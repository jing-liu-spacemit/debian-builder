#!/usr/bin/env bash
#
# run-build-package-test.sh - build-package.sh --prepare-only 的自测。
#
# 只使用临时目录和本地 Git 仓库，不联网。它会构造：
#   - 一个带自己 debian/ 和占位 Makefile 的上游源码仓库；
#   - 一个带 debian/、sources.json 和补丁层的临时打包仓库；
# 然后运行 build-package.sh --prepare-only，检查暂存源码树里的关键结果。

set -o pipefail

pass_count=0
fail_count=0

pass() { printf '通过: %s\n' "$1"; pass_count=$((pass_count + 1)); }
fail() { printf '失败: %s\n' "$1" >&2; fail_count=$((fail_count + 1)); }

assert_equal() {
    if [ "$1" = "$2" ]; then
        pass "$3"
    else
        fail "$3（期望 \"$2\"，实际 \"$1\"）"
    fi
}

assert_file_contains() {
    if [ -f "$1" ] && grep -Fq -- "$2" "$1"; then
        pass "$3"
    else
        fail "$3"
    fi
}

assert_file_missing() {
    if [ -e "$1" ]; then
        fail "$2"
    else
        pass "$2"
    fi
}

test_dir=$(cd -- "$(dirname -- "$0")" && pwd) || exit 1
packaging_dir=$(dirname -- "$test_dir")
build_script="$packaging_dir/build-package.sh"

[ -x "$build_script" ] || { printf '错误: 找不到可执行的 %s\n' "$build_script" >&2; exit 1; }

for cmd in git python3 dpkg-parsechangelog tar gzip find grep; do
    command -v "$cmd" >/dev/null 2>&1 || { printf '错误: 缺少命令 %s\n' "$cmd" >&2; exit 1; }
done

tmp_root=$(mktemp -d "${TMPDIR:-/tmp}/build-package-test.XXXXXX") || {
    printf '错误: 无法创建临时目录\n' >&2
    exit 1
}
cleanup() { rm -rf -- "$tmp_root"; }
trap cleanup EXIT

# ---------------------------------------------------------------------------
# 构造上游源码仓库：自带 debian/，另有占位 Makefile 和源码文件。
# ---------------------------------------------------------------------------
upstream="$tmp_root/upstream"
mkdir -p "$upstream/debian"
git -C "$upstream" init --quiet --initial-branch=main 2>/dev/null || git -C "$upstream" init --quiet
git -C "$upstream" config user.name "Packaging Self Test"
git -C "$upstream" config user.email "selftest@example.com"

printf 'all:\n\t@echo build\n' > "$upstream/Makefile"
printf 'upstream source\n' > "$upstream/source.txt"
printf 'upstream debian marker\n' > "$upstream/debian/upstream-marker"

git -C "$upstream" add -A
git -C "$upstream" commit --quiet -m "upstream source"
upstream_commit=$(git -C "$upstream" rev-parse HEAD) || {
    printf '错误: 无法读取上游仓库提交\n' >&2
    exit 1
}

# ---------------------------------------------------------------------------
# 构造临时打包仓库：packaging/demo/k3 有完整 debian/，packaging/empty/k3 只有 sources.json。
# ---------------------------------------------------------------------------
builder="$tmp_root/builder"
mkdir -p "$builder/packaging"
cp -- "$build_script" "$builder/packaging/build-package.sh"
chmod +x "$builder/packaging/build-package.sh"

demo="$builder/packaging/demo/k3"
mkdir -p "$demo/debian/source" "$demo/debian/patches"

printf '3.0 (quilt)\n' > "$demo/debian/source/format"

cat > "$demo/debian/control" <<'EOF'
Source: demo
Section: misc
Priority: optional
Maintainer: Test Maintainer <test@example.com>
Standards-Version: 4.6.2

Package: demo
Architecture: all
Description: demo package for packaging self-test
 Test package.
EOF

cat > "$demo/debian/changelog" <<'EOF'
demo (1.0-1) unstable; urgency=medium

  * Initial packaging.

 -- Test Maintainer <test@example.com>  Mon, 01 Jan 2026 00:00:00 +0000
EOF

