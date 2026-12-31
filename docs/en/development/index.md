---
sidebar_position: 5
---

# Development guide

## Customize the system

If the board boots, keep the existing firmware. [Get the builder](development_environment.md#where-to-get-it) on a Debian 13 computer and start with your goal.

| Goal | Recommended steps |
| --- | --- |
| Preinstall an application | [Add it to the desktop archive](integrate_image.md) and keep the existing kernel |
| Enable a driver | [Build from a public tag and try the kernel on the board](build_kernel.md). No image build is required. |
| Make an image with a new kernel | [Build the kernel and image in one step](maintain_sources.md). If you already have kernel packages, [use them directly](integrate_image.md#replace-the-kernel). |

The examples use the public v1.0 desktop archive. `--release` selects the system archive and `--bsp-tag` selects the source tag. See [advanced topics](../system_integration/index.md) for matching a release, working offline or building a base system.

## What changed on your board?

Set up the serial console and have the power specifications and **a recovery procedure for this board** ready. Start with the first symptom that applies. If the boot menu appears, check whether it lists **the drive you intend to boot**.

1. **No output or memory initialization stalls.** Check power, reset, console wiring, boot mode and memory settings. See [Early boot](firmware_customization.md).
2. **Memory is ready but the menu or drive is missing.** Find the last successful stage in the serial log. Check platform initialization, storage power and drivers in the [boot firmware](firmware_customization.md).
3. **Linux cannot mount the root filesystem.** Check the drive and `root=`. Follow the [kernel checks](build_kernel.md#troubleshooting) for the storage driver and initial filesystem.
4. **You can log in but a peripheral is missing.** If the wiring is unchanged, check the [driver](build_kernel.md). If pins, supplies or buses changed, compare the [device tree](board_adaptation.md) with your schematic.
5. **The system boots and peripherals work.** Keep the tested kernel and firmware. [Preinstall apps](integrate_image.md) or [choose the base system](../system_integration/build_debian_image.md).

**Rebuilding a boot component?** [Build U-Boot or OpenSBI from a GitHub tag](firmware_from_tag.md) to make a development archive. For EDK2 or an entire boot chain, use [the matching firmware sources](firmware_customization.md).

## After shipping

- **Software updates** Test installation and rollback on one board, then [distribute packages from your own repository](../system_integration/self_hosted_software_source.md).

- **Boot firmware** Test a [complete firmware bundle and recovery](firmware_packaging.md). To target one model, [check the firmware identifiers](firmware_identity.md), then [set up your release process](firmware_updates.md).

- **For the next maintainer** Save the board model, revision, original archive, builder commit, lists, patches and output. For a custom kernel, also keep `BUILD-INPUTS.txt` and the previous working kernel packages.

## Check the kernel in v1.0.1

The table lists the reference kernels for v1.0.1. Check on the board after a reboot. Two builds can share the same `uname -r` value. `uname -v` identifies the running build and `dpkg-query` shows the package installed on disk.

```bash
uname -r
uname -v
dpkg-query -W -f='${Package} ${Version}\n' "linux-image-$(uname -r)"
findmnt /
```

| Kernel | Debian package version |
| --- | --- |
| K3 | `6.18.3-1+spacemit21` |
| K3 [development kit](development_environment.md#get-the-sources-you-need) `7ceb95356e0d` | `6.18.3-1+spacemit21+dev1` |
| K1 | [`6.6.63-1+spacemit17`](https://github.com/spacemit-com/linux-6.6/commit/efee05b3553fd3b3821afbee536771dc463263ee) |

On the original image, check the output of `uname -r` for your board.

- **K3** shows `6.18.3+deb13+16-k3-uefi`, built from vendor commit `fd0dc5ea`.
- **K1** shows `6.6.63+deb13+16-k1`, built from commit `efee05b3`.

The K3 development archive retains the reference driver fixes and omits signing material and test keys. Its default kernel ends in `+17-k3-uefi`. Adding a layer such as `examples/vcan` gives `+18-k3-uefi`. Keep the original kernel for recovery.

If you used `--release v1.0` for the application exercise, the builder keeps the kernel from that archive. Before any system updates, expect `6.18.3-1+spacemit18` on K3 and `6.6.63-1+spacemit16` on K1.

With `--rootfs`, `--release` selects the system template only. Check the kernel you imported or installed during the build.
