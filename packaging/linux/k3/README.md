[English](README_EN.md)

# K3 内核打包文件

这里只保留本板的改动。完整的 `debian/` 在准备源码时生成，离线前请先[缓存上游打包文件](../../README.md#准备内核打包文件)。

参考镜像的内核包是 `6.18.3-1+spacemit21`。配套的开发归档移除了签名材料和测试密钥。[sources.json](sources.json) 固定开发源码 `7ceb95356e0d` 和归档摘要，默认包版本为 `6.18.3-1+spacemit21+dev1`。

| 从哪里开始 | 不加产品补丁时的内核包 | 备注 |
| --- | --- | --- |
| v1.0.1 参考系统 | `linux-image-6.18.3+deb13+16-k3-uefi` | 查板上原始版本 |
| v1.0.1 开发归档 | `linux-image-6.18.3+deb13+17-k3-uefi` | 默认使用 `kernel-k3` 中的 `.orig.tar.xz` |
| [GitHub 标签](../../../docs/zh/development/maintain_sources.md) | `linux-image-6.18.3+deb13+18-k3-uefi` | 包版本含 `+bsp1`，标签已包含两项网卡修复 |

`debian/rules` 通过 `debian/control-real` 生成包定义。试装或制镜请一起保留带版本的镜像包、`linux-image-k3-uefi` 和两个 `linux-base` 包。

`debian/bin/stubble-image.py` 的 `BOARDS['k3-uefi']` 决定嵌入设备树的顺序。启动桩 stubble 逐份检查 `compatible` 和 `machdb.txt` 中的板名。详见[设备树匹配规则](../../../docs/zh/development/board_adaptation.md#启动时怎样选择设备树)。

`spacemit-k3-wait-before-pcie-enumeration.patch` 在首次枚举前等待存储链路就绪，降低 Pico-ITX 找不到固态硬盘的风险。

[编译和试装](../../../docs/zh/development/build_kernel.md) · [模块签名](debian/certs/README.spacemit-module-signing) · [打包文件参考](../../README.md)
