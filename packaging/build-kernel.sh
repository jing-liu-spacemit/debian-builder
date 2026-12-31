#!/usr/bin/env bash
#
# build-kernel.sh - 一条命令编译 K3 或 K1 的 Debian 内核包。
#
# Debian 13 riscv64 原生打包，或在 Debian 13 amd64 上用 --cross 只交叉编译启动用的包。
# 两种方式共用打包目录、补丁、配置和板端检查。交叉编译显式选择本板的目标。
#
# 用法见 --help。

set -o pipefail
original_args=("$@")
job=""

info() { printf '%s\n' "$*"; }
die() {
    printf '错误: %s\n' "$*" >&2
    if [ -n "$job" ] && [ -f "$job/run.json" ]; then printf '%s\n' "$*" >> "$job/error.log"; fi
    exit 1
}

usage() {
    cat <<'EOF'
用法: packaging/build-kernel.sh <k3|k1> [选项]

选项:
  --layer 目录      应用内核配置或补丁，见 packaging/README.md 的“补丁层”。
  --prepare-only    只准备源码，支持 amd64。此时 --output 是源码目录的上级，默认 build/packaging。
  --cross           在 Debian 13 amd64 上交叉编译启动用的包，不含开发头文件和工具。
  --output 目录     产物目录，默认 ./out/kernel-<板型>。里面放 .deb、BUILD-INPUTS.txt、
                    SHA256SUMS 和板端试装工具 kernel-on-board。目录必须为空或不存在。
  --work 目录       中间文件目录，默认 build/packaging。内核源码树约 1.5 GiB，编译后
                    约 30 GiB，请放在空间足够的磁盘上。
  --jobs N          并行编译任务数，默认等于可用 CPU 数（容器里按 CPU 配额计算）。
                    可先用 --jobs 2。K3 交叉编译建议为链接单独预留 12 GiB 内存。
  --source 方式     auto（默认）优先用匹配的源码包。tarball 只用源码包，git 只用仓库。
                    K3 开发版只用源码包。K1 默认可回退到指定的 Git 仓库。
  --bsp-tag 标签    按制作器指定的 GitHub 标签和提交构建。可加 --from-git 指定已有仓库。
  --from-git 目录   本地仓库。搭配 --bsp-tag 或 --commit 完整提交号，忽略未提交的改动。
  --offline         只用本机源码包、已缓存的标签或本机仓库。请提前安装依赖。
  --full            完整构建，包括文档、perf 等工具和调试符号包。需要更多时间和磁盘。
  --no-deps         检查构建依赖，不自动安装。
  --keep-tree       构建成功后保留源码树，便于再次编译时排查。默认删除。
  -h, --help        显示本帮助。

示例:
  packaging/build-kernel.sh k3
  packaging/build-kernel.sh k3 --cross --jobs 2 --layer examples/vcan
  packaging/build-kernel.sh k1 --jobs 16 --output /data/out/k1
  packaging/build-kernel.sh k3 --layer examples/vcan --output out/kernel-k3-vcan1
EOF
}

board=""
layer=""
output=""
work=""
jobs=""
source_mode=auto
source_args=()
offline=0
full=0
cross=0
install_deps=1
keep_tree=0
prepare_only=0

while [ $# -gt 0 ]; do
    case "$1" in
        --layer) [ $# -ge 2 ] || die "--layer 需要一个目录"; layer=$2; shift 2 ;;
        --output) [ $# -ge 2 ] || die "--output 需要一个目录"; output=$2; shift 2 ;;
        --work) [ $# -ge 2 ] || die "--work 需要一个目录"; work=$2; shift 2 ;;
        --jobs) [ $# -ge 2 ] || die "--jobs 需要一个数字"; jobs=$2; shift 2 ;;
        --source) [ $# -ge 2 ] || die "--source 需要 auto、tarball 或 git"; source_mode=$2; shift 2 ;;
        --bsp-tag|--from-git|--commit)
            [ $# -ge 2 ] || die "$1 需要参数"; source_args+=("$1" "$2"); shift 2 ;;
        --offline) source_args+=("$1"); offline=1; shift ;;
        --full) full=1; shift ;;
        --cross) cross=1; shift ;;
        --prepare-only) prepare_only=1; shift ;;
        --no-deps) install_deps=0; shift ;;
        --keep-tree) keep_tree=1; shift ;;
        -h|--help) usage; exit 0 ;;
        --*) die "未知选项 $1，用 --help 查看可用选项。" ;;
        *) [ -z "$board" ] || die "多余的参数 $1"; board=$1; shift ;;
    esac
