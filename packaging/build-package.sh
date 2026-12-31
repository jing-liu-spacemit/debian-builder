#!/usr/bin/env bash
#
# build-package.sh - 按「源码提交 + 打包目录」构建 Debian 二进制包。
#
# 用法：
#   packaging/build-package.sh <组件> <板型> [--layer 目录] [--output 目录] [--source 方式] [--prepare-only]
#
# 本脚本不修改仓库里的打包目录。所有中间文件都放在 --output 指定的工作目录里，
# 每次构建的固定输入写在该工作目录的 BUILD-INPUTS.txt。
#
# 这里故意不使用 set -e。每一步都检查返回码并给出可操作的中文错误，
# 避免命令失败后只留下一个没有上下文的退出状态。

set -o pipefail

info() { printf '%s\n' "$*"; }
warn() { printf '警告: %s\n' "$*" >&2; }
die() { printf '错误: %s\n' "$*" >&2; exit 1; }

usage() {
    cat <<'EOF'
用法: build-package.sh <组件> <板型> [选项]

读取 packaging/<组件>/<板型>/sources.json 记录的完整提交，取得对应的原始源码包，
放入 packaging/<组件>/<板型>/debian，按需追加补丁层，然后构建二进制包。

选项:
  --layer 目录     追加 layer.json 和 <组件>/<板型>/*.patch。只改内核选项可用 linux/<板型>/kernel.config。
  --output 目录    工作目录。默认是仓库根目录下的 build/packaging。
  --source 方式    源码从哪里取：auto（默认）、tarball 或 git。
                   tarball 下载 sources.json 里 orig_tarball 记录的原始源码包并核对
                   摘要。git 从 repository 按提交获取。auto 优先用匹配的源码包。
                   只有配方指定了仓库和分支才可回退到 Git。K3 开发版只用源码包。
  --dry-run        检查本地版本和配置，列出补丁。不下载、不创建目录。
  --bsp-tag 标签   使用已固定标签和提交的公开 GitHub 内核。
  --from-git 目录  从本机内核仓库读取 --bsp-tag 或 --commit 指定的完整提交。
  --offline        只用本机源码和缓存。内核还需提前缓存上游打包文件，见 packaging/README.md。
  --prepare-only   只准备源码目录并打印路径，不运行 dpkg-buildpackage。
  -h, --help       显示本帮助。

示例:
  packaging/build-package.sh linux k3 --prepare-only
  packaging/build-package.sh linux k3 --layer packaging/patch-layer/example-k3-board/layer
EOF
}

# 定位脚本所在目录。脚本位于 packaging/ 下，仓库根目录是它的上一级。
script_dir=$(cd -- "$(dirname -- "$0")" && pwd) || {
    printf '错误: 无法定位脚本所在目录\n' >&2
    exit 1
}
repo_root=$(dirname -- "$script_dir")
packaging_root="$script_dir"

component=""
board=""
layer_dir=""
output_dir=""
source_mode=auto
source_args=()
offline=0
prepare_only=0
dry_run=0

while [ $# -gt 0 ]; do
    case "$1" in
        --layer)
            [ $# -ge 2 ] || die "--layer 需要一个目录参数"
            layer_dir=$2
            shift 2
            ;;
        --output)
            [ $# -ge 2 ] || die "--output 需要一个目录参数"
            output_dir=$2
            shift 2
            ;;
        --source)
            [ $# -ge 2 ] || die "--source 需要 auto、tarball 或 git"
            source_mode=$2
            shift 2
            ;;
        --bsp-tag|--from-git|--commit)
            [ $# -ge 2 ] || die "$1 需要参数"
            source_args+=("$1" "$2")
            shift 2
            ;;
        --offline)
            offline=1
            shift
            ;;
        --prepare-only)
            prepare_only=1
            shift
            ;;
        --dry-run)
            dry_run=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        --*)
            die "未知选项 $1。用 --help 查看可用选项。"
            ;;
        *)
            if [ -z "$component" ]; then
                component=$1
            elif [ -z "$board" ]; then
                board=$1
            else
                die "参数过多：$1。用法是 build-package.sh <组件> <板型> [选项]。"
            fi
            shift
            ;;
    esac
done

[ -n "$component" ] || die "缺少组件参数。用法是 build-package.sh <组件> <板型> [选项]。"
[ -n "$board" ] || die "缺少板型参数。用法是 build-package.sh <组件> <板型> [选项]。"
case "$source_mode" in
    auto|tarball|git) ;;
    *) die "--source 只能是 auto、tarball 或 git，收到的是 $source_mode。" ;;
esac

case "$component" in
    */*|.*) die "组件名 $component 不合法：不能包含斜杠，也不能以点开头。" ;;
