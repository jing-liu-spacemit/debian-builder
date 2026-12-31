#!/usr/bin/env bash
#
# integrate-image.sh - 使用自己的根文件系统、内核或应用，生成可刷写的新系统包。
#
# 输入是 SpacemiT 发布的系统包（例如 Debian-13-GNOME-K3-v1.0-*.tar.gz）。脚本只改其中的
# rootfs.ext4（以及记录内核版本的 boot-reference.json）：先用 debugfs 把根卷导出成目录，
# 在目录里 chroot 用 apt 安装给定的 .deb，再把安装前后的差异写回原根卷。
# 指定 --rootfs 时从归档建立全新的根卷，沿用原包的启动参数和卷标识。ESP、分区表、
# 刷写配置和固件文件保持原样，所以新系统包的刷写方式与官方系统包完全相同。
#
# 全程不挂载、不用 loop 设备：需要 root（chroot、mknod），但不需要特权容器。
# 用 sudo 运行。Debian 13 amd64 主机可用 qemu-user-binfmt 执行镜像里的程序。
# 用法见 --help。

set -o pipefail

info() { printf '%s\n' "$*"; }
warn() { printf '警告: %s\n' "$*" >&2; }
die() {
    printf '错误: %s\n' "$*" >&2
    if [ -n "${job:-}" ] && [ -f "$job/run.json" ]; then printf '%s\n' "$*" >> "$job/error.log"; fi
    exit 1
}

usage() {
    cat <<'EOF'
用法: sudo packaging/integrate-image.sh --system <系统包.tar.gz> [选项]

检查环境（不修改镜像）:
  --check             检查主机工具和 riscv64 执行环境，可用普通用户运行。

必选:
  --system 文件       官方系统包，例如 Debian-13-GNOME-K3-v1.0-202611280545.tar.gz。

要导入的内容（至少给一项）:
  --rootfs 文件       配合 --board，用可信的 Debian 13 riscv64 根目录归档（.tar 或 .tar.gz）
                      替换整个根卷。归档里的程序会以管理员身份运行。若尚未装内核，请提供
                      --kernel-dir，或在归档里配置板级软件源并加 --use-apt。
  --kernel-dir 目录   build-kernel.sh 的产物目录。脚本从中挑出镜像需要的内核包：
                      版本化的 linux-image、linux-base（K3）和对应元包。
  --deb 文件          再装一个 .deb，可以重复多次（例如自己的应用、驱动、配置包）。
  --package 名称      从镜像配置的软件源安装包，可写成 名称=版本。可重复，需联网。

可选:
  --board k3|k1       选择导入平台，检查内核包。使用 --rootfs 时必填。
  --output 文件       新系统包路径，默认放在系统包旁边，文件名加 -custom-<时间>。
  --work 目录         中间目录，默认 ./build/integrate。K3 GNOME 系统包大约需要 30 GiB。
  --keep-old-kernel   旧内核与新内核的包名不同且能共存时，保留旧内核作为启动菜单第二项。
                      同名包会被替换。默认只留新内核。
  --grow-rootfs 大小  增加根卷容量，例如 512M、2G。与 --rootfs 一起使用时按整 MiB 增加。
                      刷写前确认目标分区能容纳扩大的根卷。
  --no-network        仅用已有包和本地 .deb 解析依赖。安装脚本仍能使用主机网络。
  --use-apt           安装前刷新镜像内的软件源索引，可为本地包下载依赖。
  -h, --help          显示本帮助。

以下示例中的 Acme 是虚构厂商。示例包可用 ./builder example 生成。
  sudo packaging/integrate-image.sh --no-network \
      --system Debian-13-GNOME-K3-v1.0-202611280545.tar.gz \
      --deb out/acme-packages/acme-release_1.1_all.deb
EOF
}

system=""
rootfs_archive=""
rootfs_hash=""
job=""
builder_request=""
kernel_dir=""
debs=()
packages=()
output=""
work=""
keep_old=0
grow=""
network=1
refresh=0
board=""
check_only=0

while [ $# -gt 0 ]; do
    case "$1" in
        --check) check_only=1; shift ;;
        --builder-request) [ $# -ge 2 ] || die "Missing builder inputs."; builder_request=$2; shift 2 ;;
        --board) [ $# -ge 2 ] || die "--board 需要 k3 或 k1"; board=$2; shift 2 ;;
        --system) [ $# -ge 2 ] || die "--system 需要一个文件"; system=$2; shift 2 ;;
        --rootfs) [ $# -ge 2 ] && [ -n "$2" ] || die "--rootfs 需要一个文件"; rootfs_archive=$2; shift 2 ;;
        --rootfs-sha256) [ $# -ge 2 ] || die "Missing rootfs checksum."; rootfs_hash=$2; shift 2 ;;
        --kernel-dir) [ $# -ge 2 ] || die "--kernel-dir 需要一个目录"; kernel_dir=$2; shift 2 ;;
        --deb) [ $# -ge 2 ] || die "--deb 需要一个文件"; debs+=("$2"); shift 2 ;;
        --package) [ $# -ge 2 ] || die "--package 需要包名"; packages+=("$2"); shift 2 ;;
        --output) [ $# -ge 2 ] || die "--output 需要一个文件"; output=$2; shift 2 ;;
        --work) [ $# -ge 2 ] || die "--work 需要一个目录"; work=$2; shift 2 ;;
        --keep-old-kernel) keep_old=1; shift ;;
        --grow-rootfs) [ $# -ge 2 ] || die "--grow-rootfs 需要一个大小，例如 2G"; grow=$2; shift 2 ;;
        --no-network) network=0; shift ;;
        --use-apt) refresh=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) die "未知参数 $1，用 --help 查看用法。" ;;
    esac