done

case "$board" in
    k3|k1) ;;
    "") usage >&2; exit 2 ;;
    *) die "板型只能是 k3 或 k1，收到的是 $board。" ;;
esac

script_dir=$(cd -- "$(dirname -- "$0")" && pwd) || die "无法定位脚本目录"
repo_root=$(dirname -- "$script_dir")
# shellcheck source=packaging/lib/build-run.sh
source "$script_dir/lib/build-run.sh" || die "Missing lib/build-run.sh"
if (( cross && (prepare_only || full) )); then
    die "--cross 只编译启动用的包，不能与 --prepare-only 或 --full 同用。"
fi

prepare_kernel() {
    begin_run kernel "${original_args[@]}"
    result="$run_dir/result"
    local prepare_args=(linux "$board" --output "$run_dir" --source "$source_mode" --prepare-only)
    prepare_args+=("${source_args[@]}")
    [ -z "$layer" ] || prepare_args+=(--layer "$layer")
    prepare_log="$job/prepare.log"
    # Delay reporting paths until the prepared tree reaches its final location.
    if ! "$script_dir/build-package.sh" "${prepare_args[@]}" 2>&1 |
            tee "$prepare_log" | sed -u '/^源码目录：/d; /^固定输入已写入：/d'; then
        die "准备源码树失败 / Source preparation failed. See $prepare_log"
    fi
    source_dir=$(sed -n 's/^源码目录：//p' "$prepare_log" | tail -n 1)
    [[ "$source_dir" == "$run_dir"/build-linux-"$board"-*/src/linux-spacemit-* && -d "$source_dir" ]] ||
        die "没有从 $prepare_log 里找到源码目录。"
    build_dir=$(dirname -- "$(dirname -- "$source_dir")")
}

if [ "$prepare_only" -eq 1 ]; then
    [ -z "$work$jobs" ] && [ "$full" -eq 0 ] && [ "$keep_tree" -eq 0 ] && [ "$install_deps" -eq 1 ] ||
        die "只准备源码时用 --output 指定目录，请去掉编译选项。"
    output=${output:-"$repo_root/build/packaging"}
    mkdir -p -- "$output" || die "无法创建源码目录 $output。"
    work=$(cd -- "$output" && pwd -P) || die "无法进入 $output。"
    prepare_kernel
    # Both paths are on the same device. Move just this new tree, never a previous build.
    final="$work/${build_dir##*/}"
    mv -nT -- "$build_dir" "$final" && [ ! -d "$build_dir" ] || die "无法保存源码目录 $final。"
    mv -- "$job/run.json" "$job/completed.json" || die "无法保存完成状态。源码已放在 $final。"
    remove_completed_run
    info "Sources ready. Build record and source directory:"
    info "固定输入已写入：$final/BUILD-INPUTS.txt"
    info "源码目录：$final/src/${source_dir##*/}"
    exit 0
fi

# ---------------------------------------------------------------------------
# 环境检查：给出可以直接照做的提示，而不是等编译到一半才失败。
# ---------------------------------------------------------------------------
arch=$(dpkg --print-architecture 2>/dev/null) || die "找不到 dpkg。请在 Debian 13 环境里运行，见 README_CN.md。"
if (( offline )); then install_deps=0; fi
if (( cross )); then
    [ "$arch" = amd64 ] || die "--cross 适用于 Debian 13 amd64，原生编译请去掉 --cross。"
else
    [ "$arch" = riscv64 ] || die "当前架构是 $arch。在 Debian 13 amd64 上可加 --cross 生成启动用的包，或加 --prepare-only 只准备源码。"
fi
if [ -r /etc/os-release ]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    [ "${ID:-}" = debian ] && [ "${VERSION_ID:-}" = 13 ] || info "提示：当前系统是 ${PRETTY_NAME:-未知}，打包规则按 Debian 13 验证。其他系统上依赖解析可能不同。"
fi

