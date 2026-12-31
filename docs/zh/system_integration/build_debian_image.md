---
sidebar_position: 2
---

# Debian 13 根文件系统制作

本页从 Debian 13 基础包开始，为 K3 或 K1 制作能从串口登录的 `riscv64` 命令行系统。导出根文件系统后，再[用它制作刷机包](import_rootfs.md)。

1. **电脑上**　创建工作目录，进入容器。电脑上的 `~/debian13-work` 在容器里叫 `/work`。
2. **容器里**　选包、装内核、建账号，导出 `/work/debian-base/rootfs.tar.gz`。
3. **退出容器后**　运行 `./builder image`，核对 `out/k3/custom.tar.gz` 或 `out/k1/custom.tar.gz`。

## 1. 启动构建容器

第 1 至 3 步需要 Docker。用 Debian 13 的 x86-64 或 Arm64 主机时，先安装 `qemu-user` 和 `qemu-user-binfmt`。其他发行版按其说明启用 RISC-V 用户态仿真。**如果用 Arm64 主机，导出后把整个 `debian-base` 目录复制到 Debian 13 的 x86-64 或 `riscv64` 主机，在那里完成第 4 步。**

**在电脑上**新建工作目录。下面的容器可以挂载文件系统，请在专用虚拟机或构建机中操作。只把这个工作目录共享给容器。

用 Debian 13 的 x86-64 电脑时，首次先安装工具。已装好 Docker 和仿真工具的可跳过。

```bash
sudo apt-get --error-on=any update
sudo apt-get install docker.io docker-cli qemu-user qemu-user-binfmt
```

复制下一段，进入容器。下次要继续制作，重新运行同一段即可。

```bash
(
    set -eu
    mkdir -p "$HOME/debian13-work"
    cd "$HOME/debian13-work"
    sudo docker run --rm -it --platform linux/riscv64 --privileged \
      --ulimit nofile=4096:4096 \
      --mount "type=bind,source=$PWD,target=/work" \
      --env ROOT=/work/debian-rootfs --workdir /work debian:13-slim bash
)
```

进入容器后，运行 `dpkg --print-architecture`。输出应为 `riscv64`。若启动容器时报 `exec format error`，回到主机检查 QEMU 的 `binfmt_misc` 注册。

`ROOT` 已设为 `/work/debian-rootfs`。退出容器后，工作目录和里面的文件都留在电脑上。`--ulimit` 能缩短仿真环境下安装软件前的等待时间。

## 2. 安装 Debian 基础包

**在容器中**按顺序运行到第 3 步。每段出错都会停止。排查清楚再继续，重新进入容器时先装回下面这些工具。

```bash
(
    set -eu
    test "$(pwd -P)" = /work
    test "$(dpkg --print-architecture)" = riscv64
    test "${ROOT:?}" = /work/debian-rootfs
    apt-get --error-on=any update
    apt-get install -y mmdebstrap debian-archive-keyring ca-certificates
)
```

`mmdebstrap` 从 Debian 官方源安装最小系统，同时配置常规更新和安全更新。用一个尚不存在的目录作为输出，在 `--include` 的逗号分隔列表中加入需要预装的软件包。

```bash
(
    set -eu
    test "$(pwd -P)" = /work
    test "$(dpkg --print-architecture)" = riscv64
    test "${ROOT:?}" = /work/debian-rootfs
    test ! -e "$ROOT"
    mmdebstrap --mode=root --architectures=riscv64 --variant=minbase \
      --include=ca-certificates,initramfs-tools,iproute2,systemd-sysv,grub2-common,zstd,sudo,python3,systemd-resolved,e2fsprogs,dosfstools \
      trixie "$ROOT" \
      'deb https://deb.debian.org/debian trixie main' \
      'deb https://deb.debian.org/debian trixie-updates main' \
      'deb https://deb.debian.org/debian-security trixie-security main'
)
```

`grub2-common` 用于上板后更新启动菜单，`sudo` 让测试账号可以管理系统。下载内核时先借用容器的域名解析配置，导出时再交给新系统管理。

制作器会生成 ext4 根分区。此时还没有目标盘，先写明文件系统类型，让安装内核时生成的初始内存盘带上 `fsck.ext4`，首次启动就能检查根分区。

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    rm -f -- "$ROOT/etc/resolv.conf"
    cp -L /etc/resolv.conf "$ROOT/etc/resolv.conf"
    printf 'FSTYPE=ext4\n' > "$ROOT/etc/initramfs-tools/conf.d/rootfs"
)
```

**需要无线外设时**，先查板上的芯片。比如有些 K1 配置会提示 `Possible missing firmware`。`regulatory.db` 可查 [wireless-regdb](https://packages.debian.org/trixie/all/wireless-regdb/filelist)，`rtl_bt/rtl8723a_fw.bin` 可查 [firmware-realtek](https://packages.debian.org/trixie/all/firmware-realtek/filelist)。若两者都需要，在 `--include` 末尾加 `,wireless-regdb,firmware-realtek`，将三行 Debian 源的 `main` 改为 `main non-free-firmware`，并核对固件分发许可。

### 给目标根文件系统添加适配源（可选）

第一次制作参考板系统，按下面两节配置适配源、安装内核。已经用制作器编好内核，可以直接[准备首次登录](#准备首次登录)，制镜时用 `--kernel-dir` 指定内核包。若使用[自建软件源](self_hosted_software_source.md)，跳到该页配置自建源，再回来导出。请保留 Debian 官方源和安全更新。

在宿主机按[镜像页](../image.md#校验下载)取得并校验归档公钥，将 `spacemit-rva22.gpg` 放到 `$HOME/debian13-work/`。在容器中的 `/work` 执行以下命令。

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    echo '2dc5158e12da241b8ce387ef410cbda3cc577149b3d114d4b3234952840e3543  /work/spacemit-rva22.gpg' | sha256sum -c -
    install -D -m 0644 /work/spacemit-rva22.gpg "$ROOT/usr/share/keyrings/spacemit-archive.gpg"
)
```

