---
sidebar_position: 6
---

# 管理预装软件包，失败后重试

两款板子都要装产品应用，只有一款需要额外工具。把应用写进 `common.list`，额外工具写进 `k3.list` 或 `k1.list`。下一批换版本时，改清单就能看清哪款产品受影响。只装一个包，仍可用 [`--deb`](integrate_image.md#在镜像中预装自己的应用)。

**清单用于安装软件和指定版本。** 从清单删掉一行，只会取消这次添加。制作器不会卸载原包已有的软件，也不会为了装新包而删除旧包。如果想去掉桌面或只留几项服务，先[自选基础软件制作系统](../system_integration/build_debian_image.md)，再导入。

构建已经失败了？直接看[怎样保留日志、清理和重试](#构建失败后怎么办)。

## 1. 先看清单，不做镜像

在 Debian 13 电脑的[制作器目录](development_environment.md)打开 Bash。先用虚构厂商 Acme 的应用做预览，这一步无需下载系统包。

第一次运行下面一段。K1 改成 `BOARD=k1`。已有 v1.0.1 原包时改成 `RELEASE=v1.0.1`。如果已经建过 `out/list-demo`，只运行前两行选平台和版本，接着预览自己的清单。

```bash
BOARD=k3
RELEASE=v1.0
(
    set -eu
    mkdir -p out
    mkdir out/list-demo
    ./builder example --output out/list-demo/packages
    cd out/list-demo
    printf '%s\n' '# All boards' 'packages/acme-release_1.1_all.deb' > common.list
)
```

在同一个终端预览。重新打开终端时请先设置 `BOARD` 和 `RELEASE`。

```bash
./builder image "${BOARD:?}" --release "${RELEASE:?}" \
    --package-list out/list-demo/common.list --output "out/$BOARD/product.tar.gz" --dry-run
```

找到 `acme-release=1.1` 和 `common.list:2`。这表示制作器读到了第二行里的安装包。`--dry-run` 只查本地文件、架构、重复项和输出路径，不安装、不下载。依赖和软件源版本在真正制镜时检查。

把第二行中的 `1.1` 改成 `1.2`，再预览一次。**同一个包只选一个版本。** 如果同时保留两行，制作器会指出冲突的两个位置。

## 2. 选择要安装的软件

### 先做一份能启动的系统包

有了刚才的 `common.list`，就可以制镜。请在制作器目录的同一终端操作，留出约 40 GiB（Gibibyte，吉比字节）空间。第一次用 `--setup` 安装工具。只想看不同板型要装什么，可以先跳到下一小节。

```bash
./builder image "${BOARD:?}" --release "${RELEASE:?}" \
    --package-list out/list-demo/common.list \
    --output "out/$BOARD/product.tar.gz" --setup
```

看到 `System image:` 后，直接[核对成品](#3-核对成品留给下一版)。如果只需要这份镜像，可以跳过下面的两个例子。

### 选做一项，给特定板型加工具

**从软件源安装。** 假设只有这款板子需要一个名叫 `hello` 的程序。第二份清单用随附的 `hello.list`，里面只有一行 `hello`。每份清单各用一次 `--package-list`。

```bash
./builder image "${BOARD:?}" --release "${RELEASE:?}" \
    --package-list out/list-demo/common.list \
    --package-list examples/acme-release/package-lists/hello.list \
    --use-apt --output "out/$BOARD/product-online.tar.gz" --dry-run
```

应同时列出 `acme-release` 和 `hello`。要真正安装，先运行一次 `./builder setup image`，然后去掉 `--dry-run` 再执行。此时需要访问镜像里配置的各个软件源。

**从本地文件安装。** 如果手边有板型专用的 `.deb`，放进 `out/list-demo/packages/`，把实际文件名写进 `out/list-demo/k3.list` 或 `out/list-demo/k1.list`。例如你的文件叫 `board-tools_2.0_riscv64.deb`，清单写成这样。

```text
# Board utility
packages/board-tools_2.0_riscv64.deb
```

```bash
./builder image "${BOARD:?}" --release "${RELEASE:?}" \
    --package-list out/list-demo/common.list \
    --package-list "out/list-demo/$BOARD.list" \
    --output "out/$BOARD/product-local.tar.gz" --dry-run
```

确认只出现这款板子的工具。准备好工具和原包后，去掉 `--dry-run` 制镜。

### 清单写法

| 清单里怎么写 | 制作器会怎么做 |
| --- | --- |
| `packages/my-app.deb` | 从清单旁的 `packages/` 取文件，路径有空格也无需加引号。命令行 `--deb` 则相对于当前工作目录。 |
| `hello` 或 `hello=2.10-5` | 加 `--use-apt` 才会在镜像内更新索引、下载指定包和依赖。示例版本请换成实际可用的版本。 |
| 空行、以 `#` 开头的整行 | 跳过。每行只写一项，注释单独占一行。没有软件要加时，省略这份清单。 |

- 默认只用镜像里已有的依赖和你给的本地包。本地包缺依赖且允许联网时，即使清单中全是 `.deb`，也可加 `--use-apt` 自动补齐。**原始系统包**仍可能需要下载。已备好原包、签名和工具时，可用 [`--offline`](development_environment.md#离线前要准备什么)，不能和 `--use-apt` 同用。
- 只用可信的 `riscv64` 或 `all` 包。包内脚本以管理员身份执行，也可能主动访问网络。完全断网时请在隔离环境里构建。内核包走[单独的内核目录](integrate_image.md#更换内核)。

## 3. 核对成品，留给下一版

在 `out/k3/` 或 `out/k1/` 核对同名文件。第一份镜像用 `name=product`。选做练习请按输出名改成 `name=product-online` 或 `name=product-local`。

```bash
(
    set -eu
    cd "out/${BOARD:?}"
    name=product
    sha256sum -c "$name.tar.gz.sha256"
    grep '^acme-release' "$name.packages.tsv"
    grep -E '^(installed|repository)=' "$name.integration.txt"
)
```

`.list` 记录**想装什么**，`.packages.tsv` 记录**实际装了什么**。`.integration.txt` 还能查原包摘要、本地安装包的版本和摘要、从软件源点名安装的包及版本。依赖会随软件源变化。需要重做同一版时，请保存原包、签名清单、所有安装包或软件源快照，以及制作器提交号。

将新系统[写入系统盘](../image.md#刷机)，启动后运行 `acme-info`。如果按第 1 步换成了 1.2，应显示 `Acme Box 1.2`。联网示例还可以运行 `hello`，确认程序能启动。

<details>
<summary>发布前，怎么知道两份镜像里哪些包变了？</summary>

如果同时做了 `product` 和 `product-online`，在制作器目录比较两份成品的清单。比较新旧版本时，换成同一板型两次构建的文件名。

```bash
(
    set -eu
    cd "out/${BOARD:?}"
    diff -u product.packages.tsv product-online.packages.tsv || test "$?" -eq 1
)
```

跳过文件名和行号。只有 `+hello` 表示第二份镜像新增了 `hello`，只有 `-hello` 表示移除。同一个包先出现 `-` 再出现 `+`，请对照版本号。没有输出表示两份包名和版本清单相同。配置、固件和文件内容还需单独核对。

</details>

<details>
<summary>下次用产品脚本，清单放在哪里？</summary>

先按[保存制镜设置](integrate_image.md#下一版怎样沿用这次设置)复制 `../my-product`。附加清单放在脚本旁的 `package-lists/`。脚本只自动读取 `common.list` 和当前板型的 `k3.list` 或 `k1.list`。应用 `acme-release` 已由脚本加入，请勿再加入清单。

例如只给 K3 安装 `hello`，把 `package-lists/hello.list` 复制为 `package-lists/k3.list`。已有 `k3.list` 时，只添加一行 `hello`，保留其他内容。核对脚本里 `board=k3`、`release` 和 `version`。如果产物已存在，请给 `name` 加上新的后缀，例如 `-tools`。

在制作器目录运行 `../my-product/build-image.sh --use-apt --dry-run`。脚本会在临时目录生成示例包，列出本次选中的应用和工具。预览后不会留下安装包或镜像。确认清单后，去掉 `--dry-run` 开始制镜。依赖都在本地时请去掉 `--use-apt`。

</details>

## 构建失败后怎么办

**先看报错最后几行。** 如果打印了 `./builder retry`，修好输入后，在原来的制作器目录直接复制那条命令就能重试。它会清理这一次的临时文件，再从头构建。无需先执行 `clean`。想先看看将用哪些参数、清理哪个目录，在这条命令末尾加 `--dry-run`。

| 看到什么 | 怎么处理 |
| --- | --- |
| `common.list:2` 或 `Missing .deb` | 回到清单对应行，检查相对路径。还没有 `run-` 目录时，修好后重跑原命令。 |
| `apt.log` 中提示需要 1.2，清单却选了 1.1 | 把原来那行改为 1.2，确认文件存在，再用报错里的 `retry`。重试会重新读清单。 |
| 内核源码准备或编译失败 | 先查 `prepare.log`。开始编译后再看 `build.log`。把临时源码中要保留的改动另存到工作目录之外，修改自己的配置或补丁后重试。 |
| 已有编好的内核，下载或制镜失败 | 保留完整的内核目录。按[复用内核](maintain_sources.md#失败后怎样继续)继续制镜。 |
| `Choose another --output`，或要换输入路径 | 保留已有成品，用新的路径重跑原命令。`retry` 沿用原参数，编译内核时可以[调整并行数](kernel_reference.md#编译进程被终止)。 |
| `Unmount … first` | 工作目录里仍有挂载。把 `findmnt -M "路径"` 中的路径换成报错里的挂载点，查清来源。确认无人使用后，由挂载者卸载，再重试。保留工作目录。 |

**想先腾出磁盘空间**，运行下面的命令列出失败的任务，不会删除文件。

```bash
./builder clean
```

从输出里复制对应的完整目录名。下面只演示一条路径，请换成你自己的。用过 `--work` 时，以报错中的路径为准。

```bash
run=build/integrate/run-20260101T000000Z-a9D1xy
./builder clean "$run" --dry-run
```

预览只有这个任务的 `scratch/` 后，可运行 `./builder clean "$run"`。日志和重试设置仍在，原始下载、配置、其他任务和成品都会保留。之后可用 `./builder retry "$run"`。

`retry` 可用于 `./builder image` 和 `./builder kernel`，包括只准备源码的 `--prepare-only`。它会创建新工作目录，沿用已安装的工具，跳过 `--setup`。用 `--work` 或给 `--prepare-only` 指定了 `--output` 时，请用报错中打印的完整路径。要重新打包应用或修改产品脚本里的版本号时，重跑产品脚本。
