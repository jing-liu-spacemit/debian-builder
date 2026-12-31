---
sidebar_position: 4
---

# Build a Debian image with a kernel from GitHub

Use [the builder supplied with this guide](development_environment.md#where-to-get-it) and a Linux release tag on GitHub to make a Debian 13 desktop image. The builder downloads the public v1.0 system archive, verifies the signed release files and installs your new kernel. **Keep the existing compatible firmware. You can skip the v1.0.1 source kits.**

If you already have packages, [add them to the image](integrate_image.md#replace-the-kernel). For kernel packages alone, select your board below and skip to [Build the kernel separately](#build-the-kernel-separately).

## Select the board

Open Bash in `debian-builder` on a Debian 13 x86-64 computer with internet access. For K1 set `BOARD=k1` on the first line. Keep this terminal open for the remaining steps. On `riscv64` omit `--cross`.

```bash
BOARD=k3
case "$BOARD" in
    k3) TAG=k3-br-v1.0.11 ;;
    k1) TAG=k1-bl-v2.2.11-release ;;
esac
```

## 1. Make the system archive

Allow about 80 GiB of disk space and 12 GiB of memory. On the first run, `--setup` installs tools with administrator privileges. On custom boards, [check hardware differences](./index.md#what-changed-on-your-board) first. This command uses the reference partition layout and flashing settings.

```bash
./builder image "${BOARD:?}" --bsp-tag "${TAG:?}" --release v1.0 \
    --cross --jobs 2 --keep-old-kernel --setup \
    --output "out/$BOARD/from-tag.tar.gz"
```

To preview the tag, commit and paths without downloading, replace `--setup` with `--dry-run`. A successful build prints `System image` and the output path. If it stops, [resume the failed build](#resume-a-failed-build).

## 2. Check the image and boot it

`--bsp-tag` selects the Linux sources in the board support package (BSP). `--release` selects the Debian desktop image. Their versions are independent.

| Board | Linux tag | Commit |
| --- | --- | --- |
| K3 Pico-ITX | [k3-br-v1.0.11 in linux-6.18](https://github.com/spacemit-com/linux-6.18/tree/k3-br-v1.0.11) | [`010bb57f2d13`](https://github.com/spacemit-com/linux-6.18/commit/010bb57f2d13304633364d4e99418d64ac502743) |
| K1 MUSE Pi Pro | [k1-bl-v2.2.11-release in linux-6.6](https://github.com/spacemit-com/linux-6.6/tree/k1-bl-v2.2.11-release) | [`31c449aeaad8`](https://github.com/spacemit-com/linux-6.6/commit/31c449aeaad8c7759bc983ca0e26946e5b6746dc) |

In the builder directory, run the following checks.

```bash
(
    set -eu
    cd "out/${BOARD:?}"
    sha256sum -c from-tag.tar.gz.sha256
    grep -E '^(source_tag|source_commit|version)=' from-tag.kernel/BUILD-INPUTS.txt
    grep '^default_kernel=' from-tag.integration.txt
)
```

Look for `OK`, check that `source_commit` starts with the value in the table and that the package version contains `+bsp1`. Record `default_kernel`, the kernel the image should boot by default.

Back up your data, then [flash](../image.md#flash) **`out/k3/from-tag.tar.gz`** or **`out/k1/from-tag.tar.gz`** to the system drive. Keep the existing firmware if it is compatible. After booting, run these commands on the board.

```bash
findmnt /
uname -r
dpkg-query -W -f='${Package} ${Version}\n' "linux-image-$(uname -r)"
```

Check that `/` is on the drive you just flashed, `uname -r` matches `default_kernel` and the package version matches the build record. If boot fails, select the previous kernel from the boot menu. `--keep-old-kernel` can only keep kernels that can coexist. Restore your system backup if the old kernel is unavailable.

## Build the kernel separately

Step 1 already saves the packages under `out/$BOARD/from-tag.kernel`. To build only the packages with the default tag configuration, [select the board](#select-the-board) and run the following in the builder directory with about 35 GiB free.

```bash
kernel_dir="out/kernel-${BOARD:?}-bsp"
./builder kernel "$BOARD" --bsp-tag "${TAG:?}" --cross --jobs 2 --setup \
    --output "$kernel_dir" && (
        set -eu
        cd "$kernel_dir"
        ./kernel-on-board "$BOARD" verify
        grep -E '^(version|source_tag|source_commit)=' BUILD-INPUTS.txt
    )
```

Match the tag and commit against the [table above](#2-check-the-image-and-boot-it).
Keep the complete directory for [image creation](integrate_image.md#replace-the-kernel).
To add a driver, follow the [virtual driver exercise](build_kernel.md) with `examples/vcan` and a separate output directory.

## Use your own Linux repository

**For settings or patches alone, keep using `--layer`.** If your driver changes are already on a Git branch, you can build that commit directly. [Select the board](#select-the-board) first.

<details>
<summary>I need a local repository starting at the same tag</summary>

```bash
case "${BOARD:?}" in
    k3) repo=https://github.com/spacemit-com/linux-6.18 ;;
    k1) repo=https://github.com/spacemit-com/linux-6.6 ;;
esac
git clone --depth 1 --branch "${TAG:?}" "$repo" "$HOME/linux-$BOARD" &&
    git -C "$HOME/linux-$BOARD" switch -c my-board
```

Edit and commit your driver in this repository, then return to the builder directory. Leave the `debian/` directory in the builder.

</details>

Set `src` to your local repository. The builder checks the original tag and confirms that your commit is based on it. It ignores uncommitted changes.

```bash
src="$HOME/linux-${BOARD:?}"
rev=$(git -C "$src" rev-parse --verify 'HEAD^{commit}') &&
    ./builder kernel "$BOARD" --bsp-tag "${TAG:?}" --from-git "$src" \
        --commit "$rev" --dry-run
```

Check that `Source` shows your commit. Replace `--dry-run` with `--cross --setup --jobs 2 --output "out/kernel-$BOARD-local"` to build. Use that directory for `--kernel-dir` when [building an image](integrate_image.md#replace-the-kernel). Leave changes already on your branch out of `--layer`.

**Before upgrading**, [compare the complete package versions](kernel_reference.md#add-your-own-kernel-patches). For a local commit, the `+git…` part precedes the product suffix. After switching commits, bumping `+acme1` to `+acme2` alone does not guarantee a higher version.

## Resume a failed build

Read the last error. Stay in the original builder directory and fix the problem before retrying.

- **Unknown `--bsp-tag` option.** Check `./builder image --help` and compare `git rev-parse HEAD` with the [matching builder](development_environment.md#where-to-get-it) commit.
- **Download failed before a run directory appeared.** Check connectivity, certificates, platform and tag. Repeat step 1. Keep the signature and commit checks enabled.
- **The error includes `./builder retry`.** Copy that entire command. Append `--dry-run` to preview the build options and cleanup. If you lost the command, run `./builder clean` to list the failed runs and [choose the run to retry](package_lists.md#if-a-build-fails).
- **The kernel is ready but the image failed.** Retrying the image reuses the kernel. If you retried just the kernel build, run this command once it finishes to make the image without recompiling.

```bash
./builder image "${BOARD:?}" --release v1.0 --kernel-dir "out/$BOARD/from-tag.kernel" \
    --keep-old-kernel --setup --output "out/$BOARD/from-tag.tar.gz"
```

## What to keep for the next update

- **Upstream sources.** Keep the original tag and its Git repository. In `BUILD-INPUTS.txt`, `source_tag_commit` is the commit the tag points to and `source_commit` is the commit actually built.
- **Your changes.** Keep [driver patches and kernel settings](kernel_reference.md) or [your board's device tree](board_adaptation.md#switch-to-your-hardware) in your product repository and pass them with `--layer`. Put packaging patches under `linux/k3/debian/` or `linux/k1/debian/` in the layer. You can leave the Linux repository free of packaging scripts.

- **A working release.** Keep the builder commit, `BUILD-INPUTS.txt` from the kernel directory, the system archive, manifests and checksums.

Before changing tags, open `packaging/patch-layer/bsp/linux/k3/source.json` in the next builder revision. For K1, replace `k3` with `k1` in the path. Check the repository, tag and commit, then review fixes already included upstream. For example, the K3 tag above already includes two network driver fixes. The builder checks and skips both patches. Keep maintaining board-specific changes and test boot, peripherals, upgrades and recovery.

If you also need to change boot firmware, select [the U-Boot or OpenSBI tag](firmware_from_tag.md) separately. The firmware and Linux tags differ on K3.
