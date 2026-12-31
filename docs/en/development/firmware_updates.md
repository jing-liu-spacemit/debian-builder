---
sidebar_position: 12
---

# Send a firmware update to one board model

You’ve fixed a boot problem on one of two K3 products. Only Box A should get the update. Box B and your reference board should stay as they are. Both boxes are made by Acme, a fictional manufacturer.

**You can use your own pipeline.** After a local installation test, upload the component package to the Linux Vendor Firmware Service (LVFS). On the device, fwupd checks for updates that match the component and the model.

**Skip this guide if you only need a factory image.** Use the [full firmware bundle for your board](firmware_packaging.md) for first installation and recovery. An online update uses a `.cab` file for one component.

## Whose account should you use?

| Your product | Who uploads? | Who approves a public release? |
| --- | --- | --- |
| Your own brand | [Apply for a vendor group](https://lvfs.readthedocs.io/en/latest/apply.html#vendor-groups) and use your own pipeline. | Your product team, once your group has public release privileges. |
| A board built for another brand | Arrange [affiliated uploads](https://lvfs.readthedocs.io/en/latest/upload.html#affiliated-vendors) and use your own account to upload to the brand’s group. | The brand owner tests and publishes the release. |

**To send an update only to Box A**, set the hardware requirement in step 1.

**To let a team publish only for Box A**, restrict account and signing permissions too. Authorized users can [edit hardware requirements](https://lvfs.readthedocs.io/en/latest/metainfo.html#using-chid) until the firmware reaches stable.

If the two models share a brand, ask the LVFS administrator about separate product groups. Check the [vendor ID](https://lvfs.readthedocs.io/en/latest/security.html#uefi-updatecapsule) and component namespace. Until permissions are separate, the brand owner should retain the release token, check compatibility and approve publication. The Box A pipeline can request signatures for approved Box A components and revisions. Verify that the signing service rejects a request for Box B.

## 1. Find an identifier unique to Box A

Use two units of Box A, one Box B and the reference board. Run these commands on each.

```bash
fwupdmgr get-devices --json
sudo fwupdtool hwids
```

Find the component in the first command’s output. Note its `VendorIds`, version, `DeviceId` and globally unique identifier (GUID). Use `DeviceId` to select a device on that machine. **Assign distinct GUIDs to different components and incompatible products.** If you still use the reference board’s identifiers, [update the board firmware](firmware_identity.md) first.

The second command lists [computer hardware IDs](https://fwupd.github.io/libfwupdplugin/hwids.html) (CHIDs). Each line shows the identifier on the left of the arrow and the fields used to generate it on the right. Which one should you use?

In this example, all four units report the same manufacturer. Both Box A units report `Acme Box A` as the product name, but run different firmware versions. Take three identifiers from the first Box A and look for each on the other units.

| Fields used | Which units match? |
| --- | --- |
| Manufacturer alone | All four, including Box B and the reference board. Too broad. |
| Includes product name and firmware version | Only the first Box A. The second runs a different version. |
| Manufacturer and product name | Both Box A units. Box B and the reference board are excluded. |

In this example, use the `Manufacturer + ProductName` line. Copy the full identifier on the left without braces. Check it across more units, reboots and upgrades. If hardware revisions share a product name, first confirm they can use the same firmware.

### Prepare an update for one component

This example uses a Unified Extensible Firmware Interface (UEFI) capsule. Give your signing service the product, model, hardware revision, component GUID, image index, target and minimum versions, and a digest of the payload to sign. Check the returned signed capsule and signing record against your [component and certificate](firmware_identity.md). Have the signing service allocate the anti-replay counter for this update. Record the returned counter, signing certificate identifier and signed file digest.

**Only have a flash archive or `edk2.itb`?** Use the [full bundle procedure](firmware_packaging.md). `gcab` packages files. It cannot create or sign a capsule.

In a clean directory on the build machine, prepare two files.

- `firmware.bin` is the signed capsule for your product. Its filename must match the metadata.
- `firmware.metainfo.xml` contains the [complete update metadata](https://lvfs.readthedocs.io/en/latest/metainfo.html), including the component, version and requirements.

If you have metadata, set the [hardware requirement](https://lvfs.readthedocs.io/en/latest/metainfo.html#using-chid) inside `<requires>` without dropping other requirements. Put the Box A CHID from step 1 in `<hardware>`. Joining identifiers with `|` allows a match on any one of them.

<details>
<summary>Writing your first metadata file? See the Box A example</summary>

This fictitious example illustrates the format. **Do not upload it as is.** Check three fields first.

- `<firmware type="flashed">` contains the component GUID, starting with `aaaa` here.
- `<hardware>` contains the computer CHID, starting with `1111` here.
- `<release version="12">` is the component’s target version, an integer in this example.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<component type="firmware">
  <id>org.example.Acme.BoxA.System.firmware</id>
  <name>Acme Box A System Firmware</name>
  <summary>Boot firmware for the Acme Box A</summary>
  <developer id="org.example.acme"><name>Acme</name></developer>
  <metadata_license>CC0-1.0</metadata_license>
  <project_license>LicenseRef-proprietary</project_license>
  <url type="homepage">https://example.org/</url>
  <description><p>This release updates power management and storage detection during startup on Acme Box A boards.</p></description>
  <provides>
    <firmware type="flashed">aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee</firmware>
  </provides>
  <requires>
    <id compare="ge" version="2.1.7">org.freedesktop.fwupd</id>
    <hardware>11111111-2222-4333-8444-555555555555</hardware>
  </requires>
  <custom>
    <value key="LVFS::UpdateProtocol">org.uefi.capsule</value>
    <value key="LVFS::VersionFormat">number</value>
  </custom>
  <releases>
    <release version="12" date="2026-11-20" urgency="medium">
      <checksum filename="firmware.bin" target="content"/>
      <description><p>Fixes a startup delay on Acme Box A.</p></description>
    </release>
  </releases>
</component>
```

Supply your own component name, domain, licenses, version format, date, release notes and tested fwupd version. Preserve your product’s dependencies. Set the [component category](https://lvfs.readthedocs.io/en/latest/metainfo.html#update-category) in the file or in LVFS.

</details>

If you cannot find a stable value unique to Box A, check the product, board and revision reported by the firmware. Avoid a value shared with Box B. The firmware must still verify the signature, version and target board.

## 2. Try the package locally

On the build machine, [create the archive](https://lvfs.readthedocs.io/en/latest/upload.html) with `gcab`. Record the SHA-256 (Secure Hash Algorithm 256) digest printed on the last line.

```bash
test -s firmware.bin && test -s firmware.metainfo.xml &&
gcab -c -v component.cab firmware.metainfo.xml firmware.bin &&
gcab -t component.cab &&
sha256sum component.cab
```

Copy `component.cab` to a recoverable Box A. Connect a serial console and reliable power, then back up the data. Run these commands **on the test unit**. This example uses fwupd 2.1.7.

```bash
sha256sum component.cab
fwupdmgr --version
fwupdmgr get-remotes
fwupdmgr get-details ./component.cab
```

The archive should list just the two files above. Compare the digest, vendor, component and target version. Stop on any mismatch, signature error or compatibility warning. The next command installs the update on Box A. Enter the component’s local `DeviceId`. Reboot and [check the result](#after-reboot).

```bash
read -r -p 'Device ID: ' DEVICE_ID
cat /proc/sys/kernel/random/boot_id
sudo fwupdmgr local-install ./component.cab "${DEVICE_ID:?}"
```

## 3. Upload from your own pipeline

In a release job with `curl` and `jq` installed, enter the directory containing `component.cab`. Configure two inputs.

- Set `TESTED_SHA256` to the 64 hexadecimal digits from the approved Box A test record. Obtain it from the controlled record so a different file with the same name cannot be uploaded by mistake.
- Set `LVFS_NETRC` to a protected netrc file for `fwupd.org`. Enter the upload account login and use a [user token](https://lvfs.readthedocs.io/en/latest/upload.html#automatic-uploads) in the password field. Let only the job account read it. Keep passwords, tokens and signing keys out of source control, logs and images.

**For an affiliated upload**, confirm the [affiliation](https://lvfs.readthedocs.io/en/latest/upload.html#affiliated-vendors) with the brand owner. Set `OEM_VENDOR_ID` in the controlled job to the brand owner’s numeric LVFS group ID. The device’s `VendorIds` serve a different purpose. Insert the following line just before the URL in the `curl` command. Omitting it defaults to the uploader’s group.

```text
--form-string "vendor_id=${OEM_VENDOR_ID:?}" \
```

**The following command uploads to the LVFS private remote.** Run it as shown for your own group. For an affiliated upload, add the line above first.

```bash
(
    set -euo pipefail
    test -s ./component.cab
    test "$(sha256sum component.cab | cut -d' ' -f1)" = "${TESTED_SHA256:?Set TESTED_SHA256}"
    curl --disable --fail --silent --show-error \
        --netrc-file "${LVFS_NETRC:?Set LVFS_NETRC}" \
        --form 'file=@./component.cab' --form-string 'target=private' \
        https://fwupd.org/lvfs/upload/token |
        jq -er 'select(.success == true) | .uri | select(type == "string" and length > 0)'
)
```

A successful upload prints the firmware page path. Check the owner, version, component and hardware requirement there. The file is now in `private`. Test devices cannot see it yet.

## 4. Check both models before releasing

Ask the firmware owner to move the package to the [internal test remote](https://lvfs.readthedocs.io/en/latest/upload.html#remotes), `embargo`. For affiliated uploads, use the brand owner’s test catalog. The v1.0.1 reference images enable `lvfs` and leave `lvfs-testing` and `lvfs-embargo` disabled.

Use the second Box A, Box B and the reference board. All three must detect the component and run a version older than the update. The first Box A already has the update and cannot serve as a positive test.

Enter the authorized test account and token when prompted. Use dedicated test systems and keep credentials out of shipping images.

```bash
fwupdmgr enable-remote-auth lvfs-embargo
```

Confirm the remote is enabled, refresh the catalog and check for updates. Use `--force` only for the catalog refresh.

```bash
fwupdmgr get-remotes
fwupdmgr refresh --force
fwupdmgr get-updates
```

- **Box A** should list the update. If it does not, check the test remote with `fwupdmgr get-remotes`, then compare the version, vendor, GUID and CHID.
- **Box B and the reference board** must not list this update. Confirm they fetched the same current catalog. A failed refresh makes this test inconclusive. If the wrong board sees the update, stop the release and check the matching rules.

Check the model filter separately as well. Compare the CHID in the same metadata file with the `fwupdtool hwids` output from each machine. Only the two Box A units should include it. A different component GUID can also hide the update from Box B.

Continue only on the matching Box A. Enter the component’s `DeviceId` from this unit.

```bash
read -r -p 'Device ID: ' DEVICE_ID
fwupdmgr get-releases "${DEVICE_ID:?}"
```

Find the release from `lvfs-embargo` and compare the component and version with the release page. Stop if multiple remotes offer that version and you cannot tell which will be used. The `update` command selects the newest available release. For this test, request the exact version.

```bash
read -r -p 'Target version: ' TARGET_VERSION
cat /proc/sys/kernel/random/boot_id
fwupdmgr install "${DEVICE_ID:?}" "${TARGET_VERSION:?}"
```

After restarting, follow the checks below. Run `fwupdmgr get-updates` again. The version you installed should no longer appear.

After testing, disable the remote on the three machines where you enabled it and verify its state. Disabling a remote does not revoke the token. Revoke temporary tokens and remove test credentials before returning the devices.

```bash
fwupdmgr disable-remote lvfs-embargo
fwupdmgr get-remotes
```

## After reboot

```bash
cat /proc/sys/kernel/random/boot_id
read -r -p 'Device ID: ' DEVICE_ID
fwupdmgr get-results "${DEVICE_ID:?}"
fwupdmgr get-history
fwupdmgr get-devices --json
```

Check that `boot_id` changed. Find the component by GUID in `get-devices` and read its `Version`. For an update from 11 to 12, expect 12 here. The history may still show 11 as the previous version. Check that other components kept their versions. Compare the [result reported by the firmware](firmware_identity.md) with this attempt. Power off, start the board again and check storage and networking.

Before release, use a recoverable test environment to verify that the firmware rejects an invalid signature or a version below the minimum. Test full recovery. Keep the source revision, archive digest, board models and reboot results. The `testing` channel is public to users who opt in. The `stable` channel reaches regular users. Obtain product approval before making an update public.

If a problem occurs, pause distribution. Withdrawing an update leaves installed devices on the new version. Ship a verified fix to bootable systems. Use [full recovery](firmware_customization.md#test-and-recover-on-hardware) for units that cannot boot.
