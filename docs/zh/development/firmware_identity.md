---
sidebar_position: 11
---

# 给自研板分配固件更新标识

假设你从 K3 参考板改出了一款新板。改了产品名后，fwupd 仍然列出参考板的固件。先看两块板上同一个组件的标识是否一样。部分 K3 参考板共用组件标识，**改板名不会改变这个标识**。

本页供维护 EDK2（EFI Development Kit II，第二代可扩展固件接口开发套件）的开发者使用。已有独立标识的产品可以直接[验证更新范围](firmware_updates.md)。

## 哪些地方要一起改

不能互刷的机型、硬件版本和不同组件各用独立的全局唯一标识符（Globally Unique Identifier，GUID）。同一款板的同一组件以后升级时，沿用首次分配的值。

以统一可扩展固件接口（Unified Extensible Firmware Interface，UEFI）固件为例，沿着一次更新核对四处。四个值应相同。

| 在哪里看 | 看哪个值 |
| --- | --- |
| 编译的固件 | 固件管理协议（Firmware Management Protocol，FMP）返回的 `ImageTypeId` |
| 板上运行的固件 | 固件系统资源表（EFI System Resource Table，ESRT）的 `fw_class` |
| 签名的更新文件 | Capsule 内目标组件的镜像类型 |
| [分发元数据](https://lvfs.readthedocs.io/en/latest/metainfo.html) | `<firmware type="flashed">` 的值 |

还要核对镜像序号、写入分区和容量。在 EDK2 中编入[产品公钥证书](firmware_customization.md#使用产品证书)，用对应的私钥签署 Capsule。板端验签仍然必需，即使分发平台已签署归档和元数据。首次安装新信任证书要安排整包恢复。

每个组件单独递增数字版本，记录最低允许版本和防重放计数。系统镜像版本、Debian 软件包版本和固件版本可以不同。

**最低版本在哪里改？** 请在制作器的 `packaging/edk2-spacemit/` 下核对 `k1/debian/rules` 中的 `K1_FMP_LOWEST_VERSION`，默认值是 `1`。`k3/debian/rules` 直接传入 `-D K3_FMP_LOWEST_VERSION=1`，仅设置同名环境变量不会改变它。需要改时，单独提交打包规则。

更新前分别记下本次编译的下限、待签胶囊声明的下限和目标板当前的 `lowest_supported_fw_version`。它们可能不同。按产品的升级策略逐项核对。提高下限之前，先确认恢复版本仍会被接受。

## 去哪里改源码

先按[配套源码说明](firmware_customization.md)设置 `BOARD` 和 `FW_WORK`。组件映射和平台配置从 `$FW_WORK/edk2-spacemit/` 查起，打包检查脚本从制作器根目录查起。代码和打包规则分别提交。

**两个标识很容易拿错。** 组件映射里的 `mComponents` 决定运行时的 `ImageTypeId`。平台配置中的 `FILE_GUID` 标识编入固件的模块，构建检查报告把它记为 `module_file_guid`。不要直接把这个值填进更新包。

**K3**

- 组件映射　`edk2-platforms/Silicon/Spacemit/Library/K3FmpDeviceLib/K3FmpDeviceLib.c`
- 平台配置　`edk2-platforms/Platform/Spacemit/K3/MUSE-Pico/Feature/Capsule/K3FmpDevices.dsc`
- 打包检查　`packaging/edk2-spacemit/k3/debian/firmware/verify-k3-build.py`

**K1**

- 组件映射　`edk2-platforms/Silicon/Spacemit/Library/K1FmpDeviceLib/K1FmpDeviceLib.c`
- 平台配置　`edk2-platforms/Platform/Spacemit/K1/MUSE-Pi-Pro/Feature/Capsule/K1FmpDevices.dsc`
- 打包检查　`packaging/edk2-spacemit/k1/debian/firmware/verify-k1-build.py`

K3 的嵌入式控制器（Embedded Controller，EC）另查 `edk2-platforms/Silicon/Spacemit/K3/Library/EcFmpDeviceLib/`。只为板上实际支持更新的组件建立映射。同步维护打包检查的预期资源表，保留逐项核验。先在受控测试板刷入[编入产品证书的固件](firmware_customization.md)，再对照下面的实机数据验证。

EDK2 编译成功后，在编译电脑上列出实际编入的组件名。

```bash
report="${FW_WORK:?}/build/edk2-spacemit/${BOARD:?}-build-verification.json"
jq -er '.linked_fmp_resources[].component' "$report"
```

配套版本的 K1 列出 `edk2`、`spl`、`opensbi`，K3 还有 `esos`、`bootinfo` 和受板型限制的 `ec`。再到板上核对实际允许更新的组件。临时刷机用的 `u-boot.itb` 不能作为独立在线组件写入 EDK2 所在的槽位。

## 能开机，安装却被拒绝

先比较固件在 `BoardIdentity` 中读取的设备树根节点首个 `compatible` 和待装载荷中的板型。Linux 启动后使用的设备树可能已经更换。下面的文件和本板的组件映射文件在同一目录。

- **K3** 用 `K3ComponentPolicy.c` 将首项映射到受支持的板型。为新板增加 SPL（Secondary Program Loader，第二阶段程序加载器）、OpenSBI（Open Source Supervisor Binary Interface，开源监管态二进制接口实现）、BootInfo 和 ESOS 的适用规则，并核对 ESOS 的板名。EDK2 另用 `K3FitPolicy.c` 核对候选镜像内的设备树。通用的 `spacemit,k3` 不能代替板型。
- **K1** 的 `K1NorUpdate.h`、`K1PayloadPolicy.c` 和平台配置共同约束首项、`PcdK1BoardDescription` 和 FIT（Flattened Image Tree，扁平化镜像树）中的产品描述。参考板首项是 `spacemit,k1`，产品描述配置为 `k1-MUSE-Pi-Pro`。新板需同步更新生产配置、载荷、检查规则和测试样本。

调整分区时，同步检查该目录里的 `K3NorUpdate.c`、`K3NorUpdate.h` 或 K1 的同名对应文件，核对固定偏移、容量和保留区。K3 自研板先按[控制器更新说明](firmware_customization.md#自研-k3-板先关闭控制器更新)核对维护开关和供电策略。

## 在板上核对

```bash
cat /sys/class/dmi/id/{bios_vendor,sys_vendor,product_name,board_name}
for entry in /sys/firmware/efi/esrt/entries/*; do
    [ -d "$entry" ] || continue
    grep -H . "$entry"/{fw_class,fw_type,fw_version,lowest_supported_fw_version,last_attempt_version,last_attempt_status}
done
```

用 `fwupdmgr get-devices --json` 的 `VendorIds` 核对[厂商要求](https://lvfs.readthedocs.io/en/latest/security.html#uefi-updatecapsule)。若出现 `No vendor ID set`，检查 `UpdateError`、桌面管理接口（Desktop Management Interface，DMI）的厂商值和[插件规则](https://fwupd.github.io/libfwupdplugin/uefi-capsule-README.html)。资源表为空时，先确认使用了预期的启动固件并注册了该组件。

[试装并重启](firmware_updates.md)后再读一次。`fw_version` 应为目标版本，`last_attempt_version` 应对应这次更新，`last_attempt_status` 应为 `0`。结合本次启动标识和 [fwupdmgr 的历史记录](https://fwupd.github.io/libfwupdplugin/fwupdmgr.html)判断，不要把上次成功的记录当成本次结果。
