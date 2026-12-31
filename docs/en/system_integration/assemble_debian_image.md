---
sidebar_position: 3
---

# Add a version file to a system archive by hand

Unpack a desktop archive on a Debian 13 computer, write a version file under `/etc` and check it on the board after repacking. To [install an application and its dependencies](../development/integrate_image.md), use the builder.

This example uses the v1.0.1 desktop archive for K3. For K1, use the corresponding K1 archive. An x86-64 computer is sufficient. You can skip installing the builder.

## Before you start

1. On a Debian 13 computer, [download and verify](../image.md) the `GNOME` system archive and manifests for your board. Keep the originals.
2. Open Bash in that download directory. Use the same terminal for all the steps. Run as a regular user except when installing tools.

```bash
sudo apt-get install e2fsprogs gawk diffutils jq
export PATH="/usr/sbin:/sbin:$PATH"
df -h "$HOME"
```

Check that your home filesystem has at least 30 GiB of free space. If a command fails, stop, fix the problem and start again with a fresh working directory.

## 1. Extract the system archive

Read the desktop archive name from the manifest and create a new working directory.

```bash
SYSTEM_ARCHIVE=$(jq -er '.files[] | select(.role == "GNOME") | .name' release-manifest.json)
work=$(mktemp -d "$HOME/debian-image.XXXXXXXX")
echo "$SYSTEM_ARCHIVE"
echo "$work"
```

The first line should show the `Debian-13-GNOME-…tar.gz` file you downloaded. The second line gives the working directory. Check the platform and release before extracting.

```bash
(
    set -eu
    mkdir "${work:?}/system"
    tar --no-same-owner -xzvf "${SYSTEM_ARCHIVE:?}" -C "$work/system" >"$work/members.txt"
    cd "$work/system"
    sha256sum --quiet -c SHA256SUMS
    md5sum --quiet -c md5sums.txt
    ls -lh rootfs.ext4
)
```

Look for `rootfs.ext4`. This file contains the root filesystem. You will leave the partition layout and boot files untouched.

## 2. Write the version string

The file `/etc/acme-image-release` takes its name from Acme, a fictional manufacturer. The commands below write one line to the file. You can replace `acme-demo 1.0` with your product name and version.

```bash
(
    set -eu
    cd "${work:?}/system"
    printf '%s\n' 'acme-demo 1.0 based on Debian 13 v1.0.1' >../site-release
    debugfs -w -R 'write ../site-release /etc/acme-image-release' rootfs.ext4
    debugfs -R 'cat /etc/acme-image-release' rootfs.ext4 | cmp ../site-release -
    e2fsck -fn rootfs.ext4
    cat ../site-release
)
```

The commands read the file back, compare its contents and check the filesystem. Look for your version string on the last line.

```text
acme-demo 1.0 based on Debian 13 v1.0.1
```

This method adds a new regular file. For an application with dependencies, see [preinstall a package](../development/integrate_image.md).

## 3. Update the checksums

The flashing tool uses two manifests inside the archive. Only the entries for `rootfs.ext4` need new checksums. Paste this block as written. It preserves any `./` prefix in the original filenames.

```bash
(
    set -eu
    cd "${work:?}/system"
    for list in SHA256SUMS md5sums.txt; do
        case "$list" in SHA256SUMS) tool=sha256sum;; md5sums.txt) tool=md5sum;; esac
        name=$(awk '$2=="rootfs.ext4" || $2=="./rootfs.ext4" {print $2}' "$list")
        case "$name" in rootfs.ext4|./rootfs.ext4) ;; *) exit 1;; esac
        sum=$("$tool" "$name" | cut -d" " -f1)
        awk -v file="$name" -v digest="$sum" '$2==file {$0=digest "  " file} {print}' "$list" >"$list.new"
        mv "$list.new" "$list"
    done

    sha256sum --quiet -c SHA256SUMS
    md5sum --quiet -c md5sums.txt
)
```

If the checks finish without errors, you can repack the image.

## 4. Repack the image

Use the same file order as the original archive. Allow a few minutes for a desktop image.

```bash
(
    set -euo pipefail
    cd "${work:?}"
    tar --no-recursion --verbatim-files-from -C system -cf - -T members.txt |
        gzip -1 >acme-system.tar.gz
    tar -tzf acme-system.tar.gz | cmp members.txt -
    sha256sum acme-system.tar.gz >acme-system.tar.gz.sha256
    sha256sum -c acme-system.tar.gz.sha256
    echo "$work/acme-system.tar.gz"
)
```

Look for the following result. The next line gives the full path to your new archive.

```text
acme-system.tar.gz: OK
```

## 5. Check on the board

Back up your data and [flash](../image.md#flash) `acme-system.tar.gz` to the system drive. Keep the existing firmware if it is compatible. Run the following commands **on the board** after it boots.

```bash
findmnt /
cat /etc/acme-image-release
```

If you see the string from step 2, you are running your own image. If the file is missing, use `findmnt /` to check whether the system booted from the drive you just flashed.

You can now [install, upgrade and roll back an application on this board](self_hosted_software_source.md#try-it-on-one-board) without building another image.

When distributing the new archive, sign your own release manifest. The original signatures only cover the original files.

## Troubleshooting and recovery

| Symptom | What to do |
| --- | --- |
| K1 enters the firmware shell | Follow the [warm-reset instructions](../release_notes/v1.0.md#k1-enters-the-firmware-shell-after-flashing-or-a-hardware-reset). |
| The firmware sees the drive but lists no bootable partition | In the UEFI Shell, run `map -v` for drive and partition mappings and `bcfg boot dump -v` for boot entries. |
| The kernel cannot mount the root filesystem | At the initramfs prompt, run `cat /proc/cmdline` and `blkid`. Compare `root=` with the partitions that Linux detects. |
| The board boots the old system | [Check the root volume](../image.md#flash) with `findmnt /` and `lsblk`. Copies may share an identifier. Power off, leave just the new drive connected and check again after boot. |

To roll back, restore your system backup. Check the root volume again before installing updates. If the board stopped booting after a firmware change, follow the board instructions to enter flashing mode and restore the previously working firmware for that board.

## What else changes when replacing the kernel?

The board's Unified Extensible Firmware Interface (UEFI) firmware starts the GRand Unified Bootloader (GRUB) from the EFI System Partition (ESP). GRUB loads the stubble boot file and the initial RAM filesystem (initramfs) separately. The stubble file contains the Linux kernel and its matching device trees. Stubble selects the device tree for the board and starts the kernel.

```text
Board UEFI firmware → GRUB on the ESP → stubble boot file → Linux → root filesystem
```

Update the kernel boot file, modules and initramfs together. K1 also needs the ESOS firmware in the initramfs. Follow [Replace the kernel](../development/integrate_image.md#replace-the-kernel) to update these files and the boot menu together.
