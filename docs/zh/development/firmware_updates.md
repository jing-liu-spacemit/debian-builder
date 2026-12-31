---
sidebar_position: 12
---

# 只给自己的板子推送固件更新

假设你维护 A、B 两款 K3 盒子，刚修好了 A 款开机卡住的问题。发布后，只有 A 款应该收到更新，B 款和开发用的参考板都要保持原样。下面用虚构厂商 Acme 的产品演示。

**可以用自己的流水线。** 通过试装后，把组件包上传到 Linux 厂商固件服务（Linux Vendor Firmware Service，LVFS）。板上的 fwupd 按组件和板型查找更新。

**只做出厂镜像时可以跳过本篇。** 首次安装和无法开机时，请用[本板的完整固件包](firmware_packaging.md)。在线更新用的是单个组件的 `.cab` 文件。

## 用谁的账号上传

| 你的情况 | 谁来上传 | 谁决定公开发布 |
| --- | --- | --- |
| 用自己的品牌出货 | 你[申请厂商组](https://lvfs.readthedocs.io/en/latest/apply.html#vendor-groups)，用自己的流水线上传 | 你们的产品团队。新组需先取得公开发布权限 |
| 替其他品牌做板子 | 双方开通[代上传](https://lvfs.readthedocs.io/en/latest/upload.html#affiliated-vendors)后，你用自己的账号上传到品牌方的组 | 品牌方测试通过后发布 |

**只让 A 款收到更新**，按第 1 步设置板型条件。

**让一个团队只能发布 A 款的固件**，还要限制账号和签名权限。固件进入稳定版前，有权限的人可以[修改板型条件](https://lvfs.readthedocs.io/en/latest/metainfo.html#using-chid)。

如果两款共用品牌，先向 LVFS 管理员确认能否按产品分组，并核对[厂商标识](https://lvfs.readthedocs.io/en/latest/security.html#uefi-updatecapsule)和组件命名空间。权限还没分开时，品牌方保管发布令牌、核对板型并批准发布。可以让 A 款流水线申请签名，签名服务只接受登记过的 A 款组件和硬件版本。用 B 款的测试包验证请求会被拒绝。

## 1. 找出 A 款独有的标识

准备两台 A 款、一台 B 款和参考板。在每一台上运行以下命令。

```bash
fwupdmgr get-devices --json
sudo fwupdtool hwids
```

先在第一条命令的结果里找到要更新的组件，记下厂商 `VendorIds`、版本、`DeviceId` 和组件的全局唯一标识符（Globally Unique Identifier，GUID）。`DeviceId` 只用来在本机选择设备。**不可互刷的机型或组件要分配不同的 GUID。** 如果还沿用参考板的标识，先[修改板上固件](firmware_identity.md)。

第二条命令列出[计算机硬件标识](https://fwupd.github.io/libfwupdplugin/hwids.html)（Computer Hardware ID，CHID）。每行箭头左边是标识，右边是生成它用到的字段。一台板子会有好几个标识，该选哪一个？

举个例子。四台机器填了相同的厂商名，两台 A 款的产品名都是 `Acme Box A`，但固件版本不同。拿第一台 A 款的三个标识去另外三台上找，结果如下。

| 用到的字段 | 哪些设备会匹配 |
| --- | --- |
| 只有厂商名 | 四台都匹配。B 款和参考板也在内，范围太大。 |
| 含产品名和固件版本 | 只匹配第一台 A 款，漏掉了版本不同的第二台。 |
| 厂商名和产品名 | 正好匹配两台 A 款，排除了 B 款和参考板。 |

本例选 `Manufacturer + ProductName` 那一行，复制左侧的完整标识，去掉花括号。实际产品还要换机、重启和升级复查。如果不同硬件版本共用产品名，先确认它们可以使用同一份固件。

### 准备单个组件的更新文件

本例使用统一可扩展固件接口（Unified Extensible Firmware Interface，UEFI）的 Capsule（固件更新胶囊）。请把产品、板型、硬件版本、组件 GUID、镜像序号、目标版本、最低允许版本及待签文件的摘要交给自己的签名服务。用服务返回的已签名文件和签名记录核对[组件和证书](firmware_identity.md)。请签名服务为这次更新分配防重放计数，保存返回的计数、签名证书标识和成品摘要。

**只有整包或 `edk2.itb`？** 先按[整包方式](firmware_packaging.md)维护。`gcab` 只归档文件，不能生成胶囊或签名。

在打包电脑上建一个空目录，放入两个文件。

- `firmware.bin` 是本产品已签名的 Capsule，文件名须与更新说明一致。
- `firmware.metainfo.xml` 是[完整的更新说明](https://lvfs.readthedocs.io/en/latest/metainfo.html)，包含组件、版本和适用条件。

已有更新说明时，在 `<requires>` 中设置[板型条件](https://lvfs.readthedocs.io/en/latest/metainfo.html#using-chid)，保留其余要求。`<hardware>` 填上一步选出的 A 款 CHID。用 `|` 连接多个值时，命中任意一个即可。

<details>
<summary>第一次写更新说明？展开看 A 款的示例</summary>

这是用于阅读和检查格式的虚构示例，**请勿直接上传**。重点核对三处。

- `<firmware type="flashed">` 对应组件 GUID。示例以 `aaaa` 开头。
- `<hardware>` 对应整机 CHID。示例以 `1111` 开头。
- `<release version="12">` 对应这个组件要升级到的数字版本。

```xml
<?xml version="1.0" encoding="UTF-8"?>
<component type="firmware">
  <id>org.example.Acme.BoxA.System.firmware</id>
  <name>Acme Box A System Firmware</name>
  <summary>Boot firmware for the Acme Box A</summary>
  <developer id="org.example.acme"><name>Acme</name></developer>
  <metadata_license>CC0-1.0</metadata_license>
  <project_license>LicenseRef-proprietary</project_license>
  <url type="homepage">https://example.org/</url>
  <description><p>This release updates power management and storage detection during startup on Acme Box A boards.</p></description>
  <provides>
    <firmware type="flashed">aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee</firmware>
  </provides>
  <requires>
    <id compare="ge" version="2.1.7">org.freedesktop.fwupd</id>
    <hardware>11111111-2222-4333-8444-555555555555</hardware>
  </requires>
  <custom>
    <value key="LVFS::UpdateProtocol">org.uefi.capsule</value>
    <value key="LVFS::VersionFormat">number</value>
  </custom>
  <releases>
    <release version="12" date="2026-11-20" urgency="medium">
      <checksum filename="firmware.bin" target="content"/>
      <description><p>Fixes a startup delay on Acme Box A.</p></description>
    </release>
  </releases>
</component>
```

使用自己的组件名称、域名、许可、版本格式、日期、变更说明和实际验证过的 fwupd 版本。保留产品需要的依赖条件。按[组件分类](https://lvfs.readthedocs.io/en/latest/metainfo.html#update-category)填写适用的类别，或在 LVFS 页面设置。

</details>

如果找不到稳定的 A 款专用值，先查固件上报的产品名、板名和硬件版本。不要用 A、B 共有的值代替。板上的固件仍要检查签名、版本和适用板型。

## 2. 先在 A 款上试装

在装有 `gcab` 的打包电脑上[制作组件包](https://lvfs.readthedocs.io/en/latest/upload.html)。在测试记录中保存最后一行的 SHA-256（Secure Hash Algorithm 256，256 位安全哈希算法）摘要。

```bash
test -s firmware.bin && test -s firmware.metainfo.xml &&
gcab -c -v component.cab firmware.metainfo.xml firmware.bin &&
gcab -t component.cab &&
sha256sum component.cab
```

把 `component.cab` 复制到一台能恢复的 A 款样板。接好稳定电源和串口，备份数据。在**样板上**执行以下命令。本例使用 fwupd 2.1.7。

```bash
sha256sum component.cab
fwupdmgr --version
fwupdmgr get-remotes
fwupdmgr get-details ./component.cab
```

先确认归档只含上面两个文件。核对摘要、厂商、组件和目标版本。若任一项不符，或设备提示签名或匹配错误，请停止。下面的命令会在 A 款样板上安装更新。输入本机该组件的 `DeviceId`。重启后做[重启检查](#重启检查)。

```bash
read -r -p 'Device ID: ' DEVICE_ID
cat /proc/sys/kernel/random/boot_id
sudo fwupdmgr local-install ./component.cab "${DEVICE_ID:?}"
```

## 3. 从自己的流水线上传

在装有 `curl` 和 `jq` 的流水线中，进入 `component.cab` 所在目录。准备两项输入。

- `TESTED_SHA256` 取自已通过试装的 A 款测试记录，只填 64 位十六进制摘要。由受控发布任务读取，避免拿错同名包。
- `LVFS_NETRC` 指向流水线保管的 netrc 文件。为 `fwupd.org` 配置上传账号，密码字段填[用户令牌](https://lvfs.readthedocs.io/en/latest/upload.html#automatic-uploads)。文件只允许任务账号读取。不要把登录密码、令牌或签名私钥放进源码、日志和镜像。

**代上传时**，先请品牌方确认[代上传关系](https://lvfs.readthedocs.io/en/latest/upload.html#affiliated-vendors)，在受控任务里把 `OEM_VENDOR_ID` 固定为品牌方的 LVFS 数字组号。它和板上读出的 `VendorIds` 用途不同。把这一行插到下方 `curl` 命令中网址所在行的前面。省略时默认归上传者所在组。

```text
--form-string "vendor_id=${OEM_VENDOR_ID:?}" \
```

**下面的命令会上传到 LVFS 私有区。** 使用自己的厂商组时直接运行。代上传时先加上面那一行。

```bash
(
    set -euo pipefail
    test -s ./component.cab
    test "$(sha256sum component.cab | cut -d' ' -f1)" = "${TESTED_SHA256:?Set TESTED_SHA256}"
    curl --disable --fail --silent --show-error \
        --netrc-file "${LVFS_NETRC:?Set LVFS_NETRC}" \
        --form 'file=@./component.cab' --form-string 'target=private' \
        https://fwupd.org/lvfs/upload/token |
        jq -er 'select(.success == true) | .uri | select(type == "string" and length > 0)'
)
```

成功时会打印固件页面路径。在该页面核对所属厂商、版本、组件和硬件条件。此时文件在 `private`，测试板查不到更新是正常的。

## 4. 让 A 款收到更新，B 款收不到

由固件所属厂商将包移到[内部测试目录](https://lvfs.readthedocs.io/en/latest/upload.html#remotes) `embargo`。代上传时用品牌方的测试目录。v1.0.1 参考镜像默认启用 `lvfs`，关闭 `lvfs-testing` 和 `lvfs-embargo`。

准备第二台 A 款、一台 B 款和参考板。三台都要识别出对应组件，当前版本都要低于目标版本。已经装过新版的第一台 A 款不能用来判断有没有推送。

按提示输入获授权的测试账号和令牌。请用专用测试机，不要把测试凭据带进出厂镜像。

```bash
fwupdmgr enable-remote-auth lvfs-embargo
```

确认测试源已启用，刷新目录，再查询更新。下面的 `--force` 仅用于刷新目录。

```bash
fwupdmgr get-remotes
fwupdmgr refresh --force
fwupdmgr get-updates
```

- **A 款**应列出这次更新。若没有，先用 `fwupdmgr get-remotes` 检查测试源，再核对版本、厂商、GUID 和 CHID。
- **B 款和参考板**都不应列出这次更新。先确认它们成功取到了同一份最新测试目录。刷新失败时不能判断板型是否匹配。只要有一台匹配错了，就暂停发布，检查板型条件。

还可以在打包电脑上单独验证板型条件。保持同一份元数据，逐台比对上一步选取的 CHID。只有两台 A 款的 `fwupdtool hwids` 输出中应包含它。如果 B 款的组件 GUID 本就不同，单靠收不到更新还无法判断 CHID 是否选对。

只在匹配正确的 A 款上继续。按提示填入这台样板上对应组件的 `DeviceId`。

```bash
read -r -p 'Device ID: ' DEVICE_ID
fwupdmgr get-releases "${DEVICE_ID:?}"
```

在输出中找到来自 `lvfs-embargo` 的目标版本。对照发布页检查组件和版本。多个来源有同版固件又无法确认来源时，先停下来。直接执行 `update` 会选择最新可用版本，试装时请明确指定要验的版本。

```bash
read -r -p 'Target version: ' TARGET_VERSION
cat /proc/sys/kernel/random/boot_id
fwupdmgr install "${DEVICE_ID:?}" "${TARGET_VERSION:?}"
```

重启后按下节检查。再运行 `fwupdmgr get-updates`，刚装好的版本不应继续出现。

测试结束后，在三台测试机上关闭本次启用的源，并核对状态。停用源不会撤销令牌。按你的凭据管理流程撤销临时令牌，清除测试凭据，再交还设备。

```bash
fwupdmgr disable-remote lvfs-embargo
fwupdmgr get-remotes
```

## 重启检查

```bash
cat /proc/sys/kernel/random/boot_id
read -r -p 'Device ID: ' DEVICE_ID
fwupdmgr get-results "${DEVICE_ID:?}"
fwupdmgr get-history
fwupdmgr get-devices --json
```

先看 `boot_id` 是否变化。再在 `get-devices` 输出中按组件 GUID 找到本次更新的设备，核对 `Version`。例如，从 11 升到 12，这里应显示 12。历史记录里仍可能看到原版本 11。核对其他组件的版本没有变化。对照[固件返回的更新结果](firmware_identity.md)核实本次记录，再断电冷启动，检查存储和网络。

发布前还要在可恢复的测试环境里验证错签和过低版本都会被拒绝，并练习整包恢复。保存源码版本、包摘要、测试板型和重启结果。`testing` 已对开启测试频道的公众可见，`stable` 面向普通用户。产品负责人批准后再公开。

出现问题时先暂停分发。撤下包后，已经安装的设备仍在运行新版本。能开机的设备使用经验证的修复版，无法开机的设备按[整包恢复步骤](firmware_customization.md#上板和恢复)处理。
