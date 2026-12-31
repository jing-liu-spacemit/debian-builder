---
sidebar_position: 10
---

# 组装和检查固件包

用 `pack-firmware` [换入新编译的文件](#换入新文件)，例如 `edk2.itb`。制作器在本地检查分区并生成开发包，保留原文件，**全程不写板**。若分区或刷机步骤有变化，先[准备本板的配方](#用自己的分区和配方)。

在 Debian 13 的[制作器目录](development_environment.md)打开 Bash。沿用上一步的 `BOARD` 和 `FW_WORK`。新开终端时，先设 `BOARD=k3` 或 `BOARD=k1`，再把 `FW_WORK` 设为包含 `reference/` 的目录。

**只换一个文件，刷写时仍会执行整份配方。** K3 Pico-ITX 的 `ec:flash` 可能更新嵌入式控制器（Embedded Controller，EC）。禁用系统固件中的自动更新不会删掉这条刷机指令。K1 参考配方没有此动作。不要把参考配方直接用于自研板。控制器固件可能有单独的分发许可。未获授权时，不要把参考控制器文件放进要分发的包里。

## 用参考包练习

先按[取出参考固件](firmware_customization.md#1-从固件包查源码版本)准备 `reference/`。下面的步骤可断网操作。

```bash
archive="out/${BOARD:?}/practice-fw.tar.gz"
./builder pack-firmware "$BOARD" --workspace "${FW_WORK:?}" \
    --output "$archive" --dry-run
```

核对板型和容量。看到 `Layout checked` 后，去掉 `--dry-run`，再执行一次。然后[核对成品](#核对成品)。

## 换入新文件

在参考板上，[编译固件](firmware_customization.md#3-编译一次参考版本)后，记下 `Built` 后的文件名和摘要。下面以 `edk2` 为例。改了其他组件时，只换 `--replace` 后面的名字。 每次都从原包或本次指定的配方开始。要保留两项改动，请在同一条命令里[逐项写出 `--replace`](firmware_from_tag.md)。

在 `$FW_WORK/build/` 下找左边的编译结果。制作器会按 `--replace` 自动取用它，替换包里箭头右边的文件。

- **`--replace edk2`**\
  `edk2-spacemit/edk2.itb` → `edk2.itb`
- **`--replace opensbi`**\
  `opensbi/build/platform/generic/firmware/fw_dynamic.itb` → `fw_dynamic.itb`
- **`--replace spl`**\
  `u-boot/FSBL.bin` → `factory/FSBL.bin`
- **`--replace loader`**\
  `u-boot/u-boot.itb` → `u-boot.itb`

工作目录中有 `firmware-sources.json` 时，组包会核对源码提交、打包规则和成品摘要。任一项变了，都要先重编对应组件。旧版工作目录的源码中带有 `debian/`，上表中的路径从 `$FW_WORK/` 算起。

```bash
archive="out/${BOARD:?}/board-fw.tar.gz"
./builder pack-firmware "$BOARD" --workspace "${FW_WORK:?}" \
    --replace edk2 --output "$archive" --dry-run
```

先看 `Replace` 指向的文件，再核对目标分区、文件大小和板型。看到 `Layout checked` 后，去掉 `--dry-run` 生成开发包。

```bash
./builder pack-firmware "${BOARD:?}" --workspace "${FW_WORK:?}" \
    --replace edk2 --output "${archive:?}"
```

**改了其他组件？** 在预览和正式组包两条命令里都换掉 `--replace edk2`。每次都从原包开始。

| 要装进这份包的改动 | 使用的选项 |
| --- | --- |
| 只有 OpenSBI | `--replace opensbi` |
| U-Boot 的第二阶段程序加载器（Secondary Program Loader，SPL）和临时加载器 | `--replace u-boot`，相当于 `--replace spl --replace loader` |
| 上面两个组件加 EDK2，例如第 2 步选择了 `FW_COMPONENT=all` | `--replace u-boot --replace opensbi --replace edk2` |

然后[核对成品](#核对成品)。如果启动信息、环境区或分区也变了，改用下一节。

## 用自己的分区和配方

为本板新建一个目录。放入 `fastboot.yaml`、`partition_nor.json` 和它们引用的全部文件。可以保留配套的 `factory/bootinfo_*.bin` 和 `ec-release.json`。旧签名、摘要、编译记录和其他资料另存。不要使用符号链接。

制作器读取两份采用 JSON（JavaScript Object Notation，JavaScript 对象表示法）格式的文件，只支持一份分区表和参考板采用的 80 字节或非型闪存（NOR Flash）启动信息 `BootInfo`。**`--layout` 只影响这个固件包。** 系统包有自己的临时加载器和分区表，`./builder image` 沿用所选系统包的布局。自研板要分别检查两套文件。

| 检查什么 | 在哪里看 |
| --- | --- |
| 先加载什么、再写什么 | `fastboot.yaml` 的 `stage` 是临时加载。唯一的 `multi_flash` 引用 `partition_nor.json`。 |
| 哪个文件会留在板上 | 在分区表内逐项核对 `offset`、`size` 和 `image`。参考配方里 `uboot` 分区写入的是 `edk2.itb`。 |
| 何时停下 | 板型或硬件修订不清、闪存容量或擦除粒度不符、没有备用区或恢复资料、控制器动作不明，都先停下检查。 |

<details>
<summary>只做预览。用 K3 v1.0 参考包练习去掉控制器更新</summary>

按[公开标签示例](firmware_from_tag.md)完成第一段解包即可。保持 `BOARD=k3` 和 `FW_WORK`，在制作器目录执行。下面只复制启动闪存所需的文件，确认原配方中的控制器文件和操作成对出现，再从副本里同时去掉这两步。脚本不修改原包。

```bash
(
    set -eu
    test "${BOARD:?}" = k3
    ref="${FW_WORK:?}/reference"
    (cd "$ref" && sha256sum --quiet -c SHA256SUMS)
    layout=out/k3/layout-preview
    mkdir -p out/k3
    mkdir "$layout" "$layout/factory"
    cp "$ref"/{partition_nor.json,env.bin,esos.itb,fw_dynamic.itb,edk2.itb,u-boot.itb} "$layout/"
    cp "$ref"/factory/{bootinfo_spinor.bin,FSBL.bin} "$layout/factory/"
    jq -e '
      if .support == ["k3"] and (.actions | length) == 10
        and .actions[6].stage.file == "ec-k3-pico-itx.bin"
        and .actions[7].oem.args == "ec:flash"
      then del(.actions[6,7])
      else error("Unexpected K3 recipe. Stop and inspect the original.")
      end
    ' "$ref/fastboot.yaml" > "$layout/fastboot.yaml"
    jq -se 'all(.. | strings; test("ec:flash|ec-k3-pico-itx") | not)' \
        "$layout/fastboot.yaml" "$layout/partition_nor.json"
    bytes=$(jq -e '.minimum_nor_bytes' "$ref/firmware-bundle.json")
    ./builder pack-firmware k3 --layout "$layout" --flash-bytes "$bytes" \
        --output out/k3/preview-only.tar.gz --dry-run
)
```

输出应先显示 `true`，只列出 `factory/FSBL.bin` 和 `u-boot.itb` 两行 `stage`，最后显示 `Layout checked`。这里用的是原包的**最低容量**，不是对实物的检测。`out/k3/layout-preview/` 是演示副本，请勿刷写。原配方不同就停下核对，别按序号删其他动作。

</details>

将本板配方放在 `~/my-board/flash`，或把下面的目录改成实际路径。先按器件规格把 `bytes` 设为闪存的总字节数。容量未知时请先核对硬件，不要照抄参考值。

```bash
archive="out/${BOARD:?}/custom-fw.tar.gz"
./builder pack-firmware "$BOARD" --layout "$HOME/my-board/flash" \
    --flash-bytes "${bytes:?Set flash capacity in bytes}" \
    --output "$archive" --dry-run
```

只要本板文件都在配方目录中，就不需要 `--workspace`。如果想直接用编译结果，且文件名和目标分区沿用参考约定，可在命令中加上 `--workspace "$FW_WORK" --replace edk2`。自定义路径请先把文件放到配方指定的位置。

**先区分临时加载和写入闪存。** 对照 `fastboot.yaml` 里的 `stage`、控制器操作和 `partition_nor.json` 里的分区、偏移和文件名。`Layout checked` 表示文件、配方结构和容量检查已通过。只有 `--replace` 点名的组件才会额外核对预期用途。自定义文件名要由你确认目标分区和载荷是否匹配。

核对 `fastboot.yaml` 的 `support` 所列板型、分区偏移和文件大小。看到 `Layout checked` 后，去掉 `--dry-run` 再运行。

## 核对成品

制作器会从成品读回每个文件。使用 `--replace` 时，把每个 `Verified` 后的摘要与对应的 `Built` 比较。**仅用 `--layout` 时没有 `Verified` 行**。两种方式都要在刚才的终端核对归档和文件列表。

```bash
(
    set -eu
    cd "$(dirname -- "${archive:?}")"
    sha256sum -c "$(basename -- "$archive").sha256"
    tar -tzf "$(basename -- "$archive")"
)
```

看到 `OK` 后，逐项比对本次编译的文件。下面以自定义配方中的 `edk2.itb` 为例。用文件列表里的实际路径替换 `./edk2.itb`，用本次编译产物的路径替换 `built`。如果用的是原件，就和已验签的原件比较。

```bash
(
    set -eo pipefail
    built="${FW_WORK:?}/build/edk2-spacemit/edk2.itb"
    tar -xOzf "${archive:?}" ./edk2.itb | cmp - "$built"
    echo 'Payload matches'
)
```

应看到 `Payload matches`。没有 `FW_WORK` 时，直接把 `built` 设为自己的文件路径。任何一项不一致都不要写板。

| 提示 | 怎样处理 |
| --- | --- |
| `Changed reference` | 参考文件已变化。保留改动，重新取一份干净的参考包。 |
| `Wrong fastboot.yaml` | 核对 `BOARD` 和配方中的 `support`，检查是否混用了 K1 和 K3 文件。 |
| `Overlap` 或 `exceeds partition` | 按文件名核对分区起点、实际大小和容量，修正输入后重试。 |
| `SPL offset or size` | 核对 BootInfo 中的起点和上限。K3 参考分区为 524,288 字节，实际限制 475,136。K1 为 262,144 和 221,184。`backup field` 只供核对。 |
| `Choose another --output` | 原有成品已保留。把 `archive` 改成新路径，再从预览开始。 |

## 上板前再看什么

开发包已重新生成两份包内摘要和归档摘要。先按[上板和恢复](firmware_customization.md#上板和恢复)在可恢复的测试板上验收。

交付前还要复核许可、记录实际来源和版本、签署最终包摘要。制作量产卡时还要同步隐藏启动区、卡用分区表和加载器。
按板型在线推送请看[固件更新](firmware_updates.md)。
