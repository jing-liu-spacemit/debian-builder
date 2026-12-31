---
sidebar_position: 2
---

# Build a flashable image from your Debian 13 root filesystem

Continue from [Build a Debian 13 root filesystem](build_debian_image.md). Use the `riscv64` archive `rootfs.tar.gz` you exported for the same board and release.

`--rootfs` replaces the entire root filesystem, including the original desktop, applications and first-boot account wizard. To add an application to the existing desktop image, [preinstall it with `--deb`](../development/integrate_image.md#preinstall-your-application-in-the-image).

## 1. Check the archive on your computer

Use a Debian 13 x86-64 computer or a `riscv64` host with about 40 GiB (gibibytes) of free space. Exit the build container, [get the builder](../development/development_environment.md) and open Bash in `debian-builder`. Stay in the same terminal.

For archives from other sources, check the contents first. The filename alone does not establish compatibility.

- Use Debian 13 `riscv64` with `dpkg`, its package database, `/sbin/init` and `initramfs-tools`.
- The top level of `rootfs.tar.gz` or `rootfs.tar` must contain `etc/`, `usr/` and `var/` directly. Unmount `/boot/efi` before exporting.
- The kernel and modules must match the target board. If the archive has no kernel, follow the instructions below to supply one. Prepare a login account or a first-boot setup flow.

Keep the path below if you followed the previous guide. Otherwise set `ROOTFS` to the absolute path of your archive. Use `BOARD=k1` for K1.

Check the origin and checksum of the archive first. **Programs from it will run as root during the build.** The example uses the [v1.0 reference kernel](build_debian_image.md#install-the-reference-kernel). For the v1.0.1 files, set `RELEASE=v1.0.1`. This selects the system archive. It leaves your imported kernel version unchanged.

```bash
BOARD=k3
RELEASE=v1.0
ROOTFS="$HOME/debian13-work/debian-base/rootfs.tar.gz"
./builder image "${BOARD:?}" --release "${RELEASE:?}" --rootfs "${ROOTFS:?}" --dry-run
```

Look for `Imported kernels` in the preview. Kernel names end in `-k3-uefi` on K3 and `-k1` on K1.

The preview checks local inputs only. The build verifies the signed system archive and package dependencies. Select the generated **`custom.tar.gz`** in the flashing tool, then verify boot and login on the board.

If you see `No regular login user`, check that your first-boot account setup works. Otherwise [create a test user](build_debian_image.md#prepare-the-first-login) before exporting.

<details>
<summary>What if I see “No k3 kernel” or “No k1 kernel”?</summary>

[Install the reference kernel](build_debian_image.md#install-the-reference-kernel) in the build container, export the archive again and repeat the preview. If you need a specific version, install it before exporting or use a repository snapshot.

If you have kernel packages, add `--kernel-dir` with the [complete output directory](../development/integrate_image.md#replace-the-kernel) to both commands. Check the version and path after `Kernel:`. Use `--use-apt` for missing dependencies if the build host is online.

If you have already [configured the board repository](build_debian_image.md#add-the-board-support-repository-to-the-target-root-file-system-optional) inside the archive, append `--use-apt` to both commands. The build installs the candidate version of `linux-image-k3-uefi` or `linux-image-k1`. The standard Debian repositories alone do not carry these packages. Check for `Install linux-image-k3-uefi` or `Install linux-image-k1` in the preview.

</details>

**Already have a kernel but the preview failed?**

- `does not match` means the archive contains a kernel for a different board or a generic kernel such as `linux-image-6.12.2-riscv64`. Neither `--kernel-dir` nor `--use-apt` bypasses this check. Replace it in a copy of the build tree and export again, or start with a minimal system without a kernel. Leave the host and running board kernels installed.
- `Incomplete linux-image-…` means files are missing for an installed package. Reinstall the same version in the target tree. Check `/boot/vmlinux-VERSION` and `/lib/modules/VERSION/modules.dep` before exporting again.
- `Invalid stubble kernel` or `Expected a stubble kernel`. A matching filename alone is insufficient. The stubble boot image at `/boot/vmlinux-VERSION` must embed the kernel, its matching version and the device tree in `.dtb` on K1 or `.dtbauto` on K3. Keep the initramfs separate. [Build the kernel with the builder](../development/build_kernel.md) or start with a kernel-free archive and supply `--kernel-dir`. If the preview reports a hard link, the format check runs after extraction.
- **Separate `/boot` mount.** Place the kernel files under `/boot` on the root volume and remove the separate mount entry in the copy. Unmount `/boot/efi` before export.

**K3 keeps an existing initramfs** and creates one if it is missing. After changing the boot drive type or storage drivers, run `update-initramfs -u -k all` inside the target system before export. Check that it includes the drivers your board needs. Keep that command off the build host.

K1 also needs firmware for the auxiliary core. If both `esos.elf` and its `esos` hook are absent, the builder takes the pair from the matching K1 system archive. To use your own versions, [provide both files](build_debian_image.md#copy-the-auxiliary-firmware-for-k1). The builder rebuilds the initial RAM filesystem (initramfs) for each kernel you keep and verifies that each copy of `esos.elf` matches the selected file.

## 2. Build the system archive

**Why use a GNOME system archive?** It supplies the boot partition, partition layout, kernel arguments and flashing configuration. The builder creates the root volume and boot menu from your files, keeps both inputs intact and leaves the board and boot firmware untouched.

<details>
<summary>What happens to my existing mounts and boot menu?</summary>

- In `/etc/fstab`, the builder uses the template entries for `/` and `/boot/efi` and keeps your other mounts. Check that the new board will have the drives they need.
- Keep `/boot` on the root volume. Unmount `/boot/efi` before exporting and leave that directory empty. The builder rewrites `/boot/grub/grub.cfg` using the kernel arguments from the template.

</details>

Continue in the same terminal with any kernel options from the preview. The builder downloads and verifies the archive. Use `--setup` to install tools on the first run. For local files, [replace `--setup` for offline use](../development/development_environment.md#preparing-to-work-offline).

```bash
./builder image "${BOARD:?}" --release "${RELEASE:?}" --rootfs "${ROOTFS:?}" --setup
```

## 3. Verify the files before flashing

Wait for `System image` and the output path. Check the image checksum, compare the recorded root filesystem digest with your input and list the installed kernels.

```bash
(
    set -eu
    digest=$(sha256sum < "${ROOTFS:?}" | cut -d' ' -f1)
    cd "out/${BOARD:?}"
    sha256sum -c custom.tar.gz.sha256
    grep '^base_system=' custom.integration.txt
    grep -Fx "rootfs_sha256=$digest" custom.integration.txt
    grep '^linux-image-' custom.packages.tsv
)
```

Look for `custom.tar.gz: OK`, the original archive name in `base_system`, `rootfs_sha256=…` and the expected kernel packages. Check whether [the production card restriction](../image.md#flash) applies to the original archive. Importing a root filesystem preserves its production layout. Keep `custom.integration.txt`, `custom.packages.tsv` and the checksum alongside the system archive. Sign the new archive and manifests with your own key before distribution.

## 4. Flash the image and check that it boots

Back up your data, then [flash](../image.md#flash) **`out/k3/custom.tar.gz`** or **`out/k1/custom.tar.gz`** to the system drive. Keep the existing firmware if it is compatible.

Sign in with the account from your archive. Run these commands on the board.

```bash
findmnt /
lsblk -o NAME,SIZE,MODEL,MOUNTPOINTS
findmnt /boot/efi
uname -r
grep -Fx "default_kernel=$(uname -r)" /etc/debian-builder-integration
grep '^rootfs_sha256=' /etc/debian-builder-integration
```

Both mounts should be on the new drive. Check that `default_kernel` matches the running kernel and the last line matches the digest from step 3. Try your own application or service, reboot and check again.

## Troubleshooting

- **The error mentions `wrapper directory`.** [Repack the original tree](#fix-the-archive-layout-only) from the directory containing `etc/`, `usr/` and `var/`. If the archive contains only `rootfs.ext4`, get the original root tree or ask the supplier for a file-level archive.
- **The root volume is too small.** Add `--grow-rootfs 2G` to increase it by 2 GiB. Check free space on the build host and capacity on the target drive first.
- **Preview, host checks or download failed.** No image build has started yet. Correct the input, tools or connection and repeat the original command.
- **The error includes `./builder retry`.** Check the log and correct the input at the same path. Run the full retry command in the original builder directory. To change options, [clean that run](../development/package_lists.md#if-a-build-fails) and start a new build.
- **The output exists.** Keep it. Add `--output "out/$BOARD/test2.tar.gz"` to both commands. Replace `custom` with `test2` in every filename when verifying and flashing.
- **Linux starts but cannot mount the root volume.** Check `root=` and the storage drivers on the serial console. See [troubleshooting and recovery](assemble_debian_image.md#troubleshooting-and-recovery).
- **No desktop or no way to sign in.** A minimal system uses the command line. Connect the serial console and use the account you set up before exporting. If you skipped account creation, [set up a login](build_debian_image.md#prepare-the-first-login), export the root filesystem again and rebuild the image.

To roll back, restore your system backup. On a custom board, check the [kernel device tree](../development/board_adaptation.md) and [boot firmware](../development/firmware_customization.md) separately.

## Fix the archive layout only

Use this if you packed an existing Debian 13 tree with an extra parent directory. The commands leave the hostname, network and login settings intact. Start with a trusted, inactive tree that retains ownership, permissions and extended attributes. Remove temporary mounts first. Never point at the running system.

On a Debian 13 host, set `TREE` to the root of that tree. The new archive goes into a fresh directory under your home directory. The original archive stays in place.

```bash
TREE="$HOME/my-rootfs"
(
    set -eu
    umask 077
    tree=$(realpath -e -- "${TREE:?}")
    test -f "$tree/etc/debian_version"
    test -d "$tree/usr"
    test -d "$tree/var"
    python3 - "$tree" <<'PY'
import json, subprocess, sys
from pathlib import Path
tree = Path(sys.argv[1])
if Path.home().resolve().is_relative_to(tree):
    sys.exit("The output would be inside the root tree.")
mounts = subprocess.check_output(["findmnt", "--json", "--list", "--output", "TARGET"])
for entry in json.loads(mounts)["filesystems"]:
    if Path(entry["target"]).is_relative_to(tree):
        sys.exit("Unmount first: " + entry["target"])
PY
    out=$(mktemp -d "$HOME/rootfs-export.XXXXXXXX")
    sudo tar --one-file-system --numeric-owner --acls --xattrs --xattrs-include='*' \
        -C "$tree" -czf - . > "$out/rootfs.tar.gz"
    cd "$out"
    sha256sum rootfs.tar.gz > SHA256SUMS
    sha256sum -c SHA256SUMS
    printf '%s\n' "$out/rootfs.tar.gz"
)
```

After `rootfs.tar.gz: OK`, use the path printed on the last line as `ROOTFS` in [step 1](#1-check-the-archive-on-your-computer) and preview again.
