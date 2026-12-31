---
sidebar_position: 9
---

# Build U-Boot or OpenSBI from GitHub

If you only need a [system image](maintain_sources.md), you can skip this page. Build a boot component from a public tag on your computer, replace it in a v1.0 reference package and [add a message to the boot log](#include-your-own-changes-in-the-archive). **The exercise creates files without flashing a board.**

U-Boot provides the temporary flashing loader and the Secondary Program Loader (SPL). OpenSBI (Open Source Supervisor Binary Interface) sets up the next stage. For EFI Development Kit II (EDK2) or auxiliary-core firmware, use the [matching source kit](firmware_customization.md#2-check-out-the-matching-sources).

| Platform | Tag for [U-Boot](https://github.com/spacemit-com/uboot-2022.10) and [OpenSBI](https://github.com/spacemit-com/opensbi) |
| --- | --- |
| K3 Pico-ITX | `k3-br-v1.0.10`. Select the Linux tag `k3-br-v1.0.11` separately |
| K1 MUSE Pi Pro | `k1-bl-v2.2.11-release` |

Open the [builder directory](development_environment.md) on Debian 13 x86-64. This example builds OpenSBI for K3. For K1, change the first two lines to `BOARD=k1` and `FW_TAG=k1-bl-v2.2.11-release`. To build U-Boot, set `FW_COMPONENT=u-boot` on the third line. For K1 U-Boot, first complete the [multiarch setup in step 3](firmware_customization.md#3-build-the-reference-version-once). Omit `--cross` for a native `riscv64` build.

## 1. Extract the reference archive

**Verify and extract the reference archive.** Use `--setup` to install the tools on the first run. Use a separate `FW_WORK` for this v1.0 exercise. If you already have the archive, follow [extract an archive offline](firmware_customization.md#extract-an-archive-offline).

**Already extracted this reference?** Keep `BOARD`, `FW_TAG` and `FW_WORK`, and skip the next block. To build another component, change only `FW_COMPONENT`, for example to `FW_COMPONENT=u-boot`. Use a separate directory for each reference archive.

```bash
BOARD=k3
FW_TAG=k3-br-v1.0.10
FW_COMPONENT=opensbi
FW_WORK="$PWD/out/bsp-firmware-$BOARD"
./builder firmware "$BOARD" --release v1.0 --reference-only --setup --output "$FW_WORK"
```

## 2. Build one component

Preview the repository, tag, commit, patch and numeric version before building. `Would fetch` means the tag is missing locally. The preview checked local settings only. The build will download the tag and verify the actual commit.

**Offline build.** Install dependencies first. Add `--offline` to the preview and replace `--setup` with `--offline` in the build. Use a cached tag or add `--from-git "$HOME/src/opensbi"` to both `build-firmware` commands. Point it to a complete local checkout with the original tag. For U-Boot, use its repository.

```bash
./builder build-firmware "${BOARD:?}" --workspace "${FW_WORK:?}" \
    --component "${FW_COMPONENT:?}" --bsp-tag "${FW_TAG:?}" --cross --dry-run
```

```bash
./builder build-firmware "${BOARD:?}" --workspace "${FW_WORK:?}" \
    --component "${FW_COMPONENT:?}" --bsp-tag "${FW_TAG:?}" --cross --setup --jobs 2
```

## 3. Package your changes

After `Built opensbi` or both `Built spl` and `Built loader`, preview the replacement files.

```bash
archive="out/${BOARD:?}/bsp-${FW_COMPONENT:?}.tar.gz"
./builder pack-firmware "$BOARD" --workspace "${FW_WORK:?}" \
    --replace "$FW_COMPONENT" --output "$archive" --dry-run
```

Check the `Replace` lines, partition capacity and board model. After `Layout checked`, repeat without `--dry-run` and [verify the development archive](firmware_packaging.md#verify-the-archive). **The `ec:flash` action in the K3 reference recipe can still update the embedded controller (EC).** These commands only prepare local files. Check your flashing instructions and [recovery procedure](firmware_customization.md#test-and-recover-on-hardware) before using the archive.

**Need both results in one archive?** Each invocation starts again from `reference/`. With only `--replace u-boot`, you get the original OpenSBI. If you built both in the same workspace, use the following command.

```bash
archive="out/${BOARD:?}/opensbi-and-uboot.tar.gz"
./builder pack-firmware "$BOARD" --workspace "${FW_WORK:?}" \
    --replace opensbi --replace u-boot --output "$archive" --dry-run
```

Check that the preview replaces `fw_dynamic.itb`, `factory/FSBL.bin` and `u-boot.itb`. Remove `--dry-run` to produce the archive. The boot record (`BootInfo`), `env.bin` and `edk2.itb` stay at their reference versions. To change the boot record or environment, [prepare a custom layout](firmware_packaging.md#use-your-own-layout-and-recipe).

**Why did the checksum of `FSBL.bin` change after rebuilding U-Boot for K3?** In the public tag `k3-br-v1.0.10`, the header tool `tools/build_binary_file.py` generates temporary development keys when no external keys are supplied. Checksums can therefore differ between builds. Compare the three checksums from **the same build**. In `$FW_WORK/build/u-boot/BUILD-INPUTS.json`, find `FSBL.bin` under `outputs`. Its checksum must match both `Built spl` during compilation and `Verified factory/FSBL.bin` after packaging. If the checksums differ, do not flash the archive. Never use temporary development keys for production signing.

<details>
<summary>Where are the source revisions, patches and packaging?</summary>

For OpenSBI on K3, `packaging/patch-layer/bsp/opensbi/k3/source.json` pins the original repository, tag and commit. The adjacent `source.patch` carries the matching code changes. The packaging lives in `packaging/opensbi/k3/debian/`. For U-Boot, replace `opensbi` with `u-boot` in those paths. Commit patch or packaging changes in your builder repository before building. Keep `$FW_WORK/build/$FW_COMPONENT/BUILD-INPUTS.json`.

To use a local repository, add `--from-git DIR` and keep `--bsp-tag` and the original tag. This still selects the tag. To include your own changes in a flash archive, update the patch as shown below.

</details>

## Include your own changes in the archive

Suppose you want to distinguish two K3 prototypes at startup. Add a marker to the OpenSBI log, check that it reached `fw_dynamic.itb` on the build computer, then place that file in the development archive.

**Why did another build ignore my local commit?** `--bsp-tag` always selects the pinned tag, including when paired with `--from-git`. The builder applies one `source.patch` on that tag and adds packaging separately. The example keeps the existing fixes and adds your change to the same patch. For a build without a flash archive, [try a local commit](#try-one-commit-from-a-local-repository).

### Start with a fresh working copy

Create a branch in the builder for your board, for example `git switch -c box-a-firmware`. Stay in the same Bash session. Install Git and `jq` and configure your Git author name and email. These commands create a source checkout, verify the tag and commit the existing patch.

**For this exercise offline**, prepare a local OpenSBI repository with the original tag and all its objects. Replace the `repo=` line below with `repo="$HOME/src/opensbi"`, adjusting the path to your checkout.

```bash
src="$HOME/opensbi-box-a"
layer=packaging/patch-layer/bsp/opensbi/k3
(
    set -eu
    pin="$layer/source.json"
    tag=$(jq -er .tag "$pin")
    test ! -e "$src"
    repo=$(jq -er .repository "$pin")
    git clone --depth 1 --branch "$tag" --single-branch --no-local -- "$repo" "$src"

    test "$(git -C "$src" rev-parse "refs/tags/$tag")" = "$(jq -er .tag_object "$pin")"
    test "$(git -C "$src" rev-parse HEAD)" = "$(jq -er .commit "$pin")"
    git -C "$src" switch -c box-a
    git -C "$src" apply --index "$PWD/$layer/source.patch"
    git -C "$src" commit -m "Apply the matching Debian changes"
)
```

### Change one line in the source repository

This changes `Platform Name` to `Box A Platform Name` in the startup log. When working on your own board, commit only the source changes you have reviewed.

```bash
(
    set -eu
    cd "${src:?}"
    test -z "$(git status --porcelain)"
    grep -F 'Platform Name' lib/sbi/sbi_init.c
    sed -i 's/Platform Name/Box A Platform Name/' lib/sbi/sbi_init.c
    git diff -- lib/sbi/sbi_init.c
    git commit -m "Identify the Box A test build in the boot log" -- lib/sbi/sbi_init.c
)
```

### Update the patch in the builder

Generate the full diff against the **original tag**, retaining the credits and license in the patch header. Check the diff for `lib/sbi/sbi_init.c` and the original fixes, including boot identity reporting. Stop and review your source commits if you see private keys, generated binaries or `debian/`.

```bash
(
    set -eu
    test -z "$(git status --porcelain -- "${layer:?}")"
    test -z "$(git -C "${src:?}" status --porcelain)"
    base=$(jq -er .commit "$layer/source.json")
    file="$layer/source.patch"
    git -C "$src" diff --exit-code --stat "$base" HEAD -- debian platform/generic/spacemit/key
    git -C "$src" diff --stat "$base" HEAD
    tmp=$(mktemp)
    trap 'rm -f -- "$tmp"' EXIT
    sed '/^diff --git /,$d' "$file" > "$tmp"
    git -C "$src" diff --no-ext-diff --no-textconv --binary \
        --src-prefix=a/ --dst-prefix=b/ "$base" HEAD >> "$tmp"
    grep -q '^diff --git ' "$tmp"
    cp -- "$tmp" "$file"
    git diff -- "$file"
)
```

Commit this patch only after review. Keep the source commits in their own repository for future upstream submissions or rebases.

```bash
git commit -m "Include Box A changes on the K3 OpenSBI tag" -- "${layer:?}/source.patch"
```

### Rebuild in a separate directory

Use the same v1.0 archive in a new directory to keep the result from step 2 for comparison. Offline, adjust the first `firmware` command as in [offline extraction](firmware_customization.md#extract-an-archive-offline) and replace `--setup` with `--offline` in the second command, `build-firmware`.

```bash
FW_WORK="$PWD/out/box-a-k3"
./builder firmware k3 --reference-only --release v1.0 --setup --output "$FW_WORK" &&
./builder build-firmware k3 --workspace "$FW_WORK" --component opensbi \
    --from-git "${src:?}" --bsp-tag k3-br-v1.0.10 --cross --setup --jobs 2
```

Check for the marker in the built file. The command then prints the original tag, commit and Git tree ID of your patch directory. If the marker is missing, check whether you committed the updated `source.patch`.

```bash
(
    set -eu
    cd "${FW_WORK:?}/build/opensbi"
    grep -aFq 'Box A Platform Name' build/platform/generic/firmware/fw_dynamic.itb
    jq -er '.source_tag, .source_commit, .patch_tree' BUILD-INPUTS.json
)
```

After you see all three lines, preview packaging. Confirm that the replacement is `fw_dynamic.itb`, then remove `--dry-run` and [compare the files](firmware_packaging.md#verify-the-archive). This exercise does not change device identity or validate the hardware settings of a new board.

```bash
archive=out/k3/box-a.tar.gz
./builder pack-firmware k3 --workspace "${FW_WORK:?}" --replace opensbi \
    --output "$archive" --dry-run
```

## Try one commit from a local repository

**Use this section for a standalone trial.** Skip it when following the source kit instructions to adapt a board or assemble a flash archive. This example builds K3 OpenSBI on a Debian 13 `amd64` computer. Set `src` to a local repository you trust. Prepare the reference firmware in a new directory, then check the selected commit and versions.

Choose a branch for the board that includes the boot identity and version interfaces. The preview checks the commit, board configuration path and packaging versions. A generic upstream branch may pass this preview but fail the version checks during the build.

```bash
src="$HOME/src/opensbi"
trial="$HOME/trial-k3"
rev=$(git -C "$src" rev-parse --verify HEAD) &&
    ./builder firmware k3 --release v1.0 --reference-only --setup --output "$trial" &&
    ./builder build-firmware k3 --workspace "$trial" --component opensbi \
        --from-git "$src" --commit "$rev" --cross --dry-run
```

To build, rerun just the last `./builder build-firmware` command with `--setup` in place of `--dry-run`. Omit `--cross` on a `riscv64` computer. Skip `./builder firmware` if you already have a reference workspace. For U-Boot, change both the repository and the selection to `--component u-boot`. When offline, use a local reference archive and replace `--dry-run` with `--offline` for the trial build.

The builder uses the specified full commit, skips the top-level `debian/` and adds its own rules to a temporary copy. It leaves uncommitted changes untouched and excludes them from the build. See `$trial/local-build/opensbi/BUILD-INPUTS.json` for the inputs and outputs. Trial builds leave `build/` intact. `pack-firmware` never picks files from `local-build/`.
