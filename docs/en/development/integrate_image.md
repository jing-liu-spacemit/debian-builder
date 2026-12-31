---
sidebar_position: 2
---

# Preinstall an application or replace the kernel in a desktop image

Use `./builder image` to add an application to the Debian 13 image while keeping the original desktop and kernel. The example uses `acme-release 1.1` from the fictional vendor Acme to show how to build, flash and verify the image.

If you have a `.deb` package, skip the example and [preinstall your application in the image](#preinstall-your-application-in-the-image). For existing kernel packages, see [Replace the kernel](#replace-the-kernel).

## 1. Make an image from the original archive

[Get the builder](development_environment.md#where-to-get-it) on a Debian 13 host with about 40 GiB free. Leave any build container with `exit`. Open Bash in the host’s `debian-builder` directory. For K1 set `BOARD=k1` on the first line.

On the first run, `--setup` installs tools with administrator privileges. The builder downloads the public v1.0 archive and verifies its signatures. To use local downloads, replace `--setup` as described in [offline preparation](development_environment.md#preparing-to-work-offline).

```bash
BOARD=k3
RELEASE=v1.0
./builder image "$BOARD" --release "$RELEASE" --demo --setup
```

File checks and compression can take several minutes without output. To watch `apt.log` during installation, run the printed `tail -f` command in a second terminal. Continue when you see `System image` and the output path.

## 2. Check and flash the system image

Check the new files in the builder directory. In a new terminal, first run `BOARD=k3` or `BOARD=k1` to select the platform you built for.

```bash
(
    set -eu
    cd "out/${BOARD:?}"
    sha256sum -c acme-app.tar.gz.sha256
    grep '^acme-release' acme-app.packages.tsv
    grep '^base_system=' acme-app.integration.txt
)
```

The first line should say `acme-app.tar.gz: OK`. The second should show `acme-release` and `1.1`. The last line names the original archive. Check whether [the production card restriction](../image.md#flash) applies to this template. Stop if any check fails.

Back up your data, then [flash](../image.md#flash) **`out/k3/acme-app.tar.gz`** to the system drive. For K1, use **`out/k1/acme-app.tar.gz`**. Keep the existing firmware if it is compatible.

## 3. Verify on the board

Log in to the board you just flashed and run these commands there.

```bash
findmnt /
lsblk -o NAME,SIZE,MODEL,MOUNTPOINTS
dpkg-query -W -f='${Package} ${Version}\n' acme-release
acme-info
```

Compare the device name and size to confirm that the new drive supplies the root volume. The last two lines should look like this.

```text
acme-release 1.1
Acme Box 1.1
```

Next, [upgrade to 1.2 and roll back to 1.1](../system_integration/self_hosted_software_source.md).

## Preinstall your application in the image

Run the command in the [builder directory](development_environment.md#where-to-get-it) with the path to your package in place of `./my-app.deb`. The `--deb` option installs your application in a copy of the original desktop image. Omitting `--demo` leaves out the sample application.

For K1 set `BOARD=k1` on the first line. To use a v1.0.1 archive, check the [release notes](../release_notes/v1.0.1.md) for your board and set `RELEASE=v1.0.1`. Use only trusted `riscv64` or `all` packages. Their installation scripts run as root.

```bash
BOARD=k3
RELEASE=v1.0
./builder image "${BOARD:?}" --release "${RELEASE:?}" --setup --deb ./my-app.deb \
    --output "out/$BOARD/my-system.tar.gz"
```

Under `out/$BOARD/`, verify `my-system.tar.gz.sha256` and check your package and version in `my-system.packages.tsv`. Follow step 2 to flash `my-system.tar.gz`, then check the boot drive as in step 3 and run your application.

Repeat `--deb` to supply missing dependencies. If downloads are allowed, add `--use-apt` without `--offline`. For packages shared across products, use [package lists](package_lists.md).

## Replace the kernel

**Only testing a driver?** [Install the packages on a board](build_kernel.md#try-it-on-a-board). To put the result in a system image, pass the complete build directory with `--kernel-dir`. Omit the build options `--cross` and `--jobs` when reusing packages.

Allow about 40 GiB in the builder directory on the Debian 13 host. Set `kernel_dir` to the **entire directory** you gave to `--output` when building the kernel. It must contain `BUILD-INPUTS.txt` and `SHA256SUMS`.

This continues the [driver exercise](build_kernel.md) with a public tag and the v1.0 system archive. For K1 change the first line. For the [matching v1.0.1 sources](build_kernel.md#repeat-the-build-with-the-v101-sources), use `RELEASE=v1.0.1` and the output directory from that build.

```bash
BOARD=k3
RELEASE=v1.0
kernel_dir="out/kernel-$BOARD-bsp-vcan"
grep -E '^(board|version|source_tag|source_commit|layer_name)=' "$kernel_dir/BUILD-INPUTS.txt" &&
./builder image "$BOARD" --release "$RELEASE" --kernel-dir "$kernel_dir" --keep-old-kernel \
    --output "out/$BOARD/kernel-system.tar.gz" --dry-run
```

For a GitHub build, compare `source_tag` and `source_commit` with [the tag and commit you selected](maintain_sources.md#2-check-the-image-and-boot-it). The original K3 development version ends in `+spacemit21+dev1`. The tag examples include `+bsp1`.

Check the platform, version and patch layer before building the image. On the first run, use `--setup` to install tools. To include an application, add `--deb ./my-app.deb`.

```bash
./builder image "${BOARD:?}" --release "${RELEASE:?}" --kernel-dir "${kernel_dir:?}" --keep-old-kernel \
    --output "out/$BOARD/kernel-system.tar.gz" --setup && (
        set -eu
        cd "out/$BOARD"
        sha256sum -c kernel-system.tar.gz.sha256
        grep '^base_system=' kernel-system.integration.txt
        grep '^default_kernel=' kernel-system.integration.txt
    )
```

Look for `OK` and confirm that `base_system` names the original archive you selected and `default_kernel` matches the new kernel. `--keep-old-kernel` preserves kernels with distinct, coinstallable package names. Same-name packages replace the previous files. An older kernel may not support new hardware, so keep separate recovery media.

On custom hardware check the partitions, flashing loader and [boot firmware](firmware_customization.md) before [writing `kernel-system.tar.gz` to the system drive](../image.md#flash). The builder updates the boot menu and `kernel_release` in an existing `boot-reference.json`. Its `board` field keeps the reference model. Check the kernel and root device **on the board**. Also [check the device tree](board_adaptation.md#check-on-the-board) on custom hardware and repeat after a cold boot.

```bash
uname -r
uname -v
findmnt /
dpkg-query -W "linux-image-$(uname -r)"
cat /etc/debian-builder-integration
if [ -r /proc/device-tree/model ]; then
    tr '\0' '\n' </proc/device-tree/model
fi
if [ -r /proc/device-tree/compatible ]; then
    tr '\0' '\n' </proc/device-tree/compatible
fi
```

Compare `uname -r` with `default_kernel` and the version in `uname -v` with `dpkg-query`. If several builds share a release name, [check the running build and test your change](build_kernel.md#check-the-boot-files-before-rebooting).

## Build the sample packages

Step 1 already built the sample packages. To practice upgrades and rollbacks without making an image, run this in the [builder directory](development_environment.md#where-to-get-it).

```bash
./builder example
```

Open `out/acme-packages/`. It contains `acme-release_1.1_all.deb` for the factory image, `acme-release_1.2_all.deb` for an upgrade and their `SHA256SUMS` file. Copy these three files to [try them on a board](../system_integration/self_hosted_software_source.md#try-it-on-one-board).

## Reuse the settings for the next image

Make one copy of the example to keep the application with its build script. Run `./builder setup image` first if you have not installed the tools. If `../my-product` exists, reuse it or choose another directory.

```bash
test ! -e ../my-product && cp -R examples/acme-release ../my-product
```

Try replacing `Acme Box` in `../my-product/acme-info` with your product name. Check the settings at the top of `../my-product/build-image.sh`.

| Setting | What it controls |
| --- | --- |
| `board=k3` | The board. For K1, set `board=k1`. |
| `release=v1.0.1` | The Debian archive. To practise on v1.0, set `release=v1.0`. |
| `version=1.1` | The application version to install. Start with 1.1. |

If you already have the archive in the default download directory, add `--offline` to the script invocation. For another location, set `--downloads` on the `./builder image` command inside the script. Save the script, then preview it from `debian-builder`.

```bash
../my-product/build-image.sh --dry-run
```

Check for `acme-release=1.1` and the correct board, then run `../my-product/build-image.sh` to build the image. When you see the image filename and `OK`, change `version=1.1` to `version=1.2` and run the same command again. Both images remain available, so allow space for the second archive.

For K3 and v1.0, look for `acme-release` version `1.2` in `out/k3/my-box-k3-v1.0-1.2.packages.tsv`. Flash the corresponding `.tar.gz`. After boot, `acme-info` should print the product name and `1.2`.

The sample `build.sh` produces packages for both 1.1 and 1.2. For your application, replace the packaging command and `--deb` path in `build-image.sh`. Track `my-product` in Git. Record the builder commit (run `git rev-parse HEAD` in `debian-builder`) and keep the original archive, signed manifests and packages for each release.

To add other software to this product, keep [reusable lists](package_lists.md#3-check-the-result-and-keep-it-for-the-next-release) in `../my-product/package-lists/`. The script reads `common.list` and the list for the selected board.

## Build in a CI job

Run this Bash script in your continuous integration (CI) job. Start with the sample app. A successful job produces the system archive and three files you can use to check it. You do not need a board.

**Prepare the runner once.** Use a dedicated Debian 13 host or virtual machine. Package scripts run as root. Use trusted inputs and keep signing keys off the runner. Install Python 3, then run `./builder setup image --yes` as root from the builder directory. This installs dependencies without prompting and still refuses package removals. A regular user needs existing non-interactive `sudo` access. Omit `--yes` for an interactive install.

**Start each build in a clean workspace.** Check out a pinned builder commit and set `BOARD=k3` or `BOARD=k1`. This example uses the published `v1.0` release. The default is to download the files. To reuse a cache, point `DOWNLOADS` at [the original archive and signed files for this board and release](development_environment.md#preparing-to-work-offline). The cache can be read-only. For a fully offline job, also disable networking on the runner.

```bash
set -euo pipefail
BOARD=${BOARD:-k3}
RELEASE=${RELEASE:-v1.0}
name="system-$BOARD-$RELEASE"
inputs=()
if [[ -n ${DOWNLOADS:-} ]]; then
    inputs=(--downloads "$DOWNLOADS" --offline)
fi
./builder image "$BOARD" --release "$RELEASE" --demo "${inputs[@]}" \
    --output "dist/$name.tar.gz"
cd dist
sha256sum -c "$name.tar.gz.sha256"
grep -Fx $'acme-release\t1.1' "$name.packages.tsv"
test -s "$name.integration.txt"
```

Archive the [four files](#files-to-keep) in `dist/` only when every command succeeds. Record the builder commit alongside the artifacts. To preinstall your application, replace `--demo` with `--deb ./my-app.deb` and update the package name and version in the `grep` check. To change the kernel, see [Replace the kernel](#replace-the-kernel).

On failure, keep the console output and `build/integrate/run-*/*.log`. If the run has a `run.json` file, fix the input and [clean up and retry](package_lists.md#if-a-build-fails) in the **same workspace**. If the runner was discarded, start again from the same commit and original archive.

## Files to keep

- `.tar.gz.sha256` verifies the new archive. Generate and sign your own release manifest before distribution.
- `.packages.tsv` lists package names and versions.
- `.integration.txt` records the original digest, installation inputs and default kernel. A copy is available on the board at `/etc/debian-builder-integration`.

## Troubleshoot and recover

### Preparing the host and the original archive

- **The x86-64 host reports unavailable `binfmt_misc` or `riscv64` emulation after setup.** Run `packaging/integrate-image.sh --check` on the host. If it fails, check `systemctl status systemd-binfmt.service` and `cat /proc/sys/fs/binfmt_misc/qemu-riscv64` there. Look for `enabled` and `F` in `flags`. Reinstalling inside a container cannot enable missing host support. You can also use a Debian 13 `riscv64` machine.

- **The filesystem check reports `FEATURE_C12` or `orphan_file`.** Run `e2fsck -V` on the build host. Version 1.46.5 cannot read this filesystem feature. Keep the original archive and check again with 1.47 or later on Debian 13.

- **A download or signature check fails.** Check the file name, platform and version. Try an empty `--downloads` directory and keep the originals for diagnosis.

### Installing packages and creating the image

- **`Choose another --output`.** The builder kept an existing file. Choose a new `--output` name. In the example script, edit the `name=` line, for instance by appending `-retry1` to the name.

- **Disk space is still in use after a failure.** Run `./builder clean` to find the attempt. Fix the input, then use the printed `./builder retry` command. See [cleanup and retry](package_lists.md#if-a-build-fails).

- **Missing dependencies.** Check `apt.log` in the run directory. To stay offline, supply all dependencies with `--deb` or a [package list](package_lists.md). To fetch dependencies online, keep `--downloads "$HOME/downloads"`, replace `--offline` with `--use-apt` and rerun the command.

- **Insufficient root volume space.** Check that the target partition can accommodate a larger image before using `--grow-rootfs 2G`. For host space issues, point `--work` to a larger directory.

- **Unexpected boot menu format.** Start from an unmodified archive. For a full `update-grub` menu, [install and check the kernel on the board](build_kernel.md).

### After flashing

- **Boot failure.** Select the previous kernel if still listed. Otherwise restore the verified system archive. If the boot menu never appears, locate the failing stage in the serial log before considering firmware recovery.

- **Your application is missing after flashing.** [Identify the drive that supplies `/`](../image.md#flash), especially if more than one drive is connected. Then check the original archive and installed packages in `/etc/debian-builder-integration`.

Use [your own repository](../system_integration/self_hosted_software_source.md) to maintain packages after delivery and manage [firmware updates](firmware_updates.md) separately.