done

export PATH="$PATH:/usr/sbin:/sbin"
case "$(dpkg --print-architecture 2>/dev/null)" in
    riscv64) ;;
    amd64)
        handler=/proc/sys/fs/binfmt_misc/qemu-riscv64
        grep -qx enabled /proc/sys/fs/binfmt_misc/status 2>/dev/null ||
            die "主机未启用 binfmt_misc。Host binfmt_misc unavailable. Run on a Debian 13 host with binfmt_misc enabled, or use a riscv64 machine."
        [ -r "$handler" ] ||
            die "主机未注册 riscv64 仿真。Run ./builder setup image on the host. If already installed, check systemctl status systemd-binfmt.service."
        grep -qx enabled "$handler" && grep -q '^flags: .*F' "$handler" ||
            die "仿真配置不适用于制镜。Check $handler for enabled and an F in flags before retrying."
        ;;
    *) die "Use Debian 13 riscv64 or amd64 with qemu-user-binfmt." ;;
esac

for cmd in tar gzip sha256sum md5sum debugfs dumpe2fs e2fsck resize2fs chroot mknod dpkg-deb python3 flock; do
    command -v "$cmd" >/dev/null 2>&1 || die "缺少命令 $cmd。Debian 上安装 e2fsprogs tar gzip python3 后重试。"
done
e2fs_version=$(debugfs -V 2>&1 | sed -n 's/^debugfs \([0-9.]*\).*/\1/p' | head -n 1)
dpkg --compare-versions "${e2fs_version:-0}" ge 1.47 \
    || die "根卷使用 orphan_file，请升级 e2fsprogs / Found debugfs ${e2fs_version:-unknown}. Use e2fsprogs 1.47 or newer on Debian 13 for orphan_file support."

if [ -n "$rootfs_archive" ]; then
    for cmd in mke2fs blkid grub-script-check; do
        command -v "$cmd" >/dev/null || die "Missing $cmd. Run ./builder setup image."
    done
fi
if [ "$check_only" -eq 1 ]; then
    info "Ready for image integration ($(dpkg --print-architecture), debugfs $e2fs_version)."
    exit 0
fi
case "$board" in ""|k3|k1) ;; *) die "--board 需要 k3 或 k1。" ;; esac
[ -n "$system" ] || { usage >&2; exit 2; }
[ -f "$system" ] || die "找不到系统包 $system。"
[ -n "$rootfs_archive" ] || [ -n "$kernel_dir" ] || [ $((${#debs[@]} + ${#packages[@]})) -gt 0 ] ||
    die "请指定 --rootfs、--kernel-dir、--deb 或 --package。"
if [ -n "$rootfs_archive" ]; then
    [ -n "$board" ] && [ -f "$rootfs_archive" ] || die "Use --board k3 or k1 and --rootfs FILE."
fi
[ "$network" -eq 1 ] || [ "$refresh" -eq 0 ] || die "--no-network 不能与 --use-apt 一起用。"
if [ "${#packages[@]}" -gt 0 ]; then
    [ "$network" -eq 1 ] || die "--no-network 不能与 --package 一起用。"
    for request in "${packages[@]}"; do
        [[ "$request" =~ ^[a-z0-9][a-z0-9+.-]+(=([0-9]+:)?[0-9][a-zA-Z0-9.+:~-]*)?$ ]] ||
            die "--package 需要包名或包名=版本。"
        case "${request%%=*}" in
            linux-image-*|linux-base-*|*-) die "不支持的软件源包名 $request。" ;;
            *++) ;;
            *+) die "不支持的软件源包名 $request。" ;;
        esac
    done
fi
[[ -z "$grow" || "$grow" =~ ^[1-9][0-9]*[KMG]?$ ]] || die "--grow-rootfs 的大小写成 512M、2G 这样的形式。"
[ "$(id -u)" -eq 0 ] || die "需要 root：chroot 和创建设备文件需要管理员权限。请用 sudo 运行。"

system=$(realpath -- "$system")
script_dir=$(cd -- "$(dirname -- "$0")" && pwd)
repo_root=$(dirname -- "$script_dir")
delta="$script_dir/lib/rootfs_delta.py"
boot="$script_dir/lib/rootfs_boot.py"
[ -f "$delta" ] || die "找不到 $delta。"
[ -n "$work" ] || work="$repo_root/build/integrate"
mkdir -p "$work" || die "无法创建中间目录 $work"
work=$(cd -- "$work" && pwd)
if [ -z "$output" ]; then
    base=$(basename -- "$system" .tar.gz)
    output="$(dirname -- "$system")/${base}-custom-$(date +%Y%m%d%H%M).tar.gz"
fi
for path in "$output" "$output.partial" "$output.sha256" "${output%.tar.gz}.packages.tsv" "${output%.tar.gz}.integration.txt"; do
    [ ! -e "$path" ] && [ ! -L "$path" ] || die "输出文件 $path 已存在。换一个 --output。"
done
mkdir -p -- "$(dirname -- "$output")" || die "无法创建输出目录。"
# shellcheck source=packaging/lib/build-run.sh
source "$script_dir/lib/build-run.sh" || die "Missing lib/build-run.sh"
if [ -n "$builder_request" ]; then
    begin_run image "$builder_request"
else
    begin_run direct
fi
stage="$run_dir/system"
root="$run_dir/root"
mkdir -p "$stage" "$root" "$run_dir/debs" || die "Cannot create temporary directories."
if [ -n "$rootfs_archive" ]; then
    info "导入独立根文件系统 / Importing $rootfs_archive"
    rootfs_package=$(python3 -I "$script_dir/lib/rootfs_archive.py" "$rootfs_archive" "$root" \
        "$board" "$kernel_dir" "$refresh" "$rootfs_hash" 2> >(tee "$job/import.log" >&2)) ||
        die "导入失败 / Check the rootfs archive. See $job/import.log"
    [ -z "$rootfs_package" ] || packages+=("$rootfs_package")
fi

# ---------------------------------------------------------------------------
# 收集要安装的包
# ---------------------------------------------------------------------------
staged_debs=()
copy_deb() {
    local file="$1" target="$run_dir/debs/${1##*/}" arch
    [[ "$file" != -* ]] || file="./$file"
    [[ "$file" == *.deb ]] || die "需要 .deb 文件：$file"
    [ ! -e "$target" ] || die "有同名软件包：$file"
    arch=$(dpkg-deb -f "$file" Architecture) || die "$file 不是有效的 .deb 文件。"
    case "$arch" in riscv64|all) ;; *) die "$file 是 $arch 架构，需要 riscv64 或 all。" ;; esac
    cp -- "$file" "$target" || die "无法复制 $file。"
    staged_debs+=("$target")
}

