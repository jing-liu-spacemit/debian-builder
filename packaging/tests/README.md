[English](README_EN.md)

# 测试制作器和自建源脚本

在 Debian 13 上进入制作器根目录。先运行下面的 Python 测试，再按修改内容选择其他测试。各命令独立运行，逐条检查返回值。下面的自动测试只用临时目录，结束时删除自己创建的
文件，不联网。用 `--k3-source-tree`/`--k1-source-tree` 给出的源码树只读取，需要改动时
测试会先复制到临时目录，不会改动你的源码。

**用普通用户运行。** 只有根文件系统测试需要管理员权限，请在可以丢弃的测试环境中运行。末尾的实际编译和制镜步骤需要另外准备源码或联网下载。

```bash
python3 -B -m unittest discover -s packaging/tests
packaging/tests/run-build-package-test.sh
sudo packaging/tests/run-rootfs-delta-test.sh
packaging/tests/run-rsync-fallback-test.sh
packaging/tests/run-new-board-layer-test.sh
```

## 选择要运行的测试

- **`test_kernel_packaging.py`**　用临时归档还原两板打包目录，验证缺少缓存、摘要不符和越界路径会停止。

- **`test_builder.py`**　命令帮助、安装依赖前的检查、发行清单和摘要、输出保护、示例包、内核和固件输入检查。普通用户，需要 Python 3、`dpkg-deb`、`gpgv` 和标准命令行工具。

- **`test_bsp.py`、`test_firmware_bsp.py`**　用本地测试仓库检查公开标签对象、完整提交、补丁重放和断网缓存。另查制镜失败后复用原内核，以及 U-Boot 两个分区同时替换。无需网络或实板。

- **`test_workflows.py`**　多清单组合、软件源刷新配置、包来源与重复项、内核包和启动菜单核对、清理和重试、失败时保留已有成品。普通用户，需要 `apt-config` 和 `dpkg-deb`。使用临时软件包，模拟板上安装。

- **`test_rootfs.py`**　用小型归档检查普通和压缩格式、目录层级、内核与平台是否匹配、启动文件、K1 小核固件和重试时的输入摘要。普通用户可离线运行。

- **`test_archive.py`**　用临时命令记录 `aptly` 调用。检查帮助和错误参数不会触发仓库操作，并核对添加包和发布时使用的日期和参数。无须配置真实仓库。

- **`run-build-package-test.sh`**　`build-package.sh` 的源码准备、补丁层、control 生成、源码获取方式。普通用户即可。

- **`test_firmware_pack.py`**　单组件取件、构建版本、交叉编译参数和 K1 依赖检查、离线组包、文件替换、摘要、板型和分区边界。普通用户，用小型测试文件，无需真实固件或板卡。

- **`run-rootfs-delta-test.sh`**　`integrate-image.sh` 不挂载导出、写回根卷的辅助程序 `lib/rootfs_delta.py`。需要 root 和 e2fsprogs 1.47 以上（Debian 13）。

- **`run-rsync-fallback-test.sh`**　`build-kernel.sh` 编译时代替本地 rsync 拷贝的 `lib/rsync-fallback/rsync`。需要能正常本地拷贝的 rsync 作对照，不要在 SpacemiT Studio 实例里运行。

- **`run-new-board-layer-test.sh`**　`new-board-layer.py` 的示例层、派生板补丁与编出的设备树（DTB，device tree blob，设备树二进制）、machdb 摘要和各种拒绝提示。需要 K3/K1 内核源码，见下节。

`run-build-package-test.sh` 依赖 `git`、`python3`、`dpkg-parsechangelog`（`dpkg-dev`）、`make`、
`patch`、`tar` 和 `gzip`。`run-new-board-layer-test.sh` 依赖 `python3`、`tar`、`patch`、
`gcc` 或 `cpp`（两者有一个即可）、`dtc`、`diff`、`grep` 和 `sed`；`dtc` 由
`device-tree-compiler` 包提供。

## run-build-package-test.sh 的检查项

测试先构造一个带自己 `debian/` 的上游源码仓库，再构造一个临时打包仓库（含若干演示组件和
补丁层），把 `build-package.sh` 复制进去提交，然后逐项运行 `--prepare-only`：

- 正常准备：源码树里的 `debian/` 来自打包目录，上游自带的 `debian/` 已不在；原始源码包排除了
  上游 `debian/`；`BUILD-INPUTS.txt` 记录源码提交、制作器提交和打包子目录树对象。
