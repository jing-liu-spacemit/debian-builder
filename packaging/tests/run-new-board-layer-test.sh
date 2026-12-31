#!/usr/bin/env bash
#
# run-new-board-layer-test.sh - new-board-layer.py 的自测。
#
# 用真实内核设备树生成补丁层，再按内核构建的方式打补丁、编译设备树、核对摘要。
# 内核源码来自 PACKAGING_SOURCE_CACHE 的原始源码包，或用 --k3-source-tree /
# --k1-source-tree 指定。只使用临时目录，不联网。
#   packaging/tests/run-new-board-layer-test.sh
#   packaging/tests/run-new-board-layer-test.sh --k3-source-tree ~/linux-6.18 --k1-source-tree ~/linux-6.6
set -o pipefail
pass_count=0
fail_count=0
pass() { printf '通过: %s\n' "$1"; pass_count=$((pass_count + 1)); }
fail() { printf '失败: %s\n' "$1" >&2; fail_count=$((fail_count + 1)); }

test_dir=$(cd -- "$(dirname -- "$0")" && pwd) || exit 1
packaging_dir=$(dirname -- "$test_dir")
tool="$packaging_dir/new-board-layer.py"
[ -f "$tool" ] || { printf '错误: 找不到 %s\n' "$tool" >&2; exit 1; }
k3_tree=""
k1_tree=""
while [ $# -gt 0 ]; do
    case "$1" in
        --k3-source-tree|--k1-source-tree)
            if [ $# -lt 2 ] || [ -z "$2" ]; then
                printf '错误: %s 后面缺少源码目录。下一步：加上源码目录，或用 --help 查看用法。\n' \
                    "$1" >&2
                exit 2
            fi
            if [ "$1" = --k3-source-tree ]; then k3_tree=$2; else k1_tree=$2; fi
            shift 2 ;;
        --k3-source-tree=*) k3_tree=${1#*=}; shift ;;
        --k1-source-tree=*) k1_tree=${1#*=}; shift ;;
        -h|--help) sed -n '1,12p' "$0"; exit 0 ;;
        *) printf '错误: 不认识的参数 %s\n' "$1" >&2; exit 2 ;;
    esac
done
for cmd in python3 tar patch dtc diff grep sed; do
    command -v "$cmd" >/dev/null 2>&1 || {
        printf '错误: 缺少命令 %s。请安装它（设备树编译器是 device-tree-compiler 包）后重试。\n' "$cmd" >&2
        exit 1
    }
done
command -v gcc >/dev/null 2>&1 || command -v cpp >/dev/null 2>&1 || {
    printf '错误: 缺少 C 预处理器 gcc 或 cpp。本测试两者都支持，请安装其中一个后重试。\n' >&2
    exit 1
}

tmp_root=$(mktemp -d "${TMPDIR:-/tmp}/new-board-layer-test.XXXXXX") || {
    printf '错误: 无法创建临时目录\n' >&2; exit 1; }
trap 'rm -rf -- "$tmp_root"' EXIT
# ---------------------------------------------------------------------------
# 取得内核源码：优先用参数，其次从源码缓存里的原始源码包解出需要的子集。
# 源码缓存的默认位置与 build-package.sh、new-board-layer.py 一致。
# ---------------------------------------------------------------------------
cache_root="${PACKAGING_SOURCE_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/debian-packaging-sources}"
orig_dir="$cache_root/orig"

sources_info() {  # soc -> 原始源码包顶层目录名、缓存里的文件名
    python3 - "$packaging_dir/linux/$1/sources.json" <<'PY'
import json, os, sys
d = json.load(open(sys.argv[1], encoding='utf-8'))
print(f"{d['source']}-{d['upstream_version']}")
print(os.path.basename(d['orig_tarball']['url']))
PY
}

extract_tree() {  # soc
    local soc=$1 top tar_name tree tarball
    local extra=()
    { read -r top; read -r tar_name; } <<< "$(sources_info "$soc")" || return 1
    tarball="$orig_dir/$tar_name"
    [ -f "$tarball" ] || return 1
    tree="$tmp_root/$soc-tree"
    mkdir -p "$tree" || return 1
    printf '从 %s 解出板级示例需要的文件\n' "$tarball" >&2
    if [ "$soc" = k3 ]; then
        extra+=("$top/arch/riscv/configs/k3_bianbu_defconfig")
    fi
    tar xf "$tarball" -C "$tree" --strip-components=1 \
        "$top/arch/riscv/boot/dts" "$top/include/dt-bindings" \
        "$top/include/uapi/linux/input-event-codes.h" \
        "$top/scripts/dtc/include-prefixes" "${extra[@]}" 2>/dev/null || true
    [ -d "$tree/arch/riscv/boot/dts/spacemit" ] &&
        [ -d "$tree/scripts/dtc/include-prefixes" ] || return 1
    printf '%s\n' "$tree"
}