if [ -n "$kernel_dir" ]; then
    [ -d "$kernel_dir" ] || die "找不到内核产物目录 $kernel_dir。"
    if [ -f "$kernel_dir/SHA256SUMS" ]; then
        ( cd -- "$kernel_dir" && sha256sum --quiet -c SHA256SUMS ) || die "$kernel_dir/SHA256SUMS 校验失败，内核包可能不完整。"
    fi
    found=0
    for deb in "$kernel_dir"/*.deb; do
        [ -f "$deb" ] || continue
        name=$(dpkg-deb -f "$deb" Package)
        case "$name" in
            linux-image-*-dbg|linux-headers-*|linux-kbuild-*|linux-support-*|linux-doc*|linux-source*) continue ;;
            linux-image-*|linux-base-*)
                if [ -n "$board" ]; then
                    case "$board/$name" in
                        k3/*-k3-uefi|k1/*-k1) ;;
                        *) die "Kernel package $name does not match $board." ;;
                    esac
                    version=$(dpkg-deb -f "$deb" Version)
                    grep -qxF "version=$version" "$kernel_dir/BUILD-INPUTS.txt" ||
                        die "Kernel version $version differs from BUILD-INPUTS.txt."
                fi
                copy_deb "$deb"
                case "$name" in linux-image-[0-9]*) found=1 ;; esac
                ;;
        esac
    done
    [ "$found" -gt 0 ] || die "$kernel_dir 里没有 linux-image-*.deb。请先运行 packaging/build-kernel.sh。"
fi
for deb in "${debs[@]}"; do
    [ -f "$deb" ] || die "找不到 $deb。"
    copy_deb "$deb"
done
new_kernels=()
declare -A wanted=()
local_files=()
if (( ${#staged_debs[@]} + ${#packages[@]} )); then info "要安装的包："; fi
# Use the exact inputs, including dotfiles. A glob can silently drop a hidden .deb.
for deb in "${staged_debs[@]}"; do
    local_files+=("/tmp/integrate-debs/${deb##*/}")
    name=$(dpkg-deb -f "$deb" Package)
    [ -n "$name" ] && [ -z "${wanted[$name]+set}" ] || die "缺少包名或重复指定了 $name。"
    wanted[$name]=$(dpkg-deb -f "$deb" Version) || die "无法读取 $deb 的版本。"
    info "  $name ${wanted[$name]}"
    case "$name" in
        linux-image-*-dbg) ;;  # 调试符号包不是可启动的内核
        linux-image-[0-9]*) new_kernels+=("${name#linux-image-}") ;;
    esac
