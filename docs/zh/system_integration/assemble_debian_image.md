---
sidebar_position: 3
---

# 手工给系统包加一个版本文件

在 Debian 13 电脑上手工解开原包，在 `/etc` 写入出厂版本号，再打包并上板核对。这里只加一个文件。要安装应用和依赖，请用[制作器预装应用](../development/integrate_image.md)。

以下使用 K3 的 v1.0.1 桌面系统包，K1 换用本板原包。普通 x86-64 电脑即可，无需安装制作器。

## 准备工作

1. 在 Debian 13 电脑上[下载并校验](../image.md)本板的 `GNOME` 系统包和清单。请保留原件。
2. 打开 Bash，进入刚才的下载目录。在同一个终端按顺序做完下面几步。除安装工具外，都以普通用户执行。

```bash
sudo apt-get install e2fsprogs gawk diffutils jq
export PATH="/usr/sbin:/sbin:$PATH"
df -h "$HOME"
```

确认主目录所在分区至少还有 30 GiB（Gibibyte，吉比字节）空间。任一步报错就停下来，解决后从新目录重做。

## 1. 解开系统包

从清单中找到桌面系统包，创建一个空的工作目录。

```bash
SYSTEM_ARCHIVE=$(jq -er '.files[] | select(.role == "GNOME") | .name' release-manifest.json)
work=$(mktemp -d "$HOME/debian-image.XXXXXXXX")
echo "$SYSTEM_ARCHIVE"
echo "$work"
```

第一行应是你下载的 `Debian-13-GNOME-…tar.gz` 文件名，第二行是工作目录。确认板型、版本都对，再解包。

```bash
(
    set -eu
    mkdir "${work:?}/system"
    tar --no-same-owner -xzvf "${SYSTEM_ARCHIVE:?}" -C "$work/system" >"$work/members.txt"
    cd "$work/system"
    sha256sum --quiet -c SHA256SUMS
    md5sum --quiet -c md5sums.txt
    ls -lh rootfs.ext4
)
```

看到 `rootfs.ext4` 就找到了系统里的文件。这个例子只改它，分区表和启动文件都保留。

## 2. 写入版本号

本例用虚构厂商 Acme 的名字给版本文件 `/etc/acme-image-release` 命名。下面的命令只写一行文字，可以把 `acme-demo 1.0` 换成自己的产品名和版本号。

```bash
(
    set -eu
    cd "${work:?}/system"
    printf '%s\n' 'acme-demo 1.0 based on Debian 13 v1.0.1' >../site-release
    debugfs -w -R 'write ../site-release /etc/acme-image-release' rootfs.ext4
    debugfs -R 'cat /etc/acme-image-release' rootfs.ext4 | cmp ../site-release -
    e2fsck -fn rootfs.ext4
    cat ../site-release
)
```

命令写完后会读回文件，比较内容并检查文件系统。最后一行应显示你写入的文字。

```text
acme-demo 1.0 based on Debian 13 v1.0.1
```

这一步适合新增一个普通文件。安装带依赖的应用，请用[预装软件包](../development/integrate_image.md)的方法。

## 3. 更新校验值

刷机工具要用包内的两份清单校验文件。`rootfs.ext4` 已经变了，只更新它对应的两行。下面的命令可直接复制，原来文件名前的 `./` 也会保留。

```bash
(
    set -eu
    cd "${work:?}/system"
    for list in SHA256SUMS md5sums.txt; do
        case "$list" in SHA256SUMS) tool=sha256sum;; md5sums.txt) tool=md5sum;; esac
        name=$(awk '$2=="rootfs.ext4" || $2=="./rootfs.ext4" {print $2}' "$list")
        case "$name" in rootfs.ext4|./rootfs.ext4) ;; *) exit 1;; esac
        sum=$("$tool" "$name" | cut -d" " -f1)
        awk -v file="$name" -v digest="$sum" '$2==file {$0=digest "  " file} {print}' "$list" >"$list.new"
        mv "$list.new" "$list"
    done

    sha256sum --quiet -c SHA256SUMS
    md5sum --quiet -c md5sums.txt
)
```

没有报错就可以打包。

## 4. 重新打包

按原包的文件顺序生成新包。桌面镜像比较大，这一步需要一些时间。

```bash
(
    set -euo pipefail
    cd "${work:?}"
    tar --no-recursion --verbatim-files-from -C system -cf - -T members.txt |
        gzip -1 >acme-system.tar.gz
    tar -tzf acme-system.tar.gz | cmp members.txt -
    sha256sum acme-system.tar.gz >acme-system.tar.gz.sha256
    sha256sum -c acme-system.tar.gz.sha256
    echo "$work/acme-system.tar.gz"
)
```

看到下面的结果，下一行就是新系统包的完整路径。

```text
acme-system.tar.gz: OK
```

## 5. 到板子上看结果

备份数据，按[刷机说明](../image.md#刷机)将 `acme-system.tar.gz` 写入系统盘。已有兼容固件时，只刷系统包。启动后在**板子上**执行以下命令。

```bash
findmnt /
cat /etc/acme-image-release
```

如果能读到第 2 步写的版本号，就用上了自己做的系统。找不到文件时先看 `findmnt /` 的输出，确认是从刚刷的盘启动的。

现在可以用这块板[试装应用、升级再退回](self_hosted_software_source.md#先在一台板子上试装)，不用再做镜像。

准备交付给别人时，请用自己的签名发布新包和清单。原来的签名只适用于下载的原包。

## 启动排查与恢复

| 现象 | 处理方法 |
| --- | --- |
| K1 停在 `Shell>` | 按[首启恢复步骤](../release_notes/v1.0.md#k1-刷写后或硬复位后进入固件-shell)执行暖复位。 |
| 固件识别整盘，启动菜单没有对应分区 | 在固件命令行用 `map -v` 查看盘和分区映射，用 `bcfg boot dump -v` 查看启动项。 |
| 内核找不到根卷 | 在初始内存文件系统的命令行运行 `cat /proc/cmdline` 和 `blkid`，比较 `root=` 指定的根卷与系统实际识别的分区。 |
| 能登录，但进了旧系统 | 用 `findmnt /` 和 `lsblk` [核对根卷](../image.md#刷机)。同源盘可能共用标识。先断电，只保留新盘，再启动复查。 |

需要回退时，请恢复系统备份。启动后再次核对根卷，确认无误再更新软件。如果刚更新过固件且启动失败，按板卡说明进入刷机模式，刷回本板原先使用的固件包。

## 换内核时还要改哪些文件

板卡的统一可扩展固件接口（Unified Extensible Firmware Interface，UEFI）固件从 EFI 系统分区（EFI System Partition，ESP）启动 GRUB（GRand Unified Bootloader，启动加载器）。GRUB 加载用 stubble 封装的内核启动文件，并单独加载初始内存文件系统。这个启动文件包含 Linux 内核和同版设备树。stubble 为当前板型选用设备树，再把控制权交给内核。

```text
板上 UEFI 固件 → ESP 中的 GRUB → stubble 内核启动文件 → Linux → 根文件系统
```

内核启动文件、模块和初始内存文件系统需要一起更新，K1 还要保留小核固件 ESOS。按[更换内核](../development/integrate_image.md#更换内核)操作，制作器会同时更新启动菜单。
