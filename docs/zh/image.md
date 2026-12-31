---
sidebar_position: 2
---

# 下载和刷写 Debian 镜像

下载前，请在[发行说明](release_notes/v1.0.1.md)中核对适用板卡。**用的是自研板？** 先核对[本板的启动固件和分区](development/firmware_customization.md)，不要直接刷参考板固件。

| 板卡当前状态 | 要下载的文件 |
| --- | --- |
| 首次安装 | 同一份签名清单中的 `Firmware` 启动固件和 `GNOME` 桌面系统包，文件名中的时间可以不同 |
| 固件已兼容，只更新系统盘 | 只下载 `GNOME` |
| 只恢复启动固件，保留系统盘 | 只下载 `Firmware`，K3 Pico-ITX 还可能更新嵌入式控制器 |

## 下载

| 板型 | 资源中心 |
| --- | --- |
| K1 MUSE Pi Pro | [K1 下载](https://spacemit.com/community/resources-download/Images%20Collects/K1/Debian) |
| K3 CoM260 IFX、K3 Pico-ITX | [K3 下载](https://spacemit.com/community/resources-download/Images%20Collects/K3/Debian) |

在[K3 版本目录](https://archive.spacemit.com/image/k3/version/debian/)或[K1 版本目录](https://archive.spacemit.com/image/k1/version/debian/)中找到相同版本。再下载以下四个文件，和刚下载的包放进同一个空目录，保留原名。

- `release-manifest.json` 和 `release-manifest.json.sig`，列出这次发布的板型和文件。
- `SHA256SUMS` 和 `SHA256SUMS.sig`，用来核对下载的文件是否完整。

后面的例子把这个目录写成 `$HOME/downloads`。每个目录只放一款板子、一个版本的文件。

## 校验下载

在 Debian 13 电脑上安装工具。打开 Bash，进入存放上面这些文件的目录。

```bash
sudo apt-get install ca-certificates curl gpgv jq coreutils
```

先通过可信的发布渠道独立确认[归档公钥](https://archive2.spacemit.com/debian/spacemit-rva22.gpg)的 SHA-256（Secure Hash Algorithm 256，256 位安全哈希算法）摘要。下面的命令从备用站取得同一把公钥，核对摘要后检查两份签名和已下载的包。目录中已有 `spacemit-rva22.gpg` 时，直接校验这份文件。

**离线校验**　将已核对的 `spacemit-rva22.gpg` 和镜像放在同一目录。制作器自动校验时使用自带的公钥。

```bash
(
set -eu
if [ ! -e spacemit-rva22.gpg ]; then
    curl -q -fsSL --proto '=https' --remove-on-error \
        https://archive2.spacemit.com/debian/spacemit-rva22.gpg \
        -o spacemit-rva22.gpg
fi
echo '2dc5158e12da241b8ce387ef410cbda3cc577149b3d114d4b3234952840e3543  spacemit-rva22.gpg' | sha256sum -c -
for list in release-manifest.json SHA256SUMS; do
    gpgv --keyring "$PWD/spacemit-rva22.gpg" "$list.sig" "$list"
done
jq -r '[.version,.board], (.files[] | [.role,.name]) | @tsv' release-manifest.json
for file in ./*.tar.gz; do
    test -f "$file"
    name=${file#./}
    digest=$(jq -er --arg f "$name" '.files[] | select(.name == $f) | .sha256' release-manifest.json)
    test "$digest" = "$(awk -v f="$name" '$2 == f {print $1}' SHA256SUMS)"
    printf '%s  %s\n' "$digest" "$name" | sha256sum --strict -c -
done
)
```

确认两份签名都通过、板型和版本正确、下载的每个包后面都显示 `OK`。如果文件缺失、签名或校验值不对，请先重新下载，暂时不要刷机。

**我拿到的是哪一版？** 上面命令输出的表格首行给出镜像版本和板型，例如 `v1.0.1    k3`。请以验签通过的 `release-manifest.json` 和文件摘要为准。固件包内 `firmware-bundle.json` 的 `version` 是构建时的标识，可能与镜像版本不同。

**下载时出现证书错误**　看到 `curl: (60)` 或 `Certificate check failed` 时，先用 `date -u` 看时间，再检查 `ca-certificates` 是否已安装。公司网络可能需要管理员配置受信任的证书。也可以在能正常验证证书的电脑上下载公钥和同版文件，一起复制到这个目录，重新执行上面的校验。请保留证书和签名检查。

**为什么签名信息里有 `internal`？** `gpgv` 显示的 `Debian internal staging repository <repository@example.invalid>` 是这把归档公钥上的名称，不是联系地址。完整指纹为 `501FF2ABE85520CEADAB4CF6912E5943A9F77E02`。请以上面独立确认的公钥摘要和两份签名的验证结果为准。

**想把自己的应用装进镜像？** 保留这个目录，按[预装应用](development/integrate_image.md)里的离线示例复用原包。如果只想加一个版本号，可以直接[改一个文件](system_integration/assemble_debian_image.md)。要刷原版系统，继续往下看。

## 刷机

**制作量产卡前请确认系统包。** 以下两份系统包的量产布局保留了旧版 `edk2.itb`。这两份原包和沿用该布局的定制包**只能用于刷写系统盘，不能直接制作量产卡**。预装应用、更换内核或导入 `rootfs.tar.gz` 都会保留原布局。

- `Debian-13-GNOME-K3-v1.0.1-202612171212.tar.gz`
- `Debian-13-GNOME-K1-v1.0.1-202612171236.tar.gz`

**定制包怎么查原包？** 查看制作器输出的 `*.integration.txt` 中的 `base_system`。看到 `production_card=system-drive-only` 时，请勿直接制卡。安装或恢复启动固件，请使用本板同一份签名清单里的独立 `Firmware` 包。

**刷写系统包会覆盖目标盘。** 备份数据，核对板型、硬件版本和存储介质，准备稳定电源、串口和可以恢复的原件。如果工具无法识别启动闪存，请停止刷写，切勿强制擦除。

**如果要改启动固件**，先保存本板的串口启动日志、启动菜单、板卡版本和可用的恢复包。记下每个可见组件的版本，K3 还要记录嵌入式控制器的版本。恢复时要用它们核实恢复了哪些部分。仅更新系统盘时跳过固件步骤。

**K3 Pico-ITX 刷固件时请保持供电。** 刷机工具会先检查嵌入式控制器，需要时更新它，再写入启动闪存。等工具报告成功后再重启。若中途失败，保留日志，先不要刷系统。

1. 按板卡说明进入刷机模式，打开 [Titan Flasher](https://www.spacemit.com/community/document/info?lang=zh&nodepath=tools%2Fuser_guide%2Fflasher_user_guide.md)。
2. 需要安装或恢复固件时，选独立的 `Firmware` 包。**只恢复固件时，到这里就可以重启，检查原系统盘能否启动。** 已有兼容固件、只想换系统时跳过这一步。
3. 仅在安装系统时执行这一步。按需重新进入刷机模式，选 `GNOME` 系统包或你自己制作的系统包，核对目标盘，再开始刷写。

**同时连接多块系统盘时** 同一个原包做出的两块盘可能有[相同的文件系统标识](https://manpages.debian.org/trixie/mount/mount.8.en.html)（Universally Unique Identifier，通用唯一标识符，UUID）。即使在菜单中选对启动盘，`root=UUID=…` 也可能指向另一块盘。试机和回退前先关机断电，只保留要启动的那块同源盘。板载存储无法拆除时，请按板卡说明先隔离另一块盘或为测试盘配置独立的根卷标识和对应的启动项。

首次开机按[初始化向导](user_guide/initial_setup_and_sessions.md)创建用户并登录。进入桌面后，在板上打开终端核对系统盘和内核。

```bash
findmnt -no SOURCE /
lsblk -o NAME,SIZE,MODEL,UUID,MOUNTPOINTS
uname -r
```

用第一行的设备名在列表中找到挂载到 `/` 的分区，按容量和型号核对它属于哪块盘。最后一行是运行中的内核。若 `lsblk` 的 `UUID` 列为空，可用 `sudo findmnt -no UUID /` 单独查看根文件系统标识。若根卷来自另一块盘，先停下更新操作，核对启动项和存储设备。无法启动时按[串口现象排查](system_integration/assemble_debian_image.md#启动排查与恢复)。

刷过启动固件，还要断电重启，比较串口中各阶段的版本和启动顺序，检查系统能否找到目标盘。需要回退时，按[固件恢复步骤](development/firmware_customization.md#上板和恢复)分别核对启动闪存、控制器和系统盘。

## 在系统中查询固件更新

已经装好 Debian，想知道手里的板子有没有更新？联网后在板子上运行以下命令。它们只查询设备、软件源和可用版本，不会写入启动固件。

```bash
fwupdmgr get-devices
fwupdmgr get-remotes
fwupdmgr refresh
fwupdmgr get-updates
```

先看设备列表里有没有要更新的组件，再看最后一条命令的结果。只有维护方为这个板型发布了匹配的新版本，才会列出更新。没有结果时看[常见问题](faqs.md#fwupd-没有列出更新怎么办)。

要给自己的产品发更新，请看[用自己的流水线只更新一款板子](development/firmware_updates.md)。fwupd 使用签名的组件包，不能直接安装完整刷机包。