# 只有确实要安装依赖时才提示认证。普通用户无需启用免密 sudo。
SUDO=()
if [ "$(id -u)" -ne 0 ] && [ "$install_deps" -eq 1 ]; then
    SUDO=(sudo)
    if [ ! -t 0 ]; then SUDO+=(-n); fi
fi

apt_install() {
    "${SUDO[@]}" env DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=5 install -y --no-remove --no-install-recommends "$@"
}

need_pkgs=()
for pair in git:git curl:curl rsync:rsync python3:python3 dpkg-parsechangelog:dpkg-dev make:make patch:patch \
            dpkg-checkbuilddeps:dpkg-dev fakeroot:fakeroot; do
    command -v "${pair%%:*}" >/dev/null 2>&1 || need_pkgs+=("${pair#*:}")
done
python3 -c 'import jinja2' 2>/dev/null || need_pkgs+=(python3-jinja2)
if [ "$board" = k3 ]; then
    python3 -c 'import dacite' 2>/dev/null || need_pkgs+=(python3-dacite)
    command -v kernel-wedge >/dev/null 2>&1 || need_pkgs+=(kernel-wedge)
fi
[ -e /etc/ssl/certs/ca-certificates.crt ] || need_pkgs+=(ca-certificates)
if (( cross )); then
    # The native Build-Depends include packages for tools we don't build, and
    # omit target-specific host tools such as mkimage on amd64.
    mapfile -t cross_packages < "$script_dir/lib/kernel-cross.list" || die "Missing lib/kernel-cross.list."
    cross_deps=$(IFS=,; echo "${cross_packages[*]}")
    [ -n "$cross_deps" ] || die "Empty lib/kernel-cross.list."
    if ! command -v dpkg-checkbuilddeps >/dev/null 2>&1; then
        (( install_deps )) || die "缺少 dpkg-dev / Missing dpkg-dev. Run ./builder setup kernel-cross first."
        need_pkgs+=("${cross_packages[@]}")
    elif ! missing=$(dpkg-checkbuilddeps -d "$cross_deps" -c '' /dev/null 2>&1); then
        if (( ! install_deps )); then
            printf '%s\n' "$missing" >&2
            die "请先安装交叉编译依赖 / Run ./builder setup kernel-cross before building with --no-deps."
        fi
        need_pkgs+=("${cross_packages[@]}")
    fi
fi
if [ "${#need_pkgs[@]}" -gt 0 ]; then
    [ "$install_deps" -eq 1 ] || die "缺少准备源码用的工具：${need_pkgs[*]}。请安装后重试，或去掉 --no-deps。"
    info "安装构建工具 / Installing build tools: ${need_pkgs[*]}"
    "${SUDO[@]}" apt-get --error-on=any -o Acquire::Retries=5 update || die "apt-get update 失败，请检查网络和软件源。"
    apt_install "${need_pkgs[@]}" || die "安装 ${need_pkgs[*]} 失败。"
fi

if [ -z "$jobs" ]; then
    # 容器和云实例里 nproc 可能报整机 CPU 数，实际可用的以 cgroup 配额为准。
    jobs=$(nproc 2>/dev/null || echo 4)
    if [ -r /sys/fs/cgroup/cpu.max ]; then
        read -r quota period < /sys/fs/cgroup/cpu.max
        if [ "$quota" != max ] && [ "${period:-0}" -gt 0 ]; then
            limit=$(( quota / period ))
            [ "$limit" -ge 1 ] || limit=1
            [ "$limit" -lt "$jobs" ] && jobs=$limit
        fi
    fi
fi
case "$jobs" in *[!0-9]*|0*|"") die "--jobs 必须是正整数" ;; esac

[ -n "$output" ] || output="$PWD/out/kernel-$board"
mkdir -p "$output" || die "无法创建产物目录 $output"
output=$(cd -- "$output" && pwd)
[ -z "$(ls -A "$output")" ] || die "产物目录 $output 不是空的。请保留旧文件，换一个 --output。"
[ -n "$work" ] || work="$repo_root/build/packaging"
mkdir -p "$work" || die "无法创建中间目录 $work"
work=$(cd -- "$work" && pwd -P) || die "无法进入中间目录。"
[[ "$work" != *[[:space:]:]* ]] ||
    die "内核编译目录不能有空格或冒号。用 --work 指定其他目录。 / Choose a --work path without spaces or colons."

