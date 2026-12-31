---
sidebar_position: 8
---

# 定制启动固件

自研板需要先准备本板的串口、数据备份、可用的恢复工具和已验证的固件。**不要把参考板固件直接刷入未经验证的新板。**

先查目标盘的供电、接线和启动顺序。如果已看到 Linux 日志，先查[根卷和存储驱动](build_kernel.md#常见问题)。

## 串口停在哪里

下面按参考板开机顺序排列。对照串口日志，找出最后成功的一步。先排除硬件问题，再决定是否改对应组件。

1. **没输出或卡在内存训练。** 查供电、复位、启动模式、串口和时钟。再查 U-Boot 的 SPL（Secondary Program Loader，第二阶段程序加载器）和内存参数。对应文件是 `FSBL.bin`（First Stage Boot Loader，第一级启动程序）。
2. **内存已就绪，进入下一阶段时卡住。** 对照 OpenSBI（Open Source Supervisor Binary Interface，开源监管态二进制接口实现）日志，查平台初始化、处理器核启动、中断、保留内存和传递的设备树。对应文件是 `fw_dynamic.itb`。
3. **固件看不到目标盘，或上报的板型错误。** 查 EDK2（EFI Development Kit II，第二代可扩展固件接口开发套件）的存储驱动、启动顺序和板型识别。对应文件是 `edk2.itb`。
4. **到了 GRUB（GRand Unified Bootloader，启动加载器）菜单，选中系统却加载失败。** 核对启动项里的内核、初始内存文件系统和目标盘。见[系统包的启动文件](build_kernel.md#重启前核对启动文件)。

**只有刷机时看不到盘**，查 `factory/FSBL.bin`、临时加载器 `u-boot.itb` 和 `fastboot.yaml`。参考分区表里名叫 `uboot` 的分区装的是 **`edk2.itb`**。改这个文件不会更新刷机用的临时加载器。

只改 U-Boot 或 OpenSBI 时，按[公开标签编译并组包](firmware_from_tag.md)。

要沿用 v1.0.1 的修复、改 EDK2 或编译小核程序，请用本板配套源码。已有源码资料时直接从[第 2 步](#2-取出配套源码)开始，制作器会同时准备参考包。

## 1. 从固件包查源码版本

在 Debian 13 主机的[制作器目录](development_environment.md#到哪里取)打开 Bash，K1 改为 `BOARD=k1`。`--reference-only` 会下载并核对 v1.0.1 固件包和签名清单，无需源码。首次用 `--setup` 安装工具。

```bash
BOARD=k3
FW_WORK="$PWD/out/reference-$BOARD"
./builder firmware "$BOARD" --reference-only --setup --output "$FW_WORK" &&
    jq '.partitions[] | [.name, .offset, .size, .image]' "$FW_WORK/reference/partition_nor.json"
```

你会看到三份源码的原始提交，以及每个分区的名字、偏移、大小和文件。`$FW_WORK/reference` 下是解开的原包。保留它，接下来可以[离线练习组包](firmware_packaging.md)。这里不会写板。

### 离线解包

先在联网时运行一次 `./builder setup firmware`，把[离线所需的文件](development_environment.md#离线前要准备什么)按版本和平台分开放好。例如，将当前要用的 K3 文件放在 `~/downloads/k3`。公钥随制作器提供。

本页任一 `./builder firmware` 命令都可以把 `--setup` 换成 `--downloads "$HOME/downloads/$BOARD" --offline`。保留原命令的版本选项。要从公开标签编译，还要准备对应源码和工具。

<details>
<summary>只有固件包，没有制作器时怎么查？</summary>

安装 `jq` 和 `python3`，把[校验通过的 Firmware 包和发布清单](../image.md)放在 `~/downloads`。先看板型和文件名，再解到新目录。

```bash
DOWNLOADS="$HOME/downloads"
manifest="$DOWNLOADS/release-manifest.json"
BOARD=$(jq -er '.board | select(. == "k3" or . == "k1")' "$manifest")
name=$(jq -er '.files[] | select(.role == "Firmware") | .name' "$manifest")
FW_ARCHIVE="$DOWNLOADS/$name"
echo "$BOARD"
ls -lh "$FW_ARCHIVE"
```

Acme 是虚构的示例厂商。在 `~/acme` 下为每次解包新建一个目录。

```bash
mkdir -p "$HOME/acme"
FW_WORK=$(mktemp -d "$HOME/acme/firmware-${BOARD:?}.XXXXXXXX")
(
    set -eu
    case "$BOARD" in k3|k1) ;; *) exit 1 ;; esac
    echo "${FW_WORK:?}"
    mkdir "$FW_WORK/reference"
    tar --no-same-owner -xzf "${FW_ARCHIVE:?Set FW_ARCHIVE}" -C "$FW_WORK/reference"
    cd "$FW_WORK/reference"
    sha256sum --quiet -c SHA256SUMS
    md5sum --quiet -c md5sums.txt
    test "$(jq -er '.scope' firmware-bundle.json)" = "${BOARD}_nor_firmware_flash_bundle"
    jq '.source_lock | {uboot, opensbi, edk2, edk2_platform}' source-manifest.json
    jq '.package_commit' build-receipts/edk2_receipt.json
    jq '.partitions[] | [.name, .offset, .size, .image]' partition_nor.json
)
```

记下输出的工作目录。以签名清单为准确认发行版本，`firmware-bundle.json` 的 `version` 可能仍是固件制作时的旧标签。

</details>

## 2. 取出配套源码

先向板卡供应商确认硬件修订、内存型号、启动介质、闪存类型和容量。索取本板的源码、初始化参数、分区表、刷机配方、控制器固件、恢复方法和再分发说明。

配套源码已含该版修复，请勿再次应用公开标签的 `source.patch`。只想读代码时，验签后按资料里的 `README_CN.md` 克隆所需的 `.bundle`，无需下载固件包。

**只编小核程序？** 先[核对本板源码资料](development_environment.md#按需取得源码)，然后打开 `~/debian-dev/firmware-k3/README_CN.md` 或 `~/debian-dev/firmware-k1/README_CN.md` 的第 4 步。两板都不必下载参考固件包。K3 编译还需要配套制作器。只有在 K3 预览小核固件组包时，才要回到本页[取出参考包](#1-从固件包查源码版本)。

**先选一个组件。** 下面用 EDK2 演示怎样改启动盘识别。`FW_COMPONENT` 决定制作器从资料包里取出哪个仓库。

- 启动菜单、固件里的存储驱动　选 `edk2`，取 `edk2-spacemit.bundle`。
- 平台初始化和处理器启动　选 `opensbi`，取 `opensbi.bundle`。
- 内存初始化或临时刷机加载器　选 `u-boot`，取 `u-boot.bundle`。
- 编译三个组件　选 `all`。

在编译机上[取得并验签本板的配套源码](development_environment.md#按需取得源码)。K3 的文件如下。

```text
debian-dev/firmware-k3/
├── SHA256SUMS
├── SHA256SUMS.sig
├── README_CN.md
├── README.md
├── sources.json
├── build-esos.sh
└── sources/k3/firmware/
    ├── commits.json
    ├── edk2-spacemit.bundle
    ├── edk2-spacemit.copyright
    ├── opensbi.bundle
    ├── u-boot.bundle
    ├── esos.bundle
    ├── esos.copyright
    └── esos-lite.bundle
```

K1 的目录是 `firmware-k1/sources/k1/firmware/`，没有 `esos-lite.bundle` 和 `esos.copyright`。保留完整资料，制作器需要 `commits.json` 核对版本和打包规则，并自动使用对应的版权说明。**缺少配套源码时**，保留已验证的启动固件，先[制作系统镜像](integrate_image.md)。

回到 `debian-builder` 目录，K1 改为 `BOARD=k1`。第 1 步已装工具时可去掉 `--setup`。用本地固件包时，[指定下载目录](#离线解包)。 **源码目录 `FW_WORK` 的完整路径不要含空格或冒号。** 固件的编译脚本会拆开这样的路径。

```bash
BOARD=k3
FW_COMPONENT=edk2
FW_KIT="$HOME/debian-dev/firmware-$BOARD"
FW_WORK="$PWD/out/firmware-$BOARD"
./builder firmware "$BOARD" --component "$FW_COMPONENT" --setup \
    --kit "$FW_KIT" --output "$FW_WORK"
```

看到 `Firmware workspace` 后，说明已核对参考固件和开发资料的签名与摘要。换版本或组件时，用新工作目录保留原来的修改。

**哪些文件需要我维护？** 以 K3 的 EDK2 为例。

- **改板级代码**，在 `$FW_WORK/edk2-spacemit/` 建分支并提交。改其他组件时，换成 `$FW_WORK/u-boot/` 或 `$FW_WORK/opensbi/`。
- **改依赖、包版本或编译步骤**，在制作器里建分支并提交 `packaging/edk2-spacemit/k3/debian/` 下的改动。其他组件也按 `packaging/仓库名/平台/debian/` 查找。
- **查看成品**，编译后到 `$FW_WORK/build/edk2-spacemit/`。原固件保留在 `$FW_WORK/reference/`，方便对照。

<details>
<summary>怎样核对来源，或使用供应商自己的仓库？</summary>

参考包里 `source-manifest.json` 的 `source_lock.uboot` 和 `source_lock.opensbi` 是前两个打包仓库的原始提交。EDK2 要看 `build-receipts/edk2_receipt.json` 的 `package_commit`。`edk2` 和 `edk2_platform` 分别是核心与平台源码，指向不同的仓库。

`original` 是编译参考固件时用的提交，`checked out` 是你从源码包解出的提交。验签后的 `commits.json` 记录两者的对应关系。第一次运行 `./builder firmware` 时，制作器会将每个所选组件的规则与 `packaging_tree` 比对。若不匹配，请换回同版制作器再准备目录。`$FW_WORK/firmware-sources.json` 保存这次选择和制作器提交，保留原件。

供应商另行提供仓库时，按其说明验签，确认版本对照、打包规则、许可和恢复方法。要沿用本页命令，请从制作器刚解出的提交新建分支，把供应商的板级修改应用到对应仓库并提交。

**有旧工作目录？** 旧版源码根目录有 `debian/`，工作目录没有 `firmware-sources.json`。仍按原方式在源码内编译和取用成品。要切换到新版，另建工作目录，分别迁移板级代码和打包修改。

</details>

## 3. 编译一次参考版本

先用原始源码编译一次，再改自己的板子。沿用第 2 步的终端，核对源码目录、提交和版本。预览可以在普通电脑上做。

**给自研 K3 板编译 EDK2 或全部组件时**，先在当前终端[关闭控制器更新](#自研-k3-板先关闭控制器更新)。Pico-ITX 的参考配置默认开启这项功能。

```bash
./builder build-firmware "${BOARD:?}" --workspace "${FW_WORK:?}" \
    --component "${FW_COMPONENT:?}" --dry-run
```

只取了一个组件，就只会看到它的版本。下表用 v1.0.1 的参考配置举例。若数值不同，先核对本次交付的版本表和你的环境变量。

| 组件 | K3 | K1 |
| --- | --- | --- |
| `edk2` | 58 | 25 |
| `opensbi` | 18 | 8 |
| `u-boot` | SPL 16，启动信息 65541 | SPL 5 |

**刷机工具识别不到启动闪存？** 先停止刷写。工具使用包内的 `u-boot.itb` 识别闪存，请核对它是否支持本板的闪存型号。

**新板还不能启动，也能在电脑上编译。** 在 Debian 13 x86-64 电脑上直接用下面的命令。在 `riscv64` 板子或云实例上去掉 `--cross`。用普通用户运行，第一次保留 `--setup`，按提示确认安装编译工具和组件依赖。**给自己的板子改 EDK2** 时先看[第 4 步](#4-改成自己的板子)，设置控制器和证书选项。

<details>
<summary>只在 x86-64 电脑上编译 K1 的 U-Boot 时多做这一步</summary>

K1 的 U-Boot 包还需要 `riscv64` 的开发库。选择 `u-boot` 或 `all` 时，在**专用的 Debian 13 x86-64 虚拟机或容器**里运行以下命令。这会改变该环境能安装的软件包架构。制作器会检查设置，缺少时会停在安装依赖之前。

```bash
sudo dpkg --add-architecture riscv64
dpkg --print-foreign-architectures
```

看到 `riscv64` 后，在同一环境中继续。下面的 `--setup` 会更新软件包索引。若提示找不到 `libssl-dev:riscv64`，检查 Debian 镜像站是否提供这个架构，软件源配置是否只允许 `amd64`。详见 [Debian 多架构说明](https://wiki.debian.org/Multiarch/HOWTO)。

已经准备好依赖、需要离线编译时，在下一条命令里把 `--setup` 换成 `--offline`。

</details>

```bash
./builder build-firmware "${BOARD:?}" --workspace "${FW_WORK:?}" \
    --component "${FW_COMPONENT:?}" --cross --setup --jobs 2
```

进入编译阶段后，可以在另一个终端运行屏幕上的 `tail -f` 命令看进度。按 Ctrl+C 停止查看，编译仍会继续。看到对应组件的 `Built` 行后，记下文件路径和摘要。**只想试编译，到这里就完成了。** 要把文件放回参考包，直接去[换入新文件](firmware_packaging.md#换入新文件)。

只编 `edk2` 或 `opensbi` 时，分别找 `Built edk2` 或 `Built opensbi`。编 `u-boot` 时，需要同时看到 `Built spl` 和 `Built loader`。

制作器在临时副本中合并源码和打包规则，编译结束后自动清理副本。`$FW_WORK/build/` 下每个组件的 `BUILD-INPUTS.json` 记录本次源码提交、打包规则、版本和成品摘要。源码目录里不会写入 `debian/` 或编译产物。

**编译失败怎么办？** 在 `$FW_WORK/build/` 下找到这次的 `build-*.log`，先看第一处错误。补齐依赖或提交修正后，重跑上面的编译命令。内存不够时用 `--jobs 1`。若 `all` 中途停止，可用 `--component` 分别编译失败和还没执行的组件。已完成的组件无需重编。重编前，制作器将该组件的旧成品移到 `build/previous-*/`，组包时不会拿旧文件顶替。

<details>
<summary>仅旧版工作目录。断电后重编 U-Boot，提示 `.scmversion` 已存在</summary>

U-Boot 在编译期间放置这个文件。**先确认没有其他编译在用同一份源码。** 下面第一条命令应显示一个以 `-g` 开头的短版本号，第二条应显示相同的值。文件来源不清、值不一致或仍有编译在运行时，请保留原目录，另取一份源码。

```bash
cat "${FW_WORK:?}/u-boot/.scmversion"
git -C "$FW_WORK/u-boot" log -1 --format='-g%h' --abbrev=10
```

确认是上次中断留下的文件后，把它移到源码目录外保存，再预览。在制作器目录执行。

```bash
(
    set -eu
    src="${FW_WORK:?}/u-boot"
    test -f "$src/.scmversion"
    test ! -L "$src/.scmversion"
    test "$(cat "$src/.scmversion")" = "$(git -C "$src" log -1 --format='-g%h' --abbrev=10)"
    saved=$(mktemp -d "$FW_WORK/previous-build.XXXXXXXX")
    mv "$src/.scmversion" "$saved/"
    echo "$saved"
    ./builder build-firmware "${BOARD:?}" --workspace "$FW_WORK" \
        --component u-boot --dry-run
)
```

核对预览的版本后，重跑上面的编译命令，选 `FW_COMPONENT=u-boot`。`./builder clean` 只清理制镜和内核任务的临时文件。

</details>

<details>
<summary>如何手工编译和维护版本？</summary>

**以下手工命令只用于 Debian 13 `riscv64` 主机。** 在 `amd64` 电脑上请用上面的 `./builder build-firmware` 和 `--cross --setup`，以安装目标架构依赖并交叉编译。

用制作器编译时可以跳过。回到**制作器根目录**，沿用第 2 步的工作目录，安装 `jq`，将 `FW_COMPONENT` 设为单个组件。以下命令只使用已提交的文件。

**先设置版本，再编译。** 制作器从 `debian/changelog` 读取 EDK2 版本，从 `reference/build-receipts/` 读取 SPL、启动信息和 OpenSBI 版本。手工编译时请先执行第 3 步的预览，在同一个终端给所选组件的整行版本变量加上 `export` 并运行。例如，若 K3 的 U-Boot 预览显示 `K3_SPL_RELEASE_VERSION=16 K3_BOOTINFO_RELEASE_VERSION=65541`，就运行 `export K3_SPL_RELEASE_VERSION=16 K3_BOOTINFO_RELEASE_VERSION=65541`。漏设时，即使编译成功，SPL 也可能带着与参考包不同的版本号。

```bash
(
    set -eu
    unset K1_PACKAGE_SOURCE_COMMIT K3_PACKAGE_SOURCE_COMMIT
    case "${FW_COMPONENT:?}" in
        edk2) repo=edk2-spacemit ;;
        u-boot|opensbi) repo="$FW_COMPONENT" ;;
        *) echo "Select edk2, opensbi or u-boot"; exit 1 ;;
    esac
    src="${FW_WORK:?}/$repo"
    rev=$(git -C "$src" rev-parse HEAD)
    work=$(mktemp -d "$FW_WORK/manual.XXXXXXXX")
    echo "$work"
    tree="$work/$repo"
    git clone --no-local --no-checkout "$src" "$tree"
    git -C "$tree" checkout --detach "$rev"
    (
        export GIT_INDEX_FILE="$work/rules.index"
        git read-tree "HEAD:packaging/$repo/${BOARD:?}/debian"
        git checkout-index --all --prefix="$tree/debian/"
    )
    cd "$tree"
    if test "$repo" = edk2-spacemit; then
        cp "$FW_WORK/edk2-spacemit.copyright" debian/copyright
        base=$(jq -er '.sources["edk2-spacemit"].published' "$FW_WORK/firmware-sources.json")
        if test "$BOARD" = k1 && test "$rev" != "$base"; then
            python3 -B debian/record-k1-edits.py --source-commit "$rev"
        fi
    elif test "$BOARD" = k1; then
        python3 debian/firmware/source-identity.py --prepare-changelog --source-commit "$rev"
    fi
    sudo apt-get --no-remove build-dep ./
    dpkg-buildpackage -b -us -uc -j4
)
```

在命令打印的 `manual.*` 目录找 `.deb`，在它的源码副本里找固件。手工成品请放到[自己的组包目录](firmware_packaging.md#用自己的分区和配方)。不要覆盖制作器在 `build/` 下核对过的文件。

交付时保留源码提交、规则、版本、`.deb`、构建记录、工具链、编译目录、`BUILD_TAG` 和摘要。临时加载器可能写入构建标识，EDK2 可能写入编译目录。

</details>

## 4. 改成自己的板子

**先看串口最后一条消息。** 内存初始化前停住，先看 SPL。能进 EDK2，但找不到新换的启动盘，先核对平台配置里的存储驱动和启动项。固件能列出盘后，再检查 Linux 的存储驱动。

**在原平台路径下修改板级代码。** 先在刚解出的源码仓库里建分支。例如，首次修改 EDK2 时，在制作器目录运行 `git -C "$FW_WORK/edk2-spacemit" switch -c my-board`。在该仓库提交修改，再回到制作器目录重跑第 3 步。下方文件路径从各自源码仓库的根目录算起。

**准备发布自己的版本。** 在制作器的分支上单独维护打包规则，更新 Debian 包版本和固件数值版本，检查输出文件名和板型。保留一份能编译的参考版本，每次只改一个启动阶段。

**改过代码，版本号没有变？** 这是默认行为。先按产品的版本计划分配新值，预览时和实际编译时都用同一组值。运行 `jq '.versions, .outputs' "$FW_WORK/build/opensbi/BUILD-INPUTS.json"` 可核对 OpenSBI 的数值版本和文件摘要。U-Boot 把路径里的 `opensbi` 换成 `u-boot`。

按板型设置版本号。

- **K3** 的 OpenSBI 用 `K3_OPENSBI_RELEASE_VERSION`，SPL 用 `K3_SPL_RELEASE_VERSION`，启动信息用 `K3_BOOTINFO_RELEASE_VERSION`。
- **K1** 的 OpenSBI 用 `K1_OPENSBI_VERSION`，SPL 用 `K1_SPL_VERSION`。启动信息按本板格式处理。
- **两板的 EDK2** 都从对应的 `debian/changelog` 读取版本。K1 的包版本要保留 `+spacemitk1` 格式。

**K3 常改的文件**

- SPL 和临时 U-Boot　`configs/k3_defconfig`、`arch/riscv/dts/k3_spl.dts`、`board/spacemit/k3/`。
- OpenSBI　`platform/generic/configs/k3_defconfig` 和 `platform/generic/spacemit/spacemit_k3.c`。
- EDK2 平台配置　`edk2-platforms/Platform/Spacemit/K3/MUSE-Pico/MUSE-Pico.dsc`。
- EDK2 设备树　`edk2-platforms/Platform/Spacemit/K3/DeviceTree/`。

**K1 常改的文件**

- SPL 和临时 U-Boot　`configs/k1_defconfig`、`arch/riscv/dts/k1-x_spl.dts`、`board/spacemit/k1-x/`。
- OpenSBI　`platform/generic/configs/k1_defconfig` 和 `platform/generic/spacemit/spacemit_k1.c`。
- EDK2 平台配置　`edk2-platforms/Platform/Spacemit/K1/MUSE-Pi-Pro/MUSE-Pi-Pro.dsc`。
- EDK2 设备树　`edk2-platforms/Platform/Spacemit/K1/DeviceTree/`。

**改完后检查**

- 核对引脚复用、时钟、电源、内存训练参数、串口和启动存储。内存参数和板型检测必须按原理图及实际物料确认。SPL 变化时同时检查 BootInfo、`env.bin` 和同次构建的 `u-boot.itb`。改变位置或尺寸时重新验证所有介质的布局。
- 区分固件识别的板型和 Linux 最终使用的设备树。K3 逐个检查嵌入的候选树，见[板型选择](board_adaptation.md)。K1 参考固件树的首个 `compatible` 是 `spacemit,k1`，Linux 示例的首项为 `spacemit,k1-x`。若需在线更新，还要同步适配[固件的板型和载荷检查](firmware_identity.md)。

**只改 SPL、临时 U-Boot 或 OpenSBI**，提交后[重新编译所选组件](#3-编译一次参考版本)，再到[第 5 步](#5-生成开发包)。不用找 EDK2 的检查报告。刷写前仍要核对配方里的 `ec:flash`。

**另建 EDK2 平台时，先改构建入口。** 只新建 `.dsc` 仍可能编出参考板固件。在制作器的 `packaging/edk2-spacemit/$BOARD/debian/` 内一起检查下面三处。

1. 在 `rules` 中让 `PLATFORM_DSC` 指向新平台，核对 `FIT_OUTPUT`。K1 还要看 `PLATFORM_NAME` 和 `FD_OUTPUT`，K3 查找写死的 `MUSE-Pico` 构建路径。
2. 对照 `firmware/verify-k1-build.py` 或 `firmware/verify-k3-build.py` 更新检查路径和板型期望，保留检查。K1 还要核对启动固件文件 `MUSE-PI-PRO.fd` 的复制和安装位置。
3. 重新编译，核对日志中的平台路径、成品内的板型和设备树、文件摘要。再按[源码维护说明](#维护-edk2-源码)检查提交，并核对下面的控制器和证书选项。

### 自研 K3 板先关闭控制器更新

嵌入式控制器（Embedded Controller，EC）的供电条件由编译选项指定。参考固件不会实时检测电源。给自研板编译时，在运行 `build-firmware` 前执行以下命令。

```bash
export K3_EC_MAINTENANCE_ENABLE=FALSE K3_EC_POWER_APPROVED=FALSE
```

编译完成后，运行下列命令。输出应为 `true`，表示两个更新选项都已关闭。

```bash
jq -e '.ec_maintenance_enabled == false and .ec_power_approved == false' \
    "${FW_WORK:?}/build/edk2-spacemit/k3-build-verification.json"
```

**再检查刷机配方。** 以上开关只影响 EDK2。刷机工具仍会执行配方中的 `ec:flash`。给自研板[准备自己的分区和配方](firmware_packaging.md#用自己的分区和配方)时，只保留本板已验证的步骤。核实控制器型号、供电和恢复方法后再开放更新。电池供电产品还需要在运行时检查电源。

### 使用产品证书

先确定本产品的[更新范围和标识](firmware_identity.md)。EDK2 用 `PRODUCT_CERT` 指定的证书验证固件更新胶囊。下载文件用归档公钥验签，启动链的签名按板卡说明配置。

把 `PRODUCT_CERT` 设为单个 PEM（Privacy Enhanced Mail，隐私增强邮件）格式公开证书的绝对路径，路径中不要含空格。以下 FMP 指 Firmware Management Protocol（固件管理协议）。在运行 `build-firmware` **之前**执行以下命令。未导出变量时，打包规则会使用默认参考证书。私钥留在独立签名服务。

```bash
case "${BOARD:?Set BOARD to k3 or k1}" in
    k3) export K3_FMP_CERT="${PRODUCT_CERT:?Set PRODUCT_CERT}" ;;
    k1) export K1_FMP_CERT="${PRODUCT_CERT:?Set PRODUCT_CERT}" ;;
    *) exit 1 ;;
esac
```

例如，K1 的 EDK2 从 25 升到 26 时，在制作器的 `packaging/edk2-spacemit/k1/debian/changelog` 新增版本 `0.0.26+spacemitk1`，在制作器分支上提交后再预览。制作器应显示 `K1_FMP_EDK2_VERSION=26`。如果之前手动指定过其他值，先执行 `unset K1_FMP_EDK2_VERSION`。K3 用自己的包版本格式和 `K3_FMP_VERSION`。

构建后将 `EXPECTED_VERSION` 设为本次采用的数字版本（如 `26`）。用下列命令核对生成的固件版本、镜像摘要和内嵌证书。仅当结果为 `true` 才继续，上板后还要验证实际更新和恢复。

```bash
(
    set -euo pipefail
    report="$FW_WORK/build/edk2-spacemit/$BOARD-build-verification.json"
    expected=$(openssl x509 -in "$PRODUCT_CERT" -outform DER | sha256sum | cut -d' ' -f1)
    fit=$(sha256sum "$FW_WORK/build/edk2-spacemit/edk2.itb" | cut -d' ' -f1)
    jq -e --arg digest "$expected" --arg fit "$fit" --argjson version "${EXPECTED_VERSION:?Set EXPECTED_VERSION}" '
        .passed == true and .edk2_numeric_version == $version and
        .firmware_inputs.fit.sha256 == $fit and .trust.embedded_in_each_fmp == true and
        ((.trust.certificate_der_sha256 // .trust.der_sha256) == $digest)
    ' "$report"
)
```

## 5. 生成开发包

继续使用第 2 步的同一个终端。下方两份源码说明也使用 `BOARD`、`FW_KIT` 和 `FW_WORK`。打开新终端或换板时，先按第 2 步重新设置这三个变量，指向本板已经核对的目录，无需重新取件。

**使用参考板的配方**　无论改了一项还是多项，按[换入新文件](firmware_packaging.md#换入新文件)选择全部替换项，再核对摘要。

**自研板的配方不同**，请改用[自己的分区和刷机配方](firmware_packaging.md#用自己的分区和配方)，先在电脑上检查。

**K3** 的小核固件 `esos.itb` 在单独分区中。只改上面三个组件时保留原件。要重编 ESOS，按 `~/debian-dev/firmware-k3/README_CN.md` 第 4 步运行 `build-esos.sh`。两个仓库 `esos` 和 `esos-lite` 都要保留。脚本默认核对并使用 `~/debian-builder/packaging/esos/k3/debian/` 的配套规则。若制作器放在 `~/projects/debian-builder`，先运行 `export DEBIAN_BUILDER="$HOME/projects/debian-builder"`。 构建脚本默认 `K3_ESOS_RELEASE_VERSION=16`。自有产品要显式设置版本，核对成品记录。脚本只产生未签名的开发文件。

**K1** 把 ESOS 放在系统的初始内存文件系统中。重做内核或系统时保留 `/lib/firmware/esos.elf` 和可执行脚本 `/usr/share/initramfs-tools/hooks/esos`，然后[检查启动文件](build_kernel.md#重启前核对启动文件)。按 `~/debian-dev/firmware-k1/README_CN.md` 第 4 步重编时，只需 `esos` 源码，无需制作器中的额外规则。

## 上板和恢复

1. 保存原固件包，备份系统和板级参数，确认能进入刷机模式。整包刷写会覆盖启动闪存和环境区。
2. 在可恢复的样板上，使用板型认可的工具和配方先安装自研板固件。保存串口上 SPL、OpenSBI、EDK2 的版本和启动盘枚举结果。早期阶段失败时停止后续写入，从该阶段的输入查起。
3. 在系统盘上安装[配套系统包](integrate_image.md)。确认板型、根卷、全部处理器核、存储和网络。验证冷启动、热重启、升级以及恢复，再扩大交付范围。
4. **只写过系统盘**　恢复系统备份或换回已验证的内核。若看不到菜单，先看串口里能否识别系统盘、启动项是否还在。启动项丢失和启动闪存损坏需要分别处理。
5. **写过启动闪存**　按本板说明进入恢复模式，用同一硬件修订验证过的整包恢复。断电重启，核对串口各阶段、[固件资源版本](firmware_identity.md#在板上核对)、启动项和实际挂载的盘。K1 的小核随系统和初始内存盘恢复。K3 还要确认小核分区。
6. **更新过控制器或切换过证书**　按产品专用的恢复方法分别核对控制器版本和信任的签名证书。恢复系统备份不会撤销这两项改动。无法确认恢复路径前不要更换。

## 维护 EDK2 源码

- **只改本板代码。** 两板的 `$FW_WORK/edk2-spacemit/` 都包含展开的核心、平台和嵌套源码。确认 `git status` 没有遗漏的文件后，回制作器执行 `./builder build-firmware`。K1 的本地源码记录由制作器在临时副本中生成并检查，无需另交一份记录。
- **升级上游组件。** 对照资料包的 `sources.json` 核对原始版本、归档和许可。K1 还要核对 13 处嵌套源码。来源或依赖有变化时，同步检查制作器中的打包规则。保留源码内的许可文件和随包的 `edk2-spacemit.copyright`。
