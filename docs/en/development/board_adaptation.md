---
sidebar_position: 5
---

# Add a device tree for your board

A device tree tells Linux which devices are fitted, which bus they use and how their pins and supplies are wired. **Same wiring, missing driver?** [Change the kernel configuration](build_kernel.md). **Different wiring?** Start here.

If the system boots but a peripheral is missing, check its driver and device tree against the schematic. If boot fails, [start with the serial log](./index.md#what-changed-on-your-board).

The examples use Acme, a fictional manufacturer. [Get the builder](development_environment.md), open `debian-builder` and choose the [K3](#k3-example) or [K1](#k1-example) exercise. Renaming a board demonstrates patch generation. For real hardware, [work from your own schematic](#switch-to-your-hardware).

Use the same [Linux release tag](maintain_sources.md) to generate the device tree and build the kernel.

Use a working reference installation to try the example packages. If you already installed `+vcan1`, restore the reference installation first. With the same base version, `+acme1` sorts before `+vcan1`.

<details>
<summary>Working with the matching v1.0.1 sources</summary>

Omit `--bsp-tag` and its value in both steps. The package version will omit `+bsp1`.

</details>

## K3 example

### 1. Read the example

Open the two sample files included with the builder.

```bash
cat packaging/patch-layer/example-k3-board/input/k3-acme-box.dts
cat packaging/patch-layer/example-k3-board/input/kernel.config
```

The first file includes the Pico-ITX device tree and inherits most of its settings. These lines give the board its own name and identifier.

```dts
#include "k3-pico-itx.dts"

/ {
    model = "Acme K3 Box";
    compatible = "acme,k3-box", "spacemit,k3";
};
```

The second file adds support for an ASIX AX88172 Ethernet adapter. Its driver is disabled in the reference K3 configuration. The line `CONFIG_USB_NET_AX8817X=m` builds the `asix` driver as a module. You can check the package even if you don’t have the adapter.

### 2. Generate the patches

Run this on a Debian 13 computer or board. The first run uses `--setup` to install tools. The builder downloads and verifies the K3 kernel source, compiles the device tree with `gcc` and `dtc` as a check and generates patches for the kernel and packaging files.

```bash
./builder board k3 --bsp-tag k3-br-v1.0.11 --setup
```

Look for `k3-acme-box`, `acme,k3-box` and package version `6.18.3-1+spacemit21+dev1+bsp1+acme1`. Inspect `out/layer-k3/layer.json` and the accompanying patches. On x86, you can stop here to review the example.

### 3. Build the kernel with the new tree

Build on a [Debian 13 x86-64 computer](development_environment.md). On `riscv64`, omit `--cross`. If you switched computers, repeat step 2 with the same builder version on the new machine.

```bash
./builder kernel k3 --bsp-tag k3-br-v1.0.11 --layer out/layer-k3 --cross --setup \
    --jobs 2 --output out/kernel-k3-acme1
```

Run both checks from the builder directory. The first reads the device trees embedded in the boot image. The second checks for the network driver. Both work with the local packages, without a board.

```bash
./builder board k3 --inspect out/kernel-k3-acme1
(cd out/kernel-k3-acme1 && ./kernel-on-board k3 verify --module asix)
```

**Check the trees.** The three reference boards should still be there, with your board last. If you only see the reference boards, check the directories passed to `--layer` and `--inspect`.

```text
4. Acme K3 Box
   compatible: acme,k3-box spacemit,k3
   Firmware model: Acme K3 Box
   Firmware model: acme k3 box board
```

**Check the names.** The first line shows the model in the kernel device tree. The two `Firmware model` lines list names the kernel package maps to this tree. Compare them with the firmware source or the serial log before Linux starts. Watch for differences in case, spaces and hyphens. For example, the reference firmware can report `SpacemiT K3 Pico ITX` while the Linux tree says `SpacemiT K3 Pico-ITX`. If you see `no entry in .machdb` and need to select the tree by model, check `--firmware-model` and the packaging patch.

**Check the driver.** Look for a path ending in `/asix.ko` or a compressed variant such as `/asix.ko.zst`. If you get no output, check that `layer_name` in `out/kernel-k3-acme1/BUILD-INPUTS.txt` is `k3-acme-box`. Then check `input/kernel.config` and the build log.

[Try the kernel on a board of the same model](build_kernel.md#try-it-on-a-board). After rebooting, compare `ip -br link` before and after plugging in the adapter. **An original Pico-ITX may still select its own tree.** You can still test the driver. On your new board, also [check the selected device tree](#check-on-the-board).

## K1 example

K1 embeds a single device tree. This example inherits `spacemit,k1-x` from MUSE Pi Pro and changes the name to `acme k1 muse pi pro`. Omit `--firmware-model` for K1.

```bash
cat packaging/patch-layer/example-k1-board/input/k1-acme-muse.dts
./builder board k1 --bsp-tag k1-bl-v2.2.11-release --setup
```

Look for `k1-acme-muse` and version `6.6.63-1+spacemit17+bsp1+acme1`. Build on a Debian 13 x86-64 computer as follows. On `riscv64`, omit `--cross`.

```bash
./builder kernel k1 --bsp-tag k1-bl-v2.2.11-release --layer out/layer-k1 --cross --setup \
    --jobs 2 --output out/kernel-k1-acme1 &&
    ./builder board k1 --inspect out/kernel-k1-acme1
```

**Expect one device tree.** Its model should be `acme k1 muse pi pro` and its `compatible` should be `spacemit,k1-x`. If you still see `spacemit k1-x MUSE-Pi-Pro board`, check the patch layer and output directory before installing. If you compile on another machine, generate the patches there first.

**Before installation, check the physical board.** Compare its markings, hardware revision and firmware model with the device tree shown by `--inspect`. A K1 package carries only one tree. Two K1 products can differ in power, pin assignments and peripherals. Stop if you cannot confirm the match.

## Switch to your hardware

**Start with your schematic.** Copy the sample inputs into your source directory and choose a unique board name. Adapt power, pins and boot storage first, then add peripherals one by one. Changes to memory, boot media or board detection also call for a [boot firmware review](firmware_customization.md). The examples change names and a few settings. They still describe reference hardware.

**Pass your changes to the builder.** Expand the command for your platform and try the original example first. For your hardware, change `--dts`, the maintainer, version suffix and output directory.

<details>
<summary>K3 device tree and firmware board names</summary>

```bash
packaging/new-board-layer.py --soc k3 --bsp-tag k3-br-v1.0.11 \
    --dts packaging/patch-layer/example-k3-board/input/k3-acme-box.dts \
    --firmware-model "Acme K3 Box" --firmware-model "acme k3 box board" \
    --config packaging/patch-layer/example-k3-board/input/kernel.config \
    --maintainer "Acme <dev@example.invalid>" --suffix +acme2 \
    --output out/layer-k3-acme2
```

Copy the exact board name from the firmware device tree or the serial log before Linux starts. Pass `--firmware-model` once per name. Supply your own driver settings or omit `--config` if unnecessary.

</details>

<details>
<summary>K1 device tree</summary>

```bash
packaging/new-board-layer.py --soc k1 --bsp-tag k1-bl-v2.2.11-release \
    --dts packaging/patch-layer/example-k1-board/input/k1-acme-muse.dts \
    --maintainer "Acme <dev@example.invalid>" --suffix +acme2 \
    --output out/layer-k1-acme2
```

</details>

**Rebuild the kernel.** Use the previous output as `--layer`. For the K1 example, change the first line to `BOARD=k1`. Omit `--cross` on `riscv64`.

```bash
BOARD=k3
case "$BOARD" in
    k3) TAG=k3-br-v1.0.11 ;;
    k1) TAG=k1-bl-v2.2.11-release ;;
esac
./builder kernel "$BOARD" --bsp-tag "$TAG" --layer "out/layer-$BOARD-acme2" \
    --cross --setup --jobs 2 --output "out/kernel-$BOARD-acme2" &&
    ./builder board "$BOARD" --inspect "out/kernel-$BOARD-acme2"
```

For your board, use your own layer and output directories. Keep the inputs and patches in your product repository. Increment the suffix for each change on the same base. When switching commits or updating the kernel, regenerate and compare the patches, then [check the full package versions](kernel_reference.md#add-your-own-kernel-patches) before installing or creating images.

## Check on the board

Check the boot firmware and partition layout for your board first. Then choose one method.

- [Try the kernel on your board](build_kernel.md#try-it-on-a-board).
- [Build and flash a system archive](integrate_image.md#replace-the-kernel) from the full output directory. The custom board example above uses `--release v1.0 --kernel-dir "out/kernel-$BOARD-acme2"`.

After rebooting, check which device tree the system used.

```bash
tr '\0' '\n' < /proc/device-tree/compatible | head -n 1
tr '\0' '\n' < /proc/device-tree/model
uname -r
```

| Where you test | Expected result |
| --- | --- |
| Original K3 Pico-ITX | The reference model may still appear. Connect a supported adapter to test the driver. |
| K3 board reporting the example identity in firmware | Expect `acme,k3-box` and `Acme K3 Box`. If they differ, check the matching order below. |
| Board with the K1 example tree | The first `compatible` stays `spacemit,k1-x`. Check that `model` is `acme k1 muse pi pro`. |
| Your production board | Check your own identifiers, active root filesystem and every changed peripheral. Repeat after a cold boot. |

## Troubleshooting

### Generating patches and building the kernel

- **`gcc` reports `No such file or directory`.** Check the file and relative path in `#include`. The `--include` option adds files only to the top of `spacemit/`. For `#include "sub/x.dtsi"`, put the file under `sub/` in the `.dts` directory.

- **Generation reports that a local file conflicts with a kernel file.** A local file has the same name as an existing kernel file or directory but different content, or two local files would land in the same place. Rename it as prompted and update the `#include`.

- **The build reports `missing or invalid device tree`.** The `.dts` did not produce the `.dtb`. Check that the file name matches the Makefile entry and look for `.dts` syntax errors in `build.log`.

- **The build reports `vendored stubble source changed`.** `machdb.txt` was edited by hand without updating `SOURCE.json`. Generate the layer with `new-board-layer.py` instead.

### Checking the package and the running board

- **`--inspect` does not list your model.** Check the output directory, the target board and `layer_name` in `BUILD-INPUTS.txt`. If you only have a standalone `.dtb`, check the [packaging patch for the boot image](#how-the-boot-stub-selects-a-device-tree).

- **`--inspect` lists your board but Linux shows another model.** Run `kernel-on-board` with `running` to check that the installed kernel actually booted. Read the original values in the firmware source and early serial logs. On K3, check the listed order and `machdb.txt` for an earlier match. On K1, check the single tree. `/proc/device-tree` shows the final tree passed to Linux.

- **Serial output stops early in the kernel.** Check console arguments, serial port and interrupt nodes. Compare with a known working configuration and reapply the board changes one at a time.

## How the boot stub selects a device tree

The SpacemiT Debian packaging tools embed device trees in the kernel image, `/boot/vmlinux-*`. The stubble boot stub selects the tree at startup.

- **K3** embeds multiple device trees. With the default configuration, stubble checks each tree in the order in which it was embedded. For each candidate, it first compares the initial `compatible` string with the first one in the firmware tree. If that fails, it checks whether the firmware `model` maps to this candidate in `machdb.txt`. The first match wins. Reusing a reference `model` can select an earlier tree even if the new board has a distinct `compatible`.
- **K1** embeds a single device tree and always uses it.

Installing a `.dtb` in `/usr/lib/linux-image-<version>/spacemit/` does not add it to the boot image. The layer includes patches for both the kernel source and the packaging.

- **Source patch `board-<name>.patch`**\
  Adds the `.dts` and the local files it includes (`.dtsi`, headers) and registers the `.dtb` in `arch/riscv/boot/dts/spacemit/Makefile`.
- **Packaging patch `debian/board-<name>.patch`**\
  Updates the list in `debian/bin/stubble-image.py`. K1 replaces the original board. K3 adds the new board and its firmware `model` strings to `machdb.txt` and updates the digest in `SOURCE.json`. The patch may add kernel settings.

## File requirements for your own device tree

1. **Device tree source.** Start from the closest reference, such as `k3-pico-itx.dts` on K3 or `k1-x_MUSE-Pi-Pro.dts` on K1. Choose a new file name such as `k3-acme-box.dts`. The name without `.dts` identifies your board. Start it with a letter or digit and use only letters, digits and `_ . + -`. Avoid names already used in the kernel’s `spacemit/` directory.

   On K3, use your own company prefix for the first `compatible`. It must differ from the first `compatible` of every board in the kernel's `spacemit/` directory, and from every `Compatible:` already registered in `machdb.txt` (including non-SpacemiT boards such as `deepcomputing,fml13v05`), or stubble cannot tell the boards apart. K1 embeds only one device tree and the script does not check for duplicates, so keeping `spacemit,k1-x` is fine there.

   Put your `.dtsi` files and headers beside the `.dts` or in subdirectories. The script preserves relative paths and resolves `#include` as if the files were already in the kernel’s `spacemit/` directory. A file in a subdirectory can use `#include "../k3-camera.dtsi"` to include a kernel file. Pass other files individually with `--include` to place them at the top of `spacemit/`.

   Check your files against these rules. The script names the file if a check fails.

   - Use relative paths for local includes. You can still use `#include <dt-bindings/...>` for kernel headers.
   - Use only letters, digits and `_ . + - @` for files and subdirectories. Avoid spaces.
   - Check that all files are nonempty.
   - Keep your `.dts` and local files outside the kernel source tree so that the script can identify them.
   - The script reuses identical files already in the kernel tree. If the contents differ, rename the local file and update its `#include` directives.

2. **The model reported by the firmware (K3).** Check the firmware device tree source or the boot log before Linux starts. `/proc/device-tree/model` shows the value Linux received. The boot stub may already have selected a different tree.

   EFI Development Kit II (EDK2) and U-Boot may report different values, such as `SpacemiT K3 Pico ITX` and `spacemit k3 pico-itx board`. Pass `--firmware-model` once for each value used by your board, with no leading spaces. You may omit this option if the firmware uses the tree you are compiling and the tree contains a `model`.

   Choose a unique firmware `model`. Check existing kernel board models and `Model:` entries in `machdb.txt` for collisions, including prefixes. For example, `SpacemiT K3 Pico` can match `SpacemiT K3 Pico ITX`. Also check the firmware tree’s first `compatible` for conflicts. See `packaging/linux/k3/debian/lib/stubble/pe.c` for the selection order.

3. **Optional kernel configuration fragment.** Use 8-bit Unicode Transformation Format (UTF-8) text. Specify one setting per line, such as `CONFIG_XXX=y`, `CONFIG_XXX=m` or `# CONFIG_XXX is not set`. Blank lines and comments starting with `#` are allowed.
