---
sidebar_position: 1
---

# Get the builder

K3 and K1 use the same `debian-builder` repository on a Debian 13 host. If you already have the matching revision, return to your exercise.

## Where to get it

Get [debian-builder v1.0.1](https://github.com/jing-liu-spacemit/debian-builder/tree/v1.0.1) from GitHub. Open Bash on Debian 13 and install the prerequisites once.

```bash
sudo apt-get --error-on=any update
sudo apt-get install ca-certificates curl git gpgv python3
```

Clone the builder for this release and check its version. Skip the first line if you already have that revision.

```bash
git clone --branch v1.0.1 https://github.com/jing-liu-spacemit/debian-builder.git "$HOME/debian-builder"
cd "$HOME/debian-builder" && ./builder --version
```

Expect `Debian v1.0.1`. This is the builder version. The examples use `--release v1.0` to select the published desktop archive. The first command with `--setup` installs tools.

You can now [customize the system](./index.md#customize-the-system). Online builds fetch their inputs automatically. Read on for matching sources, offline builds or a different build architecture.

## Get the sources you need

**Skip this section for [kernel builds from GitHub tags](build_kernel.md), applications and root filesystem imports.** The table lists the v1.0.1 kits. Run one command in the builder directory. Firmware availability depends on your board and supplier.

| Task | Run the command, then open the guide |
| --- | --- |
| K3 kernel, drivers or device trees | `./builder sources kernel-k3` <br/> `~/debian-dev/kernel-k3/README.md` |
| K3 firmware or auxiliary cores | `./builder sources firmware-k3` <br/> `~/debian-dev/firmware-k3/README.md` |
| K1 firmware or auxiliary core | `./builder sources firmware-k1` <br/> `~/debian-dev/firmware-k1/README.md` |

**K3 kernel.** The first command caches the development archive. To read drivers, unpack the `.dsc` as described in the source kit.

**Already have a signed source kit?** Put the files in the directory shown above and add `--offline`. To verify the K3 kernel kit, run the following command.

```bash
./builder sources kernel-k3 --offline
```

Look for `Verified kernel-k3`. To verify a kit stored elsewhere, add `--output DIR` pointing at the directory containing `SHA256SUMS`. Repeat the same command after an interrupted download. If a signature is missing or a checksum fails, check the version and source before continuing.

### Matching K1 kernel sources for v1.0.1

For an online build the builder downloads and verifies the matching archive automatically. There is no `./builder sources kernel-k1` command. A build from a public GitHub tag uses the tag instead of this archive.

**For an offline build**, download `linux-spacemit_6.6.63.orig.tar.gz` on a connected computer using `orig_tarball.url` in `packaging/linux/k1/sources.json` or get the same file from your supplier. Copy it to `~/downloads/` on the build computer. Run these commands in the builder repository.

```bash
(
    set -eu
    src="$HOME/downloads/linux-spacemit_6.6.63.orig.tar.gz"
    cache="${PACKAGING_SOURCE_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/debian-packaging-sources}/orig"
    digest=$(python3 -c 'import json; print(json.load(open("packaging/linux/k1/sources.json"))["orig_tarball"]["sha256"])')
    echo "$digest  $src" | sha256sum -c -
    mkdir -p "$cache"
    cp -n -- "$src" "$cache/"
    echo "$digest  $cache/${src##*/}" | sha256sum -c -
)
```

After both checks report `OK`, [build from the matching sources](build_kernel.md#repeat-the-build-with-the-v101-sources). The default directory is `~/.cache/debian-packaging-sources/orig/`. If the second check fails, inspect the existing file in the cache. The copy command leaves it intact.

### Preparing to work offline

Install the required tools while connected. What `--offline` needs depends on the command.

| Command | Local files |
| --- | --- |
| `sources` | Keep `SHA256SUMS`, `SHA256SUMS.sig` and every file listed in the manifest together. Preserve the subdirectories. Only `kernel-k3` caches kernel sources after verification. |
| `kernel` | The kernel source and the packaging files below. Use a matching source archive, a cached public tag or `--from-git` with a local repository containing the tag and complete sources. |
| `image` | The [GNOME system archive, both manifests and both signatures](../image.md#verify-downloads) for one board and release, plus all applications and dependencies. For existing kernel packages use [`--kernel-dir`](integrate_image.md#replace-the-kernel). |
| `firmware` | [Firmware archive, both manifests and both signatures](../image.md#verify-downloads) for a single board and release. Provide the board’s verified source kit separately or use `--reference-only` to extract just the archive. |
| `build-firmware` | Matching local source or a public tag cached by a previous build. Install the component’s build dependencies beforehand. |

**To build an image offline**, run `./builder setup image` while connected. Keep the files for each board and release in a separate directory. For files in `~/downloads`, replace `--setup` in the image command with `--downloads "$HOME/downloads" --offline`. The builder includes the verification key and stores the source cache separately.

**Offline kernel builds** also need the Debian packaging and stubble sources. Online builds fetch and verify them automatically. To cache these two files in advance, run the following commands from the builder root. For K1, replace `k3` with `k1`.

```bash
python3 -B packaging/lib/kernel_packaging.py k3
python3 -B packaging/lib/kernel_packaging.py k3 --offline
```

The second command only checks the cache. If you move your sources to another machine, copy the `packaging/` directory from the source cache too. The cache root defaults to `~/.cache/debian-packaging-sources/`. Set `PACKAGING_SOURCE_CACHE` to use another location.

For kernel builds use `--offline` at each step, including preview and source preparation. If a command includes `--setup`, replace that option with `--offline`.

A preview neither fetches missing files nor verifies that the download cache is complete. `--offline` does not isolate installation scripts. Use a disconnected build environment if those scripts must have no network access.

## When you need a build environment

On x86-64, use `--cross` for kernel and firmware builds. To install the kernel tools ahead of time, run `./builder setup kernel-cross`. K1 U-Boot also needs [target libraries](firmware_customization.md#3-build-the-reference-version-once). Omit `--cross` on `riscv64`. Use a native build for kernel headers or `--full`.

### Using an x86 computer

Skip this section if you use `--cross` for the kernel or boot firmware. Use this emulated container to run `riscv64` programs on x86-64. Install `docker.io`, `docker-cli`, `qemu-user` and `qemu-user-binfmt` on the Debian 13 host first. The first command should print `riscv64`. For `exec format error`, check that `/proc/sys/fs/binfmt_misc/qemu-riscv64` is enabled and its `flags` include `F`.

```bash
sudo docker run --rm --platform linux/riscv64 debian:13-slim dpkg --print-architecture
```

```bash
sudo docker build --platform linux/riscv64 -t debian-builder-env -f packaging/Dockerfile packaging
mkdir -p ../debian-data build out
sudo docker run --rm -it --platform linux/riscv64 \
    --mount "type=bind,source=$PWD,target=/work" --workdir /work \
    --mount "type=bind,source=$(realpath ../debian-data),target=/data" \
    --env HOME=/data --env GIT_CONFIG_COUNT=1 \
    --env GIT_CONFIG_KEY_0=safe.directory --env GIT_CONFIG_VALUE_0=/work \
    debian-builder-env bash
```

**Save your files in the directories below before leaving the container.** With `--rm`, files elsewhere in the container disappear when you exit. Mount only trusted directories.

Host paths are relative to the builder directory.

- **Output, work directories and logs.** `/work/out/` and `/work/build/` in the container map to `out/` and `build/` in the current directory on the host.
- **Your driver configuration and patches.** `$HOME/my-kernel/` in the container maps to `../debian-data/my-kernel/` on the host.
- **Kernel and firmware sources.** `$HOME/debian-dev/` in the container maps to `../debian-data/debian-dev/` on the host.

You are root in the container. Emulated builds take longer. Use `--jobs 2` if memory is limited. To make a system image, run `exit` and work in the builder directory on the host.

### Using a cloud instance

In [SpacemiT Studio](https://www.spacemit.com/community/spacemit-studio), create a build image from `packaging/Dockerfile` at the same commit. Register a repository containing that commit. Request a `riscv64` instance and check `git rev-parse HEAD` in the code directory. If local `rsync` stalls during a manual `dpkg-buildpackage` run, first run `export PATH="$PWD/packaging/lib/rsync-fallback:$PATH"` from the builder root. `build-kernel.sh` already handles this. Export all artifacts and build records before the instance expires.

## Check the builder revision if needed

In the builder directory, run the two Git commands. They print the builder commit and the K3 and K1 kernel packaging tree identifiers, in that order. Save these values with your build for later use. The optional loop prints the two base package versions and requires `dpkg-dev`.

```bash
git rev-parse HEAD
git rev-parse HEAD:packaging/linux/k3 HEAD:packaging/linux/k1
for soc in k3 k1; do
    dpkg-parsechangelog -l"packaging/linux/$soc/debian/changelog" -S Version
done
```

These are the base packaging versions, `6.18.3-1+spacemit21+dev1` for K3 and `6.6.63-1+spacemit17` for K1. Builds from the public tags add `+bsp1` and any custom suffix. Read `BUILD-INPUTS.txt` in the output directory for the final version, commit and tag.