cat > "$demo/debian/rules" <<'EOF'
#!/usr/bin/make -f
%:
	@:
EOF
chmod +x "$demo/debian/rules"

printf 'packaging debian marker\n' > "$demo/debian/packaging-marker"

cat > "$demo/debian/patches/0001-base.patch" <<'EOF'
Description: base patch from the packaging tree
--- a/source.txt
+++ b/source.txt
@@ -1 +1,2 @@
 upstream source
+base patch line
EOF
printf '0001-base.patch\n' > "$demo/debian/patches/series"

cat > "$demo/sources.json" <<EOF
{
  "source": "demo",
  "upstream_version": "1.0",
  "debian_revision": "1",
  "repository": "$upstream",
  "branch": "main",
  "commit": "$upstream_commit",
  "additional_sources": []
}
EOF

printf '# demo / k3\n\n自测用占位组件。\n' > "$demo/README.md"

# 只有 sources.json、没有 debian/ 的组件，用于检查错误提示。
empty="$builder/packaging/empty/k3"
mkdir -p "$empty"
cat > "$empty/sources.json" <<EOF
{
  "source": "empty",
  "upstream_version": "1.0",
  "debian_revision": "1",
  "repository": "$upstream",
  "branch": "main",
  "commit": "$upstream_commit",
  "additional_sources": []
}
EOF

# 不带 debian/control 的组件，分别用内核打包的两种方法生成 control，
# 再加一个两种入口都没有的组件检查错误提示。
make_generated_component() {
    # $1 组件名，$2 debian/rules 内容
    local dir="$builder/packaging/$1/k3"
    mkdir -p "$dir/debian/source"
    printf '3.0 (quilt)\n' > "$dir/debian/source/format"
    printf '%s (1.0-1) unstable; urgency=medium\n\n  * Initial packaging.\n\n -- Test Maintainer <test@example.com>  Mon, 01 Jan 2026 00:00:00 +0000\n' "$1" > "$dir/debian/changelog"
    printf '%s' "$2" > "$dir/debian/rules"
    chmod +x "$dir/debian/rules"
    cat > "$dir/sources.json" <<EOF
{
  "source": "$1",
  "upstream_version": "1.0",
  "debian_revision": "1",
  "repository": "$upstream",
  "branch": "main",
  "commit": "$upstream_commit",
  "additional_sources": []
}
EOF
}

# 写 control 时带上 changelog 版本，用来确认生成发生在补丁层改版本之后。
generate_control='printf "Source: %s\\n# version %s\\n" "$(dpkg-parsechangelog -S Source)" "$(dpkg-parsechangelog -S Version)" > debian/control'

make_generated_component gen-script "$(printf '#!/usr/bin/make -f\n%%:\n\t@:\n')"
printf '#!/bin/sh\nset -eu\n%s\n' "$generate_control" > "$builder/packaging/gen-script/k3/debian/ci-prepare-control"
chmod +x "$builder/packaging/gen-script/k3/debian/ci-prepare-control"

make_generated_component gen-rules "$(printf '#!/usr/bin/make -f\ndebian/control-real:\n\t%s\n%%:\n\t@:\n' "$(printf '%s' "$generate_control" | sed 's/\$/$$/g')")"

make_generated_component no-control "$(printf '#!/usr/bin/make -f\n%%:\n\t@:\n')"

# ---------------------------------------------------------------------------
# 构造补丁层。
# ---------------------------------------------------------------------------
layer="$builder/packaging/patch-layer/test-layer"
mkdir -p "$layer/demo/k3"
cat > "$layer/layer.json" <<'EOF'
{
  "name": "test-layer",
  "version_suffix": "+test1",
  "components": ["demo"],
  "boards": ["k3"],
  "maintainer": "Test Maintainer <test@example.com>",
  "description": "self-test patch layer"
}
EOF
cat > "$layer/demo/k3/0001-layer.patch" <<'EOF'
Description: layer patch
--- a/source.txt
+++ b/source.txt
@@ -1 +1,2 @@
 upstream source
+layer patch line
EOF

