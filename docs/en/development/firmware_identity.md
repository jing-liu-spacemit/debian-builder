---
sidebar_position: 11
---

# Assign firmware update identifiers to your board

Suppose you based a new product on a K3 reference board. You changed the product name, yet fwupd still offers the reference board’s firmware. Compare the identifiers for the same component on both boards. Some K3 reference boards share component identifiers. **Renaming the board leaves those identifiers unchanged.**

This page is for developers maintaining EFI Development Kit II (EDK2). If your product already has its own identifiers, go to [test which boards receive the update](firmware_updates.md).

## What needs to match?

Use distinct globally unique identifiers (GUIDs) for different components, incompatible models and incompatible revisions. Keep the identifier when updating the same component on compatible hardware.

For a Unified Extensible Firmware Interface (UEFI) update, follow one component through these four locations. All four values should match.

| Where to look | What to compare |
| --- | --- |
| Built firmware | `ImageTypeId` returned by the Firmware Management Protocol (FMP) |
| Running firmware | `fw_class` in the EFI System Resource Table (ESRT) |
| Signed update | Target image type in the capsule payload |
| [Distribution metadata](https://lvfs.readthedocs.io/en/latest/metainfo.html) | Value of `<firmware type="flashed">` |

Check the image index, partition and capacity as well. Embed the [product certificate](firmware_customization.md#use-your-product-certificate) in EDK2 and sign capsules with the corresponding private key. The board must verify the capsule even when the distribution service signs its archive and metadata. Plan full recovery before provisioning a new trust certificate.

Increment the numeric version of each component separately. Record the minimum version and anti-replay counter. Firmware, Debian packages and system images have independent versions.

**Where is the minimum version set?** In the builder under `packaging/edk2-spacemit/`, `k1/debian/rules` defaults `K1_FMP_LOWEST_VERSION` to `1`. The K3 rules pass `-D K3_FMP_LOWEST_VERSION=1` directly. An environment variable alone cannot override that argument. Commit any rule change separately.

Before updating, record the minimum compiled into the new firmware, the minimum declared by the capsule and the target’s current `lowest_supported_fw_version`. They may differ. Check each against your upgrade policy. Verify that your recovery version will still be accepted before raising the minimum.

## Where to edit the source

Set `BOARD` and `FW_WORK` as in the [firmware source guide](firmware_customization.md). Look up the component and platform paths under `$FW_WORK/edk2-spacemit/` and the packaging checks under the builder root. Commit source and packaging changes separately.

**Keep the two identifiers separate.** The `mComponents` mapping determines the runtime `ImageTypeId`. The platform’s `FILE_GUID` identifies a linked module and appears as `module_file_guid` in the build report. Do not copy that field into the update package.

**K3**

- **Component mapping** — `edk2-platforms/Silicon/Spacemit/Library/K3FmpDeviceLib/K3FmpDeviceLib.c`
- **Platform configuration** — `edk2-platforms/Platform/Spacemit/K3/MUSE-Pico/Feature/Capsule/K3FmpDevices.dsc`
- **Packaging checks** — `packaging/edk2-spacemit/k3/debian/firmware/verify-k3-build.py`

**K1**

- **Component mapping** — `edk2-platforms/Silicon/Spacemit/Library/K1FmpDeviceLib/K1FmpDeviceLib.c`
- **Platform configuration** — `edk2-platforms/Platform/Spacemit/K1/MUSE-Pi-Pro/Feature/Capsule/K1FmpDevices.dsc`
- **Packaging checks** — `packaging/edk2-spacemit/k1/debian/firmware/verify-k1-build.py`

For the K3 embedded controller (EC), also check `edk2-platforms/Silicon/Spacemit/K3/Library/EcFmpDeviceLib/`. Map only components that support updates on your board. Update the expected resources in the packaging verifier and retain the individual checks. Flash [firmware containing your product certificate](firmware_customization.md) on a controlled test unit and verify the live data below.

After building EDK2, list the components linked into the firmware on your build computer.

```bash
report="${FW_WORK:?}/build/edk2-spacemit/${BOARD:?}-build-verification.json"
jq -er '.linked_fmp_resources[].component' "$report"
```

For this release, K1 lists `edk2`, `spl` and `opensbi`. K3 also lists `esos`, `bootinfo` and the board-specific `ec`. Check which of these the board actually makes updatable. Never install the temporary flashing loader `u-boot.itb` as a separate update to the EDK2 slot.

## The board boots but rejects the update

Compare the first root `compatible` value read by `BoardIdentity` in the firmware device tree with the target identity in the payload. Linux may have switched to a different tree. The files below are in the component library listed above.

- **K3** maps the first value to supported boards in `K3ComponentPolicy.c`. Add rules for your board's Secondary Program Loader (SPL), OpenSBI, BootInfo and ESOS, and check the ESOS board name. For EDK2, `K3FitPolicy.c` checks the board in the candidate's device tree separately. The generic `spacemit,k3` value cannot stand in for a board.
- **K1** checks the first value, `PcdK1BoardDescription` and the product description in the Flattened Image Tree (FIT). Review `K1NorUpdate.h`, `K1PayloadPolicy.c` and the platform configuration together. The reference uses `spacemit,k1` and `k1-MUSE-Pi-Pro`. Update the product configuration, payload, validation rules and test samples together.

When changing the layout, review `K3NorUpdate.c` and `K3NorUpdate.h` or their K1 counterparts in the component library above. Check fixed offsets, capacities and reserved regions. For custom K3 boards, check the [controller update settings and power policy](firmware_customization.md#disable-controller-updates-when-bringing-up-a-custom-k3-board) first.

## Check on the board

```bash
cat /sys/class/dmi/id/{bios_vendor,sys_vendor,product_name,board_name}
for entry in /sys/firmware/efi/esrt/entries/*; do
    [ -d "$entry" ] || continue
    grep -H . "$entry"/{fw_class,fw_type,fw_version,lowest_supported_fw_version,last_attempt_version,last_attempt_status}
done
```

Compare `VendorIds` in `fwupdmgr get-devices --json` with the [vendor requirement](https://lvfs.readthedocs.io/en/latest/security.html#uefi-updatecapsule). For `No vendor ID set`, check `UpdateError`, the Desktop Management Interface (DMI) vendor fields and the [plugin rules](https://fwupd.github.io/libfwupdplugin/uefi-capsule-README.html). An empty resource table is a reason to check that the expected firmware booted and registered this component.

Read the values again [after installing and rebooting](firmware_updates.md). Expect the target `fw_version`, this attempt’s `last_attempt_version` and a `last_attempt_status` of `0`. Correlate them with the current boot identifier and [fwupdmgr history](https://fwupd.github.io/libfwupdplugin/fwupdmgr.html) to rule out a previous successful attempt.