esac
case "$board" in
    */*|.*) die "板型名 $board 不合法：不能包含斜杠，也不能以点开头。" ;;
esac

pkg_dir="$packaging_root/$component/$board"
[ -d "$pkg_dir" ] || die "找不到打包目录 $pkg_dir。请检查组件和板型的拼写，或按 packaging/README.md 新建该目录。"
sources_json="$pkg_dir/sources.json"
[ -f "$sources_json" ] || die "找不到 $sources_json。请按 packaging/sources.example.json 的字段补全 sources.json。"

require_cmd() {
    command -v "$1" >/dev/null 2>&1 || die "缺少命令 $1。$2"
}
require_cmd python3 "sources.json 由 python3 解析，请先安装 python3。"

# ---------------------------------------------------------------------------
# 解析 sources.json
# ---------------------------------------------------------------------------
parsed=$(
    python3 -I - "$sources_json" <<'PY'
import json
import re
import shlex
import sys

path = sys.argv[1]


def fail(message):
    sys.exit("sources.json 错误（%s）：%s" % (path, message))


try:
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
except OSError as exc:
    fail("无法读取文件：%s" % exc)
except json.JSONDecodeError as exc:
    fail("JSON 格式不正确：第 %d 行第 %d 列，%s" % (exc.lineno, exc.colno, exc.msg))

if not isinstance(data, dict):
    fail("顶层必须是一个 JSON 对象")


def text(key, required=True):
    value = data.get(key)
    if value is None:
        if required:
            fail("缺少字段 %s" % key)
        return ""
    if not isinstance(value, str) or not value.strip():
        fail("字段 %s 必须是非空字符串" % key)
    return value.strip()


source = text("source")
upstream_version = text("upstream_version")
debian_revision = text("debian_revision")
repository = text("repository", required=False)
branch = text("branch", required=False)
if bool(repository) != bool(branch):
    fail("repository 和 branch 必须一起填写。只使用源码包时请同时省略。")
commit = text("commit")

if not re.fullmatch(r"[a-z0-9][a-z0-9+.-]*", source):
    fail("字段 source 只能包含小写字母、数字和 + . -，例如 linux")
if not re.fullmatch(r"[0-9][0-9A-Za-z.+:~]*", upstream_version):
    fail("字段 upstream_version 必须以数字开头，只能包含数字、字母和 . + : ~，例如 6.18.0")
if not re.fullmatch(r"[0-9A-Za-z.+~]+", debian_revision):
    fail("字段 debian_revision 只能包含数字、字母和 + . ~，例如 1")
if "<" in commit or ">" in commit:
    fail("字段 commit 还是占位符。请在源码仓库中运行 git rev-parse HEAD，把完整提交填进来。")
if not re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", commit):
    fail("字段 commit 必须是完整的 40 位或 64 位十六进制提交号，不能是短号或分支名。")
if "<" in branch or ">" in branch:
    fail("字段 branch 还是占位符。请填写源码分支。")
if branch and (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/+-]*", branch) or ".." in branch or branch.endswith("/") or branch.endswith(".lock") or "@{" in branch):
    fail("字段 branch 不是合法的 Git 分支名：要以字母或数字开头，不能包含空白、.. 或以 .lock 结尾。")
if "<" in repository or ">" in repository:
    fail("字段 repository 还是占位符。请填写源码仓库地址，或本机可读的克隆目录。")
if any(ch.isspace() for ch in repository):
    fail("字段 repository 不能包含空白。")


def emit(key, value):
    print("%s=%s" % (key, shlex.quote(str(value))))


orig = data.get("orig_tarball")
orig_url = orig_sha256 = orig_commit = ""
if orig is not None:
    if not isinstance(orig, dict):
        fail("字段 orig_tarball 必须是对象，包含 url、sha256 和 commit。")
    missing = [key for key in ("url", "sha256", "commit") if not isinstance(orig.get(key), str) or not orig[key].strip()]
    if missing:
        fail("字段 orig_tarball 缺少 %s。" % "、".join(missing))
    orig_url = orig["url"].strip()
    orig_sha256 = orig["sha256"].strip().lower()
    orig_commit = orig["commit"].strip().lower()
    if any(ch.isspace() for ch in orig_url):
        fail("orig_tarball 的 url 不能包含空白。")
    if not re.fullmatch(r"[0-9a-f]{64}", orig_sha256):
        fail("orig_tarball 的 sha256 必须是 64 位十六进制摘要。")
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", orig_commit):
        fail("orig_tarball 的 commit 必须是完整提交号，说明这个源码包与哪个提交的树相同。")
    expected = "%s_%s.orig.tar." % (source, upstream_version)
    if not orig_url.rsplit("/", 1)[-1].startswith(expected):
        fail("orig_tarball 的文件名应以 %s 开头。" % expected)

if not repository and orig_commit != commit.lower():
    fail("未配置 Git 仓库时，orig_tarball 必须与 commit 匹配。")
emit("SRC_SOURCE", source)
emit("SRC_UPSTREAM_VERSION", upstream_version)
emit("SRC_DEBIAN_REVISION", debian_revision)
emit("SRC_REPOSITORY", repository)
emit("SRC_BRANCH", branch)
emit("SRC_COMMIT", commit.lower())
emit("SRC_ORIG_URL", orig_url)
emit("SRC_ORIG_SHA256", orig_sha256)
emit("SRC_ORIG_COMMIT", orig_commit)

additional = data.get("additional_sources", [])
if additional is None:
    additional = []
if not isinstance(additional, list):
    fail("字段 additional_sources 必须是数组。")

seen_names = set()
seen_prefixes = set()
for index, item in enumerate(additional):
    label = "additional_sources[%d]" % index
    if not isinstance(item, dict):
        fail("%s 必须是对象。" % label)
    missing = [key for key in ("name", "prefix", "repository", "branch", "commit") if key not in item]
    if missing:
        fail("%s 缺少字段 %s。" % (label, "、".join(missing)))

    name = item["name"]
    prefix = item["prefix"]
    repo = item["repository"]
    add_branch = item["branch"]
    add_commit = item["commit"]

    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9+-]*", name):
        fail("%s 的 name 只能包含小写字母、数字和 + -，它会被用在原始源码包文件名里。" % label)
    if name in seen_names:
        fail("additional_sources 里 name 重复：%s。" % name)
    seen_names.add(name)

    if not isinstance(prefix, str):
        fail("%s 的 prefix 必须是字符串。" % label)
    prefix = prefix.strip().strip("/")
    if "<" in prefix or ">" in prefix:
        fail("%s 的 prefix 还是占位符。请填写附加源码在源码树中的相对目录。" % label)
    if not prefix or prefix == "." or prefix.startswith("../") or "/../" in prefix or prefix.endswith("/.."):
        fail("%s 的 prefix 必须是源码树内的相对目录，例如 edk2-platforms。" % label)
    if prefix in seen_prefixes:
        fail("additional_sources 里 prefix 重复：%s。" % prefix)
    seen_prefixes.add(prefix)

    for key, value in (("repository", repo), ("branch", add_branch), ("commit", add_commit)):
        if not isinstance(value, str) or not value.strip():
            fail("%s 的 %s 必须是非空字符串。" % (label, key))
    repo = repo.strip()
    add_branch = add_branch.strip()
    add_commit = add_commit.strip()

    if "<" in add_commit or ">" in add_commit:
        fail("%s 的 commit 还是占位符。请填写完整提交。" % label)
    if not re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", add_commit):
        fail("%s 的 commit 必须是完整的 40 位或 64 位十六进制提交号。" % label)
    if "<" in add_branch or ">" in add_branch:
        fail("%s 的 branch 还是占位符。请填写附加源码分支。" % label)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/+-]*", add_branch) or ".." in add_branch or add_branch.endswith("/") or add_branch.endswith(".lock") or "@{" in add_branch:
        fail("%s 的 branch 不是合法的 Git 分支名：要以字母或数字开头，不能包含空白、.. 或以 .lock 结尾。" % label)
    if "<" in repo or ">" in repo or any(ch.isspace() for ch in repo):
        fail("%s 的 repository 必须填写源码仓库地址，或本机可读的克隆目录。" % label)

    emit("ADD_%d_NAME" % index, name)
    emit("ADD_%d_PREFIX" % index, prefix)
    emit("ADD_%d_REPOSITORY" % index, repo)
    emit("ADD_%d_BRANCH" % index, add_branch)
    emit("ADD_%d_COMMIT" % index, add_commit.lower())

emit("ADD_COUNT", len(additional))
PY
) || die "解析 $sources_json 失败。请按上面的提示修改后重试。"
eval "$parsed"

source_name=$SRC_SOURCE
upstream_version=$SRC_UPSTREAM_VERSION
debian_revision=$SRC_DEBIAN_REVISION
source_repository=$SRC_REPOSITORY
source_branch=$SRC_BRANCH
source_commit=$SRC_COMMIT
orig_url=$SRC_ORIG_URL
orig_sha256=$SRC_ORIG_SHA256
orig_commit=$SRC_ORIG_COMMIT

source_origin=git
source_suffix=""
source_upstream=""
source_tag_object=""
source_tag_commit=""
main_repo=""
# Offline is a transport restriction, not a request to switch to Git.
# Also block lazy fetches from partial clones during previews.
if (( offline || dry_run )); then
    export GIT_ALLOW_PROTOCOL=
fi
if (( ${#source_args[@]} )); then
    [ "$component" = linux ] && [ "$source_mode" = auto ] && [ "$ADD_COUNT" = 0 ] ||
        die "Use a single Linux repository and omit --source when selecting a GitHub tag or local source."
    source_mode=git
elif [ -z "$source_repository" ]; then
    [ "$source_mode" != git ] || die "此配方仅提供开发源码包。Use --source tarball or provide your own repository, branch and commit."
    source_mode=tarball
fi

base_version="${upstream_version}-${debian_revision}"

# ---------------------------------------------------------------------------
# 解析补丁层
# ---------------------------------------------------------------------------
layer_name=""
layer_suffix=""
layer_maintainer=""
layer_patch_dir=""
kernel_config=""

if [ -n "$layer_dir" ]; then
    [ -d "$layer_dir" ] || die "补丁层目录不存在：$layer_dir。请检查 --layer 后面的路径。"
    # 后面会进入源码目录打补丁，相对路径要先换成绝对路径。
    layer_dir=$(cd -- "$layer_dir" && pwd) || die "无法进入补丁层目录 $layer_dir。"
    layer_json="$layer_dir/layer.json"
    [ -f "$layer_json" ] || die "补丁层缺少 layer.json：$layer_json。"

    parsed=$(
        python3 -I - "$layer_json" "$component" "$board" <<'PY'
import json
import re
import shlex
import sys

path, component, board = sys.argv[1], sys.argv[2], sys.argv[3]


def fail(message):
    sys.exit("layer.json 错误（%s）：%s" % (path, message))


try:
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
except OSError as exc:
    fail("无法读取文件：%s" % exc)
except json.JSONDecodeError as exc:
    fail("JSON 格式不正确：第 %d 行第 %d 列，%s" % (exc.lineno, exc.colno, exc.msg))

if not isinstance(data, dict):
    fail("顶层必须是一个 JSON 对象")


def text(key):
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        fail("字段 %s 必须是非空字符串" % key)
    return value.strip()


name = text("name")
version_suffix = text("version_suffix")
maintainer = text("maintainer")

if "\n" in name or "\r" in name:
    fail("字段 name 不能包含换行")
if not re.fullmatch(r"[+~][0-9A-Za-z.+~]*", version_suffix):
    fail("字段 version_suffix 必须以 + 或 ~ 开头，只能包含数字、字母和 + . ~，例如 +trial1")
if "\n" in maintainer or "\r" in maintainer or "<" not in maintainer or ">" not in maintainer or "@" not in maintainer:
    fail("字段 maintainer 要写成 Name <email> 的形式，例如 Example Maintainer <maintainer@example.com>")

components = data.get("components")
boards = data.get("boards")
if not isinstance(components, list) or not components:
    fail("字段 components 必须是非空数组，例如 [\"linux\"]")
if not isinstance(boards, list) or not boards:
    fail("字段 boards 必须是非空数组，例如 [\"k3\"]")
if any(not isinstance(item, str) or not item for item in components):
    fail("字段 components 里的每一项都必须是非空字符串")
if any(not isinstance(item, str) or not item for item in boards):
    fail("字段 boards 里的每一项都必须是非空字符串")
if component not in components:
    fail("layer.json 的 components 不包含当前组件 %s。当前列表是 %s。" % (component, components))
if board not in boards:
    fail("layer.json 的 boards 不包含当前板型 %s。当前列表是 %s。" % (board, boards))


def emit(key, value):
    print("%s=%s" % (key, shlex.quote(str(value))))


emit("LAYER_NAME", name)
emit("LAYER_VERSION_SUFFIX", version_suffix)
emit("LAYER_MAINTAINER", maintainer)
PY
    ) || die "解析 $layer_json 失败。请按上面的提示修改后重试。"
    eval "$parsed"

    layer_name=$LAYER_NAME
    layer_suffix=$LAYER_VERSION_SUFFIX
    layer_maintainer=$LAYER_MAINTAINER
    layer_patch_dir="$layer_dir/$component/$board"
    [ -d "$layer_patch_dir" ] || die "补丁层里没有 $component/$board 目录：$layer_patch_dir。"
    if [ "$component" = linux ] && { [ -e "$layer_patch_dir/kernel.config" ] || [ -L "$layer_patch_dir/kernel.config" ]; }; then
        kernel_config="$layer_patch_dir/kernel.config"
        case "$board" in
            k3) fragment=debian/config.local/riscv64/config.k3-uefi ;;
            k1) fragment=debian/config/riscv64/config.k1 ;;
            *) die "没有 $board 的内核配置目录。" ;;
        esac
        # Fail before fetching a kernel tree. Only Kconfig data is accepted.
        config_digest=$(python3 -I - "$kernel_config" <<'PY'
import hashlib, pathlib, re, sys

path = pathlib.Path(sys.argv[1])
if not path.is_file():
    sys.exit(f"{path}: expected a file")
try:
    data = path.read_bytes()
    lines = data.decode("utf-8").splitlines()
except (OSError, UnicodeError) as exc:
    sys.exit(f"{path}: {exc}")
seen = {}
for number, line in enumerate(lines, 1):
    line = line.strip()
    if not line or (line.startswith("#") and not line.startswith("# CONFIG_")):
        continue
    item = re.fullmatch(r'(CONFIG_[a-zA-Z0-9_]+)=(?:[ymn]|-?[0-9]+|0x[a-fA-F0-9]+|"(?:[^"\\]|\\.)*")', line)
    item = item or re.fullmatch(r"# (CONFIG_[a-zA-Z0-9_]+) is not set", line)
    if not item:
        sys.exit(f"{path}:{number}: expected CONFIG_NAME=m, CONFIG_NAME=y or # CONFIG_NAME is not set")
    if item[1] in seen:
        sys.exit(f"{path}:{number}: {item[1]} already set on line {seen[item[1]]}")
    seen[item[1]] = number
if not seen:
    sys.exit(f"{path}: empty kernel configuration")
print(hashlib.sha256(data).hexdigest())
PY
        ) || die "检查 $kernel_config 中的配置。"
    fi
fi

if (( ${#source_args[@]} )); then
    [ "$offline" -eq 0 ] || source_args+=(--offline)
    [ "$dry_run" -eq 0 ] || source_args+=(--dry-run)
    # The helper emits only fixed variable names and shell-quoted values.
    parsed=$(python3 -I "$script_dir/lib/bsp.py" "$board" "${source_args[@]}") ||
        die "请检查板型、源码标签和仓库。Check the selected board, tag and Git repository."
    eval "$parsed"
fi
final_version="${base_version}${source_suffix}${layer_suffix}"

# A laptop can inspect the same inputs as the build host, before any downloads.
if [ "$dry_run" -eq 1 ]; then
    if [ "$source_mode" = tarball ]; then
        [ -n "$orig_url" ] && [ "$orig_commit" = "$source_commit" ] ||
            die "No source archive for $source_commit. Check sources.json or use --source git."
    fi
    info "$board  $source_name  $final_version"
    info "Source: $source_commit"
    if [ "$source_origin" = github_tag ]; then
        info "GitHub: $source_repository  $source_branch  (tag object $source_tag_object)"
        [ -z "$source_upstream" ] || printf 'Already upstream, omitted from this build:\n%s\n' "$source_upstream"
    fi
    if [ -n "$layer_dir" ]; then
        info "Layer: $layer_name  $layer_patch_dir"
        for patch_file in "$layer_patch_dir"/debian/*.patch "$layer_patch_dir"/*.patch; do
            [ -f "$patch_file" ] || continue
            info "  Patch: ${patch_file#"$layer_patch_dir"/}"
        done
        if [ -n "$kernel_config" ]; then
            info "  kernel.config -> $fragment"
            sed -nE '/^[[:space:]]*(CONFIG_|# CONFIG_)/s/^/    /p' "$kernel_config" ||
                die "Cannot read $kernel_config."
        fi
    fi
    info "Local inputs checked. No files written. Source archives, patches and driver dependencies are checked during the build."
    exit 0
fi

require_cmd git "请先安装 git。"
require_cmd tar "请先安装 tar。"
require_cmd gzip "请先安装 gzip。"
require_cmd dpkg-parsechangelog "它由 dpkg-dev 提供，请先安装 dpkg-dev。"

# ---------------------------------------------------------------------------
# 准备输出目录
# ---------------------------------------------------------------------------
if [ -z "$output_dir" ]; then
    output_dir="$repo_root/build/packaging"
fi
mkdir -p "$output_dir" || die "无法创建输出目录 $output_dir。请检查权限，或换一个 --output 目录。"
output_dir=$(cd -- "$output_dir" && pwd) || die "无法进入输出目录 $output_dir。"
work_dir=$(mktemp -d "$output_dir/build-${component}-${board}-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX") || die "无法在 $output_dir 下创建工作目录。请检查磁盘空间和权限。"
src_parent="$work_dir/src"
mkdir -p "$src_parent" || die "无法创建工作目录 $src_parent。"

# ---------------------------------------------------------------------------
# 找到源码仓库
# ---------------------------------------------------------------------------
RESOLVED_REPO=""

source_cache_root() {
    if [ -z "${HOME:-}" ] && [ -z "${XDG_CACHE_HOME:-}" ] && [ -z "${PACKAGING_SOURCE_CACHE:-}" ]; then
        die "无法确定源码缓存目录：HOME 未设置。请设置 HOME，或用 PACKAGING_SOURCE_CACHE 指定一个可写目录。"
    fi
    local root="${PACKAGING_SOURCE_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/debian-packaging-sources}"
    mkdir -p "$root" || die "无法创建源码缓存目录 $root。请用 PACKAGING_SOURCE_CACHE 指定一个可写目录。"
    printf '%s\n' "$root"
}

resolve_repo() {
    # $1 仓库地址或本地路径，$2 分支，$3 完整提交，$4 给人看的名称，$5 缓存目录名
    local url=$1
    local branch=$2
    local commit=$3
    local label=$4
    local slug=$5
    local repo=""

    if [ "${url#\~/}" != "$url" ]; then
        [ -n "${HOME:-}" ] || die "$label 的 repository 以 ~/ 开头，但 HOME 未设置。请写成绝对路径。"
        url="$HOME/${url#\~/}"
    fi

    # 本机目录直接使用；其余写法（https://、ssh://、file:// 等）都当远端仓库，
    # 缓存一份裸仓库后再取提交。
    if [ -d "$url" ]; then
        repo=$url
    else
        local cache_root
        cache_root=$(source_cache_root) || exit 1
        local cache_key
        cache_key=$(printf '%s' "$url" | cksum | cut -d' ' -f1)
        repo="$cache_root/$cache_key-$slug"
        if (( offline )) && { [ ! -d "$repo" ] || ! git -C "$repo" cat-file -e "$commit^{commit}" 2>/dev/null; }; then
            die "缺少本地提交 / Missing offline commit $commit in $repo. Prepare the sources online first."
        fi
        if [ ! -d "$repo" ]; then
            git init --bare --quiet "$repo" || die "无法初始化源码缓存 $repo。"
            git -C "$repo" remote add origin "$url" || die "无法在源码缓存 $repo 中登记远端 $url。"
        fi
        if ! git -C "$repo" cat-file -e "$commit^{commit}" >/dev/null 2>&1; then
            # 先只取这一个提交：内核仓的完整历史有数 GiB，构建只需要这一棵树。
            # 网络中断时重试；服务器不允许按提交号获取，或重试后仍失败，才退回获取
            # 分支的完整历史。缓存此前是浅克隆时必须同时补齐历史，否则更早的提交仍然缺失。
            info "源码缓存里没有提交 $commit，从 $url 获取（首次构建需要联网）。"
            local fetch_error="" attempt fetched=0
            for attempt in 1 2 3; do
                if fetch_error=$(git -C "$repo" fetch --quiet --depth 1 origin "$commit" 2>&1); then
                    fetched=1
                    break
                fi
                info "第 $attempt 次按提交号获取失败：$(printf '%s' "$fetch_error" | tail -n 2 | tr '\n' ' ')"
                case "$fetch_error" in
                    *"not our ref"*|*"unadvertised object"*|*"couldn't find remote ref"*) break ;;
                esac
                [ "$attempt" -eq 3 ] || sleep $((attempt * 10))
            done
            if [ "$fetched" -eq 0 ]; then
                info "改为获取分支 $branch 的完整历史。内核仓库的完整历史有数 GiB，网络慢时可能要一小时以上。"
                local unshallow=()
                if [ "$(git -C "$repo" rev-parse --is-shallow-repository 2>/dev/null)" = "true" ]; then
                    unshallow=(--unshallow)
                fi
                git -C "$repo" fetch --quiet "${unshallow[@]}" origin "$branch" || die "从 $url 获取分支 $branch 失败。请检查网络、仓库地址和访问权限。"
            fi
        fi
    fi

    git -C "$repo" rev-parse --git-dir >/dev/null 2>&1 || die "$label 的仓库 $repo 不是 Git 仓库。请检查 sources.json 里的 repository。"
    if ! git -C "$repo" cat-file -e "$commit^{commit}" >/dev/null 2>&1; then
        die "$label 的仓库 $repo 里找不到提交 $commit。请确认提交号完整（40 位或 64 位），并先把该提交获取到本地；本地克隆过旧时先运行 git fetch。"
    fi

    RESOLVED_REPO=$repo
}

ORIG_CACHED=""

fetch_orig_tarball() {
    # 下载（或从缓存取）sources.json 里 orig_tarball 记录的原始源码包，核对 SHA256。
    local cache_dir name cached actual
    cache_dir="$(source_cache_root)/orig" || exit 1
    mkdir -p "$cache_dir" || die "无法创建 $cache_dir。"
    name=${orig_url##*/}
    cached="$cache_dir/$name"
    if [ -f "$cached" ] && [ "$(sha256sum < "$cached" | cut -d' ' -f1)" = "$orig_sha256" ]; then
        info "使用缓存的原始源码包：$cached"
        ORIG_CACHED=$cached
        return 0
    fi
    case "$orig_url" in
        http://*|https://*)
            if (( offline )); then
                warn "缺少源码包或摘要不符 / Missing or invalid offline source: $cached. Expected SHA256 $orig_sha256."
                return 1
            fi
            require_cmd curl "下载原始源码包要用 curl，请先安装 curl。"
            info "下载原始源码包 $orig_url"
            # 终端里显示进度条，写日志时只报错误。断点续传：上次中断留下的 .partial
            # 会接着下载；续传失败再从头下载一次。
            local progress=(-sS)
            [ -t 2 ] && progress=(--progress-bar)
            if ! curl -fL "${progress[@]}" --retry 5 --retry-delay 5 --connect-timeout 30 -C - -o "$cached.partial" "$orig_url"; then
                rm -f -- "$cached.partial"
                curl -fL "${progress[@]}" --retry 5 --retry-delay 5 --connect-timeout 30 -o "$cached.partial" "$orig_url" || return 1
            fi
            ;;
        file://*) cp -- "${orig_url#file://}" "$cached.partial" || return 1 ;;
        *) cp -- "$orig_url" "$cached.partial" || return 1 ;;
    esac
    actual=$(sha256sum < "$cached.partial" | cut -d' ' -f1)
    if [ "$actual" != "$orig_sha256" ]; then
        rm -f -- "$cached.partial"
        warn "原始源码包摘要不符：应为 $orig_sha256，实际 $actual。"
        return 1
    fi
    mv -- "$cached.partial" "$cached" || return 1
    ORIG_CACHED=$cached
}