# Use small local sources with the real vcan configuration, without downloading Linux.
vcan="$builder/examples/vcan"
mkdir -p "$builder/examples" "$builder/packaging/linux"
cp -a -- "$packaging_dir/../examples/vcan" "$vcan" || exit 1
for board in k3 k1; do
    cp -a -- "$demo" "$builder/packaging/linux/$board"
    if [ "$board" = k3 ]; then config=config.local/riscv64/config.k3-uefi; else config=config/riscv64/config.k1; fi
    install -Dm644 /dev/null "$builder/packaging/linux/$board/debian/$config"
    echo 'CONFIG_CAN=y' > "$builder/packaging/linux/$board/debian/$config"
done

git -C "$builder" init --quiet --initial-branch=main 2>/dev/null || git -C "$builder" init --quiet
git -C "$builder" config user.name "Packaging Self Test"
git -C "$builder" config user.email "selftest@example.com"
git -C "$builder" add -A
git -C "$builder" commit --quiet -m "temporary packaging layout"
builder_commit=$(git -C "$builder" rev-parse HEAD) || {
    printf '错误: 无法读取打包仓库提交\n' >&2
    exit 1
}
expected_tree=$(git -C "$builder" rev-parse "$builder_commit:packaging/demo/k3") || {
    printf '错误: 无法读取打包子目录树对象\n' >&2
    exit 1
}

# ---------------------------------------------------------------------------
# 运行 --prepare-only。
# ---------------------------------------------------------------------------
out="$tmp_root/out"
run_log="$tmp_root/run.log"
if "$builder/packaging/build-package.sh" demo k3 --layer "$layer" --output "$out" --prepare-only >"$run_log" 2>&1; then
    pass "build-package.sh --prepare-only 正常退出"
else
    fail "build-package.sh --prepare-only 非零退出"
    sed -n '1,200p' "$run_log" >&2
fi

staged=$(sed -n 's/^源码目录：//p' "$run_log" | tail -n 1)
if [ -n "$staged" ] && [ -d "$staged" ]; then
    pass "输出里给出了实际源码目录"
else
    fail "输出里没有给出可用的源码目录"
fi

# 1. 暂存树里是打包目录提供的 debian/，上游 debian/ 已不在。
assert_file_contains "$staged/debian/control" "Source: demo" "源码树里的 debian/control 来自打包目录"
assert_file_contains "$staged/debian/packaging-marker" "packaging debian marker" "源码树里的 debian/ 是打包目录那一份"
assert_file_missing "$staged/debian/upstream-marker" "上游自带的 debian/ 已不在源码树里"

# 2. 补丁层补丁进了 debian/patches，并写在 series 末尾。
assert_file_contains "$staged/debian/patches/0001-layer.patch" "layer patch line" "补丁层补丁已复制进 debian/patches"
series_content=$(cat "$staged/debian/patches/series" 2>/dev/null)
expected_series=$(printf '0001-base.patch\n0001-layer.patch')
assert_equal "$series_content" "$expected_series" "原有补丁在前，补丁层补丁写在 series 末尾"

# 3. changelog 版本带上了补丁层后缀。
changelog_version=$(dpkg-parsechangelog -l "$staged/debian/changelog" -S Version 2>/dev/null)
assert_equal "$changelog_version" "1.0-1+test1" "changelog 顶部版本带上了补丁层后缀"
assert_file_contains "$staged/debian/changelog" "Initial packaging." "原有 changelog 记录仍然保留"

# 4. 原始源码包排除了上游 debian/。
orig_tar=$(find "$out" -type f -name 'demo_1.0.orig.tar.gz' | head -n 1)
if [ -n "$orig_tar" ]; then
    pass "生成了原始源码包 demo_1.0.orig.tar.gz"
    if tar -tzf "$orig_tar" | grep -q '^demo-1.0/debian/'; then
        fail "原始源码包里不应包含上游 debian/"
    else
        pass "原始源码包排除了上游 debian/"
    fi
    if tar -tzf "$orig_tar" | grep -Fxq 'demo-1.0/source.txt'; then
        pass "原始源码包包含上游源码文件"
    else
        fail "原始源码包缺少上游源码文件"
    fi
else
    fail "没有找到原始源码包 demo_1.0.orig.tar.gz"
fi