done
for request in "${packages[@]}"; do
    name=${request%%=*}
    [ -z "${wanted[$name]+set}" ] || die "重复指定了 $name。"
    wanted[$name]=""
    [[ "$request" != *=* ]] || wanted[$name]=${request#*=}
    info "  $request (image repositories)"
done

# ---------------------------------------------------------------------------
# 1. 解包系统包，保留成员顺序（刷机工具按清单读取）
# ---------------------------------------------------------------------------
gzip_cmd=gzip
command -v pigz >/dev/null 2>&1 && gzip_cmd=pigz
info "== 1/5 解包 / Extracting $(basename -- "$system")"
tar -I "$gzip_cmd" -xvf "$system" -C "$stage" > "$run_dir/members.txt" || die "解包系统包失败，请检查 $work 所在磁盘的空间。"
[ -f "$stage/rootfs.ext4" ] || die "系统包里没有 rootfs.ext4，这个文件不是 SpacemiT Debian 系统包。"
for f in bootfs.ext4 boot.ext4; do
    [ ! -e "$stage/$f" ] || die "系统包带独立的 $f 启动分区，本脚本只支持 /boot 在根卷里的系统包。"
done
if [ -f "$stage/SHA256SUMS" ]; then
    info "核对原包文件 / Verifying the original files"
    ( cd -- "$stage" && sha256sum --quiet -c SHA256SUMS ) || die "系统包内文件与它自带的 SHA256SUMS 不一致，系统包可能下载不完整。"
fi
if [ -f "$stage/md5sums.txt" ]; then
    ( cd -- "$stage" && md5sum --quiet -c md5sums.txt ) || die "原包 md5sums.txt 校验失败。"
fi
card_board=$(older_card_firmware "$stage") || die "无法核对制卡固件 / Cannot read edk2.itb."
image="$stage/rootfs.ext4"
e2fsck -fn "$image" > "$job/e2fsck-before.log" 2>&1 \
    || die "原包文件系统检查失败 / Check your original image and e2fsprogs version. See $job/e2fsck-before.log"
if [ -n "$grow" ] && [ -z "$rootfs_archive" ]; then
    old_size=$(stat -c %s "$image")
    truncate -s "+$grow" "$image" || die "无法扩大 rootfs.ext4。"
    resize2fs "$image" > "$job/resize2fs.log" 2>&1 || die "resize2fs 失败，日志 $job/resize2fs.log。"
    info "根卷从 $((old_size / 1048576)) MiB 扩大到 $(( $(stat -c %s "$image") / 1048576 )) MiB。"
fi

# ---------------------------------------------------------------------------
# 2. 导出根卷，在 chroot 里安装
# ---------------------------------------------------------------------------
if [ -n "$rootfs_archive" ]; then
    info "== 2/5 准备板级启动文件 / Preparing $board boot files"
    python3 -I "$boot" prepare "$root" "$stage" "$board" 2>&1 | tee -a "$job/import.log" ||
        die "无法准备启动文件 / Check the template and rootfs. See $job/import.log"
else
    info "== 2/5 导出并核对根文件系统，可能需要几分钟 / Extracting and checking files. This may take several minutes."
    # debugfs rdump 会丢掉 setuid 等特殊权限、硬链接和设备文件，rootfs_delta.py 按镜像补齐后再逐项核对。
    python3 "$delta" export "$image" "$root" "$run_dir/export" 2>&1 | tee "$job/export.log" ||
        die "导出根卷失败，日志 $job/export.log。"
    python3 "$delta" snapshot "$root" "$run_dir/before.json" || die "记录安装前状态失败。"
fi

[ "$(chroot "$root" dpkg --print-architecture)" = riscv64 ] ||
    die "Cannot execute riscv64 dpkg in the system archive. Check your QEMU registration."
old_kernels=$(chroot "$root" dpkg-query -W -f='${Package}\n' 'linux-image-[0-9]*' 2>/dev/null | sed 's/^linux-image-//')

info "== 3/5 安装并检查软件包 / Preparing packages"
# chroot 里最少的设备文件；/dev、/tmp 等目录不写回根卷。
for node in null:1:3 zero:1:5 full:1:7 random:1:8 urandom:1:9 tty:5:0; do
    IFS=: read -r n major minor <<< "$node"
    rm -f -- "$root/dev/$n" || die "Cannot prepare /dev/$n."
    mknod -m 666 "$root/dev/$n" c "$major" "$minor" || die "无法创建 /dev/$n。"
done
ln -sfn /proc/self/fd "$root/dev/fd" || die "Cannot prepare /dev/fd."
if [ "$network" -eq 1 ]; then
    rm -f -- "$root/etc/resolv.conf" && cp -- /etc/resolv.conf "$root/etc/resolv.conf" ||
        die "Cannot prepare /etc/resolv.conf."
fi
mkdir -p "$root/tmp/integrate-debs" || die "Cannot prepare temporary package directory."
if [ "${#local_files[@]}" -gt 0 ]; then
    cp -- "${staged_debs[@]}" "$root/tmp/integrate-debs/" || die "无法把软件包复制进系统。"
fi
# 不在镜像里启动服务。镜像自带的 policy-rc.d 先移开，装完原样放回（mv 保留原 inode，不算改动）。
policy="$root/usr/sbin/policy-rc.d"
if [ -e "$policy" ] || [ -L "$policy" ]; then
    mv -- "$policy" "$run_dir/policy-rc.d.image" || die "Cannot save policy-rc.d."
fi
printf '#!/bin/sh\nexit 101\n' > "$policy" && chmod 0755 "$policy" || die "Cannot prepare policy-rc.d."

# 与官方镜像制作相同：安装期间暂缓 update-grub，避免包脚本在 chroot 里猜磁盘设备；
# 装完后按官方初始菜单的格式写入新内核，刷机后的内核升级仍由标准 update-grub 处理。
divert_grub=0
if [ -e "$root/usr/sbin/update-grub" ]; then
    chroot_run dpkg-divert --local --rename --divert /usr/sbin/update-grub.integrate --add /usr/sbin/update-grub > /dev/null \
        || die "无法暂缓 update-grub。"
    printf '#!/bin/sh\nexit 0\n' > "$root/usr/sbin/update-grub" && chmod 0755 "$root/usr/sbin/update-grub" ||
        die "Cannot prepare update-grub."
    divert_grub=1
fi

apt_log="$job/apt.log"
if ! : > "$apt_log" || ! chmod 0640 "$apt_log"; then
    die "无法保存日志 / Cannot create $apt_log"
fi
if (( ${#local_files[@]} + ${#packages[@]} )); then
    printf '另开终端查看安装进度 / Follow package installation in another terminal:\n  tail -f %q\n' "$apt_log"
fi
# 同版本的本地重编包也必须实际安装。若安装会删除已有包，先停下核对依赖。
apt_local=(-o Acquire::Retries=5)
install_packages() {
    chroot_run apt-get "${apt_local[@]}" install -y --reinstall --no-remove --allow-downgrades \
        "${local_files[@]}" "${packages[@]}" >> "$apt_log" 2>&1
}
refresh_indexes() {
    info "更新镜像内软件源索引 / Refreshing the image's package indexes"
    bash "$script_dir/lib/image-apt.sh" "$root" || die "无法准备临时软件源配置。"
    # A freshly formatted volume includes everything except our temporary files.
    # Use the same private indexes for update and install; keep the archive's lists.
    if [ -n "$rootfs_archive" ]; then
        mkdir -p "$root/tmp/integrate-debs/lists/partial" || die "Cannot prepare temporary package lists."
        apt_local+=(-o Dir::State::lists=/tmp/integrate-debs/lists)
    fi
    chroot_run APT_CONFIG=/tmp/integrate-debs/indexes.conf \
        apt-get "${apt_local[@]}" --error-on=any -o Acquire::Retries=3 update >> "$apt_log" 2>&1 ||
        { tail -n 30 "$apt_log" >&2; die "镜像内更新索引失败，请检查软件源及签名 / Check the image repositories and signatures. See $apt_log"; }
}
if [ "$network" -eq 0 ]; then
    # Debian 13 的 --no-download 也会阻止 apt 把本地 .deb 转为安装路径。
    # 用空的软件源和索引目录，保留 apt 对本地包和已安装依赖的解析。
    mkdir -p "$root/tmp/integrate-debs/empty/lists/partial" || die "无法准备空的软件源目录。"
    : > "$root/tmp/integrate-debs/empty/sources.list" || die "无法准备空的软件源清单。"
    apt_local=(-o Dir::Etc::sourcelist=/tmp/integrate-debs/empty/sources.list
               -o Dir::Etc::sourceparts=/tmp/integrate-debs/empty
               -o Dir::State::lists=/tmp/integrate-debs/empty/lists)
fi
# 目标根目录没有挂载 /dev/pts，让 dpkg 直接写 apt.log。
apt_local+=(-o Dpkg::Use-Pty=0)
if (( ${#local_files[@]} + ${#packages[@]} == 0 )); then
    info "沿用归档内实装软件 / Using the packages from the archive"
elif [ "$refresh" -eq 1 ] || [ "${#packages[@]}" -gt 0 ]; then
    refresh_indexes
    install_packages || { tail -n 30 "$apt_log" >&2; die "检查软件包、版本及依赖 / Check packages, versions and dependencies. See $apt_log"; }
elif ! install_packages; then
    [ "$network" -eq 1 ] || { tail -n 30 "$apt_log" >&2; die "安装失败 / Package installation failed. See $apt_log"; }
    info "镜像里缺少依赖，更新软件源索引后重试（索引不会写进新镜像）"
    refresh_indexes
    install_packages \
        || { tail -n 30 "$apt_log" >&2; die "安装失败，请检查依赖和安装脚本 / Check dependencies and package scripts. See $apt_log"; }
fi

if [ "$keep_old" -eq 0 ] && [ "${#new_kernels[@]}" -gt 0 ]; then
    remove=()
    for k in $old_kernels; do
        keep=0
        for n in "${new_kernels[@]}"; do [ "$k" = "$n" ] && keep=1; done
        [ "$keep" -eq 1 ] && continue
        remove+=("linux-image-$k")
        chroot_run dpkg-query -W "linux-base-$k" >/dev/null 2>&1 && remove+=("linux-base-$k")
    done
    if [ "${#remove[@]}" -gt 0 ]; then
        info "删除旧内核：${remove[*]}"
        chroot_run apt-get "${apt_local[@]}" purge -y "${remove[@]}" >> "$apt_log" 2>&1 \
            || { tail -n 30 "$apt_log" >&2; die "删除旧内核失败，日志 $apt_log。"; }
    fi
fi
for name in "${!wanted[@]}"; do
    status=$(chroot_run dpkg-query -W -f='${Status} ${Version}' "$name") ||
        die "安装后找不到 $name。"
    [[ "$status" == "install ok installed "?* ]] ||
        die "$name 未正确安装：$status"
    [ -z "${wanted[$name]}" ] || [ "$status" = "install ok installed ${wanted[$name]}" ] ||
        die "$name 安装状态或版本不符：$status"
    wanted[$name]=${status#install ok installed }
done
if (( ${#local_files[@]} + ${#packages[@]} )); then
    chroot_run apt-get clean || die "无法清理软件包缓存。"
fi

if [ -n "$rootfs_archive" ] || [ "${#new_kernels[@]}" -gt 0 ]; then
    installed_kernels=$(chroot_run dpkg-query -W -f='${db:Status-Abbrev} ${Package}\n' 'linux-image-[0-9]*' \
        | awk '$1 ~ /^[ih]i$/ && $2 !~ /-dbg$/ {sub(/^linux-image-/, "", $2); print $2}') \
        || die "No installed board kernel. See $apt_log"
    [ -n "$installed_kernels" ] || die "No installed board kernel. See $apt_log"
fi
if [ -n "$rootfs_archive" ]; then
    chroot_run test -x /sbin/init || die "Missing /sbin/init. Install systemd-sysv before export."
    chroot_run dpkg --audit > "$job/dpkg-audit.log" && [ ! -s "$job/dpkg-audit.log" ] ||
        die "Unfinished package operations. See $job/dpkg-audit.log"
    for k in $installed_kernels; do
        chroot_run test -s "/lib/modules/$k/modules.dep" || die "Missing modules for $k."
        initrd="/boot/initrd.img-$k"
        update=""
        if ! chroot_run test -s "$initrd"; then
            update=-c
        elif [ "$board" = k1 ]; then
            # A user-supplied esos.elf can be newer than the copy in the archive's initramfs.
            update=-u
        fi
        if [ -n "$update" ]; then
            info "生成初始内存盘 / Building $initrd"
            chroot_run update-initramfs "$update" -k "$k" >> "$apt_log" 2>&1 ||
                { tail -n 30 "$apt_log" >&2; die "Cannot build $initrd. See $apt_log"; }
        fi
        if [ "$board" = k1 ]; then
            # Check the bytes in the final initramfs, even when the hook returned success.
            # shellcheck disable=SC2016
            chroot_run sh -ec '
                dir=$(mktemp -d /tmp/integrate-debs/initrd.XXXXXX)
                unmkinitramfs "$1" "$dir"
                tree=$dir
                if [ -d "$dir/main" ]; then tree=$dir/main; fi
                test -x "$tree/init"
                test -d "$tree/lib/modules/$2"
                cmp /usr/lib/firmware/esos.elf "$tree/lib/firmware/esos.elf"
                rm -rf -- "$dir"
            ' sh "$initrd" "$k" </dev/null >> "$apt_log" 2>&1 ||
                die "Check $initrd, its modules and the K1 esos.elf hook. See $apt_log"
        else
            contents="$run_dir/initrd-$k.list"
            chroot_run lsinitramfs "$initrd" </dev/null > "$contents" &&
                grep -qx 'init' "$contents" && grep -qF "lib/modules/$k/" "$contents" ||
                die "Check $initrd and its kernel modules. Run update-initramfs -u -k $k in the root tree."
        fi
    done
fi

if [ "$divert_grub" -eq 1 ]; then
    rm -f -- "$root/usr/sbin/update-grub"
    chroot_run dpkg-divert --local --rename --remove /usr/sbin/update-grub > /dev/null || die "无法恢复 update-grub。"
fi
rm -rf -- "$root/tmp/integrate-debs" "$policy" || die "Cannot remove temporary package files."
if [ -e "$run_dir/policy-rc.d.image" ] || [ -L "$run_dir/policy-rc.d.image" ]; then
    mv -- "$run_dir/policy-rc.d.image" "$policy" || die "Cannot restore policy-rc.d."
fi

# ---------------------------------------------------------------------------
# 4. 启动菜单与记录
# ---------------------------------------------------------------------------
info "== 4/5 保存系统改动 / Saving system changes"
default_kernel=""
if [ -n "$rootfs_archive" ] || [ "${#new_kernels[@]}" -gt 0 ]; then
    sorted=$(printf '%s\n' "$installed_kernels" | chroot_run linux-version sort --reverse) \
        || die "无法在根卷里用 linux-version 排序内核版本。"
    default_kernel=${sorted%%$'\n'*}
    if [ "${#new_kernels[@]}" -gt 0 ]; then
        preferred=$(printf '%s\n' "${new_kernels[@]}" | chroot_run linux-version sort --reverse) ||
            die "Cannot sort the new kernels."
        default_kernel=${preferred%%$'\n'*}
    fi
    [ -n "$default_kernel" ] || die "无法确定新的默认内核。"
    printf '%s\n' "$installed_kernels" | grep -qxF -- "$default_kernel" \
        || die "内核 $default_kernel 没有装好（dpkg 状态不是 ii），日志 $apt_log。"
    menu_kernels=("$default_kernel")
    for k in $sorted; do
        [ "$k" = "$default_kernel" ] || menu_kernels+=("$k")
    done
    grub_cfg="$root/boot/grub/grub.cfg"
    [ -f "$grub_cfg" ] || die "根卷里没有 /boot/grub/grub.cfg，无法更新启动菜单。"
    python3 - "$root" "$grub_cfg" "${menu_kernels[@]}" <<'PY' || die "无法生成启动菜单。"
import os, re, sys
root, path, kernels = sys.argv[1], sys.argv[2], sys.argv[3:]
text = open(path).read()


def image_name(k):
    for name in ('vmlinux-' + k, 'vmlinuz-' + k):
        p = os.path.join(root, 'boot', name)
        if os.path.isfile(p) and os.path.getsize(p) > 0:
            return name
    return None


if '### BEGIN /etc/grub.d/' in text:
    sys.exit('错误: /boot/grub/grub.cfg 是 update-grub 生成的完整菜单，不是官方镜像的初始菜单格式。'
             '这种系统包请直接在板子上安装内核包。')
entries = list(re.finditer(r"^menuentry '[^'\n]*'[^\n{]*\{\n(?:.*\n)*?\}\n", text, re.M))
if not entries:
    sys.exit('错误: /boot/grub/grub.cfg 里没有可识别的启动项。')
header = text[:entries[0].start()]
template = entries[0].group(0)
m = re.search(r'^\s*linux\s+(\S*/)(vmlinu[xz])-(\S+)', template, re.M)
if not m:
    sys.exit('错误: 启动项里没有找到 linux /boot/vmlinux-<版本> 这一行。')
prefix, old = m.group(1), m.group(3)
blocks = []
for k in kernels:
    image = image_name(k)
    initrd = os.path.join(root, 'boot', 'initrd.img-' + k)
    if not image or not os.path.isfile(initrd) or os.path.getsize(initrd) == 0:
        sys.exit(f'错误: /boot 里缺少内核 {k} 的镜像或 initrd。')
    # 先把模板里所有旧版本号换成新版本号（标题、linux、initrd 行），再只改 linux 行的
    # 镜像文件名（vmlinux 或 vmlinuz 以实际安装的为准）。不能对已替换的结果再做一次替换。
    block = template.replace(old, k)
    block = re.sub(r'^(\s*linux\s+\S*/)vmlinu[xz]-' + re.escape(k) + r'(?=\s|$)',
                   lambda mm: mm.group(1) + image, block, count=1, flags=re.M)
    # 每个启动项引用的文件必须真实存在于 /boot。
    for kind, ref in re.findall(r'^\s*(linux|initrd)\s+(\S+)', block, re.M):
        name = ref.rsplit('/', 1)[-1]
        expect = image if kind == 'linux' else 'initrd.img-' + k
        target = os.path.join(root, 'boot', name)
        if name != expect or not os.path.isfile(target) or os.path.getsize(target) == 0:
            sys.exit(f'错误: 生成的 {k} 启动项引用了 {ref}，应为 {prefix}{expect}，或 /boot 里没有这个文件。')
    blocks.append(block)
open(path, 'w').write(header + ''.join(blocks))
PY
    if [ -n "$rootfs_archive" ]; then
        grub-script-check "$grub_cfg" || die "Invalid GRUB menu."
        if ! chroot_run test -x /usr/sbin/update-grub; then
            warn "Install grub2-common in your rootfs for future on-board kernel updates."
        fi
    else
        chroot_run grub-script-check /boot/grub/grub.cfg || die "新启动菜单没有通过 grub-script-check。"
    fi
    for k in "${menu_kernels[@]}"; do info "  启动项：$k"; done
    # boot-reference.json 记录镜像默认启动的内核，根卷里一份、系统包里一份，同步改成新内核。
    for ref in "$root/boot/boot-reference.json" "$stage/boot-reference.json"; do
        [ -z "$rootfs_archive" ] || break  # rootfs_boot.py also updates the profile and volume size.
        [ -f "$ref" ] || continue
        python3 - "$ref" "$default_kernel" <<'PY' || die "无法更新 $ref。"
import json, sys
path, release = sys.argv[1], sys.argv[2]
text = open(path).read()
data = json.loads(text)
if data.get('kernel_release') not in (None, release):
    data['kernel_release'] = release
    open(path, 'w').write(json.dumps(data, indent=2) + ('\n' if text.endswith('\n') else ''))
PY
    done
fi

# 安装记录写进镜像，方便以后查这块板上跑的是哪个内核
{
    printf 'integrated_at=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    printf 'base_system=%s\n' "$(basename -- "$system")"
    printf 'base_system_sha256=%s\n' "$(sha256sum -- "$system" | cut -d' ' -f1)"
    if [ -n "$card_board" ]; then
        printf 'production_card=system-drive-only\n'
    fi
    if [ -n "$kernel_dir" ] && [ -f "$kernel_dir/BUILD-INPUTS.txt" ]; then
        # Keep the exact source, packaging and layer identities, never local checkout paths.
        printf 'kernel_inputs_sha256=%s\n' "$(sha256sum < "$kernel_dir/BUILD-INPUTS.txt" | cut -d' ' -f1)"
        sed -nE '/^kernel_config_sha256=/p; /^(source_(origin|tag|tag_object|tag_commit|commit)|builder_commit|packaging_tree|already_upstream|layer_(code|packaging)_patch_[0-9]+)=/s/^/kernel_/p' \
            "$kernel_dir/BUILD-INPUTS.txt"
    fi
    if [ -n "$rootfs_archive" ]; then
        printf 'rootfs=%s\n' "${rootfs_archive##*/}"
        printf 'rootfs_sha256=%s\n' "$(<"$run_dir/rootfs.sha256")"
        printf 'board=%s\n' "$board"
        [ ! -e "$run_dir/esos-from-template" ] || printf 'k1_esos=base_system\n'
    fi
    for deb in "${staged_debs[@]}"; do
        printf 'installed=%s %s %s\n' "$(dpkg-deb -f "$deb" Package)" "$(dpkg-deb -f "$deb" Version)" "$(sha256sum < "$deb" | cut -d' ' -f1)"
    done
    for request in "${packages[@]}"; do
        name=${request%%=*}
        printf 'repository=%s %s\n' "$name" "${wanted[$name]}"
    done
    [ -z "$default_kernel" ] || printf 'default_kernel=%s\n' "$default_kernel"
} > "$root/etc/debian-builder-integration" || die "无法生成安装记录。"
cp -- "$root/etc/debian-builder-integration" "$run_dir/integration.txt" || die "无法保存安装记录。"
# dpkg also knows packages whose configuration files remain after removal.
chroot_run dpkg-query -W -f='${db:Status-Status}\t${binary:Package}\t${Version}\n' \
    | awk -F '\t' '$1 == "installed" {print $2 "\t" $3}' > "$run_dir/packages.tsv" \
    || die "无法读取已安装的软件包清单。"
[ -s "$run_dir/packages.tsv" ] || die "根卷中没有读到已安装的软件包。"

info "写回并检查 / Writing and checking rootfs.ext4"
if [ -n "$rootfs_archive" ]; then
    python3 -I "$boot" build "$root" "$stage" "$board" "$grow" "${menu_kernels[@]}" 2>&1 |
        tee "$job/rootfs.log" || die "Cannot build rootfs.ext4. Check space or --grow-rootfs. See $job/rootfs.log"
else
    python3 "$delta" apply "$root" "$run_dir/before.json" "$image" "$run_dir/delta" --reserve-check 2>&1 |
        tee "$job/delta.log" || die "写回根卷失败，日志 $job/delta.log。"
fi
e2fsck -fn "$image" > "$job/e2fsck-after.log" 2>&1 \
    || die "写回后的根卷没有通过文件系统检查，日志 $job/e2fsck-after.log。"

# ---------------------------------------------------------------------------
# 5. 更新摘要并按原顺序重新打包
# ---------------------------------------------------------------------------
info "== 5/5 更新并核对文件摘要 / Updating and verifying checksums"
update_sum() {  # 清单文件 摘要命令
    local list=$1 cmd=$2 tmp
    [ -f "$stage/$list" ] || return 0
    tmp="$run_dir/$list"
    while IFS= read -r line || [ -n "$line" ]; do
        name=${line#*  }
        case "${name#./}" in
            rootfs.ext4|boot-reference.json|SHA256SUMS)
                ( cd -- "$stage" && "$cmd" -- "$name" ) || return 1 ;;
            *) printf '%s\n' "$line" || return 1 ;;
        esac
    done < "$stage/$list" > "$tmp" && cat "$tmp" > "$stage/$list" || return 1
    ( cd -- "$stage" && "$cmd" --quiet -c "$list" )
}
[ -f "$stage/SHA256SUMS" ] || die "缺少 SHA256SUMS。"
update_sum SHA256SUMS sha256sum || die "更新后的 SHA256SUMS 自检失败。"
update_sum md5sums.txt md5sum || die "更新后的 md5sums.txt 自检失败。"

info "压缩系统包，可能需要几分钟 / Compressing $(basename -- "$output"). This may take several minutes."
result="$run_dir/result/${output##*/}"
tar --no-recursion --verbatim-files-from -C "$stage" -cf - -T "$run_dir/members.txt" | "$gzip_cmd" > "$result.partial" \
    || die "打包失败，请检查磁盘空间。"
mv -- "$result.partial" "$result" || die "无法保存 $output。"
info "生成成品摘要 / Computing the final SHA-256 digest"
( cd -- "$run_dir/result" && sha256sum -- "${result##*/}" ) > "$result.sha256" || die "无法保存输出摘要。"
cp -- "$run_dir/packages.tsv" "${result%.tar.gz}.packages.tsv" || die "无法保存软件包清单。"
cp -- "$run_dir/integration.txt" "${result%.tar.gz}.integration.txt" || die "无法保存集成记录。"
finish_run image

info ""
info "完成：$output"
info "  摘要 / Checksum: $output.sha256"
info "  已安装软件包 / Installed packages: ${output%.tar.gz}.packages.tsv"
info "  制镜记录 / Image inputs: ${output%.tar.gz}.integration.txt"
if [ -n "$card_board" ]; then
    warn "$card_board 量产布局含旧版 edk2.itb。此包只刷系统盘，不能直接制作量产卡。"
    warn "$card_board production layout contains an older edk2.itb. Flash the system drive only. Do not make a production card directly from this archive."
fi
info "刷写系统盘前请备份数据。已有兼容固件时，只刷系统包。"
info "Back up your data before flashing the system drive. Keep compatible boot firmware."