if [ "$source_mode" != git ]; then
    if [ -z "$orig_url" ]; then
        [ "$source_mode" = auto ] || die "sources.json 没有 orig_tarball，不能用 --source tarball。"
    elif [ "$orig_commit" != "$source_commit" ]; then
        # commit 改过（例如换成自己的分支）而源码包没跟着改：源码包已不对应，不能用。
        [ "$source_mode" = auto ] || die "orig_tarball 对应提交 $orig_commit，与 commit $source_commit 不同。"
        warn "sources.json 的 commit 与 orig_tarball 对应的提交不同，不用源码包，改从 Git 获取。"
    elif fetch_orig_tarball; then
        source_origin=orig_tarball
    else
        [ "$source_mode" = auto ] || die "无法取得 $orig_url。请核对开发资料，把已验签的源文件放到 $(source_cache_root)/orig/。"
        warn "无法取得原始源码包，改从 Git 获取：$source_repository"
    fi
fi
if [ "$source_origin" = git ]; then
    resolve_repo "$source_repository" "$source_branch" "$source_commit" "主源码" "$component-$board"
    main_repo=$RESOLVED_REPO
fi

# 先核对上游打包文件，再解开内核源码。提供完整 debian/ 的旧配方仍可直接复制。
kernel_packaging=""
if [ "$component" = linux ] && { [ -f "$pkg_dir/debian.patch" ] || [ -f "$packaging_root/linux/upstream.json" ]; }; then
    require_cmd patch "准备内核打包目录需要 patch，请先安装 patch。"
    kernel_packaging="$work_dir/debian"
    packaging_args=("$board" --output "$kernel_packaging")
    if (( offline )); then packaging_args+=(--offline); fi
    python3 -B "$script_dir/lib/kernel_packaging.py" "${packaging_args[@]}" ||
        die "无法准备内核打包目录，请核对上游归档和缓存。见 packaging/README.md。"