[ -n "$k3_tree" ] || k3_tree=$(extract_tree k3) || k3_tree=""
[ -n "$k1_tree" ] || k1_tree=$(extract_tree k1) || k1_tree=""
if [ -z "$k3_tree" ] && [ -z "$k1_tree" ]; then
    cat >&2 <<EOF
错误: 找不到 K3 或 K1 内核源码，无法运行设备树测试。
源码缓存默认在 $cache_root，需要的原始源码包是：
  $orig_dir/linux-spacemit_6.18.3.orig.tar.xz
  $orig_dir/linux-spacemit_6.6.63.orig.tar.gz
可以这样取得源码，然后重新运行本测试：
  1. 联网运行 packaging/build-package.sh linux k3 --prepare-only，再用 --k3-source-tree 指向它打印的源码目录（K1 用 --k1-source-tree）；
  2. 或联网运行一次 packaging/new-board-layer.py --soc k3 ...，原始源码包会放进 PACKAGING_SOURCE_CACHE/orig/。
EOF
    exit 2
fi
[ -n "$k3_tree" ] || printf '提示: K3 源码不可用，跳过 K3 用例。\n'
[ -n "$k1_tree" ] || printf '提示: K1 源码不可用，跳过 K1 用例。\n'
# ---------------------------------------------------------------------------
# 公共辅助：跑工具、打补丁、按内核 scripts/Makefile.* 的参数编译设备树。
# ---------------------------------------------------------------------------
expect_reject() {  # 名称 期望的中文片段 参数...
    local name=$1 fragment=$2 log="$tmp_root/reject-$name.log"; shift 2
    if python3 "$tool" "$@" >"$log" 2>&1; then
        fail "$name 应该被拒绝，但生成成功了"
    elif grep -Fq -- "$fragment" "$log"; then
        pass "$name 被拒绝，提示包含「$fragment」"
    else
        fail "$name 的提示里没有「$fragment」：$(tail -n 2 "$log" | tr '\n' ' ')"
    fi
}

build_dtb() {  # 源码树 板名 输出.dtb
    local tree=$1 board=$2 out=$3 include="$1/scripts/dtc/include-prefixes"
    if command -v gcc >/dev/null 2>&1; then
        gcc -E -nostdinc -I "$include" -undef -D__DTS__ -x assembler-with-cpp \
            -o "$out.dts.tmp" "$tree/arch/riscv/boot/dts/spacemit/$board.dts" || return 1
    else
        cpp -nostdinc -I "$include" -undef -D__DTS__ -x assembler-with-cpp \
            -o "$out.dts.tmp" "$tree/arch/riscv/boot/dts/spacemit/$board.dts" || return 1
    fi
    dtc -o "$out" -b 0 -i "$tree/arch/riscv/boot/dts/spacemit" -i "$include" \
        "$out.dts.tmp" 2>"$out.dtc.log" || return 1
}

dtb_first_compatible() {  # dtb
    dtc -I dtb -O dts "$1" 2>/dev/null | sed -n 's/^[[:space:]]*compatible = "\([^"]*\)".*/\1/p' |
        head -n 1 | sed 's/\\0.*//'
}

verify_source() {  # soc 名称 补丁层 板名
    local soc=$1 name=$2 layer=$3 board=$4 src tree patch_file
    src=$k3_tree; [ "$soc" = k1 ] && src=$k1_tree
    tree="$tmp_root/tree-$name"
    cp -a "$src" "$tree" || { fail "$name 复制源码树失败"; return; }
    patch_file=$(ls "$layer"/linux/"$soc"/board-*.patch) || { fail "$name 找不到源码补丁"; return; }
    if patch -p1 --fuzz=0 -d "$tree" -i "$patch_file" >"$tree.patch.log" 2>&1; then
        pass "$name 源码补丁可以 patch -p1 --fuzz=0 打上"
    else
        fail "$name 源码补丁打不上：$(tail -n 2 "$tree.patch.log" | tr '\n' ' ')"; return
    fi
    if build_dtb "$tree" "$board" "$tmp_root/$name.dtb"; then
        pass "$name 按内核参数编出 DTB"
    else
        fail "$name 编不出 DTB"
    fi
}

