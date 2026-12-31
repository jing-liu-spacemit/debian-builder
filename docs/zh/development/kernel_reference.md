---
sidebar_position: 7
---

# 内核构建选项和补丁

只想启用一个驱动，可直接看[编译和试装内核](build_kernel.md)。需要改源码、给模块签名或长期维护内核时，再用本页。示例使用虚构厂商 Acme 的名字。

## 编译时用到的文件和选项

1. **准备源码树。** 用 `--bsp-tag` 时，制作器核对[GitHub 标签和提交](maintain_sources.md)。使用 v1.0.1 配套源码时，制作器按 `sources.json` 核对归档，下载失败时先[检查本地副本](development_environment.md#按需取得源码)。两种方式默认都缓存到 `~/.cache/debian-packaging-sources/`。制作器在临时目录放入配套的 `debian/` 并生成 `debian/control`。
2. **检查构建依赖。** 原生编译按生成的 `debian/control` 检查，缺少依赖时运行 `apt-get build-dep`。交叉编译使用 `packaging/lib/kernel-cross.list` 中的主机工具，可用 `./builder setup kernel-cross` 预装。见[开发环境](development_environment.md)。
3. **编译。** `--cross` 在 x86-64 电脑上调用本板的 `debian/rules.gen` 生成启动包。原生编译默认运行 `dpkg-buildpackage`，构建内核和必要的工具，省略文档和独立调试符号包。完整日志保存在产物目录的 `build.log`。

以 K3 为例，打开 `out/kernel-k3/`。先看启动所需的包，再看构建记录和试装工具。下面用 `*` 代表文件名中随版本或架构变化的部分。

- `linux-image-*-k3-uefi_*.deb`　内核和模块。内核镜像里已包含设备树。
- `linux-base-*-k3-uefi_*.deb`　该版本内核的共用文件。
- `linux-image-k3-uefi_*.deb`、`linux-base-k3-uefi_*.deb`　元包，指向上面的版本化包，用于以后升级。
- `linux-headers-*`、`linux-kbuild-*` 等　编译外部模块用的头文件和工具，仅原生编译提供。

K1 的启动包是 `linux-image-*-k1_*.deb` 和元包 `linux-image-k1_*.deb`。

**拿到内核包后，先做哪一步？**

- **确认版本**　看 `BUILD-INPUTS.txt` 里的源码提交、打包目录版本和补丁层。`kernel_build=cross` 表示这次用了交叉编译。
- **核对配置**　单独提供配置时，`kernel.config` 保存你请求的选项。实际结果以包内的 `/boot/config-内核版本` 为准。
- **检查文件完整性**　`SHA256SUMS` 记录了 `.deb`、构建输入、试装工具和独立配置文件（如有）的摘要。
- **准备试装**　用 `kernel-on-board` 校验文件，模拟安装，再[上板试装](build_kernel.md#在板子上试装)。

K3 和 K1 均从参考板配置开始。只改选项时，复制[内核配置示例](build_kernel.md#换成自己的驱动)。
同时改设备树时，可用[板级工具](board_adaptation.md)的 `--config`。根卷所在的存储控制器驱动必须内置或能从初始内存文件系统加载。

运行 `./builder kernel --help` 查看选项。下表使用 GiB（Gibibyte，吉比字节）表示容量。

| 选项 | 作用 |
| --- | --- |
| `--dry-run` | 预览包版本，检查当前板型的配置写法，列出要用的补丁。不下载源码。是否能打上补丁、驱动依赖是否齐全，还要用源码验证。 |
| `--cross` | 在 Debian 13 x86-64 电脑上编出板子能用的启动包，含内核、模块和设备树。K3 生成 4 个包，K1 生成 2 个。开发头文件和工具包请在 `riscv64` 上编译。不能和 `--prepare-only` 或 `--full` 同用。 |
| `--jobs N` | 同时编译的任务数。默认按可用处理器核数和容器配额计算。内存紧张时可从 `--jobs 2` 开始，链接内核还需要额外内存。 |
| `--output 目录` | 选择空目录或尚未创建的目录。 |
| `--work 目录` | 中间目录，默认 `build/packaging/`。编译路径不能含空格或冒号。普通构建至少留 35 GiB，`--full` 至少留 80 GiB。 |
| `--layer 目录` | 加入内核配置、源码补丁或板级改动。 |
| `--keep-tree` | 成功后保留源码树，方便再次手工编译。 |
| `--full` | 完整构建，包括文档、perf 等工具和调试符号包。 |
| `--source tarball` | 只用提交和摘要匹配的归档。K3 开发版默认采用这个方式。 |
| `--source git` | 从指定仓库取提交。适用于 K1，或已填写自己 `repository` 和 `branch` 的配方。 |
| `--bsp-tag 标签` | 选择[本版支持的发布标签](maintain_sources.md)，可叠加 `--layer`。与 `--source` 分开用。 |
| `--from-git 目录` | 指定自己的内核 Git 仓库，配合 `--bsp-tag` 或 `--commit` 选择源码。 |
| `--commit 提交号` | 从本地仓库读取完整的 40 位提交号。同时给了标签时，该提交必须是标签对应的提交或其后代。 |

## 手工编译内核

第一次编译建议用[内核编译示例](build_kernel.md)。想逐步检查打包规则，或需要手工调用 `dpkg-buildpackage` 时，按下面做。使用 Debian 13、普通用户和 Bash。在同一终端执行两段命令，选择路径不含空格和冒号的目录。

**先准备源码。** K1 把首行改成 `BOARD=k1 TAG=k1-bl-v2.2.11-release`。这一步在 `amd64` 和 `riscv64` 上都能运行。每次创建新目录，避免误用之前的源码。第一次用 `--setup` 安装工具。

```bash
BOARD=k3 TAG=k3-br-v1.0.11
mkdir -p build &&
    work=$(mktemp -d "$PWD/build/manual-$BOARD-XXXXXXXX") &&
    ./builder kernel "$BOARD" --bsp-tag "${TAG:?}" --setup --prepare-only --output "$work"
```

在输出末尾找到源码目录和 `BUILD-INPUTS.txt`，打开源码目录中的 `debian/control` 核对包名。只想读源码时可以到此为止。在 `amd64` 上制作启动包，回到[交叉编译示例](build_kernel.md)。

**在 `riscv64` 上手工编译。** 只在上一步成功后继续。下面用 `apt-get build-dep` 安装依赖，随后以普通用户编译。若要对照软件源的构建配置，保留这里的三个选项。它们分别省略文档、精简工具和省略单独的调试符号包。

```bash
(
    set -eu
    test "$(dpkg --print-architecture)" = riscv64
    export PATH="$PWD/packaging/lib/rsync-fallback:$PATH"
    cd "${work:?}"/build-linux-"${BOARD:?}"-*/src/linux-spacemit-*
    test -s debian/control
    export DEB_BUILD_PROFILES="nodoc pkg.linux.mintools pkg.linux.nokerneldbg"
    sudo apt-get --error-on=any update
    sudo apt-get build-dep --no-remove -P "${DEB_BUILD_PROFILES// /,}" ./
    dpkg-buildpackage -b -us -uc -j2
    ls -lh ../*.deb
)
```

产物在源码目录的上一级。命令在子进程中运行，结束后回到制作器根目录。这里用与 `build-kernel.sh` 相同的本地复制工具，处理内核编译中的两类本机文件复制。需要把内核交给 `./builder image --kernel-dir` 时，请用 `./builder kernel` 生成带摘要和 `kernel-on-board` 的完整目录。

## 编译进程被终止

在 Debian 13 x86-64 容器中编译 K3 示例时，8 GiB 内存上限曾导致链接失败。把上限调到 11 GiB 后，同一配置编译通过。使用两路并行编译时，建议预留 12 GiB，给链接阶段留些余量。

**先找第一处失败。** 例如，生成内核类型信息时出现 `Killed`，链接可能继续运行几分钟才退出。把 `run` 换成报错里的目录，在原制作器目录执行。

```bash
run=build/packaging/run-20260101T000000Z-a9D1xy
grep -nE 'Killed|Failed to (encode|generate) BTF|error:' "$run/build.log" | head
```

- 出现 `Killed` 时，在编译环境里检查 `free -h`。在容器里还要看 `/sys/fs/cgroup/memory.max` 和 `/sys/fs/cgroup/memory.events`（如果存在）。`oom_kill` 在本次构建期间增加，说明有进程因内存不足被终止。
- 出现 `Failed to encode BTF` 时，检查它前面的报错。BTF（BPF Type Format，内核类型信息格式）由 `pahole` 生成。如果提示找不到 `pahole`，检查构建依赖。若已确认内存不足，先给链接阶段增加可用内存。即使只有一个任务，链接整个内核也可能超出限制。

确认已将临时源码里的改动另存为补丁。下面先预览，再用两个并行任务从头重编。原日志保留在 `$run`。

```bash
./builder retry "$run" --jobs 2 --dry-run
./builder retry "$run" --jobs 2
```

## 从网卡找到内核选项

手上有一块插在标准接口上的网卡，却不知道 `kernel.config` 里该写什么？下面以一款 USB（Universal Serial Bus，通用串行总线）网卡为例，K3、K1 都能按这个方法查。

**在板上认设备。** 插拔前后各运行一次 `lsusb`（由 `usbutils` 提供）和 `ip -br link`。已经有可用网口就可以结束。若 `lsusb` 没增加设备，先查供电、线缆和接口。这里假设多了 `0b95:1720`，却没有新网口。用你实际看到的两个编号，外观相同的网卡也可能用不同芯片。

**在电脑上查源码。** [准备对应平台的内核源码](build_kernel.md#1-看要改的那一行)，进入 `--prepare-only` 打印的源码目录。第一条命令查编号，后两条跟着查到的 `asix` 驱动找配置项和依赖。

```bash
grep -inE '0x0b95, *0x1720' drivers/net/usb/*.c
grep -E 'asix\.o|^asix-' drivers/net/usb/Makefile
grep -A2 '^config USB_NET_AX8817X$' drivers/net/usb/Kconfig
```

- 在 `asix_devices.c` 找到了设备编号，说明这份驱动列出了该设备。
- `CONFIG_USB_NET_AX8817X` 对应 `asix.o`。编成模块后，用 `asix` 这个名字核对。
- `depends on USB_USBNET` 表示它依赖另一个选项。两板的参考配置都已启用 `CONFIG_USB_USBNET=y`。

**回到制作器目录。** 按[换成自己的驱动](build_kernel.md#换成自己的驱动)加入 `CONFIG_USB_NET_AX8817X=m`，不需要为这个例子改设备树或启动固件。要保留上一个练习的虚拟总线，就同时保留 `CONFIG_CAN_VCAN=m`。

编完进入本次产物目录，运行 `./kernel-on-board k3 verify --module asix`，K1 换 `k1`。[试装并重启](build_kernel.md#在板子上试装)后再插网卡，用 `lsusb -t` 查 `Driver=asix`，确认 `ip -br link` 多了网口，最后测试实际收发。

## 试改一处驱动源码

想先验证补丁能否应用？在 Debian 13 的普通电脑上就能做。本例只把 `vcan` 驱动的说明加上 `(product test)`，方便在板上辨认。驱动行为不变。

**第一次创建补丁目录。** 在[制作器目录](development_environment.md)打开 Bash。沿用[编译内核](build_kernel.md#1-看要改的那一行)时的 `BOARD` 和 `TAG`。如果新开终端，K3 先运行 `BOARD=k3 TAG=k3-br-v1.0.11`，K1 运行 `BOARD=k1 TAG=k1-bl-v2.2.11-release`。

本例从 `examples/vcan` 重新开始。想保留 `+vcan2` 里的网卡等配置，把第一个 `cp` 命令改为 `cp -R "$HOME/my-kernel" "$layer"`。

```bash
echo "${BOARD:?}  ${TAG:?}"
(
    set -eu
    mkdir -p out
    mkdir "out/driver-${BOARD:?}-$TAG"
    layer="out/driver-$BOARD-$TAG/layer"
    cp -R examples/vcan "$layer"
    cp examples/vcan/driver-description.patch "$layer/linux/$BOARD/"
    sed -i 's/+vcan[12]/+vcan3/' "$layer/layer.json"
)
```

**预览、准备源码和编译必须选同一个标签。** 核对 `Source` 与[标签对应的提交](maintain_sources.md#2-核对镜像试启动)。若在维护 v1.0.1 配套源码，请按[原版步骤](build_kernel.md#用-v101-配套源码重做)单独准备补丁。

只有放进 `linux/k3/` 或 `linux/k1/` 的源码补丁才会应用到相应平台。先看预览中有没有你的补丁名。`--prepare-only` 会登记补丁，`dpkg-source` 会实际应用它们。下面每次都使用新目录，方便修改补丁后重试。工具已齐时可去掉 `--setup`。

```bash
work=$(mktemp -d "out/driver-${BOARD:?}-${TAG:?}/check.XXXXXXXX") &&
(
    set -eu
    ./builder kernel "${BOARD:?}" --bsp-tag "${TAG:?}" --layer "out/driver-$BOARD-$TAG/layer" --dry-run
    echo "$work"
    ./builder kernel "$BOARD" --bsp-tag "$TAG" --layer "out/driver-$BOARD-$TAG/layer" \
        --prepare-only --setup --output "$work"
    cd "$work"/*/src/linux-spacemit-*/
    dpkg-source --before-build .
    dpkg-parsechangelog -S Version
    grep -F '(product test)' drivers/net/can/vcan.c
)
```

最后应看到以 `+bsp1+vcan3` 结尾的包版本和下面这一行。若报补丁冲突，用这次的源码版本重新生成补丁。

```text
MODULE_DESCRIPTION("virtual CAN interface (product test)");
```

<details>
<summary>在 x86-64 电脑上只编译这个驱动文件（选做）</summary>

想知道刚才改的代码能否编译？在同一个终端，沿用上一步的 `work` 目录和板型。Debian 13 电脑首次使用时再装几件工具。

```bash
sudo apt-get install --no-install-recommends gcc-riscv64-linux-gnu flex bison bc libelf-dev libssl-dev
```

下面用本板的打包规则生成配置，再交叉编译 `vcan.c`。

```bash
(
    set -eu
    cd "${work:?}"/*/src/linux-spacemit-*/
    case "${BOARD:?}" in
        k3) flavour=k3-uefi ;;
        k1) flavour=k1 ;;
        *) exit 1 ;;
    esac
    target="riscv64_none_$flavour"
    CC=riscv64-linux-gnu-gcc dpkg-architecture -ariscv64 -c \
        make -f debian/rules.gen "setup_${target}_image"
    out="debian/build/build_$target"
    grep -x 'CONFIG_CAN_VCAN=m' "$out/.config"
    make -j2 ARCH=riscv CROSS_COMPILE=riscv64-linux-gnu- O="$out" drivers/net/can/vcan.o
    strings "$out/drivers/net/can/vcan.o" | grep -F 'virtual CAN interface (product test)'
)
```

看到 `description=virtual CAN interface (product test)`，说明补丁已编进目标文件 `vcan.o`。这一步还没有生成可加载的模块或安装包。改自己的驱动时，换成相应的配置项、目标文件和检查内容。

</details>

检查完可删除本次打印的 `check.` 目录，保留旁边的 `layer/`。下次构建会重新取源码，记得把修改保存在补丁里。

**想在板上看效果**，在 x86-64 电脑上运行下面的命令。若在 `riscv64` 环境编译，去掉 `--cross`。换机器时，在同版制作器里设置相同的 `BOARD` 和 `TAG`，把 `out/driver-$BOARD-$TAG/layer/` 复制到相同位置。

```bash
./builder kernel "${BOARD:?}" --bsp-tag "${TAG:?}" --layer "out/driver-$BOARD-$TAG/layer" \
    --cross --jobs 2 --setup --output "out/kernel-$BOARD-bsp-vcan3"
```

用 `kernel-$BOARD-bsp-vcan3` 目录[在板上试装](build_kernel.md#在板子上试装)。重启后运行 `modinfo -F description vcan`，应看到 `virtual CAN interface (product test)`。结合[驱动测试](build_kernel.md#验证驱动)核对实际功能。

## 加自己的内核补丁

把自己的配置和补丁放进单独的目录。制作器会把它们加到本次构建的源码树，保留仓库里的原始打包文件。三种文件可单独使用。

**先把改动存到产品仓库。** 制作器默认忽略 `out/`。若接着上面的练习做，把 `out/driver-$BOARD-$TAG/layer/` 复制到产品仓库中，把 `layer.json` 里的版本改成 `+vcan4`，下次编译用新目录 `out/kernel-$BOARD-bsp-vcan4`。

```text
my-layer/
├── layer.json
└── linux/k3/
    ├── kernel.config                   内核配置
    ├── 0001-my-driver-fix.patch         驱动源码补丁
    └── debian/                          打包规则补丁
        └── 0001-adjust-packaging.patch
```

下面是**基于 K3 公开标签的独立示例**。K1 把目录和 `boards` 都改为 `k1`，再使用 K1 的标签。已装 `+vcan3` 时，改用 `+acme1` 会被判作降级。

```json
{
  "name": "my-layer",
  "version_suffix": "+acme1",
  "components": ["linux"],
  "boards": ["k3"],
  "maintainer": "Your Name <you@example.com>"
}
```

- **源码补丁**放入 `linux/k3/*.patch`，路径以 `a/`、`b/` 开头。制作器将它追加到 `debian/patches/series`，由 `dpkg-source` 在构建时应用。
- **打包补丁**（`linux/k3/debian/*.patch`）只能修改 `debian/` 下除 `changelog` 以外的文件。准备源码树时应用，遇到冲突会停下。
- **内核配置**（`linux/k3/kernel.config`）最后加入 `debian/config.local/riscv64/config.k3-uefi`。K1 使用 `linux/k1/kernel.config` 和 `debian/config/riscv64/config.k1`。可写 `CONFIG_NAME=y`、`CONFIG_NAME=m` 或 `# CONFIG_NAME is not set` 等标准配置，同一个选项在文件里只能出现一次。
- **版本后缀**　在相同源码和打包版本上，把 `+acme1` 递增为 `+acme2`。以 `~` 开头的版本排在原版之前。允许使用字母、数字、点、加号和波浪号。

**怎样确认能从上一版升级？** 从两次构建的 `BUILD-INPUTS.txt` 复制完整的 `version`，替换下面的示例值。若使用 `--commit`，制作器会把提交短号写入 `+git…`，它排在产品后缀前面。提交变化后，即使后缀增大，完整版本也可能降低。

```bash
old='6.18.3-1+spacemit21+dev1+bsp1+acme1'
new='6.18.3-1+spacemit21+dev1+bsp1+acme2'
if dpkg --compare-versions "$new" gt "$old"; then
    echo OK
else
    echo 'Stop. The new version is not higher.'
fi
```

只有 `OK` 表示版本号更高。若顺序不对，可固定上游标签，把差异放入补丁层，按产品版本递增后缀，再比一次。

**自己的补丁从哪来？** `--prepare-only` 展开的是源码目录，没有 Git 历史。按自己的工作习惯选一种方法。

- 从[GitHub 标签开始维护产品分支](maintain_sources.md#已有自己的内核仓库)时，源码改动可以直接提交到分支。想在不同产品间复用时，改用 `git format-patch -1 --stdout` 导出每次改动并依次编号。编译时选择原标签加补丁，或选择已含修复的提交，同一份改动只加一次。
- **v1.0.1 的 K3**　按 `kernel-k3/README_CN.md` 解开已核验的 `.dsc`。
- **v1.0.1 的 K1**　按[配套源码步骤](build_kernel.md#用-v101-配套源码重做)运行 `--prepare-only`，在打印出的源码目录执行 `dpkg-source --before-build .`。

在已打好补丁的源码上导出自己的改动。只把新增补丁放入 `--layer`。直接把这个目录作为 `--from-git` 输入会重复应用 Debian 补丁。
- 只改一个文件时，在同一份源码上应用参考补丁后，分别保存修改前的 `vcan.c.orig` 和修改后的 `vcan.c`。运行 `diff -u --label a/drivers/net/can/vcan.c --label b/drivers/net/can/vcan.c vcan.c.orig vcan.c > 0001-my-driver-fix.patch`。返回值 1 表示发现差异。检查补丁后，放入上面的板型目录。

**不要比较两个版本的源码目录来生成驱动补丁。** 在同一个标签的源码里保存修改前后的文件。如果要升级标签，在新标签上逐项试用原补丁，移除上游已收录的改动。

在制作器目录沿用同一份源码。K3 先运行 `BOARD=k3 TAG=k3-br-v1.0.11`，K1 运行 `BOARD=k1 TAG=k1-bl-v2.2.11-release`。先确认补丁能应用。

```bash
./builder kernel "${BOARD:?}" --bsp-tag "${TAG:?}" --layer my-layer \
    --prepare-only --setup --output "out/check-$BOARD-$TAG-acme1"
```

进入最后打印出的源码目录，运行 `dpkg-source --before-build .`。确认改动已经生效，再回到制作器目录编译。以下用 x86-64 举例，`riscv64` 去掉 `--cross`。

```bash
./builder kernel "${BOARD:?}" --bsp-tag "${TAG:?}" --layer my-layer --cross --jobs 2 \
    --output "out/kernel-$BOARD-bsp-acme1"
```

为新板子加设备树时，用 `new-board-layer.py` 自动生成补丁层，见[适配自己的板子](board_adaptation.md)。

## 模块签名

用本页命令编译的模块没有发行签名。运行 `modinfo -F signer vcan` 查看签名人，运行 `sudo dmesg | grep -i vcan` 看加载日志。若接口能收发，但日志里有 `module verification failed` 和 `tainting kernel`，说明当前内核允许加载未能验证的模块，并记录了这一状态。强制验签的产品需要受信签名。详见 [Linux 内核的模块签名说明](https://docs.kernel.org/admin-guide/module-signing.html)。

在打包补丁中将 `debian/certs/spacemit-module-signing.pem` 换成自己的公钥证书。构建时加 `--keep-tree` 保留 `scripts/sign-file`，或从本次 `linux-kbuild-*` 包中取得 `usr/lib/linux-kbuild-*/scripts/sign-file`。在受控签名环境中给已完成处理的 `.ko` 文件签名，再按原格式压缩。签名后不要再去除调试信息。重新生成包内校验信息并打包，再更新产物目录的 `SHA256SUMS`。重新试装并验证签名和加载。私钥不要放入源码、补丁层、镜像或交付目录。详见 `packaging/linux/k3/debian/certs/README.spacemit-module-signing`。

## 保持自己的内核不被升级覆盖

按 Debian 的版本比较规则，`+spacemit21+dev1+acme1` 高于 `+spacemit21+dev1`，下游版本仍可能被后续的 `+spacemit22` 替换。先运行 `apt-cache policy linux-image-k3-uefi linux-base-k3-uefi`（K1 用 `linux-image-k1`）和 `apt-get -s upgrade` 检查实际候选。

- 试验期可用 `sudo apt-mark hold linux-image-k3-uefi linux-base-k3-uefi` 暂停元包升级，K1 用 `sudo apt-mark hold linux-image-k1`。验证新组合后用 `unhold` 解除。
- 产品维护时从[自建软件源](../system_integration/self_hosted_software_source.md)发布配套包，核对优先级。跟踪上游安全修复，在新基线上重建补丁层并验证启动和回退。
