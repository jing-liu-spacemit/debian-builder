---
sidebar_position: 3
---

# 编译和试装内核

板子已经能启动 Debian，只缺一个驱动？本例给 K3 或 K1 开启虚拟 CAN（Controller Area Network，控制器局域网）接口 `vcan`。只加一行配置就能验证，手边没有总线设备也能做。**现有系统、设备树和启动固件都可以保留。**

先在**板子上**运行 `modinfo -n vcan`。如果已经显示模块路径，先[试用驱动](#验证驱动)，能用就可以结束。

下面从 GitHub 发布标签编译。已有内核包可从[板上试装](#在板子上试装)开始。需要保留 v1.0.1 的驱动修复时，跳到[配套源码](#用-v101-配套源码重做)。

## 1. 看要改的那一行

在[制作器目录](development_environment.md)打开 Bash。K1 把第一行改为 `BOARD=k1`。下面的预览不用下载源码，也不需要管理员权限。

```bash
BOARD=k3
case "$BOARD" in
    k3) TAG=k3-br-v1.0.11 ;;
    k1) TAG=k1-bl-v2.2.11-release ;;
esac
./builder kernel "$BOARD" --bsp-tag "${TAG:?}" --layer examples/vcan --dry-run
```

核对平台、包版本末尾的 `+bsp1+vcan1` 和 `Source` 行。K3 的提交号以 `010bb57f` 开头，K1 以 `31c449ae` 开头。**后续预览、准备源码和编译都要保留同一个 `--bsp-tag`。**

`examples/vcan/linux/k3/kernel.config`（K1 用 `linux/k1/`）只有一行 `CONFIG_CAN_VCAN=m`。`m` 表示编成可按需加载的模块。`examples/vcan/layer.json` 里的 `+vcan1` 用来区分这次改动和原版。

## 2. 编译内核包

在同一终端继续。若换了终端，先重做[第 1 步](#1-看要改的那一行)。预留至少 35 GiB（Gibibyte，吉比字节）空间。路径含空格或冒号时，加 `--work "$HOME/kernel-work"` 指定不含这两种字符的目录。

下面用 Debian 13 x86-64 电脑交叉编译，首次用 `--setup` 安装工具，需要管理员权限。在 `riscv64` 上原生编译时去掉 `--cross`。离线时先[备齐文件并替换参数](development_environment.md#离线前要准备什么)。

编译 K3 时，建议给链接阶段留出 12 GiB 内存。用容器时请先核对容器的[内存上限](kernel_reference.md#编译进程被终止)。

```bash
kernel_dir="out/kernel-${BOARD:?}-bsp-vcan"
./builder kernel "${BOARD:?}" --bsp-tag "${TAG:?}" --layer examples/vcan \
    --cross --setup --jobs 2 --output "$kernel_dir"
```

`--jobs 2` 同时运行两个编译任务。编译可能需要数小时。看到 `3/3` 后，把打印出的 `tail -f` 命令复制到另一个终端，就能跟踪 `build.log`。在**看日志的终端**按 `Ctrl+C` 退出查看。失败时按[清理和重试](package_lists.md#构建失败后怎么办)处理。

编译完成后在同一终端检查产物。请保留整个 `kernel_dir`，后面[换入系统镜像](integrate_image.md#更换内核)时可以直接用。

```bash
(
    set -eu
    cd "${kernel_dir:?}"
    grep -E '^(source_tag|source_commit|version)=' BUILD-INPUTS.txt
    ./kernel-on-board "$BOARD" verify --module vcan
)
```

- **K3**　包版本是 `6.18.3-1+spacemit21+dev1+bsp1+vcan1`，驱动在 `linux-image-6.18.3+deb13+18-k3-uefi` 里。
- **K1**　包版本是 `6.6.63-1+spacemit17+bsp1+vcan1`，驱动在 `linux-image-6.6.63+deb13+17-k1` 里。

最后应看到 `vcan.ko` 或它的压缩文件。找不到时先查[配置是否生效](#常见问题)。

## 在板子上试装

请在运行 SpacemiT Debian 13 的目标板上试装。先备份系统并确认能恢复。把**整个产物目录**复制到板上主目录，保留执行权限。只用自己构建或信任的包和脚本。

在**板上**打开 Bash。下面用刚复制的 `kernel-k3-bsp-vcan`，K1 改第一行。若你用过其他 `--output`，把第二行的目录名换成实际复制的目录，重启后也用同一个。

```bash
BOARD=k3
tool="$HOME/kernel-$BOARD-bsp-vcan/kernel-on-board"
"$tool" "$BOARD" plan
```

`plan` 只模拟安装。核对 `Directory` 是刚复制的目录，`Target` 是想试的内核。K3 应列出四个本地包，K1 两个。`upgrade` 表示升级，`reinstall` 表示重装同版。看到 `downgrade` 请先看[恢复旧内核](#恢复旧内核)。

<details>
<summary>第一次换内核，想保留发行版的内核包？</summary>

趁原内核还在运行，在安装前用普通用户执行下面的命令。它会从板上已配置的软件源下载与当前安装版本一致的启动包。请使用可信的软件源。

```bash
"${tool:?}" "${BOARD:?}" save --directory "$HOME/kernel-$BOARD-original"
```

K3 应显示 `Saved 4 kernel packages`，K1 为 `Saved 2 kernel packages`。把整个新目录留在板上，再备份到另一台机器，供[恢复旧内核](#恢复旧内核)使用。已有目录不会被覆盖。

这一步只保存软件源中的内核包。若原版已下架、没有网络或内核是自己编的，请保留原产物或能启动的旧系统盘。无论哪种方式，都请另备恢复介质。

</details>

确认安装计划和恢复办法后，在原终端运行下面的命令。

```bash
"${tool:?}" "${BOARD:?}" install
```

### 重启前核对启动文件

`install` 安装后会自动检查模块目录、内核、初始内存文件系统和 GRUB（GRand Unified Bootloader，启动加载器）菜单。K1 还会检查 `esos.elf`。要单独复查，用 `"$tool" "$BOARD" check`。

**看到 `Checked` 后核对启动项里的 `root=` 指向目标盘。** 记下目标内核和产物目录。检查失败时保持当前系统运行，先排查。确认无误后用 `sudo reboot` 重启，在启动菜单选择记下的版本。默认项可能仍指向其他内核。重新登录后，按之前的板型和版本再次设置头两行。

```bash
BOARD=k3
tool="$HOME/kernel-$BOARD-bsp-vcan/kernel-on-board"
"$tool" "$BOARD" running
```

核对实际根卷和内核版本。两次定制的 `uname -r` 可能相同。比如已经装了 `+vcan2`，`uname -v` 里却还是 `+vcan1`，说明旧内核仍在运行。`running` 会报错。先检查是否已经重启、选对了启动盘和菜单项。

`uname -v` 最多显示 64 个字节。版本太长或没有写进内核时，工具会提示 `Cannot confirm`。此时无法靠版本号判断。请继续验证这次改动。

### 验证驱动

在板上创建一个临时接口。下面的命令只会删除它自己成功创建的接口。

```bash
sudo modprobe vcan &&
    sudo ip link add vcan-test0 type vcan && {
        sudo ip link set vcan-test0 up
        ip -details link show vcan-test0
        sudo ip link del vcan-test0
    }
```

看到 `vcan-test0`、`UP` 和 `vcan` 就验证了驱动。**只需在这台板上启用驱动，到这里就完成了。** 要把它预装到下一批设备，再[把新内核装进出厂镜像](integrate_image.md#更换内核)。

<details>
<summary>不用接线，发一帧数据再读回来（选做）</summary>

板上有 Python 3 就能试。这个例子新建一个虚拟接口，发送 `vcan-ok!`，再用另一个套接字接收。退出时会清理这次创建的接口。

```bash
(
    set -eu
    dev="vcan$$"
    sudo modprobe vcan
    sudo modprobe can-raw
    sudo ip link add "$dev" type vcan
    trap 'sudo ip link del "$dev"' EXIT
    sudo ip link set "$dev" up
    python3 - "$dev" <<'PY'
import socket
import struct
import sys

address = (sys.argv[1],)
frame = struct.pack("=IB3x8s", 0x351, 8, b"vcan-ok!")
can = (socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
with socket.socket(*can) as rx, socket.socket(*can) as tx:
    rx.settimeout(2)
    rx.bind(address)
    tx.bind(address)
    tx.send(frame)
    ident, size, data = struct.unpack("=IB3x8s", rx.recv(16))
    if (ident, size, data) != (0x351, 8, b"vcan-ok!"):
        raise SystemExit("Unexpected CAN frame")
    print(hex(ident), data.decode())
PY
)
```

看到 `0x351 vcan-ok!` 就说明虚拟接口收发正常。要验证真实控制器、引脚和收发器，还需要在自己的板子上接线测试。

接口已经显示 `UP`，Python 却报 `Address family not supported by protocol`？先确认上面的 `modprobe can-raw` 成功。`vcan` 提供虚拟接口，`can-raw` 提供收发帧用的协议。自己精简过内核时，检查 `CONFIG_CAN` 和 `CONFIG_CAN_RAW` 是否为 `y` 或 `m`。

</details>

### 恢复旧内核

**新内核起不来时**，先在启动菜单选旧内核。同名包会原位替换，旧启动项可能也不可用。这时请[恢复系统备份](../image.md#刷机)。

**系统还能启动时**，用刚才 `save` 保存的目录恢复。K1 改为 `BOARD=k1`。要回到上一次自编版本，把 `kernel-$BOARD-original` 改成上次的完整产物目录名。

```bash
BOARD=k3
old="$HOME/kernel-$BOARD-original/kernel-on-board"
"$old" "$BOARD" plan
```

确认目录、目标版本和 `downgrade` 后执行回退。若显示 `reinstall`，先核对已安装版本和启动项。

```bash
"${old:?}" "${BOARD:?}" rollback
```

看到 `Checked` 并确认根卷无误后重启，手动选择旧内核。默认项可能仍指向新版。重新设置 `BOARD` 和 `old`，运行 `"$old" "$BOARD" running`，核对版本、根卷和外设。

旧目录里有 `BUILD-INPUTS.txt` 和 `SHA256SUMS`，想用新版试装工具？在新版目录运行 `./kernel-on-board k3 plan --directory ../旧目录名`。确认后把 `plan` 换成 `rollback`，重启后换成 `running`。K1 改用 `k1`。

## 换成自己的驱动

还不知道配置名？先看[从网卡找到内核选项](kernel_reference.md#从网卡找到内核选项)。

回到编译机的制作器目录，沿用[第 1 步](#1-看要改的那一行)的 `BOARD` 和 `TAG`。把自己的配置放在 `$HOME/my-kernel`，已有目录时沿用原副本。

```bash
echo "${BOARD:?}  ${TAG:?}"
test ! -e "$HOME/my-kernel" && cp -R examples/vcan "$HOME/my-kernel"
```

使用[示例容器](development_environment.md#在-x86-电脑上操作)时，主机上的 `debian-data/my-kernel` 就是容器里的 `$HOME/my-kernel`。已有配置时，把它复制到这个挂载位置。

将 `$HOME/my-kernel/linux/k3/kernel.config`（K1 用 `linux/k1/`）里的示例行替换成所需的配置和依赖项，每行写一项。每次构建都从参考配置开始。还要用 `vcan` 就保留原来那一行。打开 `$HOME/my-kernel/layer.json`，改名称和维护者。本例把 `version_suffix` 从 `+vcan1` 改成 `+vcan2`，以后每次发布递增数字并换一个输出目录。

先看预览，确认 `Source` 和第 1 步一致、版本以 `+bsp1+vcan2` 结尾，再编译。下面用 x86-64 电脑，`riscv64` 去掉 `--cross`。首次编译可加 `--setup`。

```bash
./builder kernel "${BOARD:?}" --bsp-tag "${TAG:?}" --layer "$HOME/my-kernel" --dry-run
```

```bash
./builder kernel "${BOARD:?}" --bsp-tag "${TAG:?}" --layer "$HOME/my-kernel" \
    --cross --jobs 2 --output "out/kernel-$BOARD-bsp-vcan2"
```

首次从参考系统做自己的产品时，可以从 `+box1` 开始。已经装过 `+vcan1` 的板子上，同一内核基线的 `+box1` 会被当成降级。改前缀前用 `dpkg --compare-versions` 比较完整版本。

要改驱动代码，先[试改一处驱动源码](kernel_reference.md#试改一处驱动源码)。
要按标签的默认配置编译，见[单独编译内核](maintain_sources.md#单独编译内核)。

### 只检查打包文件

沿用第 1 步的变量。以下命令会校验源码、加入配置并生成打包文件，不生成安装包。

```bash
./builder kernel "${BOARD:?}" --bsp-tag "${TAG:?}" --layer examples/vcan \
    --prepare-only --setup --output "out/source-$BOARD-$TAG"
```

在打印出的源码目录查看 `debian/control` 中的 `linux-image-` 条目。正式编译会重新准备源码，请将改动保存在外部配置或补丁中。需要开发头文件或完整打包时，用 [`riscv64` 原生编译](development_environment.md#什么时候需要编译环境)。如果已备好全部工具，用 `--no-deps` 替换 `--setup` 可在缺依赖时直接停止。

## 用 v1.0.1 配套源码重做

使用本版制作器和[配套源码](development_environment.md#按需取得源码)，沿用参考版的驱动修复。K3 的开发源码提交以 `7ceb9535` 开头，K1 以 `efee05b3` 开头。这条路线先用 `kernel` 生成包，再用 `image` 装到 v1.0.1 系统里。两步都不需要 `--bsp-tag`。

在 x86-64 电脑上进入制作器目录。K1 将第一行改成 `BOARD=k1`。已经下载了 K3 开发源码时，先用 `./builder sources kernel-k3 --offline` 核对归档。先预览，确认提交和版本后再编译。在 `riscv64` 上去掉 `--cross`。

离线时先[准备配套归档和打包文件](development_environment.md#离线前要准备什么)。

```bash
BOARD=k3
./builder kernel "$BOARD" --layer examples/vcan --dry-run
```

```bash
./builder kernel "${BOARD:?}" --layer examples/vcan --cross --setup --jobs 2 \
    --output "out/kernel-$BOARD-vcan1"
```

编译完成后，在制作器目录检查结果。括号里的命令只在检查时切换目录。

```bash
(cd "out/kernel-${BOARD:?}-vcan1" && ./kernel-on-board "$BOARD" verify --module vcan)
```

检查通过后，可以[直接试装](#在板子上试装)，也可以[装进 v1.0.1 系统包](integrate_image.md#更换内核)。

要继续改驱动，在独立目录里保存这份源码的配置和补丁。下面的命令只在第一次使用时执行。

```bash
test ! -e "$HOME/my-kernel-v101" &&
    cp -R examples/vcan "$HOME/my-kernel-v101" &&
    sed -i 's/+vcan1/+vcan2/' "$HOME/my-kernel-v101/layer.json"
```

在 `$HOME/my-kernel-v101` 里修改 `linux/k3/kernel.config` 或 `linux/k1/kernel.config`。沿用配套源码，先准备目录并核对补丁。

```bash
./builder kernel "${BOARD:?}" --layer "$HOME/my-kernel-v101" --prepare-only --setup \
    --output "out/source-$BOARD-v101"
```

进入打印出的源码目录，运行 `dpkg-source --before-build .` 验证补丁，再回到制作器目录。编译时继续使用同一个目录，不要混入另一标签的补丁。

```bash
./builder kernel "${BOARD:?}" --layer "$HOME/my-kernel-v101" --cross --jobs 2 \
    --output "out/kernel-$BOARD-vcan2"
```

按[板上试装](#在板子上试装)选择刚编好的目录。
要[制作系统包](integrate_image.md#更换内核)，使用 `--release v1.0.1` 和本节的输出目录。

## 常见问题

### 编译前和编译中

- **提示 `add --cross` 或 `omit --cross`。** 在**编译机**运行 `dpkg --print-architecture`。`amd64` 生成启动包时加 `--cross`，`riscv64` 去掉它。只看源码时用 `--prepare-only`。

- **`--cross --no-deps` 提示缺少 `dpkg-dev`、`dh-exec` 等工具。** 在编译机上运行 `./builder setup kernel-cross`，完成后重新运行原命令。只做 K1 启动包也需要 `dh-exec`。若打包时报 `cannot run debian/linux-cpupower.install`，先用 `command -v dh-exec` 确认它已安装。

- **更新软件源时报 `Not live until` 或 `not valid yet`。** 先在板上看 `date -u`。新板的时钟可能还停在 1970 年。校时后再执行 `sudo apt-get update`，通过验签后再用 `save`。

- **下载失败或补丁没打上。** 下载和打包规则的报错看 `prepare.log`。源码补丁出现 `Hunk … FAILED` 时，在 `build.log` 找第一个失败的文件和行号，核对基线。修好后[预览并重试](package_lists.md#构建失败后怎么办)。
  预览只列出补丁。想先试打，按[验证补丁](kernel_reference.md#试改一处驱动源码)操作。

- **编译时出现 `Killed`，或最后几行只说链接失败。** [查看更早的报错和内存限制](kernel_reference.md#编译进程被终止)，再决定是否减少并行任务。

### 装包和重启后

- **包里找不到模块。** `kernel.config` 是请求值。检查驱动的配置依赖和最终的 `/boot/config-内核版本`。`=y` 表示编进内核，没有单独的 `.ko`。

- **安装后 `lsinitramfs` 或 `zstd` 报错。** 先不要重启。在板上的交互终端执行 `"$tool" "$BOARD" check`，确认它能读到**目标内核**的初始内存文件系统。仍失败时检查 `df -h /boot` 和安装日志。保留可启动的旧版本，修复后再次核对。

- **看到了 Linux 日志却挂不上根卷。** 从旧内核或恢复环境启动。用 `lsblk -f` 对照失败启动项的 `root=`。检查新内核的存储驱动是否内置或包含在对应的初始内存文件系统里。改过硬件再查[设备树](board_adaptation.md)。

- **`modprobe` 拒绝加载。** 在板上检查 `sudo dmesg` 和 `modinfo -F signer vcan`。强制验签的系统需要[受信签名](kernel_reference.md#模块签名)。