fi

add_count=${ADD_COUNT:-0}
add_names=()
add_prefixes=()
add_repos=()
add_commits=()
index=0
while [ "$index" -lt "$add_count" ]; do
    name_var="ADD_${index}_NAME"
    prefix_var="ADD_${index}_PREFIX"
    repo_var="ADD_${index}_REPOSITORY"
    branch_var="ADD_${index}_BRANCH"
    commit_var="ADD_${index}_COMMIT"
    add_name=${!name_var}
    add_prefix=${!prefix_var}
    add_repository=${!repo_var}
    add_branch=${!branch_var}
    add_commit=${!commit_var}

    resolve_repo "$add_repository" "$add_branch" "$add_commit" "附加源码 $add_name" "add-$index-$add_name"
    add_names+=("$add_name")
    add_prefixes+=("$add_prefix")
    add_repos+=("$RESOLVED_REPO")
    add_commits+=("$add_commit")
    index=$((index + 1))
done

# ---------------------------------------------------------------------------
# 生成原始源码包
# ---------------------------------------------------------------------------
if [ "$source_origin" = orig_tarball ]; then
    orig_tar="$src_parent/${orig_url##*/}"
    info "使用原始源码包 ${orig_url##*/}（与提交 $source_commit 的源码树相同）"
    ln -f -- "$ORIG_CACHED" "$orig_tar" 2>/dev/null || cp -- "$ORIG_CACHED" "$orig_tar" \
        || die "无法复制原始源码包到 $orig_tar。请检查磁盘空间。"