free_gib=$(df -Pk "$work" | awk 'NR==2 {print int($4/1048576)}')
need_gib=$([ "$full" -eq 1 ] && echo 80 || echo 35)
if [ -n "$free_gib" ] && [ "$free_gib" -lt "$need_gib" ]; then
    die "中间目录空间不足，请用 --work 换盘 / $work has ${free_gib} GiB free. Use --work on a disk with at least ${need_gib} GiB free."
fi

# ---------------------------------------------------------------------------
# 1. 准备源码树
# ---------------------------------------------------------------------------
info "== 1/3 准备源码树 / Preparing kernel sources"
prepare_kernel
info "源码目录：$source_dir"
cp -- "$build_dir/BUILD-INPUTS.txt" "$result/" || die "无法复制 BUILD-INPUTS.txt"
if [ -f "$build_dir/kernel.config" ]; then
    cp -- "$build_dir/kernel.config" "$result/" || die "无法复制 kernel.config"
fi

# ---------------------------------------------------------------------------
# 2. 安装构建依赖
# ---------------------------------------------------------------------------
if [ "$full" -eq 1 ]; then
    profiles=""
else
    # 与公开软件源相同：不出文档包、只出最少的用户态工具、不出单独的调试符号包。
    profiles="nodoc pkg.linux.mintools pkg.linux.nokerneldbg"
