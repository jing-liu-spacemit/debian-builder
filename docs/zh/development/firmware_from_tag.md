---
sidebar_position: 9
---

# 从 GitHub 编译 U-Boot 或 OpenSBI

只做[系统镜像](maintain_sources.md)可以跳过本页。这里演示在电脑上用公开标签编译一个启动组件，换进 v1.0 参考固件包，最后[加一行自己的启动日志](#把自己的修改装进固件包)。**练习只生成文件，不写板。**

U-Boot 包含临时刷机加载器和第二阶段程序加载器（Secondary Program Loader，SPL）。OpenSBI（Open Source Supervisor Binary Interface，开源监管态二进制接口实现）负责下一阶段的运行环境。要改主板启动固件 EDK2（EFI Development Kit II，第二代可扩展固件接口开发套件）或小核程序，请用[配套源码](firmware_customization.md#2-取出配套源码)。

| 平台 | [U-Boot](https://github.com/spacemit-com/uboot-2022.10) 和 [OpenSBI](https://github.com/spacemit-com/opensbi) 的标签 |
| --- | --- |
| K3 Pico-ITX | `k3-br-v1.0.10`。本版 Linux 用 `k3-br-v1.0.11`，请分开选择 |
| K1 MUSE Pi Pro | `k1-bl-v2.2.11-release` |

在 Debian 13 x86-64 电脑上进入[制作器目录](development_environment.md)。下面以 K3 的 OpenSBI 为例。K1 请把前两行换成 `BOARD=k1` 和 `FW_TAG=k1-bl-v2.2.11-release`。要编译 U-Boot，第三行用 `FW_COMPONENT=u-boot`，K1 先完成[第 3 步中的多架构设置](firmware_customization.md#3-编译一次参考版本)。在 `riscv64` 上编译，去掉 `--cross`。

## 1. 解开参考包

**先验签并解开参考包。** 第一次运行时 `--setup` 会安装工具。这里的 `FW_WORK` 是本次 v1.0 练习目录。已有本地包时，按[离线解包](firmware_customization.md#离线解包)操作。

**已经解开同一份参考包？** 保留 `BOARD`、`FW_TAG` 和 `FW_WORK`，跳过下一段。要再编一项，只改 `FW_COMPONENT`，例如 `FW_COMPONENT=u-boot`。不同的参考包分目录保存。

```bash
BOARD=k3
FW_TAG=k3-br-v1.0.10
FW_COMPONENT=opensbi
FW_WORK="$PWD/out/bsp-firmware-$BOARD"
./builder firmware "$BOARD" --release v1.0 --reference-only --setup --output "$FW_WORK"
```

## 2. 编译一个组件

先预览。确认仓库、标签、提交、补丁和数字版本，再编译。看到 `Would fetch` 表示本地还没有那个标签。这次只核对了本地配置，正式编译时会下载并核对实际提交。

**离线编译**　依赖装好后，给预览加 `--offline`，正式编译把 `--setup` 换成 `--offline`。需要已缓存的原标签，或在两条 `build-firmware` 命令里都加 `--from-git "$HOME/src/opensbi"`，指向完整的本地仓库。编译 U-Boot 时改用它的仓库。

```bash
./builder build-firmware "${BOARD:?}" --workspace "${FW_WORK:?}" \
    --component "${FW_COMPONENT:?}" --bsp-tag "${FW_TAG:?}" --cross --dry-run
```

```bash
./builder build-firmware "${BOARD:?}" --workspace "${FW_WORK:?}" \
    --component "${FW_COMPONENT:?}" --bsp-tag "${FW_TAG:?}" --cross --setup --jobs 2
```

## 3. 用新文件组包

看到 `Built opensbi`，或同时看到 `Built spl` 和 `Built loader` 后，先预览替换项。

```bash
archive="out/${BOARD:?}/bsp-${FW_COMPONENT:?}.tar.gz"
./builder pack-firmware "$BOARD" --workspace "${FW_WORK:?}" \
    --replace "$FW_COMPONENT" --output "$archive" --dry-run
```

核对 `Replace`、分区容量和板型。看到 `Layout checked` 后去掉 `--dry-run` 再执行一次，按[核对成品](firmware_packaging.md#核对成品)检查开发包。**K3 参考配方中的 `ec:flash` 仍可能更新嵌入式控制器（Embedded Controller，EC）。** 这些命令只在电脑上处理文件，写板前先确认本板的配方和[恢复方法](firmware_customization.md#上板和恢复)。

**要同时放进两次编译的结果？** 每次组包都会从 `reference/` 重新开始。只写 `--replace u-boot`，先前改过的 OpenSBI 就会用回原件。两项都已在同一工作目录编好时，使用下面的命令。

```bash
archive="out/${BOARD:?}/opensbi-and-uboot.tar.gz"
./builder pack-firmware "$BOARD" --workspace "${FW_WORK:?}" \
    --replace opensbi --replace u-boot --output "$archive" --dry-run
```

确认预览列出 `fw_dynamic.itb`、`factory/FSBL.bin`、`u-boot.itb` 三项替换，再去掉 `--dry-run` 生成新包。启动信息 `BootInfo`、环境文件 `env.bin` 和 `edk2.itb` 仍是原件。需要一起改时，按[自定义配方](firmware_packaging.md#用自己的分区和配方)准备文件。

**为什么重编 K3 的 U-Boot 后，`FSBL.bin` 的摘要变了？** 公开标签 `k3-br-v1.0.10` 中的制头工具 `tools/build_binary_file.py` 在没有外部密钥时会生成临时开发密钥，所以两次构建的摘要可能不同。请核对**同一次构建**的三处摘要。打开 `$FW_WORK/build/u-boot/BUILD-INPUTS.json`，在 `outputs` 下找到 `FSBL.bin`，应与编译时的 `Built spl` 和组包后的 `Verified factory/FSBL.bin` 一致。若不一致，先停止刷写。临时开发密钥不能用于生产签名。

<details>
<summary>怎么查源码、补丁和打包规则？</summary>

以 K3 的 OpenSBI 为例，`packaging/patch-layer/bsp/opensbi/k3/source.json` 固定原仓、标签和提交，旁边的 `source.patch` 是配套代码改动。`packaging/opensbi/k3/debian/` 存放打包规则。改用 U-Boot 时，把路径中的 `opensbi` 换成 `u-boot`。修改配套补丁或打包文件后，在自己的制作器仓库提交再编译，保存 `$FW_WORK/build/$FW_COMPONENT/BUILD-INPUTS.json`。

已有原仓副本，给 `build-firmware` 加 `--from-git 目录`，保留 `--bsp-tag` 和本地原标签。仍会从原标签取代码。要让新提交进入刷机包，按下节更新补丁。

</details>

## 把自己的修改装进固件包

假设你要给 K3 的 OpenSBI 加一个开机标记，区分两块试验板。先在电脑上确认标记进了新的 `fw_dynamic.itb`，再把这个文件装回开发包。

**只在本地源码仓库提交修改，重新跑第 2 步，为什么成品没变？** `--bsp-tag` 始终选原标签，哪怕同时给了 `--from-git`。制作器在原标签上应用一份 `source.patch`，再加入单独的打包规则。下面会保留配套修复，把你的改动也放进这份补丁。只想试编，跳到[用本地提交试编](#用本地仓库试编单个提交)。

### 建一份干净的工作副本

在制作器中为自己的板子开一个分支。首次练习可用 `git switch -c box-a-firmware`。下文沿用一个 Bash 终端，需装好 Git、`jq`，并配置 Git 提交姓名和邮箱。命令会使用原标签新建源码仓库，核对后提交配套补丁。

**离线做这个练习**，先准备带原标签和完整对象的 OpenSBI 仓库，把下面的 `repo=` 一行换成 `repo="$HOME/src/opensbi"`，按实际位置改路径。

```bash
src="$HOME/opensbi-box-a"
layer=packaging/patch-layer/bsp/opensbi/k3
(
    set -eu
    pin="$layer/source.json"
    tag=$(jq -er .tag "$pin")
    test ! -e "$src"
    repo=$(jq -er .repository "$pin")
    git clone --depth 1 --branch "$tag" --single-branch --no-local -- "$repo" "$src"

    test "$(git -C "$src" rev-parse "refs/tags/$tag")" = "$(jq -er .tag_object "$pin")"
    test "$(git -C "$src" rev-parse HEAD)" = "$(jq -er .commit "$pin")"
    git -C "$src" switch -c box-a
    git -C "$src" apply --index "$PWD/$layer/source.patch"
    git -C "$src" commit -m "Apply the matching Debian changes"
)
```

### 在源码仓库改一行

本例把开机日志里的 `Platform Name` 改成 `Box A Platform Name`。在实际项目中，只提交你核对过的代码改动。

```bash
(
    set -eu
    cd "${src:?}"
    test -z "$(git status --porcelain)"
    grep -F 'Platform Name' lib/sbi/sbi_init.c
    sed -i 's/Platform Name/Box A Platform Name/' lib/sbi/sbi_init.c
    git diff -- lib/sbi/sbi_init.c
    git commit -m "Identify the Box A test build in the boot log" -- lib/sbi/sbi_init.c
)
```

### 回到制作器更新补丁

下面从**原标签**算完整差异，保留原补丁的作者和许可信息。先核对差异。应能看到 `lib/sbi/sbi_init.c`，原来的启动标识等修复也应保留。如果出现私钥、构建产物或 `debian/`，请停止并检查源码提交。

```bash
(
    set -eu
    test -z "$(git status --porcelain -- "${layer:?}")"
    test -z "$(git -C "${src:?}" status --porcelain)"
    base=$(jq -er .commit "$layer/source.json")
    file="$layer/source.patch"
    git -C "$src" diff --exit-code --stat "$base" HEAD -- debian platform/generic/spacemit/key
    git -C "$src" diff --stat "$base" HEAD
    tmp=$(mktemp)
    trap 'rm -f -- "$tmp"' EXIT
    sed '/^diff --git /,$d' "$file" > "$tmp"
    git -C "$src" diff --no-ext-diff --no-textconv --binary \
        --src-prefix=a/ --dst-prefix=b/ "$base" HEAD >> "$tmp"
    grep -q '^diff --git ' "$tmp"
    cp -- "$tmp" "$file"
    git diff -- "$file"
)
```

确认后只提交本次补丁。保留独立源码仓库中的提交，便于以后转交修复或切换基线。

```bash
git commit -m "Include Box A changes on the K3 OpenSBI tag" -- "${layer:?}/source.patch"
```

### 换一个目录复编

沿用前面的 v1.0 参考包，另建目录，保留第 2 步的结果作对照。离线时，给第一条 `firmware` 命令按[离线解包](firmware_customization.md#离线解包)替换参数，把第二条 `build-firmware` 命令中的 `--setup` 换成 `--offline`。

```bash
FW_WORK="$PWD/out/box-a-k3"
./builder firmware k3 --reference-only --release v1.0 --setup --output "$FW_WORK" &&
./builder build-firmware k3 --workspace "$FW_WORK" --component opensbi \
    --from-git "${src:?}" --bsp-tag k3-br-v1.0.10 --cross --setup --jobs 2
```

下面先在编译结果中找标记，再列出原标签、提交和补丁目录的 Git 标识。找不到标记时，先检查是否已经提交新版 `source.patch`。

```bash
(
    set -eu
    cd "${FW_WORK:?}/build/opensbi"
    grep -aFq 'Box A Platform Name' build/platform/generic/firmware/fw_dynamic.itb
    jq -er '.source_tag, .source_commit, .patch_tree' BUILD-INPUTS.json
)
```

看到三行输出后，预览组包。确认替换项是 `fw_dynamic.itb`，再去掉 `--dry-run`，按[核对成品](firmware_packaging.md#核对成品)比较文件。这个练习不会改变设备身份，也没有验证新板的硬件参数。

```bash
archive=out/k3/box-a.tar.gz
./builder pack-firmware k3 --workspace "${FW_WORK:?}" --replace opensbi \
    --output "$archive" --dry-run
```

## 用本地仓库试编单个提交

**只想试编一个提交时用这一节。** 按源码包说明改板、组包的读者可以跳过。下面以 Debian 13 `amd64` 电脑上的 K3 OpenSBI 为例。先把 `src` 换成你信任的本地仓库。用新目录接收配套的参考固件，预览这次选中的提交和版本。

选择适配该板的分支，保留启动标识和版本接口。预览只检查提交、板级配置路径和打包版本。普通上游分支即使能通过预览，也可能在构建检查时缺少版本标识。

```bash
src="$HOME/src/opensbi"
trial="$HOME/trial-k3"
rev=$(git -C "$src" rev-parse --verify HEAD) &&
    ./builder firmware k3 --release v1.0 --reference-only --setup --output "$trial" &&
    ./builder build-firmware k3 --workspace "$trial" --component opensbi \
        --from-git "$src" --commit "$rev" --cross --dry-run
```

确认后只重跑最后一条 `./builder build-firmware`，将 `--dry-run` 换成 `--setup`。在 `riscv64` 电脑上去掉 `--cross`。已有参考目录时跳过 `./builder firmware`。试编 U-Boot 时同时换仓库和 `--component u-boot`。 离线时用本地参考包，试编命令把 `--dry-run` 换成 `--offline`。

制作器读取指定的完整提交，跳过原仓顶层 `debian/`，用自己的规则在临时副本中编译。未提交的文件保持原样，也不参加这次编译。查看 `$trial/local-build/opensbi/BUILD-INPUTS.json` 核对输入和产物。这次试编不会覆盖 `build/`，`pack-firmware` 也不会从 `local-build/` 选件。
