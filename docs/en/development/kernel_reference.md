---
sidebar_position: 7
---

# Kernel build options and patches

To enable a driver, start with [building and testing a kernel](build_kernel.md). Use this page for source patches, module signing and long-term maintenance. Acme is the fictional manufacturer in the examples.

## Build files and options

1. **Prepare the source tree.** With `--bsp-tag`, the builder checks the [GitHub tag and commit](maintain_sources.md). With the v1.0.1 sources it checks the archive against `sources.json`. If the download fails, [check the local copy](development_environment.md#get-the-sources-you-need). Both methods cache sources under `~/.cache/debian-packaging-sources/` by default. The builder adds the matching `debian/` directory to a working copy and generates `debian/control`.
2. **Check dependencies.** A native build uses the generated `debian/control` and installs missing packages with `apt-get build-dep`. Cross builds use the host tools in `packaging/lib/kernel-cross.list`. Install them in advance with `./builder setup kernel-cross`. See [development environment](development_environment.md).
3. **Build.** On x86-64, `--cross` uses the board targets in `debian/rules.gen` to build boot packages. A native build runs `dpkg-buildpackage` for the kernel and the minimum set of tools, skipping documentation and separate debug symbols by default. Find the full log in `build.log` in the output directory.

For K3, open `out/kernel-k3/`. Start with the boot packages, then check the build records and installation tools. Here `*` stands for the part of the filename that varies by version or architecture.

- `linux-image-*-k3-uefi_*.deb` — Kernel and modules. The kernel image includes the device trees.
- `linux-base-*-k3-uefi_*.deb` — Common files for this kernel version.
- `linux-image-k3-uefi_*.deb`, `linux-base-k3-uefi_*.deb` — Metapackages that depend on the versioned packages above, used for upgrades.
- `linux-headers-*`, `linux-kbuild-*`, etc. — Headers and tools for external modules, included in native builds only.

The K1 boot packages are `linux-image-*-k1_*.deb` and the metapackage `linux-image-k1_*.deb`.

**What to check before installing on either board**

- **Identify the build.** Check the source commit, packaging revision and patch layer in `BUILD-INPUTS.txt`. The line `kernel_build=cross` identifies a cross build.
- **Check the configuration.** If you supplied a separate configuration file, `kernel.config` shows your requests. See `/boot/config-RELEASE` in the package for the actual result.
- **Check file integrity.** `SHA256SUMS` lists checksums for the packages, build inputs, installation helper and optional configuration file.
- **Prepare for installation.** Use `kernel-on-board` to verify the files, simulate the installation and [test on a board](build_kernel.md#try-it-on-a-board).

Both platforms start with reference board settings. For configuration changes alone, copy the [kernel example](build_kernel.md#enable-your-own-driver).
For a new device tree, use the [board tool](board_adaptation.md) with `--config`. The storage driver for the root device must be built in or available in the initial RAM filesystem.

Run `./builder kernel --help` for all options.

| Option | Effect |
| --- | --- |
| `--dry-run` | Check configuration syntax for this board and list the package version and patches without downloading sources. Testing patches and driver dependencies requires the source tree. |
| `--cross` | On Debian 13 x86-64, build boot packages containing the kernel, modules and device trees. Expect four packages for K3 and two for K1. For headers and tools, build on `riscv64`. Use this option separately from `--prepare-only` and `--full`. |
| `--jobs N` | Number of parallel jobs. The default accounts for available processors and container quotas. Try `--jobs 2` if memory is tight. Linking the kernel needs extra memory. |
| `--output DIR` | Choose an empty directory or a path that does not yet exist. |
| `--work DIR` | Work directory, default `build/packaging/`. Choose a path without spaces or colons. Allow at least 35 GiB for the default build or 80 GiB for `--full`. |
| `--layer DIR` | Add kernel settings, source patches or board changes. |
| `--keep-tree` | Keep the source tree after a successful build, for manual rebuilds. |
| `--full` | Full build, including documentation, perf and other tools, and debug symbols. |
| `--source tarball` | Require an archive that matches the configured commit and checksum. This is the K3 default. |
| `--source git` | Fetch a commit from a configured repository. Available on K1 or with your own `repository` and `branch`. |
| `--bsp-tag TAG` | Choose [a release tag supported by this builder](maintain_sources.md). You can add `--layer`. Omit `--source`. |
| `--from-git DIR` | Use your own Linux Git repository with `--bsp-tag` or `--commit` to select the sources. |
| `--commit HASH` | Read a full 40-character commit from the local repository. If you also supply a tag, the commit must be the tagged commit or a descendant. |

## Build the kernel by hand

For a first build, follow the [kernel tutorial](build_kernel.md). If you want to inspect the generated files or call `dpkg-buildpackage` yourself, use the following steps. Open Bash as an ordinary user on Debian 13. Stay in the same terminal and choose a path without spaces or colons.

**Prepare the source.** For K1 change the first line to `BOARD=k1 TAG=k1-bl-v2.2.11-release`. This works on both `amd64` and `riscv64`. Each run starts in a fresh directory. Use `--setup` to install tools on the first run.

```bash
BOARD=k3 TAG=k3-br-v1.0.11
mkdir -p build &&
    work=$(mktemp -d "$PWD/build/manual-$BOARD-XXXXXXXX") &&
    ./builder kernel "$BOARD" --bsp-tag "${TAG:?}" --setup --prepare-only --output "$work"
```

Look for the source directory and `BUILD-INPUTS.txt` at the end of the output. Open `debian/control` in the source directory and check the package name. If all you need is the source, stop here. On `amd64` use the [cross build example](build_kernel.md) for boot packages.

**Compile on `riscv64`.** Continue only after preparation succeeds. The commands install dependencies with `apt-get build-dep` and compile as an ordinary user. Keep the three build profiles to match the repository settings. They omit documentation, limit the tools built and omit separate debug packages.

```bash
(
    set -eu
    test "$(dpkg --print-architecture)" = riscv64
    export PATH="$PWD/packaging/lib/rsync-fallback:$PATH"
    cd "${work:?}"/build-linux-"${BOARD:?}"-*/src/linux-spacemit-*
    test -s debian/control
    export DEB_BUILD_PROFILES="nodoc pkg.linux.mintools pkg.linux.nokerneldbg"
    sudo apt-get --error-on=any update
    sudo apt-get build-dep --no-remove -P "${DEB_BUILD_PROFILES// /,}" ./
    dpkg-buildpackage -b -us -uc -j2
    ls -lh ../*.deb
)
```

The packages are one level above the source directory. The subshell returns you to the builder root. It uses the same local copy helper as `build-kernel.sh` for the two local copy operations used during a kernel build. For `./builder image --kernel-dir`, use `./builder kernel` to produce the complete directory with checksums and `kernel-on-board`.

## The compiler or linker stops

In our Debian 13 x86-64 container, linking the K3 example failed with an 8 GiB memory limit. The same configuration built successfully with an 11 GiB limit. For two parallel jobs we recommend about 12 GiB to leave some room for linking.

**Find the first failure.** For example, if the tool that generates kernel type information reports `Killed`, linking can continue for several minutes. In the original builder directory, set `run` to the path printed with the error.

```bash
run=build/packaging/run-20260101T000000Z-a9D1xy
grep -nE 'Killed|Failed to (encode|generate) BTF|error:' "$run/build.log" | head
```

- For `Killed`, run `free -h` in the build environment. In a container, also check `/sys/fs/cgroup/memory.max` and `/sys/fs/cgroup/memory.events` if present. An increase in `oom_kill` during this build means a process ran out of memory and was killed.
- For `Failed to encode BTF`, check the preceding lines. The `pahole` tool produces BPF Type Format (BTF) data for the kernel. If `pahole` is missing, check build dependencies. If you confirmed a memory shortage, allow more memory for linking. Even one job can exceed the limit when linking the entire kernel.

Save any edits to the temporary source tree as patches. Preview the retry, then start a fresh build with two jobs. The original log stays in `$run`.

```bash
./builder retry "$run" --jobs 2 --dry-run
./builder retry "$run" --jobs 2
```

## Find the kernel setting for a network adapter

You have a USB (Universal Serial Bus) network adapter. Which line goes in `kernel.config`? Here is how to find it on K3 or K1.

**Identify the adapter on the board.** Run `lsusb` (from `usbutils`) and `ip -br link` before and after plugging it in. If the new interface works, you are done. If nothing appears in `lsusb`, check power, cables and the port first. Suppose `0b95:1720` appears but no interface does. Use the two numbers you see. Similar products may use different chips.

**Look up the driver on a computer.** [Prepare the sources for your platform](build_kernel.md#1-inspect-the-setting) and enter the source directory printed by `--prepare-only`. The first command finds the device. The next two follow the `asix` driver to its setting and dependencies.

```bash
grep -inE '0x0b95, *0x1720' drivers/net/usb/*.c
grep -E 'asix\.o|^asix-' drivers/net/usb/Makefile
grep -A2 '^config USB_NET_AX8817X$' drivers/net/usb/Kconfig
```

- The device ID appears in `asix_devices.c`, so the driver lists this device.
- `CONFIG_USB_NET_AX8817X` builds `asix.o`. Check for a module named `asix`.
- `depends on USB_USBNET` tells you what else to enable. Both reference configurations already set `CONFIG_USB_USBNET=y`.

**Return to the builder directory.** [Enable your own driver](build_kernel.md#enable-your-own-driver) with `CONFIG_USB_NET_AX8817X=m`. This example needs no device tree or boot firmware changes. Keep `CONFIG_CAN_VCAN=m` too if you want the previous exercise to keep working.

Enter the output directory and run `./kernel-on-board k3 verify --module asix` (use `k1` on K1). After [installing the kernel and rebooting](build_kernel.md#try-it-on-a-board), reconnect the adapter. Look for `Driver=asix` in `lsusb -t` and a new interface in `ip -br link`, then test traffic in both directions.

## Try a driver source patch

You can test a patch on a regular Debian 13 computer. This one adds `(product test)` to the `vcan` driver description so you can recognize your build on the board. Driver behavior stays the same.

**Create a separate copy once.** In the [builder directory](development_environment.md), keep the `BOARD` and `TAG` you used to [build the kernel](build_kernel.md#1-inspect-the-setting). In a new terminal run `BOARD=k3 TAG=k3-br-v1.0.11` for K3 or `BOARD=k1 TAG=k1-bl-v2.2.11-release` for K1.

This exercise starts from `examples/vcan`. To keep the network driver or other settings from `+vcan2`, change the first `cp` command to `cp -R "$HOME/my-kernel" "$layer"`.

```bash
echo "${BOARD:?}  ${TAG:?}"
(
    set -eu
    mkdir -p out
    mkdir "out/driver-${BOARD:?}-$TAG"
    layer="out/driver-$BOARD-$TAG/layer"
    cp -R examples/vcan "$layer"
    cp examples/vcan/driver-description.patch "$layer/linux/$BOARD/"
    sed -i 's/+vcan[12]/+vcan3/' "$layer/layer.json"
)
```

**Use the same tag to preview, prepare and build.** Compare `Source` with [the commit for the tag](maintain_sources.md#2-check-the-image-and-boot-it). If you maintain the v1.0.1 sources, [work on that release separately](build_kernel.md#repeat-the-build-with-the-v101-sources).

The builder picks up source patches from `linux/k3/` or `linux/k1/` for the selected platform. Look for your patch name in the preview. `--prepare-only` registers them. `dpkg-source` applies them. Each check uses a new directory so you can edit a patch and try again. Omit `--setup` if you already have the tools.

```bash
work=$(mktemp -d "out/driver-${BOARD:?}-${TAG:?}/check.XXXXXXXX") &&
(
    set -eu
    ./builder kernel "${BOARD:?}" --bsp-tag "${TAG:?}" --layer "out/driver-$BOARD-$TAG/layer" --dry-run
    echo "$work"
    ./builder kernel "$BOARD" --bsp-tag "$TAG" --layer "out/driver-$BOARD-$TAG/layer" \
        --prepare-only --setup --output "$work"
    cd "$work"/*/src/linux-spacemit-*/
    dpkg-source --before-build .
    dpkg-parsechangelog -S Version
    grep -F '(product test)' drivers/net/can/vcan.c
)
```

Look for a package version ending in `+bsp1+vcan3` and this line. If a patch conflicts, regenerate it against the selected source version.

```text
MODULE_DESCRIPTION("virtual CAN interface (product test)");
```

<details>
<summary>Compile just this driver file on x86-64 (optional)</summary>

Will the edited code compile? Stay in the same terminal to use the `work` directory and board from the previous step. Install these extra tools once on your Debian 13 computer.

```bash
sudo apt-get install --no-install-recommends gcc-riscv64-linux-gnu flex bison bc libelf-dev libssl-dev
```

Generate the configuration with the packaging rules for your board, then cross-compile `vcan.c`.

```bash
(
    set -eu
    cd "${work:?}"/*/src/linux-spacemit-*/
    case "${BOARD:?}" in
        k3) flavour=k3-uefi ;;
        k1) flavour=k1 ;;
        *) exit 1 ;;
    esac
    target="riscv64_none_$flavour"
    CC=riscv64-linux-gnu-gcc dpkg-architecture -ariscv64 -c \
        make -f debian/rules.gen "setup_${target}_image"
    out="debian/build/build_$target"
    grep -x 'CONFIG_CAN_VCAN=m' "$out/.config"
    make -j2 ARCH=riscv CROSS_COMPILE=riscv64-linux-gnu- O="$out" drivers/net/can/vcan.o
    strings "$out/drivers/net/can/vcan.o" | grep -F 'virtual CAN interface (product test)'
)
```

If you see `description=virtual CAN interface (product test)`, the object file `vcan.o` contains your change. You still need a full build for a loadable module and installable packages. For your own driver, substitute its configuration option, object file and a check for your change.

</details>

Once you finish checking, you can delete the printed `check.` directory. Keep the adjacent `layer/`. The next build starts from fresh sources, so save your edits as patches.

**To try the change on your board**, run the command below on x86-64. Omit `--cross` on `riscv64`. If you switch computers, use the same builder revision, set the same `BOARD` and `TAG` and copy `out/driver-$BOARD-$TAG/layer/` to the same location.

```bash
./builder kernel "${BOARD:?}" --bsp-tag "${TAG:?}" --layer "out/driver-$BOARD-$TAG/layer" \
    --cross --jobs 2 --setup --output "out/kernel-$BOARD-bsp-vcan3"
```

Use the `kernel-$BOARD-bsp-vcan3` directory to [try the packages on the board](build_kernel.md#try-it-on-a-board). After rebooting, `modinfo -F description vcan` should print `virtual CAN interface (product test)`. Also [test the driver](build_kernel.md#test-the-driver).

## Add your own kernel patches

Keep your changes in a separate directory. The builder applies them to the temporary source tree and keeps its original packaging files intact. You can use any one of the following three kinds of files on its own.

**Keep your changes in your product repository.** The builder ignores `out/` by default. If continuing the exercise, copy `out/driver-$BOARD-$TAG/layer/` into your product repository, set `+vcan4` in `layer.json` and use a new output directory such as `out/kernel-$BOARD-bsp-vcan4`.

```text
my-layer/
├── layer.json
└── linux/k3/
    ├── kernel.config                   Kernel settings
    ├── 0001-my-driver-fix.patch         Driver source patch
    └── debian/                          Packaging patches
        └── 0001-adjust-packaging.patch
```

This **separate example starts from the public K3 tag**. For K1, change both the directory and `boards` to `k1` and use the K1 tag. Moving from `+vcan3` to `+acme1` would be a downgrade.

```json
{
  "name": "my-layer",
  "version_suffix": "+acme1",
  "components": ["linux"],
  "boards": ["k3"],
  "maintainer": "Your Name <you@example.com>"
}
```

- Put **source patches** in `linux/k3/*.patch` with `a/` and `b/` path prefixes. The builder appends them to `debian/patches/series` for `dpkg-source` to apply during the build.
- **Packaging patches** (`linux/k3/debian/*.patch`) can modify files under `debian/` except `changelog`. The builder stops on conflicts during source preparation.
- **Kernel settings** (`linux/k3/kernel.config`) are appended last to `debian/config.local/riscv64/config.k3-uefi`. On K1 use `linux/k1/kernel.config` and `debian/config/riscv64/config.k1`. Use standard entries such as `CONFIG_NAME=y`, `CONFIG_NAME=m` or `# CONFIG_NAME is not set`. List each option only once.
- **Version suffix.** On the same source and packaging version, increment `+acme1` to `+acme2`. A suffix starting with `~` sorts before the original. Use letters, digits, dots, plus signs and tildes.

**Will the new package upgrade the old one?** Replace the example values below with the full `version` from each build’s `BUILD-INPUTS.txt`. With `--commit`, the short commit ID appears in `+git…` before the product suffix. If the commit changes, a higher suffix alone can still produce a lower package version.

```bash
old='6.18.3-1+spacemit21+dev1+bsp1+acme1'
new='6.18.3-1+spacemit21+dev1+bsp1+acme2'
if dpkg --compare-versions "$new" gt "$old"; then
    echo OK
else
    echo 'Stop. The new version is not higher.'
fi
```

Only `OK` means the version is newer. If the order is wrong, keep the tag fixed, carry changes in a patch layer, increment the product suffix and compare again.

**How do I create my own patch?** The tree unpacked by `--prepare-only` has no Git history. Choose a workflow.

- When you [start a product branch at a GitHub tag](maintain_sources.md#use-your-own-linux-repository), commit source changes on that branch. To reuse patches across products, export each change with `git format-patch -1 --stdout` and number the patches in order. Build either the original tag with your patches or the commit containing the fixes. Apply each change only once.
- **K3 with v1.0.1 sources** — Unpack the verified `.dsc` as described in `kernel-k3/README.md`.
- **K1 with v1.0.1 sources** — Follow [the matching source instructions](build_kernel.md#repeat-the-build-with-the-v101-sources) to run `--prepare-only`. In the source directory it prints, run `dpkg-source --before-build .`.

Export your changes against the patched tree. Include only the new patches in `--layer`. Passing this tree to `--from-git` would apply the Debian patches twice.
- For a single file, start from one tree with the reference patches applied. Keep `vcan.c.orig` before editing and `vcan.c` after editing. Run `diff -u --label a/drivers/net/can/vcan.c --label b/drivers/net/can/vcan.c vcan.c.orig vcan.c > 0001-my-driver-fix.patch`. Exit status 1 means differences were found. Review the patch and put it in the board directory above.

**Generate a driver patch from the before and after files at one tag.** Comparing two release trees would also capture upstream changes. When moving to a new tag, test the existing patches one at a time and drop fixes already included upstream.

Stay with your selected sources in the builder directory. Run `BOARD=k3 TAG=k3-br-v1.0.11` for K3 or `BOARD=k1 TAG=k1-bl-v2.2.11-release` for K1. First check that your patches apply.

```bash
./builder kernel "${BOARD:?}" --bsp-tag "${TAG:?}" --layer my-layer \
    --prepare-only --setup --output "out/check-$BOARD-$TAG-acme1"
```

In the source directory printed at the end, run `dpkg-source --before-build .`. Check that your changes took effect. Go back to the builder directory to compile. This example uses x86-64. On `riscv64` omit `--cross`.

```bash
./builder kernel "${BOARD:?}" --bsp-tag "${TAG:?}" --layer my-layer --cross --jobs 2 \
    --output "out/kernel-$BOARD-bsp-acme1"
```

To add a device tree for a new board, let `new-board-layer.py` generate the patch layer. See [Adapt your own board](board_adaptation.md).

## Module signing

Local builds in this guide produce modules without a release signature. Run `modinfo -F signer vcan` to check the signer and `sudo dmesg | grep -i vcan` to read the load messages. If the interface works but you see `module verification failed` and `tainting kernel`, the kernel allowed the unverified module to load and recorded that state. Products that enforce verification need a trusted signature. See [Linux kernel module signing](https://docs.kernel.org/admin-guide/module-signing.html).

Use a packaging patch to replace `debian/certs/spacemit-module-signing.pem` with your public certificate. Build with `--keep-tree` to retain `scripts/sign-file` or obtain `usr/lib/linux-kbuild-*/scripts/sign-file` from the matching `linux-kbuild-*` package. Sign the final `.ko` files in a controlled signing environment before compressing them in the original format. Avoid stripping modules after signing. Regenerate the package checksums, repack and update `SHA256SUMS` in the output directory. Reinstall and check signatures and loading. Keep private keys out of source, patch layers, images and deliverables. See `packaging/linux/k3/debian/certs/README.spacemit-module-signing`.

## Keep your kernel from being replaced by upgrades

Debian sorts `+spacemit21+dev1+acme1` above `+spacemit21+dev1`. A subsequent `+spacemit22` can supersede your version. Inspect the actual candidates with `apt-cache policy linux-image-k3-uefi linux-base-k3-uefi` (use `linux-image-k1` for K1) and `apt-get -s upgrade`.

- For short tests, hold the metapackages with `sudo apt-mark hold linux-image-k3-uefi linux-base-k3-uefi` or `sudo apt-mark hold linux-image-k1`. Use `unhold` after validating the next combination.
- For a product, publish the matching set through [your own archive](../system_integration/self_hosted_software_source.md) and check priorities. Track upstream security fixes, rebuild the layer on the new baseline and test boot and rollback.
