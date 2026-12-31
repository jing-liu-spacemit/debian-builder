---
sidebar_position: 1
---

# 取得制作器

K3 和 K1 共用 `debian-builder`。在 Debian 13 主机上操作。已取得对应版本时，可以直接返回正在做的练习。

## 到哪里取

从 GitHub 获取 [debian-builder v1.0.1](https://github.com/jing-liu-spacemit/debian-builder/tree/v1.0.1)。在 Debian 13 上打开 Bash，首次使用时安装以下工具。

```bash
sudo apt-get --error-on=any update
sudo apt-get install ca-certificates curl git gpgv python3
```

克隆本版制作器并检查版本。已克隆相同版本时，跳过第一行。

```bash
git clone --branch v1.0.1 https://github.com/jing-liu-spacemit/debian-builder.git "$HOME/debian-builder"
cd "$HOME/debian-builder" && ./builder --version
```

应显示 `Debian v1.0.1`。这是制作器的版本，示例命令中的 `--release v1.0` 选择已发布的桌面系统包。首次运行带 `--setup` 的命令会安装工具。

现在可以[开始定制](./index.md#系统定制)。普通联网构建会自动取件。只有需要配套源码、离线构建或其他架构的编译环境时才用到下文。

## 按需取得源码

**用 [GitHub 标签编译内核](build_kernel.md)、只改应用或导入根文件系统，可以跳过本节。** 按需选择 v1.0.1 对应的源码，在制作器目录中执行命令。启动固件源码的提供范围以供应商对该板型的交付说明为准。

| 需要什么 | 运行命令，核对成功后打开说明 |
| --- | --- |
| K3 内核、驱动或设备树 | `./builder sources kernel-k3` <br/> `~/debian-dev/kernel-k3/README_CN.md` |
| K3 启动固件或小核程序 | `./builder sources firmware-k3` <br/> `~/debian-dev/firmware-k3/README_CN.md` |
| K1 启动固件或小核程序 | `./builder sources firmware-k1` <br/> `~/debian-dev/firmware-k1/README_CN.md` |

**K3 内核**　上表第一条命令会把开发归档放进编译缓存。只想读驱动时，按源码目录里的说明解开 `.dsc` 即可。

**已拿到一整套签名源码文件？** 将文件放到上表对应的目录，命令末尾加 `--offline`。例如，核对 K3 内核源码用下面这条命令。

```bash
./builder sources kernel-k3 --offline
```

看到 `Verified kernel-k3` 后再继续。在别处保存时加 `--output 目录`，指向含 `SHA256SUMS` 的那一层。若下载中断，重新执行原命令。缺签名或摘要不一致时，先核对版本和来源。

### K1 的 v1.0.1 配套内核源码

联网编译时，制作器会自动下载并核对配套归档。K1 没有 `./builder sources kernel-k1` 这条命令。用 GitHub 公开标签编译也无需这份归档。

**离线编译**　在联网电脑上按制作器的 `packaging/linux/k1/sources.json` 中 `orig_tarball.url` 下载 `linux-spacemit_6.6.63.orig.tar.gz`，或向供应商索取同一文件。把它复制到编译机的 `~/downloads/`，在制作器仓库运行下面的命令。

```bash
(
    set -eu
    src="$HOME/downloads/linux-spacemit_6.6.63.orig.tar.gz"
    cache="${PACKAGING_SOURCE_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/debian-packaging-sources}/orig"
    digest=$(python3 -c 'import json; print(json.load(open("packaging/linux/k1/sources.json"))["orig_tarball"]["sha256"])')
    echo "$digest  $src" | sha256sum -c -
    mkdir -p "$cache"
    cp -n -- "$src" "$cache/"
    echo "$digest  $cache/${src##*/}" | sha256sum -c -
)
```

两次都显示 `OK` 后，[用配套源码编译](build_kernel.md#用-v101-配套源码重做)。默认目录是 `~/.cache/debian-packaging-sources/orig/`。第二次核对失败时，先检查缓存里同名的旧文件。此命令不会覆盖它。

### 离线前要准备什么

先在联网时装好对应的工具。`--offline` 的作用取决于你运行的命令。

| 命令 | 本机需要的文件 |
| --- | --- |
| `sources` | 把 `SHA256SUMS`、`SHA256SUMS.sig` 和清单列出的全部文件放在一起，保留原有子目录。只有 `kernel-k3` 会在校验后缓存内核源码。 |
| `kernel` | 内核源码和下方的打包文件。源码可用配套归档、已缓存的公开标签，或用 `--from-git` 指向含完整源码和标签的本地仓库。 |
| `image` | 本板同一版本的 [GNOME 系统包、两份清单和两个签名](../image.md#校验下载)，以及应用和所有依赖。已有内核包时传 [`--kernel-dir`](integrate_image.md#更换内核)。 |
| `firmware` | 同一平台、同一版本的[固件包、两份清单和两个签名](../image.md#校验下载)。如需源码，先用 `sources` 校验本板的固件源码。只解包可加 `--reference-only`。 |
| `build-firmware` | 配套的本地源码，或上次编译已缓存的公开标签。先装好对应组件的编译依赖。 |

**离线制镜**时，先联网运行 `./builder setup image`。按版本和平台分目录存放上表的文件。假设本次文件都在 `~/downloads`，把制镜命令中的 `--setup` 换成 `--downloads "$HOME/downloads" --offline`。制作器自带验签公钥，源码缓存另存。

**离线编译内核**还需要 Debian 打包文件和 stubble 源码。联网构建时会自动下载并核对摘要。要提前备好这两份文件，在制作器根目录执行下列命令。K1 把 `k3` 换成 `k1`。

```bash
python3 -B packaging/lib/kernel_packaging.py k3
python3 -B packaging/lib/kernel_packaging.py k3 --offline
```

第二条只检查缓存。换机器时，把源码缓存中的 `packaging/` 一并复制过去。缓存根目录默认为 `~/.cache/debian-packaging-sources/`，可以用 `PACKAGING_SOURCE_CACHE` 指定。

内核编译的每个步骤都要加 `--offline`，包括预览和准备源码。有 `--setup` 时用 `--offline` 替换它。

预览不会取回缺失的文件，也不验证下载缓存是否完整。`--offline` 不会隔离第三方软件的安装脚本。要求完全断网时，请在隔离的环境中构建。

## 什么时候需要编译环境

在 x86-64 主机上用 `--cross` 编译内核和固件，可先用 `./builder setup kernel-cross` 安装内核编译工具。K1 的 U-Boot 还需[准备目标库](firmware_customization.md#3-编译一次参考版本)。在 `riscv64` 上原生编译时省略 `--cross`。需要内核开发头文件或 `--full` 时使用原生编译。

### 在 x86 电脑上操作

用 `--cross` 编译内核或启动固件时可以跳过本节。需要在 x86-64 电脑上运行 `riscv64` 程序时，可用下面的仿真容器。先在 Debian 13 主机安装 `docker.io`、`docker-cli`、`qemu-user` 和 `qemu-user-binfmt`。第一条命令应输出 `riscv64`。若出现 `exec format error`，检查 `/proc/sys/fs/binfmt_misc/qemu-riscv64` 是否已启用，`flags` 应含 `F`。

```bash
sudo docker run --rm --platform linux/riscv64 debian:13-slim dpkg --print-architecture
```

```bash
sudo docker build --platform linux/riscv64 -t debian-builder-env -f packaging/Dockerfile packaging
mkdir -p ../debian-data build out
sudo docker run --rm -it --platform linux/riscv64 \
    --mount "type=bind,source=$PWD,target=/work" --workdir /work \
    --mount "type=bind,source=$(realpath ../debian-data),target=/data" \
    --env HOME=/data --env GIT_CONFIG_COUNT=1 \
    --env GIT_CONFIG_KEY_0=safe.directory --env GIT_CONFIG_VALUE_0=/work \
    debian-builder-env bash
```

**退出容器前，把自己的文件保存在以下目录里。** `--rm` 会在退出时删除容器内其他位置的文件。只挂载可信目录。

主机上的路径从制作器目录算起。

- **成品、工作目录和日志**　容器里的 `/work/out/` 和 `/work/build/` 对应主机上当前目录下的 `out/` 和 `build/`。
- **自己的驱动配置和补丁**　容器里的 `$HOME/my-kernel/` 对应主机上的 `../debian-data/my-kernel/`。
- **内核和固件源码**　容器里的 `$HOME/debian-dev/` 对应主机上的 `../debian-data/debian-dev/`。

容器中已是管理员。仿真编译耗时较长，内存紧张时可给编译脚本加 `--jobs 2`。要做系统镜像，先执行 `exit`，在主机的制作器目录运行制镜命令。

### 使用云实例

在 [SpacemiT Studio](https://www.spacemit.com/community/spacemit-studio) 用同一提交的 `packaging/Dockerfile` 创建编译镜像，登记含该提交的代码仓库。申请 `riscv64` 实例，在代码目录核对 `git rev-parse HEAD`。若手工执行 `dpkg-buildpackage` 时本地 `rsync` 卡住，可先在制作器根目录执行 `export PATH="$PWD/packaging/lib/rsync-fallback:$PATH"`。`build-kernel.sh` 已包含这项处理。实例释放前导出所有产物和构建记录。

## 需要核对制作器版本时

在制作器目录运行前两行，依次得到制作器提交号、K3 和 K1 的内核打包目录标识。保存这三个值，便于以后复现构建。要看两个内核包的基础版本，再运行下面的循环，需要 `dpkg-dev`。

```bash
git rev-parse HEAD
git rev-parse HEAD:packaging/linux/k3 HEAD:packaging/linux/k1
for soc in k3 k1; do
    dpkg-parsechangelog -l"packaging/linux/$soc/debian/changelog" -S Version
done
```

以上是打包目录中的基础版本，K3 为 `6.18.3-1+spacemit21+dev1`，K1 为 `6.6.63-1+spacemit17`。从公开标签编译时，包版本会追加 `+bsp1` 和自己的配置后缀。最终版本、提交和标签请查输出目录中的 `BUILD-INPUTS.txt`。