verify_k3_packaging() {  # 名称 补丁层 固件 model 期望的 compatible
    local name=$1 layer=$2 model=$3 expect=$4 pkg="$tmp_root/pkg-$name" mach dtb sha patch_file
    cp -a "$packaging_dir/linux/k3" "$pkg" || { fail "$name 复制打包目录失败"; return; }
    patch_file=$(ls "$layer"/linux/k3/debian/board-*.patch) || { fail "$name 找不到打包补丁"; return; }
    if ! patch -p1 --fuzz=0 -d "$pkg" -i "$patch_file" >"$pkg.patch.log" 2>&1; then
        fail "$name 打包补丁打不上：$(tail -n 2 "$pkg.patch.log" | tr '\n' ' ')"; return
    fi
    pass "$name 打包补丁可以打上"
    mach=$(python3 - "$pkg/debian/lib/stubble/machdb.txt" "$model" <<'PY'
import sys
lines = open(sys.argv[1], encoding='utf-8').read().splitlines()
print(lines[lines.index('Model: ' + sys.argv[2]) + 1].split(':', 1)[1].strip())
PY
)
    dtb=$(dtb_first_compatible "$tmp_root/$name.dtb")
    if [ "$mach" = "$dtb" ] && [ "$dtb" = "$expect" ]; then
        pass "$name machdb Compatible 等于 DTB compatible[0]（$dtb）"
    else
        fail "$name machdb Compatible（$mach）不等于 DTB compatible[0]（$dtb）"
    fi
    sha=$(python3 - "$pkg/debian/lib/stubble/SOURCE.json" \
        "$pkg/debian/lib/stubble/machdb.txt" <<'PY'
import hashlib, json, sys
d = json.load(open(sys.argv[1], encoding='utf-8'))
print(d['sha256']['machdb.txt'] == hashlib.sha256(open(sys.argv[2], 'rb').read()).hexdigest())
PY
)
    [ "$sha" = True ] && pass "$name SOURCE.json 里 machdb.txt 的 sha256 与文件一致" ||
        fail "$name SOURCE.json 里 machdb.txt 的 sha256 与文件不一致"
}
# ---------------------------------------------------------------------------
# 1. 示例补丁层重新生成后必须与提交的 layer/ 逐字节相同。
# ---------------------------------------------------------------------------
if [ -n "$k3_tree" ]; then
    example="$packaging_dir/patch-layer/example-k3-board"
    out="$tmp_root/example"
    # 检查新包中是否确实增加了一个模块。
    if grep -Fxq '# CONFIG_USB_NET_AX8817X is not set' "$k3_tree/arch/riscv/configs/k3_bianbu_defconfig" &&
            ! grep -q '^CONFIG_USB_NET_AX8817X=[ym]' "$packaging_dir/linux/k3/debian/config.local/riscv64/config.k3-uefi" &&
            grep -Fxq 'CONFIG_USB_NET_AX8817X=m' "$example/input/kernel.config"; then
        pass "K3 示例启用原配置未开启的 asix 模块"
    else
        fail "检查 K3 的 k3_bianbu_defconfig、打包配置和示例，确保能新增 asix 模块"
    fi
    if python3 "$tool" --soc k3 --dts "$example/input/k3-acme-box.dts" \
            --firmware-model "Acme K3 Box" --firmware-model "acme k3 box board" \
            --config "$example/input/kernel.config" \
            --maintainer "Acme <dev@example.invalid>" --suffix +acme1 \
            --source-tree "$k3_tree" --output "$out" >"$tmp_root/example.log" 2>&1; then
        if diff -ru "$example/layer" "$out" >"$tmp_root/example.diff" 2>&1; then
            pass "示例补丁层与提交的 layer/ 逐字节相同"
            if grep -qF -- "./builder kernel k3 --layer " "$tmp_root/example.log" &&
               grep -qF -- "--cross --setup --jobs 2 --output out/kernel-k3-acme1" "$tmp_root/example.log" &&
               grep -F -- "./builder kernel k3 --layer " "$tmp_root/example.log" | grep -vFq -- "--cross" &&
               grep -qF -- "./builder board k3 --inspect out/kernel-k3-acme1" "$tmp_root/example.log"; then
                pass "同时提示电脑交叉编译、板上编译和包内设备树检查"
            else
                fail "示例缺少交叉编译、板上编译或检查命令"
            fi
        else
            fail "示例补丁层与提交的 layer/ 不同：$(head -n 3 "$tmp_root/example.diff" | tr '\n' ' ')"
        fi
    else
        fail "示例补丁层生成失败：$(tail -n 2 "$tmp_root/example.log" | tr '\n' ' ')"
    fi

    # 2. K3 派生板：子目录 helper 用 ../ 引用内核 dtsi。
    mkdir -p "$tmp_root/boards/subboard/sub"
    printf '/dts-v1/;\n#include "k3-pico-itx.dts"\n#include "sub/helper.dtsi"\n/ { model = "Acme K3 Sub"; compatible = "acme,k3-sub", "spacemit,k3"; };\n' \
        > "$tmp_root/boards/subboard/k3-acme-sub.dts"
    printf '#include "../k3-camera.dtsi"\n/ { acme-sub { status = "okay"; }; };\n' \
        > "$tmp_root/boards/subboard/sub/helper.dtsi"
    out="$tmp_root/sub-layer"
    if python3 "$tool" --soc k3 --dts "$tmp_root/boards/subboard/k3-acme-sub.dts" \
            --firmware-model "Acme K3 Sub" --maintainer "Sub <s@example.com>" \
            --source-tree "$k3_tree" --output "$out" >"$tmp_root/sub.log" 2>&1; then
        pass "K3 子目录 ../ 引用内核 dtsi 的板子生成成功"
        verify_source k3 k3-acme-sub "$out" k3-acme-sub
        verify_k3_packaging k3-acme-sub "$out" "Acme K3 Sub" "acme,k3-sub"
    else
        fail "K3 子目录板生成失败：$(tail -n 2 "$tmp_root/sub.log" | tr '\n' ' ')"
    fi

    # 3. 与内核逐字节相同的本地 dtsi 应被丢弃。
    mkdir -p "$tmp_root/boards/same"
    cp "$k3_tree/arch/riscv/boot/dts/spacemit/k3-camera.dtsi" "$tmp_root/boards/same/k3-camera.dtsi"
    printf '/dts-v1/;\n#include "k3-pico-itx.dts"\n#include "k3-camera.dtsi"\n/ { model = "Acme Same"; compatible = "acme,same-box", "spacemit,k3"; };\n' \
        > "$tmp_root/boards/same/k3-acme-same.dts"
    out="$tmp_root/same-layer"
    if python3 "$tool" --soc k3 --dts "$tmp_root/boards/same/k3-acme-same.dts" \
            --firmware-model "Acme Same" --maintainer "Same <s@example.com>" \
            --source-tree "$k3_tree" --output "$out" >"$tmp_root/same.log" 2>&1; then
        if grep -q '^+++ b/arch/riscv/boot/dts/spacemit/k3-camera.dtsi' "$out"/linux/k3/board-*.patch; then
            fail "与内核相同的本地 k3-camera.dtsi 仍被写进补丁"
        else
            pass "与内核逐字节相同的本地 dtsi 被丢弃，补丁里没有它"
        fi
    else
        fail "相同本地 dtsi 的板子生成失败：$(tail -n 2 "$tmp_root/same.log" | tr '\n' ' ')"
    fi
