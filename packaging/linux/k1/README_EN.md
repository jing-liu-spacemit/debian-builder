[简体中文](README.md)

# K1 kernel packaging files

This directory keeps the board changes. The builder assembles the full `debian/` tree when preparing sources. [Cache the upstream packaging files](../../README_EN.md#prepare-the-kernel-packaging-files) before working offline.

[sources.json](sources.json) pins commit [efee05b3553f](https://github.com/spacemit-com/linux-6.6/commit/efee05b3553fd3b3821afbee536771dc463263ee) on `k1-bl-v2.2.y` and the digest of `linux-spacemit_6.6.63.orig.tar.gz`. The default package version is `6.6.63-1+spacemit17`. For a [GitHub tag build](../../../docs/en/development/maintain_sources.md), check its build record for the selected commit and version.

`debian/ci-prepare-control` generates the package definitions. Keep both packages together for installation or image creation. The defaults are `linux-image-6.6.63+deb13+16-k1` and `linux-image-k1`.

`BOARDS['k1']` in `debian/bin/stubble-image.py` embeds just one device tree. The default is `k1-x_MUSE-Pi-Pro`. A replacement leaves no fallback tree in that kernel. [Check the target board and the embedded model](../../../docs/en/development/board_adaptation.md#k1-example) before installing.

[Build and install](../../../docs/en/development/build_kernel.md) · [Module signing](debian/certs/README.spacemit-module-signing) · [Packaging reference](../../README_EN.md)