- 补丁层：源码补丁复制进 `debian/patches/` 并写在 `series` 末尾；changelog 顶部版本带上后缀，
  原有记录保留。
- 打包补丁：相对路径的补丁层也能打上；changelog 记录打包补丁数量；改 `debian/` 以外文件的
  补丁被拒绝并报出路径；对不上的补丁报中文错误。
- control 生成：分别用 `debian/ci-prepare-control` 和 `debian/rules` 的 `debian/control-real`
  生成，并且发生在补丁层改版本之后；两种入口都没有时报中文错误。
- 源码获取：`file://` 地址按远端仓库缓存到 `PACKAGING_SOURCE_CACHE`；`orig_tarball` 摘要
  正确时直接使用（仓库地址无效也不影响），记录 `source_origin=orig_tarball`；摘要不符时
  `--source tarball` 报错，默认模式退回 Git。
- 输入错误：组件不存在、组件缺少 `debian/` 都返回非零并给出中文提示。

## run-rootfs-delta-test.sh 的检查项

造一个 64 MiB 的 ext4 镜像，含硬链接（两个和三个名字）、扩展属性、不同属主、属主不是 root
的符号链接、setuid/setgid 程序、粘滞位目录、setgid 目录、FIFO（First In, First Out，命名管道）、
字符设备和带空格的路径。

- 导出：`rootfs_delta.py export` 导出的目录树与造镜像用的原始目录逐项相同（类型、含
  setuid/setgid/粘滞位的权限、属主、大小、链接目标、设备号、硬链接分组）。
- 写回：在目录里修改、删除、新建文件、目录、符号链接、硬链接和扩展属性，替换 setuid 程序，
  替换原有硬链接中的一个，给未改动的文件新加一个硬链接名，把目录换成同名文件，再用
  `rootfs_delta.py apply` 写回。
- 检查：`e2fsck -fn` 通过；重新导出后与修改后的目录逐项相同、文件内容相同；`/tmp`、`/dev`
  下的改动没有写回；再直接用 `debugfs stat` 读镜像核对特殊权限、链接数、共用 inode、
  设备文件、符号链接属主和扩展属性。

## run-rsync-fallback-test.sh 的检查项

同一份源目录（嵌套目录、只含非 `.h` 文件的目录、空目录、带空格的名字、符号链接、悬空链接、
硬链接、FIFO、只读和 setgid 目录、秒以下的修改时间）分别用真正的 rsync 和替代脚本拷贝，
在 umask 022 和 077 下逐项比较类型、权限、属主、大小、链接目标、硬链接数和退出状态，
归档写法还比较修改时间：

- 内核用到的两种写法：`rsync -a 源/ 目标` 和头文件筛选
  `rsync -mrl --include='*/' --include='*\.h' --exclude='*' 源 目标`，源带和不带结尾 `/`、
  目标存在和不存在、上级目录不存在、没有 `.h`、源目录只读。
- 目标里已有指向别处的符号链接时被替换，链接指向的文件不被改写。
- 不认识的写法（规则顺序不同、源不带 `/`、`--delete`、多个源、远程路径、目标在源里面）
  原样交给真正的 rsync，前面加 `--no-inc-recursive`。
- `REAL_RSYNC` 写成裸名字、指向替代脚本自己或不存在的路径时，仍能找到真正的 rsync，不会
  无限循环。

## run-new-board-layer-test.sh 的检查项

内核源码有两种给法。默认读 `PACKAGING_SOURCE_CACHE`（不设置时是
`${XDG_CACHE_HOME:-$HOME/.cache}/debian-packaging-sources`）里 `orig/` 下的
`linux-spacemit_6.18.3.orig.tar.xz` 和 `linux-spacemit_6.6.63.orig.tar.gz`，只解出
`arch/riscv/boot/dts`、`include/dt-bindings`、`include/uapi/linux/input-event-codes.h` 和
`scripts/dtc/include-prefixes` 到临时目录。K3 还会取 `arch/riscv/configs/k3_bianbu_defconfig` 核对示例驱动。也可以用 `--k3-source-tree`、`--k1-source-tree`
直接指向 `build-package.sh --prepare-only` 准备好的原始源码目录。请使用尚未应用示例补丁的目录，否则生成同名设备树时会停止。两种源码都没有时脚本打印取得源码的方法并以 2 退出。只有 K3 或只有 K1 时，跳过另一侧并明确提示。

