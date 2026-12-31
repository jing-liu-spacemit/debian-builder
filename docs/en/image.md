---
sidebar_position: 2
---

# Download and flash Debian images

Check the [release notes](release_notes/v1.0.1.md) for supported boards before downloading. **Using a custom board?** Check [your boot firmware and partition layout](development/firmware_customization.md) first. Do not flash reference firmware onto a custom board.

| Task | Files to download |
| --- | --- |
| Set up a new board | Both the `Firmware` boot archive and the `GNOME` desktop archive from the same signed manifest. The timestamps in the filenames may differ. |
| Replace the system on a board with compatible firmware | `GNOME` only |
| Restore boot firmware and keep the system drive intact | `Firmware` only. On K3 Pico-ITX this may also update the embedded controller. |

## Download

| Board | Download Center |
| --- | --- |
| K1 MUSE Pi Pro | [K1 downloads](https://spacemit.com/community/resources-download/Images%20Collects/K1/Debian) |
| K3 CoM260 IFX and K3 Pico-ITX | [K3 downloads](https://spacemit.com/community/resources-download/Images%20Collects/K3/Debian) |

Find the same release in the [K3 archive](https://archive.spacemit.com/image/k3/version/debian/) or [K1 archive](https://archive.spacemit.com/image/k1/version/debian/). Download these four files. Keep them and the selected archives in an otherwise empty directory with their original names.

- `release-manifest.json` and `release-manifest.json.sig` identify the board and files in the release.
- `SHA256SUMS` and `SHA256SUMS.sig` let you verify the downloads.

The examples use `$HOME/downloads` for this directory. Keep each board and release in a separate directory.

## Verify downloads

Install the tools on a Debian 13 computer. Open Bash in the download directory.

```bash
sudo apt-get install ca-certificates curl gpgv jq coreutils
```

First confirm the SHA-256 (Secure Hash Algorithm 256) digest of the [archive public key](https://archive2.spacemit.com/debian/spacemit-rva22.gpg) independently through a trusted release channel. The commands fetch the same key from a mirror, check its digest, verify both signatures and check each downloaded archive. If the directory already contains `spacemit-rva22.gpg`, the commands check that copy.

**Verifying downloads offline?** Put the verified `spacemit-rva22.gpg` in the same directory as the image. The builder uses its own copy of the key for automatic checks.

```bash
(
set -eu
if [ ! -e spacemit-rva22.gpg ]; then
    curl -q -fsSL --proto '=https' --remove-on-error \
        https://archive2.spacemit.com/debian/spacemit-rva22.gpg \
        -o spacemit-rva22.gpg
fi
echo '2dc5158e12da241b8ce387ef410cbda3cc577149b3d114d4b3234952840e3543  spacemit-rva22.gpg' | sha256sum -c -
for list in release-manifest.json SHA256SUMS; do
    gpgv --keyring "$PWD/spacemit-rva22.gpg" "$list.sig" "$list"
done
jq -r '[.version,.board], (.files[] | [.role,.name]) | @tsv' release-manifest.json
for file in ./*.tar.gz; do
    test -f "$file"
    name=${file#./}
    digest=$(jq -er --arg f "$name" '.files[] | select(.name == $f) | .sha256' release-manifest.json)
    test "$digest" = "$(awk -v f="$name" '$2 == f {print $1}' SHA256SUMS)"
    printf '%s  %s\n' "$digest" "$name" | sha256sum --strict -c -
done
)
```

Check that both signatures pass, the board and release are correct, and each downloaded archive has an `OK` result. If anything is missing or fails verification, download it again before flashing.

**Which release did I download?** The first row of the table shows the image release and board, for example `v1.0.1    k3`. Use the verified `release-manifest.json` and file digests to identify the release. The `version` field in the firmware archive’s `firmware-bundle.json` identifies the build and may differ from the image release.

**Certificate errors.** If you see `curl: (60)` or `Certificate check failed`, check the clock with `date -u` and make sure `ca-certificates` is installed. On a managed network, ask your administrator about trusted certificates. You can also download the key and matching files on a computer that can verify the connection. Copy them into this directory and repeat the checks above. Keep certificate and signature checks enabled.

**Why does the signature mention `internal`?** The name `Debian internal staging repository <repository@example.invalid>` in the `gpgv` output is a label on this archive key. The address is a placeholder. The full key fingerprint is `501FF2ABE85520CEADAB4CF6912E5943A9F77E02`. Check the independently confirmed key digest and both signatures as shown above.

**Adding your application?** Keep this directory and reuse the archive in the [offline application example](development/integrate_image.md). To add a version label, [change one file](system_integration/assemble_debian_image.md). To flash the original system, continue below.

## Flash

**Before making production cards, check the system archive.** The production layouts in these two archives contain an older `edk2.itb`. Use the originals and custom images that retain these layouts **only to flash the system drive. Do not use them directly to make production cards.** Adding applications, replacing the kernel or importing `rootfs.tar.gz` preserves the layout.

- `Debian-13-GNOME-K3-v1.0.1-202612171212.tar.gz`
- `Debian-13-GNOME-K1-v1.0.1-202612171236.tar.gz`

**Which archive did you build from?** Check `base_system` in the builder’s `*.integration.txt` file. If you see `production_card=system-drive-only`, do not make a production card directly from that image. To install or restore boot firmware, use the separate `Firmware` archive from the same signed manifest for your board.

**Flashing a system image overwrites the target drive.** Back up your data, check the model, board revision and storage device, and have reliable power, a serial console and recovery files ready. If the tool cannot detect the boot flash, stop. Do not force an erase.

**If you plan to change boot firmware**, save a serial boot log, the boot menu, your board revision and working recovery files first. Record the visible component versions, including the embedded controller on K3. Use these to check what was restored. For a system-drive update only, skip the firmware step.

**Keep the K3 Pico-ITX powered throughout a firmware flash.** The tool checks the embedded controller and updates it if needed before writing the boot flash. Wait for the tool to report success before rebooting. If it fails, save the log and stop before flashing the system drive.

1. Enter flashing mode as described in the board manual. Open [Titan Flasher](https://www.spacemit.com/community/document/info?lang=en&nodepath=tools%2Fuser_guide%2Fflasher_user_guide.md).
2. To install or restore boot firmware, select the separate `Firmware` archive. **For firmware recovery alone, stop here. Reboot and check that the board starts from the original system drive.** Skip this step if you only want to replace the system and have compatible firmware.
3. Only continue if installing the system. Re-enter flashing mode if needed. Select the `GNOME` archive or the system archive you built. Check the target drive before flashing.

**If multiple system drives are connected** Two drives made from one base image may have the same [filesystem UUID](https://manpages.debian.org/trixie/mount/mount.8.en.html) (universally unique identifier). Even if you select the right drive in the boot menu, `root=UUID=…` can still refer to the other one. Before testing or rolling back, power off and leave only the intended copy connected. If the storage is built in, follow the board instructions to isolate the other drive, or give the test volume a unique identifier and update its boot entry accordingly.

On first boot, [complete setup and sign in](user_guide/initial_setup_and_sessions.md). Open a terminal on the board to check the system drive and kernel.

```bash
findmnt -no SOURCE /
lsblk -o NAME,SIZE,MODEL,UUID,MOUNTPOINTS
uname -r
```

Match the first device name to the partition mounted at `/` in the list. Use the size and model to identify its drive. The last line shows the running kernel. If `lsblk` leaves the `UUID` column blank, run `sudo findmnt -no UUID /` to read the root filesystem identifier. If the wrong drive supplies `/`, pause updates and check your boot entry and storage devices. For boot problems, see [troubleshooting and recovery](system_integration/assemble_debian_image.md#troubleshooting-and-recovery).

If you updated the firmware, perform a cold boot. Compare the versions and boot order in the serial log and check that the target drive appears. For a rollback, [check each component](development/firmware_customization.md#test-and-recover-on-hardware) on the boot flash, controller and system drive.

## Check for firmware updates from Debian

To see whether your board has a firmware update, connect it to the network and run these commands on the board. They query devices, remotes and available versions without writing boot firmware.

```bash
fwupdmgr get-devices
fwupdmgr get-remotes
fwupdmgr refresh
fwupdmgr get-updates
```

Look for the component in the device list, then read the last command’s output. An update appears only when the maintainer has published a newer version that matches your board. If nothing appears, see [troubleshooting](faqs.md#why-does-fwupd-show-no-updates).

To publish updates for your own product, see [target one board model from your pipeline](development/firmware_updates.md). The fwupd service uses signed component packages and cannot install a full flash archive directly.
