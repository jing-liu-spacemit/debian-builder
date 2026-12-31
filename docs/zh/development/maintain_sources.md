---
sidebar_position: 4
---

# 用 GitHub 上的内核制作 Debian 镜像

用[本指南配套的制作器](development_environment.md#到哪里取)和 GitHub 上的 Linux 发布标签，制作 Debian 13 桌面镜像。制作器自动下载公开的 v1.0 系统包，核对签名并装入新内核。**无需 v1.0.1 源码包，已有兼容的启动固件可以保留。**

已有内核包时可[直接装进系统包](integrate_image.md#更换内核)。只需内核包时，先选择平台，再跳到[单独编译内核](#单独编译内核)。

## 选择平台

在联网的 Debian 13 x86-64 电脑上进入 `debian-builder`，打开 Bash。K1 改第一行为 `BOARD=k1`。在同一终端完成后续步骤。在 `riscv64` 上编译时去掉 `--cross`。

```bash
BOARD=k3
case "$BOARD" in
    k3) TAG=k3-br-v1.0.11 ;;
    k1) TAG=k1-bl-v2.2.11-release ;;
esac
```

## 1. 生成系统刷机包

预留约 80 GiB（Gibibyte，吉比字节）磁盘空间和 12 GiB 内存。首次用 `--setup` 安装工具，需要管理员权限。自研板先[核对硬件差异](./index.md#我的板子和参考板不一样)，此处沿用参考板的分区和刷机配置。

```bash
./builder image "${BOARD:?}" --bsp-tag "${TAG:?}" --release v1.0 \
    --cross --jobs 2 --keep-old-kernel --setup \
    --output "out/$BOARD/from-tag.tar.gz"
```

把 `--setup` 换成 `--dry-run` 可先看标签、提交和路径，预览不下载。成功时末尾显示 `System image` 和成品路径。若失败，按[错误提示重试](#失败后怎样继续)。

## 2. 核对镜像，试启动

`--bsp-tag` 选择板级支持包（Board Support Package，BSP）中的 Linux 源码，`--release` 选择 Debian 桌面系统。两个版本号分别维护。

| 参考板 | 公开的 Linux 源码 | 标签对应的提交 |
| --- | --- | --- |
| K3 Pico-ITX | [linux-6.18 的 k3-br-v1.0.11](https://github.com/spacemit-com/linux-6.18/tree/k3-br-v1.0.11) | [`010bb57f2d13`](https://github.com/spacemit-com/linux-6.18/commit/010bb57f2d13304633364d4e99418d64ac502743) |
| K1 MUSE Pi Pro | [linux-6.6 的 k1-bl-v2.2.11-release](https://github.com/spacemit-com/linux-6.6/tree/k1-bl-v2.2.11-release) | [`31c449aeaad8`](https://github.com/spacemit-com/linux-6.6/commit/31c449aeaad8c7759bc983ca0e26946e5b6746dc) |

在制作器目录运行。

```bash
(
    set -eu
    cd "out/${BOARD:?}"
    sha256sum -c from-tag.tar.gz.sha256
    grep -E '^(source_tag|source_commit|version)=' from-tag.kernel/BUILD-INPUTS.txt
    grep '^default_kernel=' from-tag.integration.txt
)
```

确认摘要显示 `OK`，`source_commit` 开头与表中一致，包版本包含 `+bsp1`。记下 `default_kernel`，它是这份镜像默认启动的内核。

先备份数据，再按[刷机说明](../image.md#刷机)将 **`out/k3/from-tag.tar.gz`** 或 **`out/k1/from-tag.tar.gz`** 写入系统盘。已有兼容固件时，只刷系统包。启动后，在板上运行以下命令。

```bash
findmnt /
uname -r
dpkg-query -W -f='${Package} ${Version}\n' "linux-image-$(uname -r)"
```

确认 `/` 挂载在刚刷写的系统盘上，`uname -r` 与 `default_kernel` 一致，包版本与构建记录相符。如果启动失败，先从菜单选择旧内核。`--keep-old-kernel` 只能保留可以和新版共存的内核。没有可用的旧内核时，恢复系统备份。

## 单独编译内核

已完成第 1 步的读者可以直接使用 `out/$BOARD/from-tag.kernel`，无需再编译。若只要标签默认配置的内核包，先[选择平台](#选择平台)，留出约 35 GiB，在制作器目录运行以下命令。

```bash
kernel_dir="out/kernel-${BOARD:?}-bsp"
./builder kernel "$BOARD" --bsp-tag "${TAG:?}" --cross --jobs 2 --setup \
    --output "$kernel_dir" && (
        set -eu
        cd "$kernel_dir"
        ./kernel-on-board "$BOARD" verify
        grep -E '^(version|source_tag|source_commit)=' BUILD-INPUTS.txt
    )
```

确认标签和提交与[上表](#2-核对镜像试启动)一致。
请保留完整目录以便[制镜](integrate_image.md#更换内核)。
只想试加驱动，按[虚拟驱动练习](build_kernel.md)加入 `examples/vcan`，结果放到另一个目录。

## 已有自己的内核仓库

**只想改配置或加补丁，沿用 `--layer` 即可。** 已经在自己的 Git 分支里改过驱动时，可以让制作器读取那个提交。先[选择平台](#选择平台)。

<details>
<summary>我还没有本地仓库，想从同一标签开始改</summary>

```bash
case "${BOARD:?}" in
    k3) repo=https://github.com/spacemit-com/linux-6.18 ;;
    k1) repo=https://github.com/spacemit-com/linux-6.6 ;;
esac
git clone --depth 1 --branch "${TAG:?}" "$repo" "$HOME/linux-$BOARD" &&
    git -C "$HOME/linux-$BOARD" switch -c my-board
```

在这个新仓库里修改驱动并提交，再回到制作器目录。不要把制作器里的 `debian/` 复制进去。

</details>

把 `src` 改为自己的仓库位置。制作器会检查原标签、提交和两者的关系。未提交的改动不会进入内核包。

```bash
src="$HOME/linux-${BOARD:?}"
rev=$(git -C "$src" rev-parse --verify 'HEAD^{commit}') &&
    ./builder kernel "$BOARD" --bsp-tag "${TAG:?}" --from-git "$src" \
        --commit "$rev" --dry-run
```

确认 `Source` 是自己的提交。把 `--dry-run` 换成 `--cross --setup --jobs 2 --output "out/kernel-$BOARD-local"` 后编译。[制镜](integrate_image.md#更换内核)时把 `--kernel-dir` 指向这个完整目录。若改动已提交到分支，不要再通过 `--layer` 叠加同一份补丁。

**准备升级前**，先对比[两个完整包版本](kernel_reference.md#加自己的内核补丁)。用自己的提交构建时，版本中的 `+git…` 排在产品后缀之前。换了提交，只把 `+acme1` 改成 `+acme2` 并不能保证版本更高。

## 失败后怎样继续

先看最后一条错误。留在原来的制作器目录，修复问题后再重试。

- **不认识 `--bsp-tag`。** 用 `./builder image --help` 检查选项，用 `git rev-parse HEAD` 对照[配套制作器](development_environment.md#到哪里取)的提交号。
- **下载失败，没有任务目录。** 检查网络、证书、平台和标签，重跑第 1 步。不要跳过签名或提交号检查。
- **提示 `./builder retry`。** 复制报错中的整条命令。要先看将使用的参数和清理范围，在末尾加 `--dry-run`。找不到命令时，运行 `./builder clean` 列出任务，按[清理和重试](package_lists.md#构建失败后怎么办)处理。
- **内核已经编好，只有制镜失败。** 制镜任务的 `retry` 会复用内核。若刚才重试的只是内核编译，完成后运行下面的命令继续制镜，无需再次编译。

```bash
./builder image "${BOARD:?}" --release v1.0 --kernel-dir "out/$BOARD/from-tag.kernel" \
    --keep-old-kernel --setup --output "out/$BOARD/from-tag.tar.gz"
```

## 下次升级时保留什么

- **上游源码**　保留原标签和对应的 Git 仓库。`BUILD-INPUTS.txt` 中的 `source_tag_commit` 是标签指向的提交，`source_commit` 是这次实际编译的提交。
- **自己的改动**　把[驱动补丁和内核配置](kernel_reference.md)或[自研板的设备树](board_adaptation.md#换成你的硬件)放在产品仓库里，用 `--layer` 传入。打包补丁放在该目录的 `linux/k3/debian/` 或 `linux/k1/debian/`，不用把打包脚本提交到 Linux 仓库。
- **可恢复的版本**　保留制作器提交、内核目录中的 `BUILD-INPUTS.txt`、系统包及旁边的清单和摘要。

换标签时，先看新版制作器的 `packaging/patch-layer/bsp/linux/k3/source.json`，K1 请将路径里的 `k3` 换成 `k1`。核对仓库、标签和提交，再看上游已接收的补丁。例如上表的 K3 标签已经包含两项网卡修复，制作器核对后会跳过这两份补丁。保留板上专用改动，逐项验证启动、外设、升级和恢复。

若还要修改启动固件，请单独选择 [U-Boot 或 OpenSBI 的标签](firmware_from_tag.md)。K3 的固件和 Linux 使用不同的标签。
