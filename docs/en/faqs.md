---
sidebar_position: 7
---

# Frequently asked questions

## Must I flash firmware before updating the system?

If compatible firmware is installed, flash just the system archive. Before a first installation, a board or storage layout change, or an early boot fix, [check which system and firmware archives apply](image.md). Back up data and check the recovery method first.

## Where do I start with a new K3 or K1 board?

If serial output stops during memory initialization, check [the early boot stages](development/firmware_customization.md). If the boot menu appears but Linux receives the wrong device tree, check [board selection](development/board_adaptation.md). If you can log in and only need applications, [preinstall packages](development/integrate_image.md).

## Why does the kernel still look like the old one?

Run `findmnt /` to confirm the boot drive. Compare `uname -r` and `dpkg-query -W "linux-image-$(uname -r)"`. A package update can leave the running kernel name unchanged. Check the [version table](development/index.md), reboot status and selected boot entry.

## Why is the repository missing the build scripts?

Check the full commit and the `packaging/` directory in the [environment guide](development/development_environment.md). Building boot firmware also requires [separate board sources and packaging files](development/firmware_customization.md). Obtain matching inputs from your supplier if any are missing.

## Why does fwupd show no updates?

Use the [results of the update check](image.md#check-for-firmware-updates-from-debian) to narrow it down.

- **The component is missing.** Check the running firmware version and whether your board supports updates for that component.
- **Refresh failed.** Check connectivity, system time and the enabled remotes. Retry after a successful refresh.
- **Refresh succeeded but there is no upgrade.** Check the model and installed version. A matching release may not be public yet. Keep test remotes disabled on production systems.

## Can my pipeline update a single board model?

Yes. If you sell Box A and Box B, require a hardware identifier unique to Box A in the package. Manage publishing rights separately through accounts and signing permissions. See the [upload and test example](development/firmware_updates.md).

## Why is the newer application still installed after I restore a snapshot?

Switching snapshots changes the repository. Confirm that the older version is available and the data is compatible, then [downgrade the package](system_integration/self_hosted_software_source.md). For a boot failure, start with [troubleshooting and recovery](system_integration/assemble_debian_image.md#troubleshooting-and-recovery).