fi
# ---------------------------------------------------------------------------
# 4. K1 派生板：保留 spacemit,k1-x，不传 --firmware-model。
# ---------------------------------------------------------------------------
if [ -n "$k1_tree" ]; then
    mkdir -p "$tmp_root/k1"
    printf '#include "k1-x_MUSE-Pi-Pro.dts"\n/ { model = "acme k1 muse pi pro"; };\n' \
        > "$tmp_root/k1/k1-acme-muse.dts"
    out="$tmp_root/k1-layer"
    if python3 "$tool" --soc k1 --dts "$tmp_root/k1/k1-acme-muse.dts" \
            --maintainer "K1 <k@example.com>" --source-tree "$k1_tree" \
            --output "$out" >"$tmp_root/k1.log" 2>&1; then
        pass "K1 派生板不传 --firmware-model 也能生成"
        verify_source k1 k1-acme-muse "$out" k1-acme-muse
        compatible=$(dtb_first_compatible "$tmp_root/k1-acme-muse.dtb")
        [ "$compatible" = "spacemit,k1-x" ] &&
            pass "K1 派生板保留 compatible[0] = spacemit,k1-x" ||
            fail "K1 派生板 compatible[0] 是 $compatible，不是 spacemit,k1-x"
        pkg="$tmp_root/k1-pkg"; cp -a "$packaging_dir/linux/k1" "$pkg"
        patch_file=$(ls "$out"/linux/k1/debian/board-*.patch)
        if patch -p1 --fuzz=0 -d "$pkg" -i "$patch_file" >"$pkg.patch.log" 2>&1 &&
                grep -q "'k1': ('k1-acme-muse',)" "$pkg/debian/bin/stubble-image.py"; then
            pass "K1 打包补丁把 stubble-image.py 的 k1 板型换成 k1-acme-muse"
        else
            fail "K1 打包补丁没有换成单一 k1-acme-muse 板型"
        fi
    else
        fail "K1 派生板生成失败：$(tail -n 2 "$tmp_root/k1.log" | tr '\n' ' ')"
    fi
