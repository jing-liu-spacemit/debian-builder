---
sidebar_position: 8
---

# Customize the boot firmware

Before changing boot firmware, connect the serial console, back up your data and prepare recovery tools and known working firmware for this board. **Never flash a reference bundle directly onto an unverified board.**

Check drive power, wiring and boot order. If Linux is already logging messages, start with [the root device and storage driver](build_kernel.md#troubleshooting).

## Where does the serial log stop?

Follow the reference board’s startup sequence. Identify the last successful step in the serial log. Rule out hardware issues before modifying the corresponding component.

1. **No output or memory training stalls.** Check power, reset, boot mode, serial wiring and clocks. Then inspect the U-Boot Secondary Program Loader (SPL) and memory parameters. This stage uses `FSBL.bin` (First Stage Boot Loader).
2. **Memory is ready but the next stage stalls.** Read the OpenSBI (Open Source Supervisor Binary Interface) log. Check platform initialization, core startup, interrupts, reserved memory and the device tree passed on. This stage uses `fw_dynamic.itb`.
3. **Firmware cannot see the drive or reports the wrong board.** Check storage drivers, boot order and board detection in EDK2 (EFI Development Kit II). This stage uses `edk2.itb`.
4. **The GRUB (GRand Unified Bootloader) menu appears, but the selected system fails to load.** Check the kernel, initial filesystem and boot device in the menu entry. See [Boot files in the system](build_kernel.md#check-the-boot-files-before-rebooting).

**If the drive disappears only during flashing**, check `factory/FSBL.bin`, the temporary loader `u-boot.itb` and `fastboot.yaml`. In the reference layout the `uboot` partition contains **`edk2.itb`**. Changing that file leaves the temporary flashing loader unchanged.

To change only U-Boot or OpenSBI, [build from a public tag and repack](firmware_from_tag.md).

Use the matching sources for v1.0.1 fixes, EDK2 or auxiliary-core firmware. If you already have the kit, start at [step 2](#2-check-out-the-matching-sources). The builder prepares the reference package there too.

## 1. Find the source revisions in the firmware package

Open Bash in the [builder directory](development_environment.md#where-to-get-it) on a Debian 13 host. For K1 use `BOARD=k1`. With `--reference-only` the builder fetches and verifies the v1.0.1 firmware archive and signed manifests without a source kit. Use `--setup` on the first run to install tools.

```bash
BOARD=k3
FW_WORK="$PWD/out/reference-$BOARD"
./builder firmware "$BOARD" --reference-only --setup --output "$FW_WORK" &&
    jq '.partitions[] | [.name, .offset, .size, .image]' "$FW_WORK/reference/partition_nor.json"
```

You should see three original source revisions, followed by partition names, offsets, sizes and files. The extracted reference is under `$FW_WORK/reference`. Keep it for the [offline packaging exercise](firmware_packaging.md). This step leaves the board untouched.

### Extract an archive offline

While online, run `./builder setup firmware` once. Keep the [required files](development_environment.md#preparing-to-work-offline) separate by release and board. For example, place the K3 files for the selected release in `~/downloads/k3`. The builder includes the public key.

For any `./builder firmware` command on this page, replace `--setup` with `--downloads "$HOME/downloads/$BOARD" --offline`. Keep the release option as shown. A build from a public tag also needs the cached source and build tools.

<details>
<summary>What if I have the firmware archive but no builder?</summary>

Install `jq` and `python3`. Put the [verified Firmware archive and release manifest](../image.md) in `~/downloads`. Check the platform and file name before extracting to a new directory.

```bash
DOWNLOADS="$HOME/downloads"
manifest="$DOWNLOADS/release-manifest.json"
BOARD=$(jq -er '.board | select(. == "k3" or . == "k1")' "$manifest")
name=$(jq -er '.files[] | select(.role == "Firmware") | .name' "$manifest")
FW_ARCHIVE="$DOWNLOADS/$name"
echo "$BOARD"
ls -lh "$FW_ARCHIVE"
```

Acme is a fictional manufacturer. Each extraction gets a new directory under `~/acme`.

```bash
mkdir -p "$HOME/acme"
FW_WORK=$(mktemp -d "$HOME/acme/firmware-${BOARD:?}.XXXXXXXX")
(
    set -eu
    case "$BOARD" in k3|k1) ;; *) exit 1 ;; esac
    echo "${FW_WORK:?}"
    mkdir "$FW_WORK/reference"
    tar --no-same-owner -xzf "${FW_ARCHIVE:?Set FW_ARCHIVE}" -C "$FW_WORK/reference"
    cd "$FW_WORK/reference"
    sha256sum --quiet -c SHA256SUMS
    md5sum --quiet -c md5sums.txt
    test "$(jq -er '.scope' firmware-bundle.json)" = "${BOARD}_nor_firmware_flash_bundle"
    jq '.source_lock | {uboot, opensbi, edk2, edk2_platform}' source-manifest.json
    jq '.package_commit' build-receipts/edk2_receipt.json
    jq '.partitions[] | [.name, .offset, .size, .image]' partition_nor.json
)
```

Keep the working directory printed by the commands. Use the signed manifest to identify the release. The `version` field of `firmware-bundle.json` can still contain an earlier firmware build label.

</details>

## 2. Check out the matching sources

Confirm the hardware revision, memory type, boot medium, flash type and capacity with the board supplier. Obtain the board sources, initialization parameters, partition table, flashing recipe, controller firmware, recovery instructions and redistribution terms.

The matching kit includes the fixes for that release. Do not reapply `source.patch` from a public tag. To read code only, verify the kit and follow its `README.md` to clone the required `.bundle`. You can skip the firmware download.

**Only building auxiliary-core firmware?** [Verify the matching source kit](development_environment.md#get-the-sources-you-need) and follow step 4 of `~/debian-dev/firmware-k3/README.md` or `~/debian-dev/firmware-k1/README.md`. Neither board requires a reference archive for this build. K3 also needs the matching builder. Return to [extract a reference archive](#1-find-the-source-revisions-in-the-firmware-package) only to preview K3 packaging.

**Choose a component.** This example uses EDK2 for boot drive detection. Set `FW_COMPONENT` to select the repository the builder will check out from the kit.

- **Boot menu or firmware storage drivers.** Set `FW_COMPONENT` to `edk2` and get `edk2-spacemit.bundle`.
- **Platform initialization and processor startup.** Set `FW_COMPONENT` to `opensbi` and get `opensbi.bundle`.
- **Memory initialization or temporary flashing loader.** Set `FW_COMPONENT` to `u-boot` and get `u-boot.bundle`.
- **Build all three.** Set `FW_COMPONENT` to `all`.

On the build host, [fetch and verify the matching source kit](development_environment.md#get-the-sources-you-need). Here is the K3 layout.

```text
debian-dev/firmware-k3/
├── SHA256SUMS
├── SHA256SUMS.sig
├── README_CN.md
├── README.md
├── sources.json
├── build-esos.sh
└── sources/k3/firmware/
    ├── commits.json
    ├── edk2-spacemit.bundle
    ├── edk2-spacemit.copyright
    ├── opensbi.bundle
    ├── u-boot.bundle
    ├── esos.bundle
    ├── esos.copyright
    └── esos-lite.bundle
```

K1 uses `firmware-k1/sources/k1/firmware/` and omits `esos-lite.bundle` and `esos.copyright`. Keep the kit intact. The tools check revisions and packaging rules against `commits.json` and use the matching copyright files automatically. **Missing a matching kit?** Keep the tested firmware and [build the system image](integrate_image.md) first.

Return to the `debian-builder` directory. Set `BOARD=k1` for K1. Omit `--setup` if you already installed the tools in step 1. For a local firmware archive, [specify the download directory](#extract-an-archive-offline). **Choose a `FW_WORK` path without spaces or colons.** The firmware build scripts can split paths containing these characters.

```bash
BOARD=k3
FW_COMPONENT=edk2
FW_KIT="$HOME/debian-dev/firmware-$BOARD"
FW_WORK="$PWD/out/firmware-$BOARD"
./builder firmware "$BOARD" --component "$FW_COMPONENT" --setup \
    --kit "$FW_KIT" --output "$FW_WORK"
```

When `Firmware workspace` appears, the builder has verified the reference firmware and kit signatures and checksums. Use a fresh workspace for a different revision or component to keep your edits intact.

**Which files do I maintain?** This example uses EDK2 on K3.

- **Board changes.** Branch and commit in `$FW_WORK/edk2-spacemit/`. For other components use `$FW_WORK/u-boot/` or `$FW_WORK/opensbi/`.
- **Build dependencies, package versions or build steps.** Branch in the builder and commit changes under `packaging/edk2-spacemit/k3/debian/`. Other components follow the same `packaging/repository/board/debian/` layout.
- **Build results.** Look under `$FW_WORK/build/edk2-spacemit/` after compilation. The original firmware stays in `$FW_WORK/reference/` for comparison.

<details>
<summary>How do I check the revisions or use my supplier's repositories?</summary>

In the reference archive, `source_lock.uboot` and `source_lock.opensbi` in `source-manifest.json` identify the original commits in the first two packaging repositories. Use `package_commit` from `build-receipts/edk2_receipt.json` for EDK2. The `edk2` and `edk2_platform` fields identify the separate core and platform repositories.

The builder prints `original` for the reference build and `checked out` for the commit it extracted from the kit. The signed kit maps them in `commits.json`. When you first run `./builder firmware`, it checks the packaging rules for each selected component against `packaging_tree`. If they differ, switch to a matching builder and prepare the workspace again. Keep `$FW_WORK/firmware-sources.json` with the selected revisions and builder commit.

If the board supplier provides separate repositories, follow its verification instructions and confirm the revision mapping, packaging, license terms and recovery procedure. To use the commands here, start a branch from the commit the builder checked out, apply the supplier's board changes and commit them.

**Using an older workspace?** A source tree with a top-level `debian/` and no `firmware-sources.json` in the workspace keeps the original in-tree build and output paths. To switch, prepare a new workspace and migrate board and packaging changes separately.

</details>

## 3. Build the reference version once

Build the unmodified sources once before making changes. In the terminal from step 2, check the directory, commit and versions. You can preview on a regular computer.

**Building EDK2 or all components for a custom K3 board?** First [disable controller updates](#disable-controller-updates-when-bringing-up-a-custom-k3-board) in this terminal. The Pico-ITX reference settings enable them by default.

```bash
./builder build-firmware "${BOARD:?}" --workspace "${FW_WORK:?}" \
    --component "${FW_COMPONENT:?}" --dry-run
```

If you selected one component, only its version will appear. The table shows the v1.0.1 reference configuration. If a value differs, check the version table for your release and your environment variables before continuing.

| Component | K3 | K1 |
| --- | --- | --- |
| `edk2` | 58 | 25 |
| `opensbi` | 18 | 8 |
| `u-boot` | SPL 16, BootInfo 65541 | SPL 5 |

**Boot flash not detected?** Stop flashing. The tool uses `u-boot.itb` from the archive to detect the chip. Check that this loader supports the flash on your board.

**You can build before the new board boots.** Use the command below on a Debian 13 x86-64 computer. On a `riscv64` board or cloud instance, omit `--cross`. Run as a regular user. Keep `--setup` on the first run and confirm the prompts to install the tools and component dependencies. **Changing EDK2 for your board?** First review the controller and certificate settings in [step 4](#4-adapt-one-component-to-your-board).

<details>
<summary>One extra step for K1 U-Boot on x86-64 only</summary>

The K1 U-Boot package also requires `riscv64` development libraries. If you selected `u-boot` or `all`, run these commands in a **dedicated Debian 13 x86-64 virtual machine or container**. They change which package architectures that environment accepts. The builder checks the setting and stops before installing dependencies if it is missing.

```bash
sudo dpkg --add-architecture riscv64
dpkg --print-foreign-architectures
```

Once you see `riscv64`, continue in the same environment. The `--setup` option below refreshes the package indexes. If `libssl-dev:riscv64` is unavailable, check that your Debian mirror carries that architecture and your package sources allow it. See [Debian’s multiarch guide](https://wiki.debian.org/Multiarch/HOWTO).

Once dependencies are installed, replace `--setup` with `--offline` in the next command for an offline build.

</details>

```bash
./builder build-firmware "${BOARD:?}" --workspace "${FW_WORK:?}" \
    --component "${FW_COMPONENT:?}" --cross --setup --jobs 2
```

Once compilation starts, copy the printed `tail -f` command into another terminal to watch progress. Press Ctrl+C there to stop watching. The build keeps running. When you see the `Built` lines for your component, save the paths and checksums. **If you only wanted to try a build, you are done.** To put the result back into the reference package, go to [Replace one file](firmware_packaging.md#replace-one-file).

Look for `Built edk2` or `Built opensbi` if you selected either component. A `u-boot` build must report both `Built spl` and `Built loader`.

The builder combines sources and packaging in a temporary copy and removes it when done. Each component's `BUILD-INPUTS.json` under `$FW_WORK/build/` records the source commit, packaging rules, versions and output checksums. The source checkout stays free of `debian/` and build outputs.

**Build failed?** Find the first error in the latest `build-*.log` under `$FW_WORK/build/`. Install missing dependencies or commit your fix, then rerun the build command. If memory is tight, use `--jobs 1`. If `all` stopped midway, use `--component` to build the failed and remaining components individually. Before a rebuild the builder moves that component's old outputs to `build/previous-*/` and excludes them from packaging.

<details>
<summary>Older workspaces only. U-Boot reports an existing `.scmversion` after a power loss</summary>

U-Boot creates this file during compilation. **First make sure no build is using this source tree.** The first command should print a short revision beginning with `-g`. The second should print the same value. If you cannot identify the file, the values differ, or another build is running, leave this directory intact and use a fresh checkout.

```bash
cat "${FW_WORK:?}/u-boot/.scmversion"
git -C "$FW_WORK/u-boot" log -1 --format='-g%h' --abbrev=10
```

Once you have confirmed the file came from the interrupted build, save it outside the source directory and preview the build. Run this in the builder directory.

```bash
(
    set -eu
    src="${FW_WORK:?}/u-boot"
    test -f "$src/.scmversion"
    test ! -L "$src/.scmversion"
    test "$(cat "$src/.scmversion")" = "$(git -C "$src" log -1 --format='-g%h' --abbrev=10)"
    saved=$(mktemp -d "$FW_WORK/previous-build.XXXXXXXX")
    mv "$src/.scmversion" "$saved/"
    echo "$saved"
    ./builder build-firmware "${BOARD:?}" --workspace "$FW_WORK" \
        --component u-boot --dry-run
)
```

Check the versions, set `FW_COMPONENT=u-boot` and repeat the build command above. The `./builder clean` command covers temporary files from image and kernel builds only.

</details>

<details>
<summary>How do I build by hand and maintain versions?</summary>

**These manual commands require a Debian 13 `riscv64` host.** On an `amd64` computer, use `./builder build-firmware` with `--cross --setup` above to install target dependencies and cross-compile.

Skip this example if you use the builder to compile. Start in the **builder root** with the workspace from step 2. Install `jq` and choose a single `FW_COMPONENT`. The commands use committed files only.

**Set the version before compiling.** The builder reads the EDK2 version from `debian/changelog` and the SPL, BootInfo and OpenSBI versions from `reference/build-receipts/`. For a manual build, run the preview in step 3. In the same terminal, prefix the entire line of version variables for your component with `export` and run it. For example, if the K3 U-Boot preview shows `K3_SPL_RELEASE_VERSION=16 K3_BOOTINFO_RELEASE_VERSION=65541`, run `export K3_SPL_RELEASE_VERSION=16 K3_BOOTINFO_RELEASE_VERSION=65541`. If you skip this step, a successful build can still produce an SPL with the wrong version.

```bash
(
    set -eu
    unset K1_PACKAGE_SOURCE_COMMIT K3_PACKAGE_SOURCE_COMMIT
    case "${FW_COMPONENT:?}" in
        edk2) repo=edk2-spacemit ;;
        u-boot|opensbi) repo="$FW_COMPONENT" ;;
        *) echo "Select edk2, opensbi or u-boot"; exit 1 ;;
    esac
    src="${FW_WORK:?}/$repo"
    rev=$(git -C "$src" rev-parse HEAD)
    work=$(mktemp -d "$FW_WORK/manual.XXXXXXXX")
    echo "$work"
    tree="$work/$repo"
    git clone --no-local --no-checkout "$src" "$tree"
    git -C "$tree" checkout --detach "$rev"
    (
        export GIT_INDEX_FILE="$work/rules.index"
        git read-tree "HEAD:packaging/$repo/${BOARD:?}/debian"
        git checkout-index --all --prefix="$tree/debian/"
    )
    cd "$tree"
    if test "$repo" = edk2-spacemit; then
        cp "$FW_WORK/edk2-spacemit.copyright" debian/copyright
        base=$(jq -er '.sources["edk2-spacemit"].published' "$FW_WORK/firmware-sources.json")
        if test "$BOARD" = k1 && test "$rev" != "$base"; then
            python3 -B debian/record-k1-edits.py --source-commit "$rev"
        fi
    elif test "$BOARD" = k1; then
        python3 debian/firmware/source-identity.py --prepare-changelog --source-commit "$rev"
    fi
    sudo apt-get --no-remove build-dep ./
    dpkg-buildpackage -b -us -uc -j4
)
```

Look for `.deb` files in the printed `manual.*` directory and the firmware in its source copy. Place manual outputs in [your own layout directory](firmware_packaging.md#use-your-own-layout-and-recipe). Leave the builder's verified files in `build/` intact.

Retain the source commits, packaging rules, versions, `.deb` files, build records, toolchain, build directory, `BUILD_TAG` and checksums. The temporary loader may embed a build identifier and EDK2 may embed build paths.

</details>

## 4. Adapt one component to your board

**Start with the last message on the serial console.** If boot stops before memory initialization, start with SPL. If EDK2 starts but cannot find a new boot drive, check its storage driver and boot options. Once the drive appears, check the Linux storage driver.

**For changes under the existing platform path**, start a branch in the newly extracted source tree. For example, to start working on EDK2, run `git -C "$FW_WORK/edk2-spacemit" switch -c my-board` from the builder directory. Commit your edits in that repository and return to the builder for step 3. The paths below are relative to each source repository.

**When releasing your own version**, maintain packaging on a separate branch in the builder. Update the Debian package version and numeric firmware version, then check file names and board detection. Keep a buildable reference and change one stage at a time.

**Changed the code but the version stayed the same?** That is the default. Allocate the next version for your product and use the same settings for preview and build. Check the OpenSBI version and output digests with `jq '.versions, .outputs' "$FW_WORK/build/opensbi/BUILD-INPUTS.json"`. For U-Boot, replace `opensbi` with `u-boot` in the path.

Choose the version settings for your board.

- **K3** uses `K3_OPENSBI_RELEASE_VERSION` for OpenSBI, `K3_SPL_RELEASE_VERSION` for SPL and `K3_BOOTINFO_RELEASE_VERSION` for the boot record.
- **K1** uses `K1_OPENSBI_VERSION` for OpenSBI and `K1_SPL_VERSION` for SPL. Follow the board’s boot record format.
- **EDK2 on both boards** reads the version from its `debian/changelog`. Keep the `+spacemitk1` package version format on K1.

**K3 source files**

- **SPL and temporary U-Boot.** See `configs/k3_defconfig`, `arch/riscv/dts/k3_spl.dts`, `board/spacemit/k3/`.
- **OpenSBI.** See `platform/generic/configs/k3_defconfig` and `platform/generic/spacemit/spacemit_k3.c`.
- **EDK2 platform configuration.** See `edk2-platforms/Platform/Spacemit/K3/MUSE-Pico/MUSE-Pico.dsc`.
- **EDK2 device trees.** See `edk2-platforms/Platform/Spacemit/K3/DeviceTree/`.

**K1 source files**

- **SPL and temporary U-Boot.** See `configs/k1_defconfig`, `arch/riscv/dts/k1-x_spl.dts`, `board/spacemit/k1-x/`.
- **OpenSBI.** See `platform/generic/configs/k1_defconfig` and `platform/generic/spacemit/spacemit_k1.c`.
- **EDK2 platform configuration.** See `edk2-platforms/Platform/Spacemit/K1/MUSE-Pi-Pro/MUSE-Pi-Pro.dsc`.
- **EDK2 device trees.** See `edk2-platforms/Platform/Spacemit/K1/DeviceTree/`.

**What to check after editing**

- Check pin multiplexing, clocks, power, memory training parameters, console and boot storage. Match memory settings and board detection to the schematic and actual parts. For SPL changes, also check BootInfo, `env.bin` and `u-boot.itb` from the same build. Revalidate the layout of every medium when changing offsets or sizes.
- Check the firmware's board identity separately from the device tree that Linux eventually uses. K3 examines the embedded candidates in order. See [board selection](board_adaptation.md). On K1 the first `compatible` in the reference firmware tree is `spacemit,k1`. The Linux example uses `spacemit,k1-x` first. For online updates, also adapt the [board and payload checks](firmware_identity.md).

**Only changing SPL, the temporary U-Boot loader or OpenSBI?** Commit your changes, [rebuild the selected component](#3-build-the-reference-version-once) and continue to [step 5](#5-make-a-development-bundle). Skip the EDK2 verification report. Still check the flash recipe for `ec:flash` before using hardware.

**If you created a new EDK2 platform, select it in the build first.** Adding a new `.dsc` alone can still produce reference board firmware. In the builder, check these files under `packaging/edk2-spacemit/$BOARD/debian/`.

1. Point `PLATFORM_DSC` in `rules` to your new platform and check `FIT_OUTPUT`. On K1 check `PLATFORM_NAME` and `FD_OUTPUT` too. On K3 find the hard-coded `MUSE-Pico` build paths.
2. Update the expected paths and board identifiers in `firmware/verify-k1-build.py` or `firmware/verify-k3-build.py`. Keep the checks enabled. On K1 also review the copy and installation paths for `MUSE-PI-PRO.fd`.
3. Rebuild. Check the selected platform in the log, the board identity and device tree in the output, and the checksums. Review the [source changes](#maintain-the-edk2-source), then check the controller and certificate options below.

### Disable controller updates when bringing up a custom K3 board

The reference build assumes that power is suitable for updating the embedded controller (EC). It does not check the live supply. For a custom board, run this in the same shell before `build-firmware`.

```bash
export K3_EC_MAINTENANCE_ENABLE=FALSE K3_EC_POWER_APPROVED=FALSE
```

After building, run this check. An output of `true` means both options are disabled.

```bash
jq -e '.ec_maintenance_enabled == false and .ec_power_approved == false' \
    "${FW_WORK:?}/build/edk2-spacemit/k3-build-verification.json"
```

**Check the flash recipe separately.** These switches apply only to EDK2. A flashing tool will still execute `ec:flash` if present. Keep only tested steps in [your own layout and recipe](firmware_packaging.md#use-your-own-layout-and-recipe). Verify the controller model, power supply and recovery procedure before enabling updates. Battery-powered products also need a runtime power check.

### Use your product certificate

Define the [update scope and identifiers](firmware_identity.md) for your product. EDK2 uses the certificate specified by `PRODUCT_CERT` to verify firmware update capsules. Use the archive public key to verify downloads and follow your board instructions for boot chain signing.

Set `PRODUCT_CERT` to an absolute path without spaces containing a single public certificate in Privacy Enhanced Mail (PEM) format. FMP stands for Firmware Management Protocol. Run this **before** running `build-firmware`. An unexported variable leaves the packaging rules using the default reference certificate. Keep private keys in a separate signing service.

```bash
case "${BOARD:?Set BOARD to k3 or k1}" in
    k3) export K3_FMP_CERT="${PRODUCT_CERT:?Set PRODUCT_CERT}" ;;
    k1) export K1_FMP_CERT="${PRODUCT_CERT:?Set PRODUCT_CERT}" ;;
    *) exit 1 ;;
esac
```

For example, to move K1 EDK2 from 25 to 26, add a new `0.0.26+spacemitk1` entry to `packaging/edk2-spacemit/k1/debian/changelog` and commit it on the builder branch. The preview should show `K1_FMP_EDK2_VERSION=26`. If you previously set another value, run `unset K1_FMP_EDK2_VERSION` first. K3 uses its own package version format and `K3_FMP_VERSION`.

After building, set `EXPECTED_VERSION` to your numeric firmware version, such as `26`. Check the firmware version, image digest and embedded certificate below. Continue only if the result is `true`, then test updates and recovery on hardware.

```bash
(
    set -euo pipefail
    report="$FW_WORK/build/edk2-spacemit/$BOARD-build-verification.json"
    expected=$(openssl x509 -in "$PRODUCT_CERT" -outform DER | sha256sum | cut -d' ' -f1)
    fit=$(sha256sum "$FW_WORK/build/edk2-spacemit/edk2.itb" | cut -d' ' -f1)
    jq -e --arg digest "$expected" --arg fit "$fit" --argjson version "${EXPECTED_VERSION:?Set EXPECTED_VERSION}" '
        .passed == true and .edk2_numeric_version == $version and
        .firmware_inputs.fit.sha256 == $fit and .trust.embedded_in_each_fmp == true and
        ((.trust.certificate_der_sha256 // .trust.der_sha256) == $digest)
    ' "$report"
)
```

## 5. Make a development bundle

Use the same terminal as in step 2. The source guides below also use `BOARD`, `FW_KIT` and `FW_WORK`. If you start a new terminal or change boards, set these three variables again as in step 2, pointing to the verified directories for that board. You can reuse the existing checkout.

**Using the reference recipe?** [Select all replacements](firmware_packaging.md#replace-one-file) in one command and verify the checksums.

**Does your board use a different recipe?** [Supply your own layout and recipe](firmware_packaging.md#use-your-own-layout-and-recipe) and check them on the computer first.

**K3** keeps `esos.itb` on a separate partition. If you are only changing the three boot components, keep the original. To rebuild ESOS, see step 4 of `~/debian-dev/firmware-k3/README.md`. Keep both verified repositories, `esos` and `esos-lite`. The `build-esos.sh` script checks and uses the matching rules under `~/debian-builder/packaging/esos/k3/debian/` by default. If your builder is in `~/projects/debian-builder`, run `export DEBIAN_BUILDER="$HOME/projects/debian-builder"` first. The script defaults to `K3_ESOS_RELEASE_VERSION=16`. Set your own product version explicitly and check the build record. This script produces unsigned development files.

**K1** includes ESOS in the initial RAM filesystem. When rebuilding the kernel or system, preserve `/lib/firmware/esos.elf` and the executable `/usr/share/initramfs-tools/hooks/esos` hook, then [check the boot files](build_kernel.md#check-the-boot-files-before-rebooting). See step 4 of `~/debian-dev/firmware-k1/README.md` to rebuild with the `esos` source alone. K1 needs no extra packaging rules from the builder.

## Test and recover on hardware

1. Keep the previous firmware package, back up the system and board parameters, and check that you can enter recovery mode. A full flash overwrites boot flash and its environment.
2. On a recoverable test board, install the custom firmware using its approved tool and recipe. Capture the SPL, OpenSBI and EDK2 versions and storage enumeration over serial. If an early stage fails, stop further writes and inspect the inputs to that stage.
3. Install the [matching system package](integrate_image.md) on the system drive. Check the board identity, root device, processor cores, storage and networking. Validate cold boot, warm reboot, upgrade and recovery before wider distribution.
4. **Changed only the system drive?** Restore your system backup or a known working kernel. If the menu is missing, check the serial log for drive detection and confirm that the boot entry still exists. A lost entry and damaged boot flash require different remedies.
5. **Wrote the boot flash?** Enter recovery mode as specified for your board and restore a package verified on the same hardware revision. After a cold boot, check the serial stages, [firmware resource versions](firmware_identity.md#check-on-the-board), boot entries and actual system drive. Restore K1 auxiliary firmware with the system and initramfs. On K3 also check the auxiliary firmware partition.
6. **Changed the embedded controller or the trusted certificate?** Use the product recovery procedure to check the controller version and trusted certificate separately. Restoring a system backup leaves these changes in place. Confirm a recovery path before making either change.

## Maintain the EDK2 source

- **Editing board code.** Both kits include the core, platform and nested sources in `$FW_WORK/edk2-spacemit/`. Check `git status` for missed files and run `./builder build-firmware` from the builder. On K1 it automatically records and checks your local changes in the temporary copy. No separate record commit is needed.
- **Updating upstream components.** Use the kit's `sources.json` to check original revisions, archives and licenses. On K1, check the 13 nested sources as well. Review the builder's packaging rules when sources or dependencies change. Retain the license files in the source tree and the supplied `edk2-spacemit.copyright`.
