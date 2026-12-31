---
sidebar_position: 4
---

# 升级应用和自建软件源

本例用虚构厂商 Acme 的板子演示升级。板子出厂时装了 `acme-release 1.1`，现在要发布 1.2。先在一块板上试升级，再确认能装回旧版。只有几台板时，拷贝软件包就够了。要让一批板子在线升级，再往下看如何搭建服务器。

## 先在一台板子上试装

把[示例包](../development/integrate_image.md#制作示例包)目录中的两份 `.deb` 和 `SHA256SUMS` 复制到测试板的 `~/acme-packages`。若换了目录，修改下面第一行。

```bash
PKG_DIR="$HOME/acme-packages"
cd "$PKG_DIR" && sha256sum -c SHA256SUMS
```

两个文件都显示 `OK` 后，先装出厂版。已装 1.1 的板子可以跳过。

```bash
sudo apt-get install ./acme-release_1.1_all.deb
cat /usr/share/acme-release/version
```

应读到 `1.1`。现在升级。

```bash
sudo apt-get install ./acme-release_1.2_all.deb
dpkg-query -W acme-release
cat /usr/share/acme-release/version
```

看到 `1.2` 后，试着装回 1.1。

```bash
sudo apt-get install --allow-downgrades ./acme-release_1.1_all.deb
dpkg-query -W acme-release
cat /usr/share/acme-release/version
```

读到 `1.1` 就完成了这次演练。真实应用还要确认新版写过的数据能被旧版读取。

## 什么时候需要自建软件源

下面用 aptly 保存一份上游适配包，再加入自己的应用和内核。每次发布都保留一份快照，方便切换。示例会同步两个组件的二进制包和源码，先在独立的测试服务器上练习。

保留 Debian 官方源、常规更新和安全更新。板上的[启动固件](../development/firmware_updates.md)另行维护。

**想先在自己的电脑上练习？** 制作器里的 `customer-archive/README.md` 提供 Debian 13 容器演练。只想走一遍发布和回退流程时，可给容器内的 `bash /s/rehearse.sh` 加 `--mirror https://archive2.spacemit.com/debian`。备用站的软件包可能较旧，演练结果只用于检查流程。实际发布前仍需核对正式上游的包版本和签名。

## 在发布服务器上准备密钥

在独立测试服务器安装 `aptly`、`gnupg`、`gpgv` 和 `curl`。本例使用 aptly 1.6、默认目录 `$HOME/.aptly` 和一个专用的普通用户。以下服务器命令在同一 Bash 会话、同一空工作目录中依次运行。把前面的两个 `.deb` 和 `SHA256SUMS` 也复制到服务器的 `~/acme-packages`，换目录时改下面的 `PKG_DIR`。先确认磁盘能放下要同步的包和源码。

先取得并校验[上游公钥](../image.md#校验下载)。只用它验证上游索引。

```bash
set -eu
PKG_DIR="$HOME/acme-packages"
(cd "$PKG_DIR" && sha256sum -c SHA256SUMS)
if [ ! -e spacemit-rva22.gpg ]; then
    curl -q -fsSL --proto '=https' --remove-on-error \
        https://archive2.spacemit.com/debian/spacemit-rva22.gpg \
        -o spacemit-rva22.gpg
fi
echo '2dc5158e12da241b8ce387ef410cbda3cc577149b3d114d4b3234952840e3543  spacemit-rva22.gpg' | sha256sum -c -
```

为测试源生成自己的签名密钥。把下文的 `ACME` 和示例邮箱换成自己的签名身份和联系方式，按提示设置口令，通过独立可信渠道向设备管理员提供公钥和预期指纹。妥善备份私钥并在过期前安排换钥。生产签名在受控环境进行，网页目录、镜像和源码中只分发公钥。

```bash
SIGNING_EMAIL=archive@acme.example
gpg --quick-generate-key "ACME Archive <$SIGNING_EMAIL>" rsa4096 sign 2y
GPG_KEY=$(gpg --list-secret-keys --with-colons "$SIGNING_EMAIL" |
    awk -F: '$1=="fpr" {print $10; exit}')
test -n "$GPG_KEY"
gpg --export "$GPG_KEY" > acme-archive.gpg
gpg --show-keys --fingerprint acme-archive.gpg
```

<details>
<summary>想用制作器自带的脚本维护适配源？</summary>

如果希望上游内核退版时保留自己已经发布的应用，就用这个脚本。如果想把内核和应用一起退回，请直接跳到下面的手工示例。选一种方式即可。

在刚才的测试服务器上安装 `python3`，将[配套制作器](../development/development_environment.md)放在 `~/debian-builder`。沿用刚才的密钥和终端。先同步上游并加入 1.1。

```bash
ARCHIVE="$HOME/debian-builder/customer-archive/customer-archive.sh"
test -x "$ARCHIVE"
gpg --no-default-keyring --keyring trustedkeys.gpg --import spacemit-rva22.gpg
export CUSTOMER_GPG_KEY="$GPG_KEY"
export CUSTOMER_DATE=$(date +%Y%m%d)
"$ARCHIVE" mirror
"$ARCHIVE" add "$PKG_DIR/acme-release_1.1_all.deb"
```

核对软件包和版本后，签名发布到本机的 `$HOME/.aptly/public/debian/`。记下 `CUSTOMER_DATE`，它标识这次使用的上游快照。

```bash
"$ARCHIVE" publish
gpgv --keyring "$PWD/acme-archive.gpg" \
    "$HOME/.aptly/public/debian/dists/acme-trixie/InRelease"
```

用网页服务器公开上面的 `debian/` 目录，按[测试板配置](#让测试系统使用自建源)操作，把 `Suites: trixie` 改成 `Suites: acme-trixie`。在板上确认 `apt-cache policy acme-release` 的候选版本是 `1.1`。

现在只发应用。回到服务器，沿用同一个 `CUSTOMER_DATE`，无需再次同步上游。

```bash
"$ARCHIVE" add "$PKG_DIR/acme-release_1.2_all.deb"
"$ARCHIVE" publish
```

在板上运行 `sudo apt-get --error-on=any update`，再查候选版本，应为 `1.2`。以后要更新上游，在新的一天重新设置 `CUSTOMER_DATE`，再执行 `mirror` 和 `publish`。

如果新上游有问题，把下面的示例日期换成之前记下的上游快照日期。第二行会在回退成功后同步更新当前终端的日期，防止下次发布应用时再次启用有问题的上游。

```bash
previous=20261220
"$ARCHIVE" rollback "$previous" && export CUSTOMER_DATE="$previous"
```

重新打开终端时，先用 `aptly publish list` 查看 `upstream-non-free-firmware-` 后面的日期，用它设置 `CUSTOMER_DATE`。再设置签名密钥指纹 `CUSTOMER_GPG_KEY` 和之前用的路径 `ARCHIVE`、`PKG_DIR`。回退上游会保留已发布的应用，待发布的包不会上线。设备上已安装的软件需要单独降级。

后面的 `freeze_release` 和 `switch_release` 属于手工示例，使用脚本时请跳过。

</details>

## 创建镜像与首个快照

首次运行时，为 `main`、`non-free-firmware` 分别创建镜像，再创建自有仓库。示例使用适配源的稳定套件。该套件的内容会变化，记录每次实际同步的包版本。

若遇到 `x509` 证书错误，先检查系统时间、证书链和受信任的根证书，修复后再同步。下面的 `UPSTREAM` 是正式适配源。前面从备用站取得同一把归档公钥，不代表两个站的包版本相同。

```bash
set -eu
KEYRING="$PWD/spacemit-rva22.gpg"
UPSTREAM=https://archive.spacemit.com/debian
for c in main non-free-firmware; do
    aptly mirror create -architectures=riscv64 -with-sources -keyring="$KEYRING" \
        "acme-upstream-$c" "$UPSTREAM" trixie-rva22-stable "$c"
done
aptly repo create -distribution=trixie -component=main acme-own
```

每轮都创建新快照。函数同步两个上游组件，把自有包合并到 `main`，保留 `non-free-firmware` 的独立快照。将 `FIRST` 及后续轮次标识与包清单一起保存。快照名已存在时换一个未使用的标识。

```bash
freeze_release() {
    : "${PKG_DIR:?Set PKG_DIR}" "${KEYRING:?Set KEYRING}"
    release=$1
    version=$2
    (cd "$PKG_DIR" && sha256sum -c SHA256SUMS)
    aptly repo add acme-own "$PKG_DIR/acme-release_${version}_all.deb"
    for c in main non-free-firmware; do
        aptly mirror update -keyring="$KEYRING" "acme-upstream-$c"
        aptly snapshot create "acme-upstream-$c-$release" from mirror "acme-upstream-$c"
    done
    aptly snapshot create "acme-own-$release" from repo acme-own
    aptly snapshot merge -latest "acme-$release" \
        "acme-upstream-main-$release" "acme-own-$release"
    aptly snapshot show -with-packages "acme-$release" | grep acme-release
}
FIRST=$(date -u +%Y%m%dT%H%M%SZ)
echo "$FIRST"
freeze_release "$FIRST" 1.1
```

核对将发布的内核、应用版本和来源。`-latest` 选择版本较高的包。上游版本超过自有版本时，要在新基线上重放补丁并提高自有版本号。相同包名、版本和架构的内容不能悄悄替换。

## 发布到测试目录

以下命令在本机生成已签名的目录。组件和快照的顺序须相同。首次发布用 `publish snapshot`，以后切换用 `publish switch`。

```bash
aptly publish snapshot -distribution=trixie -architectures=riscv64,source \
    -component=main,non-free-firmware -origin=ACME -label='ACME Debian' \
    -gpg-key="$GPG_KEY" "acme-$FIRST" "acme-upstream-non-free-firmware-$FIRST" debian
gpgv --keyring "$PWD/acme-archive.gpg" "$HOME/.aptly/public/debian/dists/trixie/InRelease"
```

用网页服务器把 `https://repo.acme.example/debian/` 映射到 `$HOME/.aptly/public/debian/`，仅公开这个子目录。用自己的真实站点替换示例地址。在设备上确认 `dists/trixie/InRelease` 和 `pool/` 下的包都可以下载。

## 让测试系统使用自建源

将下列配置保存为 `acme.sources`，使用自己的地址。保留 Debian 官方源和安全更新。若自建源完整取代了上游适配源，先备份其配置，验证自建源后再停用重复的适配源。

```deb822
Types: deb deb-src
URIs: https://repo.acme.example/debian
Suites: trixie
Components: main non-free-firmware
Architectures: riscv64
Signed-By: /usr/share/keyrings/acme-archive.gpg
```

把 `acme.sources` 和 `acme-archive.gpg` 复制到测试板。用 `gpg --show-keys --fingerprint acme-archive.gpg` 显示指纹。将 `EXPECTED_FINGERPRINT` 设为通过可信渠道获得的公钥完整指纹，使用大写、不带空格。以下命令要求公钥文件只包含该主密钥及其子密钥。`Signed-By` 把该公钥的信任范围限制到此源。

```bash
(
set -eu
observed=$(gpg --show-keys --with-colons acme-archive.gpg |
    awk -F: '$1 == "pub" {want = 1} want && $1 == "fpr" {print $10; want = 0}')
test "$observed" = "${EXPECTED_FINGERPRINT:?Set EXPECTED_FINGERPRINT}"
sudo install -D -m 0644 acme-archive.gpg /usr/share/keyrings/acme-archive.gpg
sudo install -D -m 0644 acme.sources /etc/apt/sources.list.d/acme.sources
sudo apt-get --error-on=any update
apt-cache policy acme-release
sudo apt-get install acme-release=1.1
cat /usr/share/acme-release/version
)
```

若要预装到[自建根文件系统](build_debian_image.md)，完成 Debian 基础包安装后、导出前，先在主机上按同一指纹验证公钥，再将这两个文件放到构建容器的 `/work`。在容器内执行下列命令，替代直接配置上游适配源的步骤。K1 将两处 `linux-image-k3-uefi` 改为 `linux-image-k1`。

```bash
(
    set -eu
    test "${ROOT:?Set ROOT}" = /work/debian-rootfs
    export TMPDIR=/tmp TMP=/tmp TEMP=/tmp
    test -d "$ROOT/etc/apt"
    install -D -m 0644 /work/acme-archive.gpg "$ROOT/usr/share/keyrings/acme-archive.gpg"
    install -D -m 0644 /work/acme.sources "$ROOT/etc/apt/sources.list.d/acme.sources"
    chroot "$ROOT" apt-get --error-on=any update
    chroot "$ROOT" apt-cache policy acme-release linux-image-k3-uefi
    mount -t proc proc "$ROOT/proc"
    trap 'umount "$ROOT/proc"' EXIT
    chroot "$ROOT" apt-get -o Dpkg::Use-Pty=0 install zstd acme-release=1.1 linux-image-k3-uefi
)
```

按[安装参考内核](build_debian_image.md#安装参考内核)检查包状态和两份启动文件，
再[准备登录账号并导出](build_debian_image.md#准备首次登录)。

如果 K1 归档中没有小核固件和配套脚本，制作器会在[制作刷机包](import_rootfs.md)时从参考系统包补齐。

<details>
<summary>交付前，怎样确认客户能下载同一版内核源码？</summary>

**只在自己的软件源已发布同版源码时做这项检查。** 只更新应用可以跳过。K3 v1.0.1 参考镜像使用 `+spacemit21`。单独取得的 `kernel-k3` 是 `+spacemit21+dev1` 开发版，使用 `.orig.tar.xz`。要交付参考内核，请先向供应商核实 `+spacemit21` 对应源码的提供方式。开发版的下载结果不能用来证明参考内核已提供同版源码。

在测试板上装好目标版本，确认只启用了自己的适配源，并保留 Debian 官方源和安全更新。上面的 `Types` 要包含 `deb-src`。更新索引后，用普通用户运行以下命令。K1 把 `image` 改为 `linux-image-k1`。

```bash
(
set -eu
image=linux-image-k3-uefi
spec=$(dpkg-query -W -f='${source:Package}=${source:Version}' "$image")
dest=$(mktemp -d "$HOME/kernel-source.XXXXXX")
printf '%s -> %s\n' "$spec" "$dest"
cd "$dest"
apt-get --only-source --download-only source "$spec"
ls -1
)
```

第一行是已安装内核包对应的源码包名、版本和下载目录。确认下载地址指向自己的站点。以 `.dsc` 列出的文件名和摘要为准，核对原始源码和 Debian 打包归档。

若提示 `Can not find version`，先核对源码索引中是否有第一行的版本。若下载返回 404，检查服务器是否保留了索引列出的全部文件，包括旧版共用的原始源码。缺件时向上游索取同版文件。要先试改驱动，可用[制作器编译内核](../development/build_kernel.md)。

</details>

## 升级和回退

在原服务器会话创建第二轮快照。先检查差异，特别是同时发生变化的上游内核和驱动。

```bash
NEXT=$(date -u +%Y%m%dT%H%M%SZ)
test "$NEXT" != "$FIRST"
echo "$NEXT"
freeze_release "$NEXT" 1.2
aptly snapshot diff "acme-$FIRST" "acme-$NEXT"
aptly snapshot diff "acme-upstream-non-free-firmware-$FIRST" "acme-upstream-non-free-firmware-$NEXT"
```

确认测试范围后，在服务器切换测试目录并验证新签名。

```bash
switch_release() {
    aptly publish switch -component=main,non-free-firmware -gpg-key="$GPG_KEY" \
        trixie debian "acme-$1" "acme-upstream-non-free-firmware-$1"
    gpgv --keyring "$PWD/acme-archive.gpg" "$HOME/.aptly/public/debian/dists/trixie/InRelease"
}
switch_release "$NEXT"
```

在测试板上更新索引并确认安装的版本为 `1.2`。

```bash
sudo apt-get --error-on=any update
apt-cache policy acme-release
sudo apt-get install acme-release=1.2
dpkg-query -W acme-release
cat /usr/share/acme-release/version
```

需要回退时，在服务器恢复第一轮的两个组件。

```bash
switch_release "$FIRST"
```

切回快照只改变可供下载的版本。测试板保留已装的 `1.2`，需要显式降级。先确认 `1.1` 可用，再执行安装并核对文件。

```bash
sudo apt-get --error-on=any update
apt-cache policy acme-release
sudo apt-get install --allow-downgrades acme-release=1.1
dpkg-query -W acme-release
cat /usr/share/acme-release/version
```

应用若修改了数据格式，回退前还要验证数据备份和恢复。内核回退请保留能启动的旧内核或系统包，按[内核试装与回退](../development/build_kernel.md)复验。测试通过后再按产品流程推广。

## 常见问题

| 现象 | 检查 |
| --- | --- |
| 无法验证签名 | 核对当前发布使用的密钥指纹、`Signed-By` 路径、文件权限和设备时间。保留签名检查。 |
| 找不到软件包 | 检查 `.sources` 后缀、套件、组件、架构和 `apt-cache policy`。确认新快照已经发布。 |
| 已发布新版，板上仍看到旧版 | 先用 `aptly publish list` 核对两个组件，再检查服务器提供的 `InRelease`。本机测试站点可能将同一秒内的两次发布视为同一份文件。隔一秒重新发布并更新索引。 |
| 设备仍装到上游版本 | 比较版本、优先级和重复源。重新打包时同步更新内核元包和版本化包。 |
| 缺少外设固件 | 确认同时发布了 `non-free-firmware`，并在设备上启用了它。 |