fi
# ---------------------------------------------------------------------------
# 5. 各种必须被拒绝的输入，检查中文提示里的关键片段。
# ---------------------------------------------------------------------------
if [ -n "$k3_tree" ]; then
    d="$tmp_root/reject-input"; mkdir -p "$d/space"
    common=(--soc k3 --source-tree "$k3_tree" --maintainer "Reject <r@example.com>")
    printf '/dts-v1/;\n#include "k3-pico-itx.dts"\n/ { model = "Acme Dup Compat"; };\n' > "$d/dup.dts"
    expect_reject "重复 compatible" "与内核里的板子" "${common[@]}" \
        --dts "$d/dup.dts" --firmware-model "Acme Dup Compat" --output "$tmp_root/reject-dup"
    printf '/dts-v1/;\n#include "k3-pico-itx.dts"\n/ { compatible = "acme,inherit-model", "spacemit,k3"; };\n' > "$d/inherit.dts"
    expect_reject "继承参考板的 model" "设备树 model 相同" "${common[@]}" \
        --dts "$d/inherit.dts" --output "$tmp_root/reject-inherit"
    printf '/dts-v1/;\n/ { model = "Acme FW"; compatible = "acme,fw-box", "spacemit,k3"; };\n' > "$d/fw.dts"
    expect_reject "固件 model 已在 machdb" "machdb.txt 里已经有 Model" "${common[@]}" \
        --dts "$d/fw.dts" --firmware-model "SpacemiT K3 Pico ITX" --output "$tmp_root/reject-fw"
    # pe.c accepts a firmware model ending just before a space in the table.
    expect_reject "固件短板名会选中参考板" "machdb.txt 里已经有 Model: SpacemiT K3 Pico ITX" "${common[@]}" \
        --dts "$d/fw.dts" --firmware-model "SpacemiT K3 Pico" --output "$tmp_root/reject-short"
    printf '// abs\n' > "$d/abs.dtsi"
    printf '/dts-v1/;\n#include "%s"\n/ { model = "Acme Abs"; compatible = "acme,abs-box", "spacemit,k3"; };\n' \
        "$d/abs.dtsi" > "$d/abs.dts"
    expect_reject "绝对路径 #include" "不会改写 #include 字符串" "${common[@]}" \
        --dts "$d/abs.dts" --firmware-model "Acme Abs" --output "$tmp_root/reject-abs"
    : > "$d/empty.dtsi"
    printf '/dts-v1/;\n#include "empty.dtsi"\n/ { model = "Acme Empty"; compatible = "acme,empty-box", "spacemit,k3"; };\n' > "$d/empty.dts"
    expect_reject "空的 include 文件" "是空文件" "${common[@]}" \
        --dts "$d/empty.dts" --firmware-model "Acme Empty" --output "$tmp_root/reject-empty"
    printf '// spaced\n' > "$d/space/helper file.dtsi"
    printf '/dts-v1/;\n#include "helper file.dtsi"\n/ { model = "Acme Space"; compatible = "acme,space-box", "spacemit,k3"; };\n' > "$d/space/board.dts"
    expect_reject "文件名含空格" "不能携带的字符" "${common[@]}" \
        --dts "$d/space/board.dts" --firmware-model "Acme Space" --output "$tmp_root/reject-space"
    printf '/dts-v1/;\n/ { model = "Real"; compatible = "acme,real", "spacemit,k3"; };\n' > "$d/real.dtsi"
    ln -sf real.dtsi "$d/link.dts"
    expect_reject "--dts 符号链接指向非 .dts" "文件名不是 .dts" "${common[@]}" \
        --dts "$d/link.dts" --firmware-model "Real" --output "$tmp_root/reject-link"
    # 在源码树的副本里创建 .dts，绝不能写用户给的源码树。
    inside_tree="$tmp_root/k3-inside-tree"
    mkdir -p "$inside_tree/arch/riscv/boot/dts" "$inside_tree/scripts/dtc" "$inside_tree/include"
    if cp -a "$k3_tree/arch/riscv/boot/dts/spacemit" "$inside_tree/arch/riscv/boot/dts/" &&
            cp -a "$k3_tree/scripts/dtc/include-prefixes" "$inside_tree/scripts/dtc/" &&
            cp -a "$k3_tree/include/dt-bindings" "$inside_tree/include/"; then
        inside="$inside_tree/arch/riscv/boot/dts/spacemit/k3-inside-test.dts"
        printf '/dts-v1/;\n/ { model = "Inside"; compatible = "acme,inside", "spacemit,k3"; };\n' > "$inside"
        expect_reject ".dts 位于内核源码树内" "移到内核源码树外" \
            --soc k3 --source-tree "$inside_tree" --maintainer "Reject <r@example.com>" \
            --dts "$inside" --firmware-model "Inside" --output "$tmp_root/reject-inside"
    else
        printf '提示: 无法复制 K3 设备树子集，跳过“源码树内 .dts”用例。\n'
    fi
    mkdir -p "$tmp_root/reject-nonempty"; printf 'x\n' > "$tmp_root/reject-nonempty/file"
    expect_reject "非空的 --output" "已存在且不为空" "${common[@]}" \
        --dts "$d/fw.dts" --firmware-model "Acme FW X" --output "$tmp_root/reject-nonempty"
    expect_reject "--include 文件不存在" "找不到 --include" "${common[@]}" \
        --dts "$d/fw.dts" --firmware-model "Acme FW Missing" \
        --include "$d/missing.dtsi" --output "$tmp_root/reject-missing"
    mkdir -p "$d/dupname/sub"
    printf '/dts-v1/;\n/ { model = "Acme Dup Name"; compatible = "acme,dup-name", "spacemit,k3"; };\n' \
        > "$d/dupname/board.dts"
    printf '// another board.dts in sub\n' > "$d/dupname/sub/board.dts"
    expect_reject "子目录 --include 与板名同名" "两个不同的本地文件都要放到" "${common[@]}" \
        --dts "$d/dupname/board.dts" --include "$d/dupname/sub/board.dts" \
        --firmware-model "Acme Dup Name" --output "$tmp_root/reject-dupname"
    mkdir -p "$d/symlink-real" "$d/symlink-board"
    printf '// helper\n/ { acme-helper { status = "okay"; }; };\n' > "$d/symlink-real/helper.dtsi"
    printf '/dts-v1/;\n#include "sub/helper.dtsi"\n/ { model = "Acme Symlink"; compatible = "acme,symlink-box", "spacemit,k3"; };\n' \
        > "$d/symlink-board/board.dts"
    ln -s ../symlink-real "$d/symlink-board/sub"
    expect_reject "符号链接子目录里的本地文件" "符号链接子目录" "${common[@]}" \
        --dts "$d/symlink-board/board.dts" --firmware-model "Acme Symlink" \
        --output "$tmp_root/reject-symdir"
    printf '/dts-v1/;\n/ { model = "   "; compatible = "acme,ws-box", "spacemit,k3"; };\n' > "$d/ws.dts"
    expect_reject "model 只有空白" "只有空白" "${common[@]}" \
        --dts "$d/ws.dts" --output "$tmp_root/reject-ws"
    expect_reject "输出目录为 ." "不能是空串、. 或 .." "${common[@]}" \
        --dts "$d/fw.dts" --firmware-model "Acme FW Dot" --output .
    mkdir -p "$tmp_root/symlink-target"
    ln -s "$tmp_root/symlink-target" "$tmp_root/symlink-out"
    expect_reject "输出目录是符号链接" "是符号链接" "${common[@]}" \
        --dts "$d/fw.dts" --firmware-model "Acme FW Link" --output "$tmp_root/symlink-out"
fi

printf '\n结果：通过 %d 项，失败 %d 项\n' "$pass_count" "$fail_count"
[ "$fail_count" -eq 0 ]
