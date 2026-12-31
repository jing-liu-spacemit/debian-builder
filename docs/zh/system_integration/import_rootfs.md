---
sidebar_position: 2
---

# 用自建的 Debian 13 根文件系统制作刷机包

接着[制作根文件系统](build_debian_image.md)的步骤，使用为目标板导出的 Debian 13 `riscv64` 归档 `rootfs.tar.gz`。板型和版本应与导出时一致。

`--rootfs` 会替换整个根文件系统，原桌面、应用和首次建户向导都不会保留。只想给桌面镜像添加应用时，请用 [`--deb` 预装应用](../development/integrate_image.md#在镜像中预装自己的应用)。

## 1. 在电脑上检查归档

用 Debian 13 的 x86-64 电脑或 `riscv64` 主机，预留约 40 GiB（Gibibyte，吉比字节）可用空间。退出构建容器，[取得制作器](../development/development_environment.md)，进入 `debian-builder` 目录。在同一个 Bash 终端里操作。

使用其他来源的归档时，先核对内容。仅凭文件名无法判断能否导入。

- 系统为 Debian 13 `riscv64`，包含 `dpkg` 及安装记录、`/sbin/init` 和 `initramfs-tools`。
- `rootfs.tar.gz` 或 `rootfs.tar` 解开后顶层就是 `etc/`、`usr/`、`var/` 等目录。导出时卸载 `/boot/efi`。
- 内核和模块须匹配目标板。归档中没有内核时，按下方缺少内核的说明另行提供。提前准备登录账号或首次建户流程。

按上页导出可沿用示例路径。其他路径请将 `ROOTFS` 改为归档的绝对路径。K1 使用 `BOARD=k1`。

先核对归档来源和摘要。**正式制作时，归档里的程序会以管理员权限运行。** 下例用 [v1.0 的参考内核](build_debian_image.md#安装参考内核)。用 v1.0.1 的配套文件时，改成 `RELEASE=v1.0.1`。这个版本号只选择系统包，不会替你更换归档里的内核。

```bash
BOARD=k3
RELEASE=v1.0
ROOTFS="$HOME/debian13-work/debian-base/rootfs.tar.gz"
./builder image "${BOARD:?}" --release "${RELEASE:?}" --rootfs "${ROOTFS:?}" --dry-run
```

预览中核对 `Imported kernels`。K3 的内核名以 `-k3-uefi` 结尾，K1 以 `-k1` 结尾。

预览只检查本地输入。正式制镜时才核对系统包签名和软件包依赖。刷机时选择生成的 **`custom.tar.gz`**，并在板上验证启动和登录。

若提示 `No regular login user`，先确认自己的首次建户流程能用。没有这套流程时，在导出前[创建一个测试账号](build_debian_image.md#准备首次登录)。

<details>
<summary>提示 No k3 kernel 或 No k1 kernel，怎么办？</summary>

默认在构建容器里[安装本板参考内核](build_debian_image.md#安装参考内核)，重新导出后再预览。需要固定版本时，请先装好指定版本或使用软件源快照。

若另有内核包，预览和制镜都加 `--kernel-dir`，指向[编译时的完整输出目录](../development/integrate_image.md#更换内核)，核对 `Kernel:` 后的版本和路径。缺少依赖时可联网加 `--use-apt`。

若归档内已经[配置板级软件源](build_debian_image.md#给目标根文件系统添加适配源可选)，在两条命令后都加 `--use-apt`。制镜时会按源里的候选版本安装 `linux-image-k3-uefi` 或 `linux-image-k1`。仅有 Debian 官方源时找不到这两个包。预览时核对 `Install linux-image-k3-uefi` 或 `Install linux-image-k1`。

</details>

**已经装有内核，仍被拒绝？**

- `does not match`　发现了其他平台或通用内核，例如 `linux-image-6.12.2-riscv64`。加 `--kernel-dir` 或 `--use-apt` 也不能跳过这项检查。请在构建目录的副本中换成对应内核并重新导出，或从无内核的最小系统开始。不要在电脑或正在运行的板子上卸载内核。
- `Incomplete linux-image-…`　安装记录和文件不一致。在待导出的系统里重装相同版本，核对 `/boot/vmlinux-版本` 和 `/lib/modules/版本/modules.dep` 后重新导出。
- `Invalid stubble kernel` 或 `Expected a stubble kernel`　自编内核即便名字正确，也要能按本板的启动方式加载。`/boot/vmlinux-版本` 应是 stubble 启动文件，内含内核、相同版本号和设备树。K1 使用 `.dtb`，K3 使用 `.dtbauto`。初始内存盘须单独存放。请用[制作器编译内核](../development/build_kernel.md)，或从无内核的归档开始，传入 `--kernel-dir`。若预览提示硬链接，制作器将在解包后检查启动格式。
- **单独挂载了 `/boot`**　将内核文件放回根卷的 `/boot`，移除副本中对应的独立挂载配置。导出前卸载 `/boot/efi`。

**K3 会保留已有的初始内存盘。** 缺少时，制作器会生成它。如果换过启动盘类型或存储驱动，请先在待导出的目标系统中运行 `update-initramfs -u -k all`，确认本板需要的驱动已装入，再导出。不要在编译电脑的宿主系统上运行这条命令。

K1 还需要小核固件。归档里没有 `esos.elf` 和打包脚本 `esos` 时，制作器会从同版 K1 系统包取出这两个文件。已有自己的版本时，请[同时放入两个文件](build_debian_image.md#k1-提取小核固件)。制作器会为每个保留的内核重建初始内存盘，核对其中的 `esos.elf` 和你选用的文件是否一致。

## 2. 制作系统包

**为什么还需要 GNOME 系统包？** 制作器从它取得启动分区、分区表、启动参数和刷机配置，再用你导入的系统生成根卷和启动菜单。这个过程会保留两份输入文件，不写板、不编译启动固件。

<details>
<summary>我的归档里已经有挂载配置和启动菜单，会用哪一份？</summary>

- 制作器会把 `/etc/fstab` 里 `/` 和 `/boot/efi` 两项换成模板的配置。其他挂载项保留，请先确认新板能找到相应的盘。
- `/boot` 和根目录必须在同一个卷。导出前卸载 `/boot/efi`，让这个目录保持空白。制作器会重写 `/boot/grub/grub.cfg`，按模板设置启动参数。

</details>

在原终端继续，保留预览时选择的内核参数。制作器会下载并验签，首次用 `--setup` 安装工具。使用本地文件时，按[离线说明](../development/development_environment.md#离线前要准备什么)替换 `--setup`。

```bash
./builder image "${BOARD:?}" --release "${RELEASE:?}" --rootfs "${ROOTFS:?}" --setup
```

## 3. 刷写前核对文件

看到 `System image` 和成品路径后执行以下命令。依次校验新包、对照输入归档的摘要，再检查实际安装的内核版本。

```bash
(
    set -eu
    digest=$(sha256sum < "${ROOTFS:?}" | cut -d' ' -f1)
    cd "out/${BOARD:?}"
    sha256sum -c custom.tar.gz.sha256
    grep '^base_system=' custom.integration.txt
    grep -Fx "rootfs_sha256=$digest" custom.integration.txt
    grep '^linux-image-' custom.packages.tsv
)
```

应看到 `custom.tar.gz: OK`、原包名 `base_system`、`rootfs_sha256=…` 和预期的内核包。请按原包名核对[量产卡限制](../image.md#刷机)，导入根文件系统会保留原包的量产布局。把 `custom.integration.txt`、`custom.packages.tsv` 和校验文件随系统包留存。给别人分发时，用自己的密钥为成品和清单签名。

## 4. 刷写并验证启动

先备份数据，再按[刷机说明](../image.md#刷机)将 **`out/k3/custom.tar.gz`** 或 **`out/k1/custom.tar.gz`** 写入系统盘。已有兼容固件时，只刷系统包。

用归档里的账号登录。在板子上执行以下命令。

```bash
findmnt /
lsblk -o NAME,SIZE,MODEL,MOUNTPOINTS
findmnt /boot/efi
uname -r
grep -Fx "default_kernel=$(uname -r)" /etc/debian-builder-integration
grep '^rootfs_sha256=' /etc/debian-builder-integration
```

两个挂载点应来自新盘，`default_kernel` 应与正在运行的内核一致。最后一行应与第 3 步的摘要相同。再试一次你自己的程序或服务，重启后复查。

## 遇到问题

- **归档层级不对**　看到 `wrapper directory` 时，从包含 `etc/`、`usr/` 和 `var/` 的目录[重新打包](#只修正归档层级)。若归档里只有 `rootfs.ext4`，请先取回原始根目录或向提供方索取文件级归档。
- **根卷容量不足**　在制镜命令中加 `--grow-rootfs 2G` 额外增加 2 GiB。先确认工作盘和刷写目标都有足够空间。
- **预览、工具检查或下载失败**　还没有创建制镜任务。按报错修正输入、工具或网络后，重跑原命令。
- **报错末尾有 `./builder retry`**　查看日志，修正同一路径的输入，在原制作器目录执行报错末尾的完整重试命令。要换选项时，先[清理本次临时文件](../development/package_lists.md#构建失败后怎么办)，再运行新命令。
- **目标文件已存在**　保留原件，在两条命令里加 `--output "out/$BOARD/test2.tar.gz"`。第 3 步和刷写时，把文件名里的 `custom` 都改成 `test2`。
- **内核已启动，进不了根卷**　从串口查看 `root=` 和存储驱动，按[启动排查与恢复](assemble_debian_image.md#启动排查与恢复)检查。
- **启动后没有桌面或无法登录**　最小系统默认使用命令行。接串口，用导出前设置的账号登录。如果没创建账号，请在制作根文件系统时[设置登录账号](build_debian_image.md#准备首次登录)，重新导出并制镜。

需要回退时，请恢复系统备份。自行设计的板子还要单独确认[内核设备树](../development/board_adaptation.md)和[启动固件](../development/firmware_customization.md)。

## 只修正归档层级

如果已有自己的 Debian 13 根目录，只是打包时在外面多套了一层，用这一段。它保留主机名、网络和登录配置。请先确认源目录可信，保留了属主、权限和扩展属性，且没有正在运行的服务或临时挂载。不要指向当前运行的系统。

在 Debian 13 电脑上将 `TREE` 改成这份根目录的路径。新归档保存在主目录下单独的文件夹中，不会改写原归档。

```bash
TREE="$HOME/my-rootfs"
(
    set -eu
    umask 077
    tree=$(realpath -e -- "${TREE:?}")
    test -f "$tree/etc/debian_version"
    test -d "$tree/usr"
    test -d "$tree/var"
    python3 - "$tree" <<'PY'
import json, subprocess, sys
from pathlib import Path
tree = Path(sys.argv[1])
if Path.home().resolve().is_relative_to(tree):
    sys.exit("The output would be inside the root tree.")
mounts = subprocess.check_output(["findmnt", "--json", "--list", "--output", "TARGET"])
for entry in json.loads(mounts)["filesystems"]:
    if Path(entry["target"]).is_relative_to(tree):
        sys.exit("Unmount first: " + entry["target"])
PY
    out=$(mktemp -d "$HOME/rootfs-export.XXXXXXXX")
    sudo tar --one-file-system --numeric-owner --acls --xattrs --xattrs-include='*' \
        -C "$tree" -czf - . > "$out/rootfs.tar.gz"
    cd "$out"
    sha256sum rootfs.tar.gz > SHA256SUMS
    sha256sum -c SHA256SUMS
    printf '%s\n' "$out/rootfs.tar.gz"
)
```

看到 `rootfs.tar.gz: OK` 后，把最后一行输出的路径填入[第 1 步](#1-在电脑上检查归档)的 `ROOTFS`，重新预览。