# 5. 三项固定输入都写进了 BUILD-INPUTS.txt。
inputs=$(find "$out" -type f -name 'BUILD-INPUTS.txt' | head -n 1)
assert_file_contains "$inputs" "source_commit=$upstream_commit" "记录了源码提交"
assert_file_contains "$inputs" "builder_commit=$builder_commit" "记录了制作器提交"
assert_file_contains "$inputs" "packaging_tree=$expected_tree" "记录了打包子目录树对象"

# 6. 输入不合法时给出可操作的中文错误。
bad_component_log="$tmp_root/bad-component.log"
if "$builder/packaging/build-package.sh" nosuch k3 --output "$tmp_root/out-nosuch" --prepare-only >"$bad_component_log" 2>&1; then
    fail "不存在的组件应当报错"
else
    if grep -Fq "找不到打包目录" "$bad_component_log"; then
        pass "不存在的组件给出中文错误"
    else
        fail "不存在的组件没有给出明确的错误"
    fi
fi

empty_log="$tmp_root/empty.log"
if "$builder/packaging/build-package.sh" empty k3 --output "$tmp_root/out-empty" --prepare-only >"$empty_log" 2>&1; then
    fail "缺少 debian/ 的组件应当报错"
else
    if grep -Fq "还没有 debian/" "$empty_log"; then
        pass "缺少 debian/ 时给出中文错误"
    else
        fail "缺少 debian/ 时的错误信息不明确"
    fi
fi

# 7. 打包目录不带 debian/control 时，按打包目录提供的规则生成。
gen_layer="$builder/packaging/patch-layer/gen-layer"
mkdir -p "$gen_layer/gen-script/k3"
cat > "$gen_layer/layer.json" <<'EOF'
{
  "name": "gen-layer",
  "version_suffix": "+gen1",
  "components": ["gen-script"],
  "boards": ["k3"],
  "maintainer": "Test Maintainer <test@example.com>"
}
EOF
gen_script_log="$tmp_root/gen-script.log"
if "$builder/packaging/build-package.sh" gen-script k3 --layer "$gen_layer" --output "$tmp_root/out-gen-script" --prepare-only >"$gen_script_log" 2>&1; then
    gen_dir=$(sed -n 's/^源码目录：//p' "$gen_script_log" | tail -n 1)
    assert_file_contains "$gen_dir/debian/control" "# version 1.0-1+gen1" "ci-prepare-control 在补丁层改版本之后生成了 control"
    assert_file_contains "$(dirname "$gen_dir")/../BUILD-INPUTS.txt" "control_generated_by=./debian/ci-prepare-control" "BUILD-INPUTS.txt 记录了 control 的生成入口"
else
    fail "带 ci-prepare-control 的组件应当准备成功"
    sed -n '1,80p' "$gen_script_log" >&2
fi

gen_rules_log="$tmp_root/gen-rules.log"
if "$builder/packaging/build-package.sh" gen-rules k3 --output "$tmp_root/out-gen-rules" --prepare-only >"$gen_rules_log" 2>&1; then
    gen_dir=$(sed -n 's/^源码目录：//p' "$gen_rules_log" | tail -n 1)
    assert_file_contains "$gen_dir/debian/control" "Source: gen-rules" "debian/control-real 目标生成了 control"
else
    fail "带 debian/control-real 目标的组件应当准备成功"
    sed -n '1,80p' "$gen_rules_log" >&2
fi

no_control_log="$tmp_root/no-control.log"
if "$builder/packaging/build-package.sh" no-control k3 --output "$tmp_root/out-no-control" --prepare-only >"$no_control_log" 2>&1; then
    fail "既没有 control 也没有生成入口的组件应当报错"
else
    if grep -Fq "也没有生成它的入口" "$no_control_log"; then
        pass "缺少 control 和生成入口时给出中文错误"
    else
        fail "缺少 control 和生成入口时的错误信息不明确"
        sed -n '1,40p' "$no_control_log" >&2
    fi
fi