- K3 示例检查参考配置未启用的 `asix` 驱动是否被设为模块，比较 `patch-layer/example-k3-board` 重新生成的补丁层与提交的 `layer/` 是否逐字节相同。编译后还要[检查内核包里的模块](../../docs/zh/development/board_adaptation.md#k3-示例)。
- K3 派生板：`.dts` 的子目录 helper 用 `../k3-camera.dtsi` 引用内核文件；生成的源码补丁能
  `patch -p1 --fuzz=0` 打上，板级 DTB 按内核 `scripts/Makefile.dtbs` 的规则用同样的 cpp+dtc
  参数编出（参数由测试脚本硬编码，不读取内核 Makefile），machdb 的 `Compatible:` 等于 DTB
  的第一个 compatible，`SOURCE.json` 里 `machdb.txt` 的 sha256 与打完补丁的文件一致。
- 与内核逐字节相同的本地 dtsi 被丢弃，源码补丁里不再重复新增它。
- K1 派生板：保留 `spacemit,k1-x`，不传 `--firmware-model`；打包补丁把
  `stubble-image.py` 的 K1 板型换成这块新板。
- 拒绝输入：重复 compatible、继承参考板的 model、固件 model 已在 machdb、绝对路径
  `#include`、空的 include 文件、文件名含空格、`--dts` 符号链接指向非 `.dts`、`.dts`
  位于内核源码树内、非空的 `--output`、不存在的 `--include`、子目录 `--include` 与板名
  同名、符号链接子目录里的本地文件、model 只有空白、`--output` 为 `.`、`--output` 是
  符号链接，每种都检查中文提示里的关键片段。

## 怎样判断测试结果

检查测试末尾的通过数和失败数。核对两板时要同时准备两份原始内核源码，并检查输出中是否有跳过的项目。测试不会给实际产品签名，也不会刷板。

## 在普通电脑上实际交叉编译

单元测试会检查参数和重试逻辑。更换内核打包规则或交叉编译依赖时，还要在干净的 Debian 13 `amd64` 环境中从头编译。首次安装工具和下载源码需要联网。使用普通用户，在仓库根目录打开 Bash。一次只编一款板，K1 把第一行改为 `BOARD=k1 TAG=k1-bl-v2.2.11-release`。

```bash
BOARD=k3 TAG=k3-br-v1.0.11
(
    set -eu
    out="out/test-$BOARD-vcan1"
    ./builder kernel "$BOARD" --bsp-tag "$TAG" --cross --layer examples/vcan --setup --jobs 2 --output "$out"
    cd "$out"
    sha256sum -c SHA256SUMS
    grep -x 'kernel_build=cross' BUILD-INPUTS.txt
    grep -x "source_tag=$TAG" BUILD-INPUTS.txt
    ./kernel-on-board "$BOARD" verify --module vcan
)
```

K3 应有四个启动包，K1 应有两个。检查 `vcan.ko` 的路径和包版本。用 `--no-deps` 在已装齐工具的机器上复测时，去掉 `--setup` 并换一个空输出目录。缺少工具时应在编译前提示。验证重试时，在自己的补丁副本中制造一处无法应用的改动。失败后修正补丁，先用报错中的 `./builder retry` 命令加 `--dry-run` 核对 `--cross` 和工作目录，再重试。确认第一次的日志仍在。

## 验证一份真实镜像

本例中的 Acme 是虚构的厂商，英文单词 *acme* 意为“顶峰”。示例应用 `acme-release` 提供 `acme-info` 命令，用来查看产品名和版本。

在 Debian 13 上按[预装应用教程](../../docs/zh/development/integrate_image.md)从原始系统包制作一份带应用的系统包。按[下一版怎样沿用这次设置](../../docs/zh/development/integrate_image.md#下一版怎样沿用这次设置)练习制作应用 1.1 和 1.2 两版镜像。核对两版成品摘要和软件包清单，刷写后验证启动、运行 `acme-info` 并恢复原系统。改过内核时还要核对启动菜单、运行中的内核、设备树和受影响的外设。测试报告写明平台、硬件修订、原包名、制作器提交、修改项和实际验证范围。

测试[根文件系统导入](../../docs/zh/system_integration/import_rootfs.md)时，分别准备带内核的归档和只有基础包的归档。核对错平台和缺内核的预览提示，再用匹配内核生成系统包。启动后确认自己的账号、文件权限、内核、两个挂载点和输入摘要。K1 还要核对初始内存盘里的 `esos.elf`。
