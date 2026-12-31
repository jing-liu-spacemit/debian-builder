[English](README_EN.md)

# K1 内核打包文件

这里只保留本板的改动。完整的 `debian/` 在准备源码时生成，离线前请先[缓存上游打包文件](../../README.md#准备内核打包文件)。

[sources.json](sources.json) 固定 `k1-bl-v2.2.y` 上的提交 [efee05b3553f](https://github.com/spacemit-com/linux-6.6/commit/efee05b3553fd3b3821afbee536771dc463263ee) 和 `linux-spacemit_6.6.63.orig.tar.gz` 的摘要。默认包版本是 `6.6.63-1+spacemit17`。使用 [GitHub 标签](../../../docs/zh/development/maintain_sources.md) 时，提交和版本以后者的构建记录为准。

`debian/ci-prepare-control` 生成包定义。默认生成 `linux-image-6.6.63+deb13+16-k1` 和 `linux-image-k1`。试装或制镜时保留两个包。

`debian/bin/stubble-image.py` 中的 `BOARDS['k1']` 只封装一份设备树，默认是 `k1-x_MUSE-Pi-Pro`。替换后，内核无法再选择原树。安装前请[核对目标板和包内的板名](../../../docs/zh/development/board_adaptation.md#k1-示例)。

[编译和试装](../../../docs/zh/development/build_kernel.md) · [模块签名](debian/certs/README.spacemit-module-signing) · [打包文件参考](../../README.md)
