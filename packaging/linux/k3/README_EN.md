[简体中文](README.md)

# K3 kernel packaging files

This directory keeps the board changes. The builder assembles the full `debian/` tree when preparing sources. [Cache the upstream packaging files](../../README_EN.md#prepare-the-kernel-packaging-files) before working offline.

The reference image uses `6.18.3-1+spacemit21`. The development archive omits signing material and test keys. [sources.json](sources.json) pins the development snapshot `7ceb95356e0d` and its digest. The default package version is `6.18.3-1+spacemit21+dev1`.

| Source | Kernel package before adding your layer | Notes |
| --- | --- | --- |
| v1.0.1 reference system | `linux-image-6.18.3+deb13+16-k3-uefi` | Check the version originally installed on a board |
| v1.0.1 development archive | `linux-image-6.18.3+deb13+17-k3-uefi` | Uses the `.orig.tar.xz` in `kernel-k3` by default |
| [GitHub tag](../../../docs/en/development/maintain_sources.md) | `linux-image-6.18.3+deb13+18-k3-uefi` | Package version contains `+bsp1`. The tag includes two Ethernet fixes |

`debian/rules` generates the package definitions with `debian/control-real`. Keep the versioned image, `linux-image-k3-uefi` and both `linux-base` packages together when testing or building an image.

`BOARDS['k3-uefi']` in `debian/bin/stubble-image.py` sets the order of the embedded device trees. The stubble boot stub checks `compatible` and the model names from `machdb.txt` for each tree. See [device tree selection](../../../docs/en/development/board_adaptation.md#how-the-boot-stub-selects-a-device-tree).

`spacemit-k3-wait-before-pcie-enumeration.patch` waits for the storage link before the first scan so a Pico-ITX is less likely to miss a solid-state drive.

[Build and install](../../../docs/en/development/build_kernel.md) · [Module signing](debian/certs/README.spacemit-module-signing) · [Packaging reference](../../README_EN.md)
