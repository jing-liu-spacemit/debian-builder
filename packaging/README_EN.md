[简体中文](README.md)

# Packaging reference

To run the builder, [choose a task](../README.md). This page explains where to make changes, how package versions work and how to read a build record. Paths are relative to `packaging/`.

| Change | Files | Purpose |
| --- | --- | --- |
| Kernel baseline | [K3](linux/k3/README_EN.md) · [K1](linux/k1/README_EN.md) | Each platform selects sources in `sources.json` and keeps local changes in `debian.patch` and `debian/` |
| Public tags | `patch-layer/bsp/` · [K3](patch-layer/bsp/linux/k3/source.json) · [K1](patch-layer/bsp/linux/k1/source.json) | Tags, exact commits and patches to apply or omit for each repository |
| Product settings and drivers | [Example](../examples/vcan/layer.json) · [Patch layers](#patch-layers) | Use `--layer` to carry your changes across releases |
| Board name and peripherals | [K3 example](patch-layer/example-k3-board/README_EN.md) · [K1 example](patch-layer/example-k1-board/README_EN.md) | `new-board-layer.py` generates patches from these inputs |
| Boot firmware package versions or dependencies | `{edk2-spacemit,u-boot,opensbi}/<platform>/debian/` and `esos/k3/debian/` | Packaging rules live here. Component sources live in the [firmware workspace](../docs/en/development/firmware_customization.md) |

`build-kernel.sh` builds and collects the kernel packages. `build-package.sh` assembles the source tree, packaging rules and patches. To inspect the steps separately, [build the kernel by hand](../docs/en/development/kernel_reference.md#build-the-kernel-by-hand). `integrate-image.sh` installs the selected software and kernel into a system archive. After changing a tool, run the [tests](tests/README_EN.md).

## Prepare the kernel packaging files

On the first `./builder kernel` run, the builder downloads the Debian packaging and Ubuntu stubble sources listed in [upstream.json](linux/upstream.json) and checks their digests. K3 uses Debian packaging from `6.18.3-1` and K1 from `6.6.15-2`. Each board's `sources.json` still selects the kernel version to build.

**For offline builds**, cache the packaging files as well as the kernel source. Run these commands from the builder root while connected. Replace `k3` with `k1` for K1.

```bash
python3 -B packaging/lib/kernel_packaging.py k3
python3 -B packaging/lib/kernel_packaging.py k3 --offline
```

The first command fetches only the packaging inputs. The second verifies them without network access. If you move the sources to another computer, copy the `packaging/` directory from the source cache too. It defaults to `~/.cache/debian-packaging-sources/packaging/` or `$PACKAGING_SOURCE_CACHE/packaging/` if set. If a digest differs, move the affected file aside and run the first command again while connected.

**To inspect the complete rules**, add `--prepare-only` to your `./builder kernel` command and open `debian/` under the source directory shown. The builder applies the board's `debian.patch`, copies the local files, restores the Debian history after the local entries in `debian/changelog`, then assembles stubble. Your layer applies last. Compare `kernel_packaging_manifest_sha256` in the build record with `sha256sum packaging/linux/upstream.json`.

## sources.json fields

See [sources.example.json](sources.example.json) for the structure. For working values open [K3](linux/k3/sources.json) or [K1](linux/k1/sources.json).

For archive-only builds omit both `repository` and `branch` and supply a matching `orig_tarball`.

| Field | Meaning |
|---|---|
| `source` | Debian source package name. Use lowercase letters, digits and `+ . -`. |
| `upstream_version` | Upstream version, such as `6.18.3`. No hyphens. |
| `debian_revision` | The part after the last hyphen in the package version. |
| `repository` | Repository address or a readable local clone. |
| `branch` | Branch to fetch if the required commit is missing locally. |
| `commit` | Full 40- or 64-digit hexadecimal commit identifier. Short hashes and branch names are rejected. |

For the K3 development package `6.18.3-1+spacemit21+dev1`, set `upstream_version` to `6.18.3` and `debian_revision` to `1+spacemit21+dev1`.

The following fields control how the builder obtains the source.

**`orig_tarball`** supplies `url` (also accepts local paths or `file://`), `sha256` and the matching `commit`. Allow about 230 MiB for K3 and 315 MiB for K1 under `orig/` in the source cache. Automatic mode prefers a matching archive. K3 is archive-only. If retrieval fails, check the signed `kernel-k3` kit and the cache. K1 can use its configured repository when the archive is unavailable or the commits differ. Use `--source tarball` to require an archive. `--source git` requires both a repository and a branch.

`new-board-layer.py` reads device trees from the same archive by default. Use `--source-tree` for a prepared kernel tree or `--bsp-tag` for a public tag.

**`additional_sources`** lists other original archives. Each entry describes one repository. You can leave the list empty for configuration or device tree changes.

| Required field | Meaning |
|---|---|
| `name` | Short name for the archive. Use lowercase letters, digits and `+ -`. |
| `prefix` | Relative directory in the unpacked tree, for example `edk2-platforms`. |
| `repository` | Repository address or local clone. |
| `branch` | Branch name. |
| `commit` | Full commit identifier. |

Debian source format `3.0 (quilt)` uses these names.

```
<source>_<upstream_version>.orig.tar.gz
<source>_<upstream_version>.orig-<name>.tar.gz
```

The main archive expands into `<source>-<upstream_version>/`. Additional archives go under their own `prefix`. For `repository`, a local directory is read directly. Remote repositories, including `file://` addresses, are cached as bare clones under `$XDG_CACHE_HOME/debian-packaging-sources` or `~/.cache/debian-packaging-sources`. Set `PACKAGING_SOURCE_CACHE` to relocate the cache. If a commit is missing, the builder requests that commit first and retries interrupted transfers. If necessary it fetches the branch history. It leaves your working tree untouched.

`--offline` uses a verified local archive, a cached tag or a local repository. Install dependencies first. To check a downloaded source kit, see [Get the sources you need](../docs/en/development/development_environment.md#get-the-sources-you-need).

## Patch layers

Keep your changes in their own directory. After a base update you can reapply and review the same small set of changes.

```text
<layer>/
├── layer.json
└── <component>/<board>/
    ├── *.patch          # Source changes
    ├── kernel.config    # Optional, can be used by itself
    └── debian/*.patch   # Packaging changes
```

| Field in `layer.json` | Meaning |
|---|---|
| `name` | Layer name for the changelog. |
| `version_suffix` | Start with `+` or `~`. Then use letters, digits and `+ . ~`. For example, `+acme1` (Acme is a fictional manufacturer). The `--suffix` option in `new-board-layer.py` allows only `+` followed by letters, digits and dots. |
| `components` | Allowed components. The builder checks this list. |
| `boards` | Allowed boards. The builder checks this list too. |
| `maintainer` | Changelog identity in `Name <email>` form. |
| `description` | Optional note. |

The builder applies a layer in this order.

1. Apply `<component>/<board>/debian/*.patch` in filename order to the packaging directory before generating `debian/control`. Patches must apply exactly. The script manages `changelog`.
2. Copy source patches from `<component>/<board>/*.patch` to `debian/patches/` and append them to `series`. Duplicate names stop the build. During the build `dpkg-source` applies the patches.
3. Append `linux/<board>/kernel.config` if present. Use one entry per line, for example `CONFIG_CAN_VCAN=m` or `# CONFIG_CAN_VCAN is not set`. Check `kernel_config_sha256` in `BUILD-INPUTS.txt` and verify the final result. Other configuration options can affect the result.
4. Add the new changelog entry with the version suffix and patch counts. For example, `6.18.3-1+spacemit21+dev1` becomes `6.18.3-1+spacemit21+dev1+acme1`.

For your own device tree, generate a layer with `new-board-layer.py`. See [K3](patch-layer/example-k3-board/README_EN.md) and [K1](patch-layer/example-k1-board/README_EN.md).

## Reproduce a build

For `build-package.sh` and `./builder kernel`, open `BUILD-INPUTS.txt` in the build directory and check three values.

1. `source_commit` is the exact commit used for this build. For tag builds check `source_tag`, `source_tag_commit` and `already_upstream` when present. Extra source commits are listed separately.
2. `builder_commit` is the builder revision. Check it with `git rev-parse HEAD`.
3. `packaging_tree` is the Git tree for the packaging subdirectory. Check it with `git rev-parse <builder_commit>:packaging/<component>/<board>`.

For K3, run these commands at the builder root.

```bash
git rev-parse HEAD
git rev-parse HEAD:packaging/linux/k3
```

Keep the command, patches and configuration alongside the record. If packaging or patch files have uncommitted edits, the Git tree recorded for `HEAD` cannot reproduce those edits. Commit the changes before making a release build.

## Check K1 boot firmware

The builder takes version numbers from the reference firmware. To set versions yourself or compile by hand, see [Build the reference version once](../docs/en/development/firmware_customization.md#3-build-the-reference-version-once). Paths below start in the **component source copy with the packaging rules in place**.

Both components use `CROSS_COMPILE` to select a tool prefix in `debian/rules`. The default prefix is `riscv64-linux-gnu-`. Versions range from 1 to 2147483647. Invoking the rules directly without setting a version gives you 1. Check the reference version before choosing a value.

- **U-Boot** uses `K1_SPL_VERSION` to set `K1_SPL_RELEASE_VERSION` for the Secondary Program Loader (SPL). `K1_SPL_BUILD_ID` contains `spl:` followed by the first 12 characters of the commit. Check the commit, configuration and four file digests in `firmware-build-receipt.json`. `FSBL.bin` must contain the SPL you just built and fit within 256 KiB (kibibytes, 1,024 bytes each). Packaging also checks the uncompressed program in `u-boot.itb`, the layout in `bootinfo_spinor.bin` and the checksum in `env.bin`.
- **OpenSBI** uses `K1_OPENSBI_VERSION` to set `PLATFORM_SPACEMIT_K1X_RELEASE_VERSION`. `OPENSBI_VERSION_GIT` carries the full commit ID. Check the `generic` platform, `k1_defconfig`, commit, version and digest in `build/firmware-receipt.json`. `fw_dynamic.itb` must contain the uncompressed `fw_dynamic.bin` and fit within 192 KiB in total.

Commit any changes to tracked files before building from Git. For a source archive, set `K1_PACKAGE_SOURCE_COMMIT` to the full commit ID. Generating a temporary `debian/changelog` also requires `SOURCE_DATE_EPOCH`. An existing changelog is preserved.

Run this test from the component source copy to check the script that generates the build record. It uses small test files and needs neither a full firmware build nor a board. Check signatures and test startup on your board separately.

```bash
python3 -B debian/firmware/test-build-receipt.py -v
```

## Call the packaging script directly

In a prepared environment, `packaging/build-package.sh linux k3 --prepare-only` prepares a separate source tree. Each run creates a directory under `build/packaging/` by default. Use `--output` to set its parent and `--layer` to supply patches. Omitting `--prepare-only` starts a build. Check dependencies and disk space first. This lower-level script leaves its work directory after a failure. Run the original command again when ready.

- Use `3.0 (quilt)` in `debian/source/format`.
- The version formed from `upstream_version` and `debian_revision` must match the first entry in `debian/changelog`.
- The assembled tree must contain `debian/changelog`, `debian/rules` and `debian/source/format`.
- When `debian/control` is missing, the script runs `debian/ci-prepare-control` or the `debian/control-real` target of `debian/rules`. It records the generator in `BUILD-INPUTS.txt`.
- The unpacked or exported tree has no `.git` directory. Read the version from `debian/changelog`.
