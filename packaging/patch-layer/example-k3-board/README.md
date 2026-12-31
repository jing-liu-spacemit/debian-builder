[English](README_EN.md)

# K3 设备树和网卡示例

Acme 是虚构的示例厂商。`Acme K3 Box` 沿用 Pico-ITX 的硬件描述，同时增加一块 ASIX AX88172 网卡的驱动。

| 输入 | 检查什么 |
| --- | --- |
| [板级描述](input/k3-acme-box.dts) | 独立的 `model` 和首项 `compatible`（`acme,k3-box`） |
| [驱动配置](input/kernel.config) | `CONFIG_USB_NET_AX8817X=m` 对应 `asix` 模块 |
| [示例补丁](layer/layer.json) | `linux/k3/` 添加设备树，`linux/k3/debian/` 修改打包清单、板名匹配和内核配置 |

`layer/` 供对照。换内核源码后请从 `input/` 重新生成补丁，确保生成补丁和编译内核使用同一份源码。

[生成补丁、编译并核对驱动](../../../docs/zh/development/board_adaptation.md#k3-示例) · [为什么仍是参考板名](../../../docs/zh/development/board_adaptation.md#启动时怎样选择设备树)
