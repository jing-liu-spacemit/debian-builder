---
sidebar_position: 5
---

# 给自己的板子加设备树

设备树告诉 Linux，板上有哪些设备、接在哪条总线上、用哪些引脚和电源。**相同的硬件只缺驱动**，先看[只改内核配置](build_kernel.md)。**硬件接法变了**，再从本页开始。

系统能登录但外设不能用时，按原理图核对设备树和驱动。若启动中断，先[按串口日志定位](./index.md#我的板子和参考板不一样)。

以下为虚构厂商 Acme 设计一块新板。先[取得制作器](development_environment.md)，进入 `debian-builder`，在 [K3](#k3-示例) 或 [K1](#k1-示例) 中选一节练习。只改板名可以练习生成补丁，实际硬件要按[自己的原理图](#换成你的硬件)适配。

生成设备树和编译内核要使用同一个 [Linux 发布标签](maintain_sources.md)。

在能启动的原版参考系统上试装示例包。如果同一台板上已装过 `+vcan1`，请先恢复参考系统。同一基线的 `+acme1` 版本排在 `+vcan1` 之前。

<details>
<summary>维护 v1.0.1 配套源码时</summary>

生成设备树和编译内核两步都去掉 `--bsp-tag` 及其值。包版本不含 `+bsp1`。

</details>

## K3 示例

### 1. 看看需要改什么

制作器里已经有一份示例，先打开看一下。

```bash
cat packaging/patch-layer/example-k3-board/input/k3-acme-box.dts
cat packaging/patch-layer/example-k3-board/input/kernel.config
```

第一份文件引用了 Pico-ITX 的设备树，保留原板的大部分配置。下面几行给新板取了名字和一个专用标识。

```dts
#include "k3-pico-itx.dts"

/ {
    model = "Acme K3 Box";
    compatible = "acme,k3-box", "spacemit,k3";
};
```

第二份文件给板子加一个看得见的变化。假设你要接一块 ASIX AX88172 网卡，K3 参考配置里没有启用它的驱动。`CONFIG_USB_NET_AX8817X=m` 让内核把驱动编成 `asix` 模块。手上没有网卡也可以检查新包里有没有这个模块。

### 2. 生成补丁

在 Debian 13 电脑或板子上运行。第一次的 `--setup` 会安装工具。制作器会下载并核对 K3 内核源码，用 `gcc` 和 `dtc` 编译检查设备树，再生成内核和打包文件的补丁。

```bash
./builder board k3 --bsp-tag k3-br-v1.0.11 --setup
```

应看到板名 `k3-acme-box`、标识 `acme,k3-box` 和包版本 `6.18.3-1+spacemit21+dev1+bsp1+acme1`。查看 `out/layer-k3/layer.json` 和旁边的补丁，确认改了哪些文件。在 x86 电脑上只想试一下，到这里就可以停下。

### 3. 编译带新设备树的内核

下面在 [Debian 13 x86-64 电脑](development_environment.md)上编译。若在 `riscv64` 上编译，请去掉 `--cross`。换过机器时，在新机器上用相同版本的制作器重复第 2 步。

```bash
./builder kernel k3 --bsp-tag k3-br-v1.0.11 --layer out/layer-k3 --cross --setup \
    --jobs 2 --output out/kernel-k3-acme1
```

编译完成后，在制作器目录里核对两件事。第一条命令读取启动镜像中封装的设备树，第二条检查网卡驱动。都只读取本地内核包，无需接板。

```bash
./builder board k3 --inspect out/kernel-k3-acme1
(cd out/kernel-k3-acme1 && ./kernel-on-board k3 verify --module asix)
```

**看设备树。** 应保留三块参考板，最后一项是新板。只看到参考板时，先核对 `--layer` 和 `--inspect` 指向的目录。

```text
4. Acme K3 Box
   compatible: acme,k3-box spacemit,k3
   Firmware model: Acme K3 Box
   Firmware model: acme k3 box board
```

**看板名。** 第一行是内核设备树的板名。两行 `Firmware model` 是内核包为这份树登记的固件板名。对照固件源码或 Linux 启动前的串口日志，核对大小写、空格和连字符。例如参考板的固件可报告 `SpacemiT K3 Pico ITX`，Linux 使用的树却叫 `SpacemiT K3 Pico-ITX`。看到 `no entry in .machdb` 时，若要靠板名选择设备树，先检查 `--firmware-model` 和打包补丁。

**看驱动。** 看到以 `/asix.ko` 或 `/asix.ko.zst` 等结尾的路径，说明新包里已经有了驱动。如果没有输出，先查 `out/kernel-k3-acme1/BUILD-INPUTS.txt` 里的 `layer_name` 是否为 `k3-acme-box`，再检查 `input/kernel.config` 和编译日志。

在同型号的板子上[试装内核](build_kernel.md#在板子上试装)。重启后插上网卡，用 `ip -br link` 对照插拔前后的接口列表。**原装 Pico-ITX 仍可选中原来的设备树**，这时能验证网卡驱动。新板还要另查[实际收到的设备树](#在板子上确认)。

## K1 示例

K1 只装入一份设备树。下面从 MUSE Pi Pro 开始，沿用 `spacemit,k1-x`，把板名改成 `acme k1 muse pi pro`。K1 不需要 `--firmware-model`。

```bash
cat packaging/patch-layer/example-k1-board/input/k1-acme-muse.dts
./builder board k1 --bsp-tag k1-bl-v2.2.11-release --setup
```

看到 `k1-acme-muse` 和版本 `6.6.63-1+spacemit17+bsp1+acme1` 后，在 Debian 13 x86-64 电脑上编译。若在 `riscv64` 上编译，去掉 `--cross`。

```bash
./builder kernel k1 --bsp-tag k1-bl-v2.2.11-release --layer out/layer-k1 --cross --setup \
    --jobs 2 --output out/kernel-k1-acme1 &&
    ./builder board k1 --inspect out/kernel-k1-acme1
```

**应只看到一份设备树**，板名为 `acme k1 muse pi pro`，`compatible` 为 `spacemit,k1-x`。若仍看到 `spacemit k1-x MUSE-Pi-Pro board`，请核对刚才的补丁和产物目录，先不要上板。换机器编译时，要在新机器上重新生成补丁。

**安装前再看一眼实物。** 核对板上丝印、硬件修订、固件报告的板名以及 `--inspect` 里的设备树。K1 的包中只有一份设备树。两块板都用 K1，也可能有不同的供电、引脚和外设。无法确认时先不要试装。

## 换成你的硬件

**先按原理图改硬件描述。** 把示例输入复制到自己的源码目录，另取板名。先改供电、引脚和启动存储，再逐个接入外设。改了内存、启动介质或板型识别时，还要检查[启动固件](firmware_customization.md)。示例只改了名字和少量配置，不能用来验证不同的硬件。

**再把改动交给制作器。** 展开对应平台的命令，先用原例子试一次。换成自己的板子时，修改 `--dts`、维护者、版本后缀和输出目录。

<details>
<summary>K3 的设备树和固件板名</summary>

```bash
packaging/new-board-layer.py --soc k3 --bsp-tag k3-br-v1.0.11 \
    --dts packaging/patch-layer/example-k3-board/input/k3-acme-box.dts \
    --firmware-model "Acme K3 Box" --firmware-model "acme k3 box board" \
    --config packaging/patch-layer/example-k3-board/input/kernel.config \
    --maintainer "Acme <dev@example.invalid>" --suffix +acme2 \
    --output out/layer-k3-acme2
```

从固件设备树或 Linux 启动前的串口日志中抄下板名，原样传给 `--firmware-model`。有多个名称时重复该选项。用自己的驱动配置替换示例文件，不需要时去掉 `--config`。

</details>

<details>
<summary>K1 的设备树</summary>

```bash
packaging/new-board-layer.py --soc k1 --bsp-tag k1-bl-v2.2.11-release \
    --dts packaging/patch-layer/example-k1-board/input/k1-acme-muse.dts \
    --maintainer "Acme <dev@example.invalid>" --suffix +acme2 \
    --output out/layer-k1-acme2
```

</details>

**最后重新编译。** 把上一步的输出目录作为 `--layer`。使用示例时，K1 把第一行改成 `BOARD=k1`。在 `riscv64` 上编译时去掉 `--cross`。

```bash
BOARD=k3
case "$BOARD" in
    k3) TAG=k3-br-v1.0.11 ;;
    k1) TAG=k1-bl-v2.2.11-release ;;
esac
./builder kernel "$BOARD" --bsp-tag "$TAG" --layer "out/layer-$BOARD-acme2" \
    --cross --setup --jobs 2 --output "out/kernel-$BOARD-acme2" &&
    ./builder board "$BOARD" --inspect "out/kernel-$BOARD-acme2"
```

换成自家板型后，使用自己的层目录和输出目录。把输入和补丁存进产品仓库。同一基线上，改一次就递增一次版本后缀。换提交或更新内核时，重新生成并比较补丁，[核对完整包版本的顺序](kernel_reference.md#加自己的内核补丁)后再试装和制镜。

## 在板子上确认

先核对新板的启动固件和分区布局，再选择一种方式。

- 在板上[试装内核](build_kernel.md#在板子上试装)。
- 用本次编译的完整目录[生成系统包](integrate_image.md#更换内核)并刷写。上面修改硬件的例子使用 `--release v1.0 --kernel-dir "out/kernel-$BOARD-acme2"`。

重启后确认实际使用的设备树。

```bash
tr '\0' '\n' < /proc/device-tree/compatible | head -n 1
tr '\0' '\n' < /proc/device-tree/model
uname -r
```

| 在哪里试 | 预期结果 |
| --- | --- |
| 原装 K3 Pico-ITX | 可以仍是参考板名。接上支持的网卡验证驱动。 |
| 固件已经上报示例标识的 K3 新板 | 应选中 `acme,k3-box` 和 `Acme K3 Box`。不符时对照下面的匹配顺序。 |
| 使用 K1 示例树的板 | `compatible` 首项沿用 `spacemit,k1-x`，还要看 `model` 是否为 `acme k1 muse pi pro`。 |
| 自己的量产板 | 核对自家标识、实际根卷和每个改过的外设。断电冷启动后再验证一次。 |

## 常见问题

### 制作补丁和编译内核

- **生成时 `gcc` 报 `No such file or directory`。** 检查文件和 `#include` 的相对路径。`--include` 只把文件放在 `spacemit/` 顶层。使用 `#include "sub/x.dtsi"` 时，将文件放到 `.dts` 目录下的 `sub/`。

- **生成时报本地文件与内核里的文件冲突。** 本地文件与内核里已有的文件或目录同名但内容不同，或两个本地文件要放到同一个位置。按提示改名，并同步改 `#include`。

- **编译时报 `missing or invalid device tree`。** `.dts` 没有编出对应的 `.dtb`，检查文件名与 Makefile 登记是否一致，以及 `.dts` 语法错误（看 `build.log`）。

- **编译时报 `vendored stubble source changed`。** 手工改过 `machdb.txt` 但没有同步 `SOURCE.json`。改用 `new-board-layer.py` 生成。

### 核对包里的设备树和实际启动结果

- **`--inspect` 里没有自己的板名。** 确认产物目录、`BUILD-INPUTS.txt` 里的 `layer_name` 和板型一致。只有单独的 `.dtb` 文件时，检查[负责封装的打包补丁](#启动时怎样选择设备树)。

- **`--inspect` 里有自己的板名，启动后却是另一块板。** 先用 `kernel-on-board` 的 `running` 确认启动的是刚装的内核。再从固件源码和早期串口日志查原始值。K3 检查列表顺序和 `machdb.txt` 是否提前命中参考板。K1 核对唯一的设备树。`/proc/device-tree` 显示 Linux 最终收到的内容。

- **串口在内核早期停止输出。** 确认控制台参数、串口和中断节点。用已知可启动的参考配置对照，再逐项加入新板改动。

## 启动时怎样选择设备树

SpacemiT Debian 的打包工具将设备树封装在内核镜像 `/boot/vmlinux-*` 中。启动时由 stubble 选择设备树。

- **K3** 封装多份设备树。默认配置下，stubble 按封装顺序逐份检查。对每一份，先比较它和固件设备树的首个 `compatible`。如果没有命中，再用固件的 `model` 查 `machdb.txt`，看映射结果是否指向这一份。首份命中即停止。即使新板的 `compatible` 正确，沿用旧板的 `model` 也可能先选中靠前的参考树。
- **K1** 只封装一份设备树，启动时直接使用。

单独安装到 `/usr/lib/linux-image-<版本>/spacemit/` 的 `.dtb` 不会自动加入启动镜像。因此，补丁层同时包含源码补丁和打包补丁。

- **源码补丁 `board-<板名>.patch`**\
  加入 `.dts` 和它引用的本地文件（`.dtsi`、头文件），在 `arch/riscv/boot/dts/spacemit/Makefile` 里登记 `.dtb`。
- **打包补丁 `debian/board-<板名>.patch`**\
  更新 `debian/bin/stubble-image.py` 的板型列表。K1 替换原板型，K3 新增板型并在 `machdb.txt` 中登记固件的 `model`，同步 `SOURCE.json` 中的摘要。按需追加内核配置。

## 自己写设备树时的文件要求

1. **设备树源文件。** 选择最相近的参考板，例如 K3 的 `k3-pico-itx.dts` 或 K1 的 `k1-x_MUSE-Pi-Pro.dts`。另取一个文件名，例如 `k3-acme-box.dts`。去掉 `.dts` 后的板名须以字母或数字开头，只能使用字母、数字和 `_ . + -`，并与内核 `spacemit/` 目录里的板名不同。

   K3 的第一个 `compatible` 用你们公司自己的前缀。它不能与内核 `spacemit/` 目录里任何板的第一个 `compatible` 相同，也不能与 `machdb.txt` 里已登记的 `Compatible:` 相同（包括 `deepcomputing,fml13v05` 这类非 SpacemiT 的板），否则 stubble 无法区分两块板。K1 只封装一份设备树，脚本不检查是否重复，沿用 `spacemit,k1-x` 也可以。

   将本地 `.dtsi` 和头文件放在 `.dts` 所在目录或其子目录内。脚本按原相对路径加入补丁，解析 `#include` 时以移入内核 `spacemit/` 目录后的路径为准。子目录中的文件也可以引用内核里的 `#include "../k3-camera.dtsi"`。用 `--include` 逐个指定其他位置的文件，这些文件会放入 `spacemit/` 顶层。

   生成前按以下规则检查文件。出错时脚本会指出相应文件。

   - 本地文件使用相对路径。内核头文件仍可用 `#include <dt-bindings/...>`。
   - 文件名和子目录名只用字母、数字和 `_ . + - @`，避免空格。
   - 检查文件内容非空。
   - 把 `.dts` 和本地文件放在内核源码树之外，便于识别新增文件。
   - 与内核同名且内容相同的文件会直接复用。内容有差异时，重命名本地文件并更新 `#include`。

2. **固件报告的 model（K3）。** 在固件设备树源码或进入内核前的引导日志里核实。`/proc/device-tree/model` 显示的是 Linux 最终拿到的值，stubble 可能已经替换了设备树。

   EDK2（EFI Development Kit II，第二代可扩展固件接口开发套件）和 U-Boot 可能分别报告 `SpacemiT K3 Pico ITX` 和 `spacemit k3 pico-itx board`。按本板支持的启动环境，每个值分别传一次 `--firmware-model`，开头不要带空格。若固件直接使用本次编译的设备树且已有 `model`，脚本可以从中取值。

   为自研板使用独有的固件 `model`，检查内核已有机型和 `machdb.txt` 的 `Model:` 条目。匹配时要注意前缀，例如 `SpacemiT K3 Pico` 可能命中 `SpacemiT K3 Pico ITX`。同时检查固件设备树首个 `compatible`，避免与其他板型冲突。具体顺序见 `packaging/linux/k3/debian/lib/stubble/pe.c`。

3. **可选的内核配置片段。** 文件使用 UTF-8（8-bit Unicode Transformation Format，八位 Unicode 转换格式）编码。每行填写一项，如 `CONFIG_XXX=y`、`CONFIG_XXX=m` 或 `# CONFIG_XXX is not set`。可包含空行和以 `#` 开头的注释。