else
    orig_tar="$src_parent/${source_name}_${upstream_version}.orig.tar.gz"
    info "从提交 $source_commit 生成原始源码包：$orig_tar"
    paths=(. ':(exclude,top)debian')
    if [ -n "$source_suffix" ]; then
        # Keep signing and test keys out of the exported source and derivative packages.
        paths+=(':(exclude,top)arch/riscv/boot/key' ':(exclude,top)tools/testing/selftests/net/ovpn/data64.key'
                ':(exclude,top)tools/testing/selftests/sgx/sign_key.pem')
    fi
    if ! git --no-replace-objects -C "$main_repo" archive --format=tar \
            --prefix="${source_name}-${upstream_version}/" \
            "$source_commit" -- "${paths[@]}" | gzip -n > "$orig_tar"; then
        rm -f "$orig_tar"
        die "从提交 $source_commit 生成原始源码包失败。请确认仓库完整、提交存在，并且磁盘空间充足。"
    fi
fi

index=0
while [ "$index" -lt "$add_count" ]; do
    add_name=${add_names[$index]}
    add_prefix=${add_prefixes[$index]}
    add_repo=${add_repos[$index]}
    add_commit=${add_commits[$index]}
    add_tar="$src_parent/${source_name}_${upstream_version}.orig-${add_name}.tar.gz"
    info "从提交 $add_commit 生成附加原始源码包：$add_tar"
    if ! git -C "$add_repo" archive --format=tar \
            --prefix="${add_prefix}/" \
            "$add_commit" | gzip -n > "$add_tar"; then
        rm -f "$add_tar"
        die "附加源码 $add_name 从提交 $add_commit 生成原始源码包失败。请确认仓库完整、提交存在，并且磁盘空间充足。"
    fi
    index=$((index + 1))
