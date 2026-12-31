---
sidebar_position: 2
---

# 在桌面镜像中预装应用或更换内核

用 `./builder image` 在 Debian 13 桌面镜像中添加应用，保留原有桌面和内核。下面用虚构厂商 Acme 的示例包 `acme-release 1.1` 演示制镜、刷写和验证。

已有 `.deb` 安装包时，可跳过示例，直接[在镜像中预装自己的应用](#在镜像中预装自己的应用)。已有内核包时，见[更换内核](#更换内核)。

## 1. 用原包做第一份镜像

在 Debian 13 主机上[取得制作器](development_environment.md#到哪里取)，预留约 40 GiB（Gibibyte，吉比字节）磁盘空间。若在编译容器内，先用 `exit` 退出。在主机的 `debian-builder` 目录打开 Bash。K1 改第一行为 `BOARD=k1`。

第一次用 `--setup` 安装工具，需要管理员权限。制作器会下载公开的 v1.0 原包并验签。使用本地下载时，按[离线说明](development_environment.md#离线前要准备什么)替换 `--setup`。

```bash
BOARD=k3
RELEASE=v1.0
./builder image "$BOARD" --release "$RELEASE" --demo --setup
```

制作器在核对文件和压缩系统包时，可能十几分钟没有新提示。安装时可在另一个终端运行打印的 `tail -f` 命令查看 `apt.log`。看到 `System image` 和成品路径后继续。

## 2. 检查并刷写系统包

在制作器目录中核对新文件。如果重新打开了终端，先运行 `BOARD=k3` 或 `BOARD=k1`，选择刚才制作的那一款。

```bash
(
    set -eu
    cd "out/${BOARD:?}"
    sha256sum -c acme-app.tar.gz.sha256
    grep '^acme-release' acme-app.packages.tsv
    grep '^base_system=' acme-app.integration.txt
)
```

第一行应显示 `acme-app.tar.gz: OK`，第二行应列出 `acme-release` 和 `1.1`。最后一行是原包名。请对照[这份模板的量产卡限制](../image.md#刷机)。任一检查失败就先停下。

先备份数据，再按[刷机说明](../image.md#刷机)将 **`out/k3/acme-app.tar.gz`** 写入系统盘。K1 选择 **`out/k1/acme-app.tar.gz`**。已有兼容固件时，只刷系统包。

## 3. 在板子上确认

登录刚刷好的板子，在板子上运行以下命令。

```bash
findmnt /
lsblk -o NAME,SIZE,MODEL,MOUNTPOINTS
dpkg-query -W -f='${Package} ${Version}\n' acme-release
acme-info
```

对照设备名和容量，确认根卷在刚写入的系统盘上。最后两行应如下。

```text
acme-release 1.1
Acme Box 1.1
```

接下来可以[升级到 1.2，再退回 1.1](../system_integration/self_hosted_software_source.md)。

## 在镜像中预装自己的应用

在[制作器目录](development_environment.md#到哪里取)运行下面的命令，把 `./my-app.deb` 改成你的安装包路径。`--deb` 把应用装进原版桌面镜像的副本。这条命令省略了 `--demo`，因此不会添加示例应用。

K1 将第一行改为 `BOARD=k1`。使用 v1.0.1 系统包时，按[发行说明](../release_notes/v1.0.1.md)核对板型，再将第二行改为 `RELEASE=v1.0.1`。只使用可信的 `riscv64` 或 `all` 包，安装脚本会以管理员身份运行。

```bash
BOARD=k3
RELEASE=v1.0
./builder image "${BOARD:?}" --release "${RELEASE:?}" --setup --deb ./my-app.deb \
    --output "out/$BOARD/my-system.tar.gz"
```

在 `out/$BOARD/` 下核对 `my-system.tar.gz.sha256` 和 `my-system.packages.tsv` 中的包名、版本。按第 2 步刷写 `my-system.tar.gz`，按第 3 步检查启动盘并运行自己的应用。

缺少依赖时可多次用 `--deb` 补齐。允许联网下载依赖时加 `--use-apt`，不能与 `--offline` 同用。多个产品共享软件时，改用[预装清单](package_lists.md)。

## 更换内核

**只想试驱动？** 可以[直接在板上装内核包](build_kernel.md#在板子上试装)。做出厂镜像时，用 `--kernel-dir` 指向编好的完整目录。`--cross` 和 `--jobs` 只用于编译，复用内核时都去掉。

在 Debian 13 主机的制作器目录预留约 40 GiB。把 `kernel_dir` 设为编译时 `--output` 指定的**完整目录**，里面应有 `BUILD-INPUTS.txt` 和 `SHA256SUMS`。

下面接着[试装驱动](build_kernel.md)的公开标签示例，选用 v1.0 系统包。K1 改第一行。若用 [v1.0.1 配套源码](build_kernel.md#用-v101-配套源码重做)，换成 `RELEASE=v1.0.1` 和那次编译的目录。

```bash
BOARD=k3
RELEASE=v1.0
kernel_dir="out/kernel-$BOARD-bsp-vcan"
grep -E '^(board|version|source_tag|source_commit|layer_name)=' "$kernel_dir/BUILD-INPUTS.txt" &&
./builder image "$BOARD" --release "$RELEASE" --kernel-dir "$kernel_dir" --keep-old-kernel \
    --output "out/$BOARD/kernel-system.tar.gz" --dry-run
```

从 GitHub 标签编译时，`source_tag` 和 `source_commit` 应与[本次选定的标签和提交](maintain_sources.md#2-核对镜像试启动)一致。原版 K3 开发源码的包版本以 `+spacemit21+dev1` 结尾，标签示例则含 `+bsp1`。

核对平台、版本和补丁层再制镜。首次运行用 `--setup` 安装工具。要预装应用时加 `--deb ./my-app.deb`。

```bash
./builder image "${BOARD:?}" --release "${RELEASE:?}" --kernel-dir "${kernel_dir:?}" --keep-old-kernel \
    --output "out/$BOARD/kernel-system.tar.gz" --setup && (
        set -eu
        cd "out/$BOARD"
        sha256sum -c kernel-system.tar.gz.sha256
        grep '^base_system=' kernel-system.integration.txt
        grep '^default_kernel=' kernel-system.integration.txt
    )
```

看到 `OK` 后，核对 `base_system` 是否为选定的原包，`default_kernel` 是否为本次内核。`--keep-old-kernel` 只能保留可以共存的不同名内核。同名包会原位替换，旧内核也未必适用于新板，请另备恢复介质。

核对自研板的分区、刷机加载器和[启动固件](firmware_customization.md)后，再将 `kernel-system.tar.gz` [写入系统盘](../image.md#刷机)。制作器会更新启动菜单和已有 `boot-reference.json` 中的 `kernel_release`。其中的 `board` 仍为参考板名。请在**板子上**确认实际内核和启动盘。自研板还要核对[设备树](board_adaptation.md#在板子上确认)，断电冷启动后再查一次。

```bash
uname -r
uname -v
findmnt /
dpkg-query -W "linux-image-$(uname -r)"
cat /etc/debian-builder-integration
if [ -r /proc/device-tree/model ]; then
    tr '\0' '\n' </proc/device-tree/model
fi
if [ -r /proc/device-tree/compatible ]; then
    tr '\0' '\n' </proc/device-tree/compatible
fi
```

将 `uname -r` 和 `default_kernel` 对照，再看 `uname -v` 中的版本是否和 `dpkg-query` 一致。若同一内核名下有多次构建，按[板上试装的检查方法](build_kernel.md#重启前核对启动文件)验证本次改动。

## 制作示例包

第 1 步已经生成示例包。只练习升级和回退时，在[制作器目录](development_environment.md#到哪里取)单独运行以下命令。

```bash
./builder example
```

打开 `out/acme-packages/`。里面有出厂用的 `acme-release_1.1_all.deb`、升级用的 `acme-release_1.2_all.deb` 和两者的校验清单 `SHA256SUMS`。复制这三个文件就能[在板上试装](../system_integration/self_hosted_software_source.md#先在一台板子上试装)。

## 下一版怎样沿用这次设置

在制作器目录复制一次示例，将应用和制镜脚本放在一起。首次使用先运行 `./builder setup image`。若 `../my-product` 已存在，沿用原副本或另选目录。

```bash
test ! -e ../my-product && cp -R examples/acme-release ../my-product
```

可先把 `../my-product/acme-info` 中的 `Acme Box` 改成产品名。检查 `../my-product/build-image.sh` 开头的设置。

| 设置 | 作用 |
| --- | --- |
| `board=k3` | 选择板型。K1 用户改成 `board=k1`。 |
| `release=v1.0.1` | 选择 Debian 原包。用 v1.0 练习时改成 `release=v1.0`。 |
| `version=1.1` | 选择要预装的应用版本。先保留 1.1。 |

如果原包已在默认下载目录，可以给脚本加 `--offline`。如果手动下载到了其他目录，在脚本的 `./builder image` 命令里写明 `--downloads` 路径。在 `debian-builder` 目录先预览。

```bash
../my-product/build-image.sh --dry-run
```

确认预览列出 `acme-release=1.1` 和正确板型后，运行 `../my-product/build-image.sh` 制镜。看到成品文件名和 `OK` 后，把 `version=1.1` 改成 `version=1.2`，再运行一次。制作器会保留两版镜像，请为第二份成品另留空间。

以 K3 和 v1.0 为例，在 `out/k3/my-box-k3-v1.0-1.2.packages.tsv` 中确认 `acme-release` 的版本是 `1.2`。刷写同名 `.tar.gz`，启动后运行 `acme-info`，应显示产品名和 `1.2`。

示例的 `build.sh` 会生成 1.1 和 1.2 两个安装包。换成自家应用时，把 `build-image.sh` 里的打包命令和 `--deb` 路径换成自己的。用 Git 管理 `my-product`。在 `debian-builder` 下运行 `git rev-parse HEAD`，随每版产品保存制作器提交号、原包、签名清单和安装包。

要给同一产品预装其他软件，把[可复用的清单](package_lists.md#3-核对成品留给下一版)放到 `../my-product/package-lists/`。脚本会读 `common.list` 和所选板型的清单。

## 在流水线中制镜

持续集成（Continuous Integration，CI）可以直接运行下面的 Bash 脚本。这里用示例应用验证构建、校验和归档，全程不需要接板。

**首次准备构建机。** 在专用的 Debian 13 主机或虚拟机上安装 Python 3，然后在制作器目录运行 `./builder setup image --yes`。它自动确认安装依赖，仍然禁止卸包。手动安装可省略 `--yes`。使用管理员账号或已有免交互 `sudo` 权限的账号。只使用可信输入，安装脚本会以管理员身份运行。发布密钥请放在单独的签名环境中。

**每次构建用新的工作目录。** 检出固定的制作器提交，选择 `BOARD=k3` 或 `BOARD=k1`。下面用已发布的 `v1.0` 练习。默认联网下载。要用缓存，把 `DOWNLOADS` 设为[这块板、这个版本的原包和签名文件](development_environment.md#离线前要准备什么)所在目录。缓存可设为只读。需要完全断网时，同时关闭构建机的网络。

```bash
set -euo pipefail
BOARD=${BOARD:-k3}
RELEASE=${RELEASE:-v1.0}
name="system-$BOARD-$RELEASE"
inputs=()
if [[ -n ${DOWNLOADS:-} ]]; then
    inputs=(--downloads "$DOWNLOADS" --offline)
fi
./builder image "$BOARD" --release "$RELEASE" --demo "${inputs[@]}" \
    --output "dist/$name.tar.gz"
cd dist
sha256sum -c "$name.tar.gz.sha256"
grep -Fx $'acme-release\t1.1' "$name.packages.tsv"
test -s "$name.integration.txt"
```

命令全部成功后才归档 `dist/` 里的[四个文件](#交付时保留什么)，并记录制作器提交号。预装自己的应用时，把 `--demo` 换成 `--deb ./my-app.deb`，同时修改 `grep` 核对的包名和版本。需要换内核时见[更换内核](#更换内核)。

失败时先保留控制台输出和 `build/integrate/run-*/*.log`。若有 `run.json`，可在**原工作目录**修正输入后[清理和重试](package_lists.md#构建失败后怎么办)。临时构建机已销毁时，从同一提交和原包重新构建。

## 交付时保留什么

- `.tar.gz.sha256` 用来复核新包。交付时为新包生成并签署自己的发布清单。
- `.packages.tsv` 列出包名和版本。
- `.integration.txt` 记录原包摘要、安装输入和默认内核。板上也有一份 `/etc/debian-builder-integration`。

## 排查与回退

### 准备工具和原包

- **x86-64 上装完工具仍提示 `binfmt_misc` 或 `riscv64` 仿真不可用。** 先在主机上运行 `packaging/integrate-image.sh --check`。若仍失败，在主机检查 `systemctl status systemd-binfmt.service` 和 `cat /proc/sys/fs/binfmt_misc/qemu-riscv64`。应显示 `enabled`，且 `flags` 含 `F`。容器内重装工具无法启用主机缺少的支持。也可以换用 Debian 13 `riscv64`。

- **检查镜像时报 `FEATURE_C12` 或 `orphan_file`。** 在制镜电脑上运行 `e2fsck -V`。1.46.5 读不了这项文件系统特性。请在 Debian 13 上用 1.47 或更新版本复查，保留原包。

- **下载或签名检查失败。** 查看报错中的文件名，确认版本和平台。用空的 `--downloads` 目录重新取包，保留原件排查。

### 安装软件和生成镜像

- **提示 `Choose another --output`。** 制作器保留了旧文件。给 `--output` 换个文件名。使用上面的脚本时，改 `name=` 那一行，例如在名字末尾加 `-retry1`。

- **中途失败，磁盘空间还没释放。** 用 `./builder clean` 找到任务。修好输入后可直接用报错中的 `./builder retry` 命令，见[清理和重试](package_lists.md#构建失败后怎么办)。

- **缺少依赖。** 先读本次工作目录的 `apt.log`。继续离线时，用 `--deb` 或[清单](package_lists.md)补齐所有依赖。允许联网时，在原命令中保留 `--downloads "$HOME/downloads"`，把 `--offline` 换成 `--use-apt` 再运行。

- **根卷空间不足。** 确认实际目标分区放得下后再使用 `--grow-rootfs 2G`。宿主空间不足时用 `--work` 指向更大的目录。

- **菜单格式不匹配。** 使用未改动的原始系统包。完整的 `update-grub` 菜单可在板上[安装内核并验证](build_kernel.md)。

### 刷机后检查

- **启动失败。** 若菜单中仍有旧内核，先选它启动。否则用已验证的系统包恢复。连引导菜单都看不到时，先按串口日志定位启动阶段，再考虑恢复固件。

- **刷完看不到新应用。** [核对根卷所在的盘](../image.md#刷机)，尤其是同时连接了多块盘时。再看 `/etc/debian-builder-integration` 里的原包名和安装记录。

交付后通过[自建软件源](../system_integration/self_hosted_software_source.md)维护软件包，另按[固件更新指南](firmware_updates.md)管理固件。