# 8. 打包补丁：只允许改 debian/ 下除 changelog 以外的文件，并在生成 control 之前打上。
pkg_layer="$builder/packaging/patch-layer/pkg-layer"
mkdir -p "$pkg_layer/demo/k3/debian"
cat > "$pkg_layer/layer.json" <<'EOF'
{
  "name": "pkg-layer",
  "version_suffix": "+pkg1",
  "components": ["demo"],
  "boards": ["k3"],
  "maintainer": "Test Maintainer <test@example.com>"
}
EOF
cat > "$pkg_layer/demo/k3/debian/0001-marker.patch" <<'EOF'
Description: change a packaging file
--- a/debian/packaging-marker
+++ b/debian/packaging-marker
@@ -1 +1,2 @@
 packaging debian marker
+-- a line that looks like a diff header inside a hunk
EOF
pkg_log="$tmp_root/pkg-layer.log"
if (cd "$tmp_root" && "$builder/packaging/build-package.sh" demo k3 --layer "builder/packaging/patch-layer/pkg-layer" --output "$tmp_root/out-pkg" --prepare-only) >"$pkg_log" 2>&1; then
    pkg_dir=$(sed -n 's/^源码目录：//p' "$pkg_log" | tail -n 1)
    assert_file_contains "$pkg_dir/debian/packaging-marker" "a line that looks like a diff header" "相对路径的补丁层也能打上打包补丁"
    assert_file_contains "$pkg_dir/debian/changelog" "1 packaging patch(es)" "changelog 记录了打包补丁数量"
else
    fail "合法的打包补丁应当打上"
    sed -n '1,60p' "$pkg_log" >&2
fi

cat > "$pkg_layer/demo/k3/debian/0002-outside.patch" <<'EOF'
--- a/source.txt
+++ b/source.txt
@@ -1 +1,2 @@
 upstream source
+not allowed
EOF
bad_pkg_log="$tmp_root/bad-pkg-layer.log"
if "$builder/packaging/build-package.sh" demo k3 --layer "$pkg_layer" --output "$tmp_root/out-bad-pkg" --prepare-only >"$bad_pkg_log" 2>&1; then
    fail "打包补丁改 debian/ 以外的文件应当报错"
else
    assert_file_contains "$bad_pkg_log" "source.txt" "打包补丁改 debian/ 以外的文件时报出具体路径"
fi
rm -f "$pkg_layer/demo/k3/debian/0002-outside.patch"

cat > "$pkg_layer/demo/k3/debian/0002-stale.patch" <<'EOF'
--- a/debian/packaging-marker
+++ b/debian/packaging-marker
@@ -1 +1 @@
-something that is not there
+replacement
EOF
stale_log="$tmp_root/stale-pkg-layer.log"
if "$builder/packaging/build-package.sh" demo k3 --layer "$pkg_layer" --output "$tmp_root/out-stale-pkg" --prepare-only >"$stale_log" 2>&1; then
    fail "打不上的打包补丁应当报错"
else
    assert_file_contains "$stale_log" "无法打到当前打包目录上" "打不上的打包补丁给出中文错误"
fi
rm -f "$pkg_layer/demo/k3/debian/0002-stale.patch"