done

# ---------------------------------------------------------------------------
# 解包后使用制作器提供的 debian/ 目录。
# ---------------------------------------------------------------------------
if ! tar -xf "$orig_tar" -C "$src_parent"; then
    die "解包原始源码包 $orig_tar 失败。请检查磁盘空间和文件完整性。"
fi

extracted="$src_parent/${source_name}-${upstream_version}"
[ -d "$extracted" ] || die "解包后没有找到目录 $extracted。原始源码包可能是空的，请检查源码仓库和提交。"

source_dir="$src_parent/${source_name}-${final_version}"
mv "$extracted" "$source_dir" || die "无法把源码目录重命名为 $source_dir。"

index=0
while [ "$index" -lt "$add_count" ]; do
    add_name=${add_names[$index]}
    add_tar="$src_parent/${source_name}_${upstream_version}.orig-${add_name}.tar.gz"
    if ! tar -xzf "$add_tar" -C "$source_dir"; then
        die "附加原始源码包 $add_tar 解包失败。请检查补丁层之外的附加源码字段。"
    fi
    index=$((index + 1))
done

[ -d "$pkg_dir/debian" ] || die "打包目录 $pkg_dir 还没有 debian/。请先按 $pkg_dir/README.md 迁移该组件的打包文件。"

# 原始源码包已经排除了顶层的 debian/，这里再删一次，兼顾附加源码包带进来的内容。
rm -rf "$source_dir/debian" || die "无法删除源码树里的 debian/ 目录：$source_dir/debian。"
if [ -n "$kernel_packaging" ]; then
    mv "$kernel_packaging" "$source_dir/debian" || die "无法安装内核打包目录。"
else
    cp -a "$pkg_dir/debian" "$source_dir/debian" || die "无法把 $pkg_dir/debian 复制进源码树。请检查目录权限。"
fi

# debian/control 可以由打包目录生成，见后面的“生成 debian/control”。
for required in changelog rules source/format; do
    [ -e "$source_dir/debian/$required" ] || die "打包目录 $pkg_dir/debian 缺少 $required。请先迁移该组件的 debian/ 文件，见 $pkg_dir/README.md。"
done
[ -x "$source_dir/debian/rules" ] || die "$pkg_dir/debian/rules 没有可执行权限。请运行 chmod +x debian/rules。"

format=$(head -n 1 "$source_dir/debian/source/format" | tr -d '\r')
[ "$format" = "3.0 (quilt)" ] || die "debian/source/format 必须是 \"3.0 (quilt)\"，当前是 \"$format\"。本打包目录只支持这种格式。"

changelog="$source_dir/debian/changelog"
parsed_version=$(dpkg-parsechangelog -l "$changelog" -S Version 2>/dev/null) || die "无法解析 $changelog 的顶部版本。请确认它是合法的 Debian changelog，可用 dpkg-parsechangelog -l $changelog 检查。"
[ "$parsed_version" = "$base_version" ] || die "sources.json 的版本 $base_version 与 debian/changelog 顶部版本 $parsed_version 不一致。请修改一处，使两者相同；补丁层会在这个版本后追加后缀。"

parsed_source=$(dpkg-parsechangelog -l "$changelog" -S Source 2>/dev/null) || die "无法从 $changelog 读取源码包名。"
[ "$parsed_source" = "$source_name" ] || die "debian/changelog 的源码包名 $parsed_source 与 sources.json 的 source $source_name 不一致。请修改一处，使两者相同。"

