[English](README_EN.md)

# 打包文件参考

要运行制作器，请从[仓库首页](../README_CN.md)选任务。这里回答改哪个文件、怎样解释版本，以及如何核对一次构建。下文路径相对 `packaging/`。

| 想改什么 | 文件 | 作用 |
| --- | --- | --- |
| 内核基线 | [K3](linux/k3/README.md) · [K1](linux/k1/README.md) | 每个平台的 `sources.json` 选源码，`debian.patch` 和 `debian/` 保存本地改动 |
| 公开标签 | `patch-layer/bsp/` · [K3](patch-layer/bsp/linux/k3/source.json) · [K1](patch-layer/bsp/linux/k1/source.json) | 记录各仓库的标签、完整提交和要应用或跳过的补丁 |
| 产品配置和驱动 | [示例](../examples/vcan/layer.json) · [补丁层](#补丁层) | `--layer` 引入你的改动，便于更新基础版本 |
| 板名和外设 | [K3 示例](patch-layer/example-k3-board/README.md) · [K1 示例](patch-layer/example-k1-board/README.md) | `new-board-layer.py` 根据输入生成板级补丁 |
| 启动固件的包版本或依赖 | `{edk2-spacemit,u-boot,opensbi}/<平台>/debian/` 和 `esos/k3/debian/` | 组件源码在[固件工作目录](../docs/zh/development/firmware_customization.md)，这里保存打包规则 |

`build-kernel.sh` 负责编译和收集内核包。`build-package.sh` 负责准备源码、应用打包规则和补丁。需要分步检查时，见[手工编译内核](../docs/zh/development/kernel_reference.md#手工编译内核)。`integrate-image.sh` 将选好的软件和内核装入系统包。改过工具后请按[测试说明](tests/README.md)验证。

## 准备内核打包文件

第一次运行 `./builder kernel` 时，制作器按 [upstream.json](linux/upstream.json) 取回 Debian 内核打包文件和 Ubuntu 的 stubble 源码，逐个核对摘要。K3 使用 Debian 的 `6.18.3-1` 打包规则，K1 使用 `6.6.15-2`。实际编译的内核版本仍由各自的 `sources.json` 决定。

**准备离线编译时**，除了内核源码，还要在联网时从制作器根目录运行下面的命令。K1 把 `k3` 换成 `k1`。

```bash
python3 -B packaging/lib/kernel_packaging.py k3
python3 -B packaging/lib/kernel_packaging.py k3 --offline
```

第一条只准备打包文件，第二条断网也能核对。换机器时一并复制源码缓存中的 `packaging/`，默认位置为 `~/.cache/debian-packaging-sources/packaging/`。设置了 `PACKAGING_SOURCE_CACHE` 时，使用其下的 `packaging/`。摘要不符时先移走提示的文件，再联网运行第一条命令。

**查看完整规则**，在 `./builder kernel` 命令中加 `--prepare-only`，进入输出所示源码目录查看 `debian/`。制作器先应用本板的 `debian.patch`，再复制本地文件并还原 stubble。仓库里的 `debian/changelog` 只保留本地版本记录，打包时原样接回 Debian 的历史。此后才应用用户补丁层。构建记录的 `kernel_packaging_manifest_sha256` 可与 `sha256sum packaging/linux/upstream.json` 对照。

## sources.json 字段

完整示例见 [sources.example.json](sources.example.json)。仅使用归档时，同时省略 `repository` 和 `branch`，并提供匹配的 `orig_tarball`。

| 字段 | 说明 |
|---|---|
| `source` | Debian 源码包名，只能包含小写字母、数字和 `+ . -`。 |
| `upstream_version` | 上游版本，例如 `6.18.3`。不能包含连字符。 |
| `debian_revision` | Debian 包版本中最后一个连字符之后的部分。 |
| `repository` | 源码仓库地址，或本机可读的克隆目录。 |
| `branch` | 分支名。只有在本地缓存缺少提交时才会按这个分支获取。 |
| `commit` | 完整提交号，40 位或 64 位十六进制。短号和分支名会被拒绝。 |

例如，K3 开发包版本为 `6.18.3-1+spacemit21+dev1`，`upstream_version` 填 `6.18.3`，`debian_revision` 填 `1+spacemit21+dev1`。

以下两项控制源码的取得方式。

- `orig_tarball`　与 `commit` 对应的源码归档，见下。
- `additional_sources`　附加原始源码包列表，见下。

`orig_tarball` 给出 `url`（也接受本机路径或 `file://`）、`sha256` 和对应的 `commit`。
K3 开发归档约 230 MiB（Mebibyte，兆字节，每单位为 1,048,576 字节），K1 约 315 MiB。缓存位置为源码缓存目录下的 `orig/`。
自动模式优先使用与提交对应的归档。K3 仅提供归档，获取失败时请检查 `kernel-k3` 的签名和缓存。
K1 配置了仓库，在归档不可用或提交不同时可改从 Git 获取。
`--source tarball` 只使用归档，`--source git` 要求配方中有仓库和分支。

`new-board-layer.py` 默认读取同一归档中的设备树，也可用 `--source-tree` 指定已准备好的内核目录，或用 `--bsp-tag` 选择公开标签。

`additional_sources` 中每一项对应一个额外的原始源码包。

| 必填字段 | 说明 |
|---|---|
| `name` | 用在文件名里的短名，只能包含小写字母、数字和 `+ -`。 |
| `prefix` | 解包到源码树的哪个相对目录，例如 `edk2-platforms`。 |
| `repository` | 附加源码的仓库地址或本地克隆目录。 |
| `branch` | 附加源码的分支名。 |
| `commit` | 附加源码的完整提交号。 |

构建时生成的原始源码包命名遵循 Debian 源码包格式 3.0 (quilt) 的约定。

```
<source>_<upstream_version>.orig.tar.gz
<source>_<upstream_version>.orig-<name>.tar.gz
```

主源码包解包成 `<source>-<upstream_version>/`，附加源码包按各自的 `prefix` 解到该目录下。
每个附加仓库单独登记，分别写完整提交。只改内核配置或设备树时无需填写附加源码。

`repository` 可以写成本机已有的目录，脚本直接读取。其他写法（`https://`、`ssh://`、`file://`
等）都当作远端仓库，第一次构建会在本机缓存一份裸仓库，默认放在
`$XDG_CACHE_HOME/debian-packaging-sources`（没有设置 `XDG_CACHE_HOME` 时是
`~/.cache/debian-packaging-sources`）。可以用环境变量 `PACKAGING_SOURCE_CACHE` 换一个位置。
缓存里没有目标提交时，脚本先只获取这一个提交，网络中断时重试。服务器不支持按提交号获取或
多次失败时，再按 `branch` 获取完整历史（原缓存是浅克隆时一并补齐）。脚本不会修改任何人的工作树。

`--offline` 使用已核对的本地归档、标签缓存或仓库。它不会安装依赖。只想校验一份下载的源码资料，见[按需取得源码](../docs/zh/development/development_environment.md#按需取得源码)。

## 补丁层

把自己的改动放进独立的补丁层目录。打包目录
随 SpacemiT 版本更新时，补丁层仍然是几个清楚的补丁文件，便于合并和长期维护。

```
<补丁层>/
├── layer.json
└── <组件>/<板型>/
    ├── *.patch               # 源码补丁，追加到 debian/patches/series 末尾
    ├── kernel.config         # 可选，仅内核。可单独使用
    └── debian/*.patch        # 可选：打包补丁，直接改 debian/ 下的打包规则
```

下面列出 `layer.json` 的字段。

| 字段 | 说明 |
|---|---|
| `name` | 补丁层名称，会写进 changelog。 |
| `version_suffix` | 版本后缀，以 `+` 或 `~` 开头，后面只能有字母、数字和 `+ . ~`，例如 `+acme1`（Acme 是虚构的示例厂商）。`new-board-layer.py` 的 `--suffix` 更严格，只接受 `+` 开头、后面是字母、数字和点。 |
| `components` | 适用的组件列表。当前组件不在列表里时脚本会报错。 |
| `boards` | 适用的板型列表。当前板型不在列表里时脚本会报错。 |
| `maintainer` | 维护人，写成 `Name <email>`，会作为 changelog 的落款。 |
| `description` | 可选说明。 |

构建时按以下顺序处理补丁。

1. **打包补丁** `<组件>/<板型>/debian/*.patch` 按文件名顺序直接打到 `debian/` 上。只允许改
   `debian/` 下除 `changelog` 以外的文件（版本由 `version_suffix` 决定），不允许偏移和模糊匹配，
   对不上就报错。它们在生成 `debian/control` 之前打上，所以可以改内核配置、要封装的设备树
   清单等决定包内容的文件。
2. **源码补丁** `<组件>/<板型>/*.patch` 复制进 `debian/patches/`，追加到 `series` 末尾，
   文件名与已有补丁重名时报错。它们在运行 `dpkg-buildpackage` 时由 `dpkg-source` 应用，
   和普通 Debian 补丁一样。
3. 如有 `linux/<板型>/kernel.config`，在打包补丁生效后，将它追加到对应内核配置。每行一项，
   例如 `CONFIG_CAN_VCAN=m` 或 `# CONFIG_CAN_VCAN is not set`。保留输入文件，摘要写入
   `BUILD-INPUTS.txt` 的 `kernel_config_sha256`。选项仍受内核配置依赖约束，需检查最终产物。
4. 在 `debian/changelog` 顶部加一条记录，版本为原版本加 `version_suffix`，例如
   `6.18.3-1+spacemit21+dev1` 变成 `6.18.3-1+spacemit21+dev1+acme1`，并写明打包补丁和源码补丁的数量。

为自己的板子加设备树时，用 `new-board-layer.py` 生成补丁层，见 [K3](patch-layer/example-k3-board/README.md) 和 [K1](patch-layer/example-k1-board/README.md)。

## 核对构建记录

用 `build-package.sh` 打包或用 `./builder kernel` 编译内核时，在构建目录的 `BUILD-INPUTS.txt` 中核对三项。

1. `source_commit` 是本次编译的完整源码提交。使用公开标签时，还要核对 `source_tag`、`source_tag_commit` 和 `already_upstream`（如有）。附加源码的提交也逐项记录。
2. `builder_commit` 是制作器的提交，在仓库根目录用 `git rev-parse HEAD` 核对。
3. `packaging_tree` 是打包子目录的树对象。用 `git rev-parse <builder_commit>:packaging/<组件>/<板型>` 核对。

手工核对时在仓库根目录运行以下命令。

```bash
git rev-parse HEAD
git rev-parse HEAD:packaging/linux/k3
```

同时保存补丁层、配置和命令，复现时使用同一个制作器提交。
如果打包目录或补丁层有未提交修改，脚本会打出警告。此时 `packaging_tree` 只代表 HEAD，
不能完整还原实际使用的内容，需要先提交再构建。

## 核对 K1 启动固件

制作器按参考固件设置版本。要自己设版本或手工编译，请看[编译一次参考版本](../docs/zh/development/firmware_customization.md#3-编译一次参考版本)。以下路径相对于**带有打包规则的组件源码副本**。

两个组件的 `debian/rules` 都可用 `CROSS_COMPILE` 改工具前缀，默认是 `riscv64-linux-gnu-`。版本号范围为 1 至 2147483647，直接运行打包规则且未指定时默认为 1。请先核对参考版本，再决定要写入的值。

- **U-Boot** 用 `K1_SPL_VERSION` 设置第二级加载器（Secondary Program Loader，SPL）的 `K1_SPL_RELEASE_VERSION`。`K1_SPL_BUILD_ID` 是 `spl:` 加提交号前 12 位。核对 `firmware-build-receipt.json` 里的提交、配置和四个文件的摘要。`FSBL.bin` 应包含本次编译的 SPL，大小上限为 256 KiB（Kibibyte，二进制千字节，1 KiB 为 1,024 字节）。打包时还会检查 `u-boot.itb` 中的未压缩程序、`bootinfo_spinor.bin` 的布局和 `env.bin` 的校验值。
- **OpenSBI** 用 `K1_OPENSBI_VERSION` 设置 `PLATFORM_SPACEMIT_K1X_RELEASE_VERSION`。`OPENSBI_VERSION_GIT` 写入完整提交号。用 `build/firmware-receipt.json` 核对 `generic` 平台、`k1_defconfig`、提交号、版本和摘要。`fw_dynamic.itb` 应包含未压缩的 `fw_dynamic.bin`，整个文件不能超过 192 KiB。

用 Git 编译时，先提交已跟踪文件的改动。仅有源码归档时，用 `K1_PACKAGE_SOURCE_COMMIT` 指定完整提交号。生成临时 `debian/changelog` 还需要 `SOURCE_DATE_EPOCH`，已有的变更记录会保留。

在组件源码副本里运行下面的测试，检查生成构建记录的脚本。测试使用小样本，不编译整套固件，也不刷板。签名和板上启动还需单独验证。

```bash
python3 -B debian/firmware/test-build-receipt.py -v
```

## 直接调用打包脚本

已有构建环境时，可用 `packaging/build-package.sh linux k3 --prepare-only` 准备一棵独立源码树。默认在 `build/packaging/` 下为每次调用建立新目录。`--output` 指定其上级目录，`--layer` 指定补丁目录。去掉 `--prepare-only` 就会启动编译，请先准备好全部依赖和磁盘空间。这个底层脚本失败后保留工作目录，需手工重新调用。

构建前请核对以下几项。

- 只支持 `debian/source/format` 为 `3.0 (quilt)` 的打包目录。
- `sources.json` 的 `upstream_version` 加 `debian_revision` 必须与 `debian/changelog`
  顶部版本一致，否则直接报错。
- 缺少 `debian/changelog`、`debian/rules` 或 `debian/source/format` 时直接报错，不会继续
  生成一个不完整的源码树。
- 打包目录不带 `debian/control` 时，先查生成工具。有
  `debian/ci-prepare-control` 就运行它，否则运行 `debian/rules` 的 `debian/control-real`
  目标。两者都没有时报错。生成在补丁层改完版本之后进行，入口记录在 `BUILD-INPUTS.txt`。
- 解包或从 Git 导出的源码树没有 `.git` 目录。`debian/rules` 不能依赖 Git 元数据取
  版本，版本以 `debian/changelog` 为准。