创建目标系统的软件源文件。

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    cat > "$ROOT/etc/apt/sources.list.d/spacemit.sources" <<'EOF'
Types: deb
URIs: https://archive.spacemit.com/debian
Suites: trixie-rva22-stable
Components: main non-free-firmware
Architectures: riscv64
Signed-By: /usr/share/keyrings/spacemit-archive.gpg
EOF
)
```

### 安装参考内核

在容器里选好板型和系统包版本。例子用 `BOARD=k3` 和 `RELEASE=v1.0`。要做 K1，改为 `BOARD=k1`。拿到 v1.0.1 系统包并确认软件源提供对应版本后，再把 `RELEASE` 改为 `v1.0.1`。

这段命令会在安装期间临时挂载 `/proc`。K3 的两个包要一起指定版本。**K1** 用制作器制镜时会自动补齐小核固件。若要把归档交给其他工具，先[取出这两个文件](#k1-提取小核固件)。

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    BOARD=k3
    RELEASE=v1.0
    case "$BOARD/$RELEASE" in
        k3/v1.0)   packages=( linux-image-k3-uefi=6.18.3-1+spacemit18 linux-base-k3-uefi=6.18.3-1+spacemit18 ) ;;
        k1/v1.0)   packages=( linux-image-k1=6.6.63-1+spacemit16 ) ;;
        k3/v1.0.1) packages=( linux-image-k3-uefi=6.18.3-1+spacemit21 linux-base-k3-uefi=6.18.3-1+spacemit21 ) ;;
        k1/v1.0.1) packages=( linux-image-k1=6.6.63-1+spacemit17 ) ;;
        *) echo "Check BOARD and RELEASE" >&2; exit 1 ;;
    esac
    export TMPDIR=/tmp TMP=/tmp TEMP=/tmp
    chroot "$ROOT" apt-get --error-on=any update
    mount -t proc proc "$ROOT/proc"
    trap 'umount "$ROOT/proc"' EXIT
    chroot "$ROOT" apt-get -o Dpkg::Use-Pty=0 install zstd "${packages[@]}"
    chroot "$ROOT" dpkg --audit
    ls -lh "$ROOT"/boot/vmlinux-* "$ROOT"/boot/initrd.img-*
)
```

`dpkg --audit` 应没有输出，`ls` 应列出同一版本的 `vmlinux-…` 和 `initrd.img-…`。

v1.0 的 K3 应看到 `6.18.3+deb13+13-k3-uefi`，K1 应看到 `6.6.63+deb13+15-k1`。v1.0.1 请对照[参考内核](../development/index.md#怎样确认-v101-用的是哪版内核)。

**安装中断了，怎样继续？**

- **证书错误**　先核对时间和实际报错站点。若主站跳转后连接失败，可以把上面配置中的 `URIs` 改为 `https://archive2.spacemit.com/debian`，保留同一把公钥，重新写入源配置并重试。不要关闭证书或签名检查。
- **找不到版本**　备用站可能同步较晚。用 `chroot "${ROOT:?}" apt-cache policy linux-image-k3-uefi linux-base-k3-uefi linux-image-k1` 查看可用版本。找不到时，改用提供这组包的[软件源快照](self_hosted_software_source.md)，或在导入时传入自己编译的内核。
- **已退出容器**　重新进入，确认 `/work/debian-rootfs/etc/debian_version` 存在。若基础系统已装好，从失败的步骤继续。若 `mmdebstrap` 中途失败，为下一次制作换一个空工作目录。

### 准备首次登录

最小系统不会弹出桌面建户向导。给这块测试板建一个 `developer` 账号，按提示输入两次密码。最后一行的输出应包含 `sudo`。如果产品已有自己的首次建户流程，沿用它即可。**不要把带有共用测试密码的归档用于批量发货。**

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    chroot "$ROOT" useradd -m -s /bin/bash -G sudo developer
    chroot "$ROOT" passwd developer
    chroot "$ROOT" id developer
)
```

这个例子让有线网口自动获取地址。已有自己的网络管理服务时，保留原配置，并在导出时沿用自己的域名解析设置。

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    install -d -m 0755 "$ROOT/etc/systemd/network"
    cat > "$ROOT/etc/systemd/network/20-wired.network" <<'EOF'
[Match]
Name=en* eth*

[Network]
DHCP=yes
EOF
    chroot "$ROOT" systemctl enable systemd-networkd.service systemd-resolved.service
)
```