# ---------------------------------------------------------------------------
# 追加补丁层
# ---------------------------------------------------------------------------
patches_dir="$source_dir/debian/patches"
series="$patches_dir/series"
if [ -n "$source_upstream" ]; then
    # These two fixes overlap. Reverse the later fix first on a disposable
    # copy so the earlier one can be checked against the right source.
    check_dir="$work_dir/check-upstream"
    mkdir "$check_dir" && (cd -- "$source_dir" &&
        cp -a --parents drivers/net/ethernet/stmicro/stmmac "$check_dir") ||
        die "Cannot prepare the upstream driver check."
    mapfile -t upstream_patches <<< "$source_upstream"
    for ((index=${#upstream_patches[@]}-1; index>=0; index--)); do
        name=${upstream_patches[$index]}
        [ "$(grep -Fxc -- "$name" "$series")" = 1 ] &&
            patch -d "$check_dir" -R --force --fuzz=0 -p1 < "$patches_dir/$name" ||
            die "Cannot confirm the upstream fix for $name at $source_commit."
        awk -v skip="$name" '$0 != skip' "$series" > "$series.new" && mv -- "$series.new" "$series" ||
            die "Cannot update the temporary series for $name."
        info "Already upstream: $name"
    done
    rm -rf -- "$check_dir" || die "Cannot remove the temporary driver copy."
fi
layer_digests=()
if [ -n "$layer_dir" ]; then
    mkdir -p "$patches_dir" || die "无法创建 $patches_dir。"
    if [ ! -e "$series" ]; then
        : > "$series" || die "无法创建 $series。"
    fi
    if [ -s "$series" ] && [ "$(tail -c 1 "$series" | wc -l)" -eq 0 ]; then
        printf '\n' >> "$series" || die "无法写入 $series。"
    fi

    # 打包补丁：<补丁层>/<组件>/<板型>/debian/*.patch 修改打包规则本身（例如内核配置、
    # 要封装的设备树清单），按文件名顺序直接打到 debian/ 上。它们必须在生成
    # debian/control 之前打上，因为内核的 control 由这些文件生成。
    # 只允许改 debian/ 下除 changelog 以外的文件：版本由补丁层的 version_suffix 决定。
    packaging_applied=0
    if [ -d "$layer_patch_dir/debian" ]; then
        require_cmd patch "打包补丁要用 patch 命令，请先安装 patch。"
        for patch_file in "$layer_patch_dir"/debian/*.patch; do
            [ -f "$patch_file" ] || continue
            patch_name=$(basename -- "$patch_file")
            # 只认成对出现的文件头（--- 行紧接 +++ 行），避免把 hunk 里以 "-- " 开头的删除行当成路径。
            bad_paths=$(awk '
                function check(p) { sub(/\t.*/, "", p); sub(/^[ab]\//, "", p)
                    if (p != "/dev/null" && (p !~ /^debian\// || p == "debian/changelog")) print p }
                prev ~ /^--- / && /^\+\+\+ / { check(substr(prev, 5)); check(substr($0, 5)) }
                { prev = $0 }' "$patch_file")
            [ -z "$bad_paths" ] || die "打包补丁 $patch_name 只能修改 debian/ 下除 changelog 以外的文件，下面这些路径不允许：$(printf '%s' "$bad_paths" | sort -u | tr '\n' ' ')。源码改动请放在 $layer_patch_dir/*.patch。"
            if ! patch_output=$(cd -- "$source_dir" && patch -p1 --forward --batch --fuzz=0 --no-backup-if-mismatch --dry-run < "$patch_file" 2>&1); then
                die "打包补丁 $patch_name 无法打到当前打包目录上（不允许偏移模糊匹配）：$(printf '%s' "$patch_output" | tail -n 5 | tr '\n' ' ')。打包目录更新后请重新生成这份补丁。"
            fi
            ( cd -- "$source_dir" && patch -p1 --forward --batch --fuzz=0 --no-backup-if-mismatch --quiet < "$patch_file" ) || die "打包补丁 $patch_name 应用失败。"
            info "已应用打包补丁 $patch_name"
            packaging_applied=$((packaging_applied + 1))
            digest=$(sha256sum < "$patch_file" | cut -d' ' -f1) || die "Cannot read $patch_file."
            layer_digests+=("layer_packaging_patch_${packaging_applied}=$digest  debian/$patch_name")
        done
    fi

    applied=0
    for patch_file in "$layer_patch_dir"/*.patch; do
        [ -f "$patch_file" ] || continue
        patch_name=$(basename -- "$patch_file")
        if [ -e "$patches_dir/$patch_name" ]; then
            die "补丁层文件 $patch_name 与 debian/patches 里的文件重名。请给补丁层文件换一个名字。"
        fi
        if grep -Fxq -- "$patch_name" "$series"; then
            die "补丁层文件 $patch_name 已经在 debian/patches/series 里。请给补丁层文件换一个名字。"
        fi
        cp -- "$patch_file" "$patches_dir/$patch_name" || die "无法复制补丁 $patch_file 到 debian/patches。"
        printf '%s\n' "$patch_name" >> "$series" || die "无法把 $patch_name 写入 debian/patches/series。"
        applied=$((applied + 1))
        digest=$(sha256sum < "$patches_dir/$patch_name" | cut -d' ' -f1) || die "Cannot read $patch_name."
        layer_digests+=("layer_code_patch_${applied}=$digest  $patch_name")
    done

    if [ -n "$kernel_config" ]; then
        # Apply after packaging patches so the product can override the reference preset.
        [ -f "$source_dir/$fragment" ] || die "找不到 $fragment。"
        cp -- "$kernel_config" "$work_dir/kernel.config" || die "无法保存内核配置。"
        [ "$(sha256sum < "$work_dir/kernel.config" | cut -d' ' -f1)" = "$config_digest" ] ||
            die "准备源码时 $kernel_config 已改变，请重新运行。"
        { printf '\n'; cat "$work_dir/kernel.config" && printf '\n'; } >> "$source_dir/$fragment" ||
            die "无法写入 $fragment。"
        info "已将 $kernel_config 加到 $fragment"
    elif [ "$applied" -eq 0 ] && [ "$packaging_applied" -eq 0 ]; then
        warn "补丁层 $layer_dir 在 $component/$board 下没有 *.patch，也没有 debian/*.patch，只会在 changelog 里加一条记录。"
    fi

fi

if [ -n "$layer_dir$source_suffix" ]; then
    distribution=$(dpkg-parsechangelog -l "$changelog" -S Distribution 2>/dev/null) || distribution=""
    urgency=$(dpkg-parsechangelog -l "$changelog" -S Urgency 2>/dev/null) || urgency=""
    [ -n "$distribution" ] || distribution="unstable"
    [ -n "$urgency" ] || urgency="medium"
    changelog_date=$(LC_ALL=C date -R)

    new_changelog="$changelog.new.$$"
    {
        printf '%s (%s) %s; urgency=%s\n\n' "$source_name" "$final_version" "$distribution" "$urgency"
        if [ -n "$source_suffix" ]; then
            printf '  * Build from %s at %s.\n' "${source_branch:-local Git}" "$source_commit"
        fi
        if [ -n "$layer_dir" ]; then
            printf '  * Apply patch layer %s (%d source patch(es), %d packaging patch(es)).\n' "$layer_name" "$applied" "$packaging_applied"
        fi
        if [ -n "$kernel_config" ]; then
            printf '  * Apply kernel.config to %s.\n' "$fragment"
        fi
        printf '\n'
        printf ' -- %s  %s\n\n' "${layer_maintainer:-Local Builder <builder@example.invalid>}" "$changelog_date"
        cat "$changelog"
    } > "$new_changelog" || die "无法写入新的 debian/changelog。"
    mv -- "$new_changelog" "$changelog" || die "无法替换 debian/changelog。"

    new_parsed=$(dpkg-parsechangelog -l "$changelog" -S Version 2>/dev/null) || die "追加补丁层后无法解析 debian/changelog。请检查 layer.json 的 version_suffix 是否构成合法版本。"
    [ "$new_parsed" = "$final_version" ] || die "追加补丁层后 debian/changelog 顶部版本是 $new_parsed，预期是 $final_version。请检查 layer.json 的 version_suffix。"
fi

# ---------------------------------------------------------------------------
# 生成 debian/control
# ---------------------------------------------------------------------------
# Debian 内核打包不把 debian/control 存进版本库，而是由 debian/rules 按
# debian/config 和 changelog 生成；官方源码包里的 debian/control 也是这样来的。
# 打包目录提供 debian/ci-prepare-control 时
# 运行它，否则运行 debian/rules 的 debian/control-real 目标。
# 生成放在补丁层之后：补丁层改了 changelog 版本，打包补丁可能改了生成 control 的
# 配置文件。补丁层的源码补丁（debian/patches 里的）此时还没有打上，它们只改上游
# 源码，不影响 control。
control_generator=""
if [ ! -e "$source_dir/debian/control" ]; then
    if [ -e "$source_dir/debian/ci-prepare-control" ]; then
        [ -x "$source_dir/debian/ci-prepare-control" ] || die "$pkg_dir/debian/ci-prepare-control 没有可执行权限。请运行 chmod +x debian/ci-prepare-control。"
        control_generator="./debian/ci-prepare-control"
    elif grep -q '^debian/control-real:' "$source_dir/debian/rules"; then
        require_cmd make "生成 debian/control 需要 make，请先安装 make。"
        control_generator="make -f debian/rules debian/control-real"
    else
        die "打包目录 $pkg_dir/debian 缺少 control，也没有生成它的入口（debian/ci-prepare-control 或 debian/rules 里的 debian/control-real 目标）。请先迁移该组件的 debian/ 文件，见 $pkg_dir/README.md。"
    fi
    info "打包目录不带 debian/control，运行 $control_generator 生成。"
    control_log="$work_dir/control-generation.log"
    # PYTHONDONTWRITEBYTECODE：内核的生成脚本是 Python，不要在 debian/ 里留下 __pycache__。
    # shellcheck disable=SC2086  # control_generator 是上面写死的命令，需要按空格拆开
    if ! ( cd -- "$source_dir" && PYTHONDONTWRITEBYTECODE=1 $control_generator ) > "$control_log" 2>&1; then
        printf '%s\n' "----- $control_generator 输出的最后 20 行 -----" >&2
        tail -n 20 "$control_log" >&2
        die "生成 debian/control 失败 / Cannot generate debian/control. See $control_log
请检查构建依赖和版本后缀。K3 请用 Debian 13 的系统 Python。
Check build dependencies and version_suffix. Use Debian 13's system Python for K3 (3.12 or later)."
    fi
    [ -s "$source_dir/debian/control" ] || die "$control_generator 执行成功，但没有生成 debian/control。请检查 $pkg_dir/debian/rules。"
fi

# ---------------------------------------------------------------------------
# 记录三项固定输入
# ---------------------------------------------------------------------------
git -C "$repo_root" rev-parse --show-toplevel >/dev/null 2>&1 || die "打包仓库不是 Git 仓库，无法记录制作器提交。请在 git clone 出来的 debian-builder 仓库里运行本脚本。"
repo_top=$(git -C "$repo_root" rev-parse --show-toplevel 2>/dev/null) || die "无法读取打包仓库的顶层目录。"
[ "$repo_top" = "$repo_root" ] || die "脚本所在的 packaging/ 不在 Git 仓库顶层目录下（顶层是 $repo_top）。为了记录打包子目录树对象，请在仓库根目录运行本脚本。"

builder_commit=$(git -C "$repo_root" rev-parse HEAD 2>/dev/null) || die "无法读取制作器提交（当前仓库的 HEAD）。"
tree_path="packaging/$component/$board"
packaging_tree=$(git -C "$repo_root" rev-parse "$builder_commit:$tree_path" 2>/dev/null) || die "无法读取打包子目录树对象 $builder_commit:$tree_path。请确认 $tree_path 已经提交。"
tree_type=$(git -C "$repo_root" cat-file -t "$packaging_tree" 2>/dev/null) || die "无法读取对象 $packaging_tree 的类型。"
[ "$tree_type" = "tree" ] || die "$builder_commit:$tree_path 不是目录树对象（实际是 $tree_type）。请检查路径。"

inputs=("$tree_path")
if [ -n "$kernel_packaging" ]; then
    inputs+=(packaging/linux/upstream.json packaging/linux/stubble.{COPYRIGHT,patch} packaging/lib/kernel_packaging.py)
fi
dirty_changes=$(git -C "$repo_root" status --porcelain -- "${inputs[@]}" 2>/dev/null)
[ -n "$dirty_changes" ] && warn "打包目录 $tree_path 有未提交修改。BUILD-INPUTS.txt 里记录的树对象只代表 HEAD，不能完整还原本次实际使用的打包目录。"

layer_abs=""
layer_dirty=""
if [ -n "$layer_dir" ]; then
    layer_abs=$(cd -- "$layer_dir" && pwd)
    case "$layer_abs" in
        "$repo_root"/*)
            layer_rel=${layer_abs#"$repo_root"/}
            layer_dirty=$(git -C "$repo_root" status --porcelain -- "$layer_rel" 2>/dev/null)
            [ -n "$layer_dirty" ] && warn "补丁层 $layer_rel 有未提交修改。复现构建前请先提交补丁层。"
            ;;
    esac
fi

build_inputs="$work_dir/BUILD-INPUTS.txt"
{
    printf '# 本文件记录本次构建的固定输入。核心三项是 source_commit、builder_commit、packaging_tree。\n'
    printf 'component=%s\n' "$component"
    printf 'board=%s\n' "$board"
    printf 'source=%s\n' "$source_name"
    printf 'version=%s\n' "$final_version"
    printf 'source_repository=%s\n' "$source_repository"
    printf 'source_branch=%s\n' "$source_branch"
    printf 'source_commit=%s\n' "$source_commit"
    printf 'source_origin=%s\n' "$source_origin"
    if [ "$source_origin" = github_tag ]; then
        printf 'source_tag=%s\n' "${source_branch#refs/tags/}"
        printf 'source_tag_object=%s\n' "$source_tag_object"
        printf 'source_tag_commit=%s\n' "$source_tag_commit"
        if [ -n "$source_upstream" ]; then
            printf 'already_upstream=%s\n' "${source_upstream//$'\n'/,}"
        fi
    fi
    if [ "$source_origin" = orig_tarball ]; then
        printf 'orig_tarball_url=%s\n' "$orig_url"
        printf 'orig_tarball_sha256=%s\n' "$orig_sha256"
    fi
    printf 'builder_commit=%s\n' "$builder_commit"
    printf 'packaging_tree=%s\n' "$packaging_tree"
    printf 'packaging_tree_path=%s\n' "$tree_path"
    if [ -n "$kernel_packaging" ]; then
        printf 'kernel_packaging_manifest_sha256=%s\n' "$(sha256sum < "$packaging_root/linux/upstream.json" | cut -d' ' -f1)"
    fi
    index=0
    while [ "$index" -lt "$add_count" ]; do
        printf 'additional_source_%s_commit=%s\n' "${add_names[$index]}" "${add_commits[$index]}"
        index=$((index + 1))
    done
    if [ -n "$control_generator" ]; then
        printf 'control_generated_by=%s\n' "$control_generator"
    fi
    if [ -n "$layer_dir" ]; then
        printf 'layer_name=%s\n' "$layer_name"
        printf 'layer_directory=%s\n' "$layer_abs"
        printf 'layer_version_suffix=%s\n' "$layer_suffix"
        if (( ${#layer_digests[@]} )); then printf '%s\n' "${layer_digests[@]}"; fi
        if [ -n "$kernel_config" ]; then
            printf 'kernel_config_sha256=%s\n' "$config_digest"
        fi
    fi
    if [ -n "$dirty_changes" ]; then
        printf 'packaging_tree_note=packaging/%s/%s 工作树有未提交修改，上面的 tree 对象只代表 HEAD。\n' "$component" "$board"
    fi
    if [ -n "$layer_dirty" ]; then
        printf 'layer_tree_note=补丁层工作树有未提交修改。\n'
    fi
} > "$build_inputs" || die "无法写入 $build_inputs。"

info "固定输入已写入：$build_inputs"
info "源码提交：$source_commit"
info "制作器提交：$builder_commit"
info "打包树对象：$packaging_tree"
info "源码目录：$source_dir"

if [ "$prepare_only" -eq 1 ]; then
    info "已按 --prepare-only 停止，没有运行 dpkg-buildpackage。"
    exit 0
fi

# ---------------------------------------------------------------------------
# 构建二进制包
# ---------------------------------------------------------------------------
require_cmd dpkg-buildpackage "它由 dpkg-dev 提供，请先安装 dpkg-dev。"

info "运行 dpkg-buildpackage -b -us -uc（工作目录：$source_dir）"
if ! ( cd -- "$source_dir" && dpkg-buildpackage -b -us -uc ); then
    die "dpkg-buildpackage 失败。可以加 --prepare-only 重新准备源码目录，然后进入 $source_dir 手动排查。"
fi

info "二进制包输出目录：$src_parent"
if ! ls -1 "$src_parent"/*.deb >/dev/null 2>&1; then
    warn "没有在 $src_parent 下找到 .deb 文件。请查看上面的构建日志。"
fi
