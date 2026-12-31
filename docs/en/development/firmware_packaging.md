---
sidebar_position: 10
---

# Assemble and check a firmware bundle

Use `pack-firmware` to [replace a component](#replace-one-file) such as `edk2.itb`. The builder checks the layout and creates a local development archive, leaving the original files and board untouched. If the partitions or flashing steps have changed, [prepare a recipe for your board](#use-your-own-layout-and-recipe) first.

Open Bash in the [builder directory](development_environment.md) on Debian 13. Keep `BOARD` and `FW_WORK` from the previous step. In a new terminal, set `BOARD=k3` or `BOARD=k1` and set `FW_WORK` to the directory containing `reference/`.

**Replacing one file still produces a full flash package.** The K3 Pico-ITX recipe can update the embedded controller (EC) through `ec:flash`. Disabling automatic updates in the firmware does not remove this step from the flash recipe. The K1 reference recipe omits it. Never use a reference recipe unchanged on an unverified design. The controller firmware can have separate distribution terms. Exclude it from redistributable packages unless you have permission.

## Try the reference package

[Extract the reference firmware](firmware_customization.md#1-find-the-source-revisions-in-the-firmware-package) first. You can complete the rest offline.

```bash
archive="out/${BOARD:?}/practice-fw.tar.gz"
./builder pack-firmware "$BOARD" --workspace "${FW_WORK:?}" \
    --output "$archive" --dry-run
```

Check the board and capacity. After `Layout checked`, remove `--dry-run` and run the command again. Then [verify the archive](#verify-the-archive).

## Replace one file

For a reference board, save the file name and checksum after `Built` in the [firmware build](firmware_customization.md#3-build-the-reference-version-once). The example uses `edk2`. For a different component, change the name after `--replace`. Each build starts from the original package or the layout you supply. To keep two changes, [repeat `--replace` in one command](firmware_from_tag.md).

Look under `$FW_WORK/build/` for the files on the left. The builder uses `--replace` to copy each result to the path on the right in the archive.

- **`--replace edk2`**\
  `edk2-spacemit/edk2.itb` → `edk2.itb`
- **`--replace opensbi`**\
  `opensbi/build/platform/generic/firmware/fw_dynamic.itb` → `fw_dynamic.itb`
- **`--replace spl`**\
  `u-boot/FSBL.bin` → `factory/FSBL.bin`
- **`--replace loader`**\
  `u-boot/u-boot.itb` → `u-boot.itb`

If your workspace has `firmware-sources.json`, the builder checks the source commit, packaging rules and file checksum. Rebuild the affected component if any of them changed. In older workspaces with `debian/` in the source tree, look for these paths directly under `$FW_WORK/`.

```bash
archive="out/${BOARD:?}/board-fw.tar.gz"
./builder pack-firmware "$BOARD" --workspace "${FW_WORK:?}" \
    --replace edk2 --output "$archive" --dry-run
```

Check the path after `Replace`, the target partition, file size and board. Once you see `Layout checked`, remove `--dry-run` to build the package.

```bash
./builder pack-firmware "${BOARD:?}" --workspace "${FW_WORK:?}" \
    --replace edk2 --output "${archive:?}"
```

**Changed other components?** Replace `--replace edk2` in both the preview and packaging commands. Each invocation starts from the reference archive.

| Include these changes | Use these options |
| --- | --- |
| OpenSBI only | `--replace opensbi` |
| U-Boot Secondary Program Loader (SPL) and temporary loader | `--replace u-boot`, equivalent to `--replace spl --replace loader` |
| Both components plus EDK2, for example after choosing `FW_COMPONENT=all` in step 2 | `--replace u-boot --replace opensbi --replace edk2` |

Then [verify the archive](#verify-the-archive). For changes to boot information, the environment or partitions, follow the next section instead.

## Use your own layout and recipe

Create a new directory for the board. Include `fastboot.yaml`, `partition_nor.json` and all files they reference. You may keep matching `factory/bootinfo_*.bin` files and `ec-release.json`. Store old signatures, checksums, build records and other material elsewhere. Use regular files, not symlinks.

Both recipe files must use JSON (JavaScript Object Notation). The builder accepts one partition table and the reference 80-byte NOR flash boot record (`BootInfo`). **`--layout` applies only to this firmware package.** The system archive has its own temporary loader and partition table. `./builder image` keeps its template’s layout. Check both sets for a custom board.

| Question | Check |
| --- | --- |
| What loads temporarily? | The `stage` entries in `fastboot.yaml`. A single `multi_flash` must refer to `partition_nor.json`. |
| What stays on the board? | Check `offset`, `size` and `image` for each partition. In the reference layout the `uboot` partition receives `edk2.itb`. |
| When should I stop? | Stop for an unknown board revision, incompatible flash capacity or erase size, missing recovery information, uncertain reserved regions or unclear controller actions. |

<details>
<summary>Preview only. Remove the controller update from a K3 v1.0 example</summary>

Extract the archive with the first block of the [public tag example](firmware_from_tag.md). Keep `BOARD=k3` and `FW_WORK`. Run the following block in the builder directory. It copies only the payloads needed for boot flash, checks the controller file and operation as a pair, and drops both actions in the copy. It leaves the reference intact.

```bash
(
    set -eu
    test "${BOARD:?}" = k3
    ref="${FW_WORK:?}/reference"
    (cd "$ref" && sha256sum --quiet -c SHA256SUMS)
    layout=out/k3/layout-preview
    mkdir -p out/k3
    mkdir "$layout" "$layout/factory"
    cp "$ref"/{partition_nor.json,env.bin,esos.itb,fw_dynamic.itb,edk2.itb,u-boot.itb} "$layout/"
    cp "$ref"/factory/{bootinfo_spinor.bin,FSBL.bin} "$layout/factory/"
    jq -e '
      if .support == ["k3"] and (.actions | length) == 10
        and .actions[6].stage.file == "ec-k3-pico-itx.bin"
        and .actions[7].oem.args == "ec:flash"
      then del(.actions[6,7])
      else error("Unexpected K3 recipe. Stop and inspect the original.")
      end
    ' "$ref/fastboot.yaml" > "$layout/fastboot.yaml"
    jq -se 'all(.. | strings; test("ec:flash|ec-k3-pico-itx") | not)' \
        "$layout/fastboot.yaml" "$layout/partition_nor.json"
    bytes=$(jq -e '.minimum_nor_bytes' "$ref/firmware-bundle.json")
    ./builder pack-firmware k3 --layout "$layout" --flash-bytes "$bytes" \
        --output out/k3/preview-only.tar.gz --dry-run
)
```

Expect `true`, just two `stage` lines for `factory/FSBL.bin` and `u-boot.itb`, and finally `Layout checked`. This uses the **minimum capacity in the archive**. It cannot detect the actual chip. Do not flash the example under `out/k3/layout-preview/`. If the original recipe differs, inspect it before making any changes.

</details>

Use `~/my-board/flash` or change the path to your layout directory. Set `bytes` to the total flash capacity in bytes from the device specification. If unsure, check the hardware before proceeding.

```bash
archive="out/${BOARD:?}/custom-fw.tar.gz"
./builder pack-firmware "$BOARD" --layout "$HOME/my-board/flash" \
    --flash-bytes "${bytes:?Set flash capacity in bytes}" \
    --output "$archive" --dry-run
```

When the layout directory already contains every file, omit `--workspace`. To use a build output directly with the reference file and partition names, add `--workspace "$FW_WORK" --replace edk2`. For custom paths, copy the file to the location specified by the recipe first.

**Distinguish temporary loads from flash writes.** Check each `stage` and controller action in `fastboot.yaml` against the partitions, offsets and filenames in `partition_nor.json`. `Layout checked` confirms files, layout structure and sizes. The builder also checks the intended use of components named by `--replace`. For custom paths, verify each payload against its target partition yourself.

Review the board identifiers in `support` in `fastboot.yaml`, the partition offsets and file sizes. After `Layout checked`, remove `--dry-run` and run the command again.

## Verify the archive

The builder reads back every file in the archive. For `--replace`, compare each `Verified` checksum with its `Built` value. **With `--layout` alone there are no `Verified` lines.** In either case, check the archive and file list in the same terminal.

```bash
(
    set -eu
    cd "$(dirname -- "${archive:?}")"
    sha256sum -c "$(basename -- "$archive").sha256"
    tar -tzf "$(basename -- "$archive")"
)
```

After `OK`, compare each new payload with this build. The example uses `edk2.itb` in a custom layout. Replace `./edk2.itb` with the exact path listed by `tar` and set `built` to the corresponding build output. For an unchanged file, compare it with the verified original instead.

```bash
(
    set -eo pipefail
    built="${FW_WORK:?}/build/edk2-spacemit/edk2.itb"
    tar -xOzf "${archive:?}" ./edk2.itb | cmp - "$built"
    echo 'Payload matches'
)
```

Expect `Payload matches`. If you did not use `FW_WORK`, set `built` to the path of your own file. Stop before flashing if any comparison fails.

| Message | Next step |
| --- | --- |
| `Changed reference` | Preserve your changes and extract a fresh reference. |
| `Wrong fastboot.yaml` | Check `BOARD` and `support` for a mix of K1 and K3 files. |
| `Overlap` or `exceeds partition` | Check the offset, file size and partition capacity. Correct the inputs and retry. |
| `SPL offset or size` | Check the BootInfo offset and limit. The K3 reference partition allows 524,288 bytes but BootInfo limits it to 475,136. K1 allows 262,144 and limits it to 221,184. Use `backup field` for inspection only. |
| `Choose another --output` | The existing output is intact. Set `archive` to another path and repeat the preview. |

## Before using hardware

The development package includes fresh internal checksums and a separate archive checksum. Follow [hardware testing and recovery](firmware_customization.md#test-and-recover-on-hardware) on a recoverable test board.

Before distribution, review licences, record actual sources and versions, and sign the final checksums. Update the hidden boot area, card partition table and loader when building production cards.
For online delivery by board, see [firmware updates](firmware_updates.md).
