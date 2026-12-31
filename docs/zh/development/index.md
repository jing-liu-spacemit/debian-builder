---
sidebar_position: 5
---

# 开发指南

## 系统定制

板子能启动时，先保留原有启动固件。在 Debian 13 电脑上[取得制作器](development_environment.md#到哪里取)，按目标选一项。

| 目标 | 推荐做法 |
| --- | --- |
| 预装应用 | [在原桌面系统包中加入应用](integrate_image.md)，沿用原内核 |
| 启用驱动 | [用公开标签编译内核并在板上试装](build_kernel.md)，无需制镜 |
| 制作带新内核的镜像 | [编译公开标签并直接制镜](maintain_sources.md)。已有内核包时[直接装入镜像](integrate_image.md#更换内核)，跳过编译 |

应用和制镜示例用公开的 v1.0 桌面系统包。`--release` 选系统包，`--bsp-tag` 选源码标签。需要指定版本、离线构建或自选基础系统时，见[进阶参考](../system_integration/index.md)。

## 我的板子和参考板不一样

先准备串口、供电资料和**本板可用的恢复办法**。按顺序找到最早出现的问题。看到启动菜单时，也要确认菜单里能选到**打算启动的那块盘**。

1. **没输出，或卡在内存初始化。** 先查供电、复位、串口接线、启动模式和内存参数。见[早期启动](firmware_customization.md)。
2. **内存已就绪，没看到菜单或目标盘。** 对照串口最后一条成功日志，查平台初始化、存储供电和[启动固件](firmware_customization.md)里的驱动。
3. **Linux 已启动，挂不上根卷。** 先核对目标盘和 `root=`，再按[内核检查](build_kernel.md#常见问题)排查存储驱动和初始内存文件系统。
4. **能登录，新外设不能用。** 接线没变先查[驱动](build_kernel.md)。改过引脚、供电或总线，对照原理图核对[设备树](board_adaptation.md)。
5. **启动和外设都正常。** 沿用验证过的内核与固件，开始[预装应用](integrate_image.md)或[自选基础系统](../system_integration/build_debian_image.md)。

**确定要改启动固件？** 只改 U-Boot 或 OpenSBI，可以[从 GitHub 标签编译并组包](firmware_from_tag.md)。要改 EDK2 或重编整套启动组件，选[配套固件源码](firmware_customization.md)。

## 板子交付以后

- **更新软件**　先在一台板上试装和回退，再[用自己的软件源分发](../system_integration/self_hosted_software_source.md)。

- **更新启动固件**　先验证[本板的完整固件包和恢复流程](firmware_packaging.md)。需要按板型推送时，先[核对更新标识](firmware_identity.md)，再[配置自己的发布流程](firmware_updates.md)。

- **留给下一位维护者**　保存板型、硬件版本、原包、制作器提交号、清单、补丁和本次成品。自己编过内核时，一并保留 `BUILD-INPUTS.txt` 和能启动的上一版内核包。

## 怎样确认 v1.0.1 用的是哪版内核

下表列出 v1.0.1 的参考内核。请在板子上核对，刚装过内核时先重启。两次构建的 `uname -r` 可能相同。`uname -v` 显示正在运行的内核构建信息，`dpkg-query` 显示磁盘上安装的包版本。

```bash
uname -r
uname -v
dpkg-query -W -f='${Package} ${Version}\n' "linux-image-$(uname -r)"
findmnt /
```

| 内核 | Debian 包版本 |
| --- | --- |
| K3 | `6.18.3-1+spacemit21` |
| K3 [开发版](development_environment.md#按需取得源码) `7ceb95356e0d` | `6.18.3-1+spacemit21+dev1` |
| K1 | [`6.6.63-1+spacemit17`](https://github.com/spacemit-com/linux-6.6/commit/efee05b3553fd3b3821afbee536771dc463263ee) |

在原版镜像上，`uname -r` 的输出应与下面的板型一致。

- **K3** 显示 `6.18.3+deb13+16-k3-uefi`，对应厂商源码提交 `fd0dc5ea`。
- **K1** 显示 `6.6.63+deb13+16-k1`，对应源码提交 `efee05b3`。

K3 开发归档保留了参考版的驱动修复，移除了签名材料和测试密钥。开发版内核默认以 `+17-k3-uefi` 结尾，加上 `examples/vcan` 等补丁层后为 `+18-k3-uefi`。保留原内核以便回退。

如果预装应用练习用了 `--release v1.0`，制作器会保留 v1.0 原包里的内核。未做系统更新时，K3 应为 `6.18.3-1+spacemit18`，K1 应为 `6.6.63-1+spacemit16`。

用 `--rootfs` 导入时，`--release` 只选择系统模板。请核对自己导入或在制镜时安装的内核。