fi
profile_csv=${profiles// /,}

info "== 2/3 检查构建依赖 / Checking build dependencies"
# 用返回码判断，不解析提示文字：不同版本 dpkg 的措辞（大小写）不同。
if (( cross )); then
    dpkg-checkbuilddeps -d "$cross_deps" -c '' /dev/null || die "Run ./builder setup kernel-cross."
    info "交叉编译 / Debian $arch → riscv64 ($board), boot packages only."
    printf 'kernel_build=cross\nbuild_arch=%s\ntarget_arch=riscv64\n' "$arch" >>"$result/BUILD-INPUTS.txt" ||
        die "Cannot record cross build."
elif ! missing=$(cd -- "$source_dir" && dpkg-checkbuilddeps ${profiles:+-P"$profile_csv"} 2>&1 >/dev/null); then
    missing=$(printf '%s\n' "$missing" | sed -n 's/^dpkg-checkbuilddeps: error: [Uu]nmet build dependencies: //p')
    [ -n "$missing" ] || missing="（见 dpkg-checkbuilddeps 输出）"
    if [ "$install_deps" -eq 1 ]; then
        info "安装缺少的构建依赖 / Installing missing build dependencies: $missing"
        "${SUDO[@]}" apt-get --error-on=any -o Acquire::Retries=5 update || die "apt-get update 失败，请检查网络和软件源。"
        ( cd -- "$source_dir" && "${SUDO[@]}" env DEBIAN_FRONTEND=noninteractive \
            apt-get -o Acquire::Retries=5 build-dep -y --no-remove --no-install-recommends ${profiles:+-P "$profile_csv"} ./ ) \
            || die "安装构建依赖失败 / Could not install build dependencies. Check apt-get build-dep ./ in $source_dir"
    else
        die "缺少构建依赖 / Missing build dependencies: $missing"
    fi
else
    info "构建依赖齐全。"
fi

# ---------------------------------------------------------------------------
# 3. 编译
# ---------------------------------------------------------------------------
# 内核编译用 rsync 做本地拷贝（头文件安装，以及完整构建时的几个工具目录）。SpacemiT Studio
# 实例里的 rsync 做本地拷贝会卡住，而且实例内不能给进程发信号，卡住后连 timeout 也停不下来。
# 所以这几处固定改由 tar 完成（结果与 rsync 相同，见 lib/rsync-fallback/rsync），其他环境
# 也一样，保证各处构建过程一致。
REAL_RSYNC=$(command -v rsync) || die "找不到 rsync，请安装 rsync。"
export REAL_RSYNC
export PATH="$script_dir/lib/rsync-fallback:$PATH"

compile_kernel() (
    cd -- "$source_dir" || exit 1
    export DEB_BUILD_PROFILES="$profiles"
    if (( ! cross )); then
        # Let dpkg set parallel=N without discarding other build options.
        exec dpkg-buildpackage -b -us -uc "-j$jobs"
    fi
    # Use the same generated Debian rules. A full binary-arch also tries to
    # build native tools and headers. The boot packages need only these targets.
    local flavour=k1 targets=(image meta)
    if [ "$board" = k3 ]; then
        flavour=k3-uefi
        targets=(base image meta)
    fi
    local target="riscv64_none_$flavour"
    local rules=(dpkg-architecture -ariscv64 -c env -u CC make "-j$jobs" -f debian/rules.gen)
    # Keep compiler diagnostics and one progress line per object in build.log.
    export DEB_RULES_REQUIRES_ROOT=no DEB_BUILD_OPTIONS="parallel=$jobs terse"
    dpkg-source --before-build . || exit 1
    CC=riscv64-linux-gnu-gcc "${rules[@]}" "build-arch_${target}_image" || exit 1
    CC=riscv64-linux-gnu-gcc "${rules[@]}" "${targets[@]/#/binary-arch_${target}_}"
)

version=$(dpkg-parsechangelog -l "$source_dir/debian/changelog" -S Version)
info "== 3/3 编译内核 / Building linux-spacemit $version ($jobs jobs${profiles:+, profiles: $profiles})"
printf '可能需要数小时。另开终端查看进度 / This can take hours. Follow progress in another terminal:\n  tail -f %q\n' "$job/build.log"
start=$(date +%s)
if ! compile_kernel > "$job/build.log" 2>&1; then
    tail -n 40 "$job/build.log" >&2
    # A killed pahole or objcopy can be followed by several minutes of linking.
    # Surface the earlier diagnostic even if it has scrolled out of the log tail.
    if LC_ALL=C grep -nEm1 '(^|[[:space:]:])Killed([[:space:]]|$)|Failed to (encode|generate) BTF|btf_encoder__write_elf: failed' "$job/build.log" >&2; then
        printf '%s\n' '请查看上方行号附近的日志和构建机内存限制。若内存不足，降低并行度或给链接阶段增加内存。' \
            'Check this line in build.log and the memory limit. If out of memory, lower parallelism or allow more memory for linking.' >&2
        printf '预览重试 / Preview a retry:\n  ./builder retry %q --jobs 1 --dry-run\n' "$job" >&2
    fi
    die "编译失败 / Kernel build failed. Full log: $job/build.log
源码目录 / Source directory: $source_dir"
fi
elapsed=$(( $(date +%s) - start ))

parent=$(dirname -- "$source_dir")
collect_kernel_packages "$parent" "$result" "$cross" || die "无法收集编译产物 / Cannot collect kernel packages."
install -m 755 "$script_dir/lib/board_kernel.py" "$result/kernel-on-board" || die "无法保存试装工具。"
checks=(BUILD-INPUTS.txt kernel-on-board)
if [ -f "$result/kernel.config" ]; then checks+=(kernel.config); fi
( cd -- "$result" && sha256sum -- *.deb "${checks[@]}" > SHA256SUMS ) || die "无法生成 SHA256SUMS"
( cd -- "$result" && ./kernel-on-board "$board" verify ) ||
    die "内核包不完整或版本不匹配 / Missing or mismatched kernel packages. See $job/build.log"

cp -- "$prepare_log" "$job/build.log" "$result/" || die "无法保存构建日志。"
finish_run kernel
if [ "$keep_tree" -eq 1 ]; then info "源码目录：$source_dir"; fi

info ""
info "完成，用时 $((elapsed / 60)) 分钟 / Packages ready in $((elapsed / 60)) min: $output"
( cd -- "$output" && ls -1 -- *.deb | sed 's/^/  /' )
info ""
info "把整个目录复制到同型测试板，在板上的产物目录里运行 / On the matching test board:"
info "  ./kernel-on-board $board plan       # 模拟安装 / Simulate"
info "  # 可选，安装前从软件源保存原版包 / Optional: save the original packages from your repository before installing"
info "  ./kernel-on-board $board save --directory \"\$HOME/kernel-$board-original\""
info "  # 先确认恢复介质能用 / Check your recovery media before installing"
info "  ./kernel-on-board $board install    # 试装并检查启动文件 / Install and check boot files"
info "  ./kernel-on-board $board running    # 重启后核对 / Check after reboot"
printf '在制作器目录预览系统包 / Preview the system image:\n  ./builder image %s --kernel-dir %q --keep-old-kernel --dry-run\n' "$board" "$output"