# 9. 远端仓库（file:// 地址）走缓存和按提交获取，不直接读本地目录。
remote="$builder/packaging/remote/k3"
mkdir -p "$remote"
cp -a "$demo/debian" "$remote/debian"
sed -i 's/^demo (/remote (/' "$remote/debian/changelog"
sed -i 's/^Source: demo/Source: remote/' "$remote/debian/control"
cat > "$remote/sources.json" <<EOF
{
  "source": "remote",
  "upstream_version": "1.0",
  "debian_revision": "1",
  "repository": "file://$upstream",
  "branch": "main",
  "commit": "$upstream_commit",
  "additional_sources": []
}
EOF
git -C "$builder" add -A && git -C "$builder" commit --quiet -m "remote component"
remote_log="$tmp_root/remote.log"
if PACKAGING_SOURCE_CACHE="$tmp_root/cache" "$builder/packaging/build-package.sh" remote k3 --output "$tmp_root/out-remote" --prepare-only >"$remote_log" 2>&1; then
    assert_file_contains "$remote_log" "从 file://$upstream 获取" "file:// 地址按远端仓库获取"
    if ls -d "$tmp_root"/cache/*-remote-k3 >/dev/null 2>&1; then
        pass "远端仓库缓存在 PACKAGING_SOURCE_CACHE 下"
    else
        fail "远端仓库没有缓存到 PACKAGING_SOURCE_CACHE"
    fi
else
    fail "file:// 仓库应当准备成功"
    sed -n '1,60p' "$remote_log" >&2
fi

# 10. 原始源码包：摘要对就直接用，不再访问仓库；摘要不对时报错，auto 时退回 Git。
tarball="$builder/packaging/tarball/k3"
mkdir -p "$tarball"
cp -a "$demo/debian" "$tarball/debian"
sed -i 's/^demo (/tarball (/' "$tarball/debian/changelog"
sed -i 's/^Source: demo/Source: tarball/' "$tarball/debian/control"
mkdir -p "$tmp_root/orig-src"
git -C "$upstream" archive --prefix=tarball-1.0/ "$upstream_commit" | gzip -n > "$tmp_root/orig-src/tarball_1.0.orig.tar.gz"
orig_sha=$(sha256sum < "$tmp_root/orig-src/tarball_1.0.orig.tar.gz" | cut -d' ' -f1)
write_tarball_sources() {  # $1 sha256，$2 repository
    cat > "$tarball/sources.json" <<EOF
{
  "source": "tarball",
  "upstream_version": "1.0",
  "debian_revision": "1",
  "repository": "$2",
  "branch": "main",
  "commit": "$upstream_commit",
  "orig_tarball": {
    "url": "file://$tmp_root/orig-src/tarball_1.0.orig.tar.gz",
    "sha256": "$1",
    "commit": "$upstream_commit"
  },
  "additional_sources": []
}
EOF
}
write_tarball_sources "$orig_sha" "$tmp_root/no-such-repository"
git -C "$builder" add -A && git -C "$builder" commit --quiet -m "tarball component"
tarball_log="$tmp_root/tarball.log"
if PACKAGING_SOURCE_CACHE="$tmp_root/cache" "$builder/packaging/build-package.sh" tarball k3 --output "$tmp_root/out-tarball" --prepare-only >"$tarball_log" 2>&1; then
    tarball_dir=$(sed -n 's/^源码目录：//p' "$tarball_log" | tail -n 1)
    assert_file_contains "$tarball_dir/source.txt" "upstream source" "用原始源码包准备了源码树（仓库地址无效也不影响）"
    assert_file_contains "$(dirname "$tarball_dir")/../BUILD-INPUTS.txt" "source_origin=orig_tarball" "BUILD-INPUTS.txt 记录了源码来自原始源码包"
else
    fail "摘要正确的原始源码包应当准备成功"
    sed -n '1,60p' "$tarball_log" >&2
fi

# K3 的开发归档不提供等价 Git 发布仓库。无仓库时自动模式也只认匹配的归档。
archive_cmd=("$builder/packaging/build-package.sh" tarball k3)
archive_log="$tmp_root/archive-only.log"
sed -i '/"repository":/d' "$tarball/sources.json"
if "${archive_cmd[@]}" --dry-run >"$archive_log" 2>&1; then
    fail "只填写分支时应当报错"
else
    assert_file_contains "$archive_log" "repository 和 branch" "仓库和分支必须成对提供"
fi
sed -i '/"branch":/d' "$tarball/sources.json"
if PACKAGING_SOURCE_CACHE="$tmp_root/cache" "${archive_cmd[@]}" --prepare-only \
        --output "$tmp_root/out-archive-only" >"$archive_log" 2>&1; then
    pass "只指定源码包时 auto 能准备源码"
else
    fail "有配套源码包时不应要求远端仓库"
fi
if "${archive_cmd[@]}" --dry-run --source git >"$archive_log" 2>&1; then
    fail "仅有源码包时不允许强制使用 git"
else
    assert_file_contains "$archive_log" "--source tarball" "无仓库时提示选用源码包"
fi
sed -i "s/$orig_sha/$(printf '%064d' 0)/" "$tarball/sources.json"
if PACKAGING_SOURCE_CACHE="$tmp_root/cache-archive" "${archive_cmd[@]}" --prepare-only \
        --output "$tmp_root/out-bad-archive" >"$archive_log" 2>&1 || grep -Fq '改从 Git 获取' "$archive_log"; then
    fail "无仓库时源码包校验失败应停止"
else
    assert_file_contains "$archive_log" "原始源码包摘要不符" "无仓库且摘要不符时停止"
fi
sed -i "0,/$upstream_commit/s//$(printf '%040d' 0)/" "$tarball/sources.json"
if "${archive_cmd[@]}" --dry-run >"$archive_log" 2>&1; then
    fail "无仓库时不能绕开归档提交"
else
    assert_file_contains "$archive_log" "orig_tarball 必须与 commit 匹配" "无仓库时拒绝不匹配的提交"
fi

write_tarball_sources "$(printf '0%.0s' $(seq 64))" "$tmp_root/no-such-repository"
bad_tarball_log="$tmp_root/bad-tarball.log"
if PACKAGING_SOURCE_CACHE="$tmp_root/cache-bad" "$builder/packaging/build-package.sh" tarball k3 --source tarball --output "$tmp_root/out-bad-tarball" --prepare-only >"$bad_tarball_log" 2>&1; then
    fail "摘要不符的原始源码包应当报错"
else
    assert_file_contains "$bad_tarball_log" "原始源码包摘要不符" "摘要不符时给出中文错误"
fi

write_tarball_sources "$(printf '0%.0s' $(seq 64))" "$upstream"
fallback_log="$tmp_root/fallback.log"
if PACKAGING_SOURCE_CACHE="$tmp_root/cache-fallback" "$builder/packaging/build-package.sh" tarball k3 --output "$tmp_root/out-fallback" --prepare-only >"$fallback_log" 2>&1; then
    assert_file_contains "$fallback_log" "改从 Git 获取" "auto 模式下原始源码包不可用时退回 Git"
else
    fail "auto 模式下原始源码包不可用时应当退回 Git"
    sed -n '1,60p' "$fallback_log" >&2
fi

for board in k3 k1; do
    cfg_log="$tmp_root/kernel-$board.log"
    cfg_cmd=("$builder/packaging/build-package.sh" linux "$board" --layer "$vcan" --output "$tmp_root/kernel" --prepare-only)
    if "${cfg_cmd[@]}" >"$cfg_log" 2>&1; then
        cfg_dir=$(sed -n 's/^源码目录：//p' "$cfg_log" | tail -n 1)
        if [ "$board" = k3 ]; then config=config.local/riscv64/config.k3-uefi; else config=config/riscv64/config.k1; fi
        assert_file_contains "$cfg_dir/debian/$config" "CONFIG_CAN_VCAN=m" "$board 用 kernel.config 添加选项"
        assert_file_contains "$cfg_dir/debian/$config" "CONFIG_CAN=y" "$board 原有选项保留"
        assert_file_contains "$cfg_dir/debian/changelog" "1.0-1+vcan1" "$board 带配置版本后缀"
        digest=$(sha256sum < "$vcan/linux/$board/kernel.config" | cut -d' ' -f1)
        assert_file_contains "$cfg_dir/../../BUILD-INPUTS.txt" "kernel_config_sha256=$digest" "$board 记录自定义配置摘要"
        assert_equal "$(cat "$builder/packaging/linux/$board/debian/$config")" "CONFIG_CAN=y" "$board 参考配置不变"
    else
        fail "$board 内核配置层"
        tail -10 "$cfg_log" >&2
    fi
done
for bad in 'CONFIG_CAN_VCAN=y' 'CONFIG_CAN_TEST=?' 'CONFIG_CAN_DEV=m # comment'; do
    printf 'CONFIG_CAN_VCAN=m\n%s\n' "$bad" >"$vcan/linux/$board/kernel.config"
    if "${cfg_cmd[@]}" >"$cfg_log" 2>&1; then
        fail "不接受重复或错误的内核配置 $bad"
    else
        assert_file_contains "$cfg_log" 'kernel.config:2' '错误内核配置给出文件和行号'
    fi
done

printf '\n通过 %d 项，失败 %d 项\n' "$pass_count" "$fail_count"
[ "$fail_count" -eq 0 ]
