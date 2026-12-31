[English](README_EN.md)

# K1 设备树示例

[输入文件](input/k1-acme-muse.dts)沿用 MUSE Pi Pro 的硬件描述，只把 `model` 改为 `acme k1 muse pi pro`。Acme 是虚构的示例厂商。

这个示例用来检查改名是否生效。K1 启动镜像只带一份设备树，生成时省略 `--firmware-model`。改引脚、供电或总线时，应根据实际电路更新设备树，不能只改板名。

[生成补丁并核对包内板名](../../../docs/zh/development/board_adaptation.md#k1-示例) · [K1 内核打包文件](../../linux/k1/README.md)