## 3. 导出根文件系统

**仍在容器里**，把当前系统导出到新目录。脚本先检查临时挂载，再清空机器标识、恢复域名解析配置，保留文件属主、权限和扩展属性。重新导出要选新的 `OUT` 路径，并相应修改下面的校验路径。

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    test -r /proc/self/mountinfo
    if grep -qE ' /work/debian-rootfs(/| )' /proc/self/mountinfo; then
        echo 'Unmount filesystems below /work/debian-rootfs first.' >&2
        exit 1
    fi
    OUT=/work/debian-base
    mkdir "$OUT"
    rm -f "$ROOT/etc/machine-id" "$ROOT/var/lib/dbus/machine-id"
    touch "$ROOT/etc/machine-id"
    rm -f -- "$ROOT/etc/resolv.conf"
    ln -s ../run/systemd/resolve/stub-resolv.conf "$ROOT/etc/resolv.conf"
    printf '%s\n' debian > "$ROOT/etc/hostname"
    grep -qw debian "$ROOT/etc/hosts" || printf '127.0.1.1\tdebian\n' >> "$ROOT/etc/hosts"
    chroot "$ROOT" dpkg-query -W -f='${binary:Package}\t${Version}\n' > "$OUT/packages.tsv"
    tar --numeric-owner --acls --xattrs --xattrs-include='*' \
        -C "$ROOT" -czf "$OUT/rootfs.tar.gz" .
    (cd "$OUT" && sha256sum rootfs.tar.gz packages.tsv > SHA256SUMS)
)
```

确认导出成功后，输入 `exit` 离开容器。**回到电脑上**运行下面的命令，两行都应显示 `OK`。

```bash
(cd "$HOME/debian13-work/debian-base" && sha256sum -c SHA256SUMS)
```

## 4. 生成刷机包

接下来按[导入根文件系统](import_rootfs.md)操作。选择与上面相同的板型和版本。保留 `debian-base/` 下的三个文件，制作器会读其中的 `rootfs.tar.gz`。**刷机时选择新生成的 `out/k3/custom.tar.gz` 或 `out/k1/custom.tar.gz`。**

## K1 提取小核固件

**只用 `./builder image --rootfs` 时可跳过本节。** 用同版 K1 参考系统里的 `esos.elf` 和打包脚本。只改内核并沿用原系统时，两者已经在板上，按[内核试装步骤](../development/build_kernel.md#在板子上试装)检查即可。

**在主机上**另开终端，按[解开系统包](assemble_debian_image.md#1-解开系统包)完成下载校验和第 1 步，保留这个终端的 `work` 变量。请使用原版 K1 系统包，下面的命令用 `debugfs` 只读提取两个文件。目标目录 `k1` 应当还不存在。

```bash
(
    set -eu
    image="${work:?}/system/rootfs.ext4"
    test -s "$image"
    cd "$HOME/debian13-work"
    mkdir k1
    cd k1
    debugfs -R 'dump /usr/lib/firmware/esos.elf esos.elf' "$image"
    debugfs -R 'dump /usr/share/initramfs-tools/hooks/esos esos' "$image"
    test -s esos.elf && test -s esos || exit 1
    sha256sum esos.elf esos > SHA256SUMS
)
```

**回到构建容器**，在安装内核前放好两个文件。第二个文件是生成初始内存文件系统时会执行的脚本，需要执行权限。

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    cd /work/k1
    sha256sum -c SHA256SUMS
    install -D -m 0644 esos.elf "$ROOT/usr/lib/firmware/esos.elf"
    install -D -m 0755 esos "$ROOT/usr/share/initramfs-tools/hooks/esos"
)
```

回到[安装参考内核](#安装参考内核)，选择 `BOARD=k1`。装完后在容器中检查。

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    chroot "$ROOT" sh -ec 'lsinitramfs /boot/initrd.img-*-k1 | grep -E "(^|/)lib/firmware/esos\.elf$"'
)
```

应看到以 `lib/firmware/esos.elf` 结尾的路径。若没有，先检查源文件和脚本权限，修复后用 `chroot "$ROOT" update-initramfs -u -k all` 重新生成，再检查。检查通过后回到[准备首次登录](#准备首次登录)，再导出根文件系统。

自研板使用自己的[设备树](../development/board_adaptation.md)和[启动固件](../development/firmware_customization.md)。交付前在目标板上演练升级和恢复，保存制作脚本、软件包清单、归档摘要和恢复介质。

## 需要默认使用 256 位向量时

制作基础系统可使用 Debian 13 自带的 QEMU。仅当目标程序要求默认向量长度为 256 位时，再在专用仿真主机上评估 [SpacemiT 版本的安装脚本](https://archive.spacemit.com/qemu/install_qemu_user_riscv64.sh)。该脚本会改变主机的 `binfmt_misc` 注册，执行前核对脚本来源和现有注册，并保留恢复方法。
