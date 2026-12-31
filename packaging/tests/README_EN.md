[简体中文](README.md)

# Test the builder and repository scripts

Open the builder root on Debian 13. Run the Python tests first. Choose the other checks according to what you changed. Run each command separately and check the exit status.

**Use an ordinary account.** Only the root filesystem test needs administrator privileges. Run it in a disposable environment. The automated tests below use temporary directories and run offline. When you supply a kernel tree, the tests copy the files they need before making changes. Real builds and image checks at the end require the relevant sources or network access.

```bash
python3 -B -m unittest discover -s packaging/tests
packaging/tests/run-build-package-test.sh
sudo packaging/tests/run-rootfs-delta-test.sh
packaging/tests/run-rsync-fallback-test.sh
packaging/tests/run-new-board-layer-test.sh
```

## Choose your tests

- `test_kernel_packaging.py` restores both board layouts from local archives and checks missing files, bad digests and unsafe archive paths.

- `test_builder.py` checks command help, preflight checks before installing dependencies, manifests, digests, output protection, example packages and kernel and firmware inputs. Install Python 3, `dpkg-deb`, `gpgv` and standard shell tools.

- `test_bsp.py` and `test_firmware_bsp.py` use local repositories to check tag objects, commits, patch application and offline caches. They test kernel reuse when retrying an image and replacing both U-Boot partitions. No network or hardware is required.
- `test_workflows.py` checks list merging, package origin, refresh settings, duplicates, kernel packages, boot menu entries, cleanup, retry and existing output after failure. It uses `apt-config` and `dpkg-deb` and simulates board installation.
- `test_rootfs.py` uses small tar and gzip archives to check directory layout, board and kernel compatibility, boot files, K1 auxiliary firmware and input digests on retry. Run it offline as an ordinary user.
- `test_archive.py` records calls to a stand-in for `aptly`. It checks that help and invalid arguments leave the repository alone. It also checks the add and publish arguments, including the upstream date.
- `run-build-package-test.sh` checks source preparation, patch layers, control generation and source selection. Install Git, Python 3, `dpkg-dev`, `make`, `patch`, `tar` and `gzip`.
- `test_firmware_pack.py` uses small fixtures to check component selection, versions, cross-build options, K1 prerequisites, offline packing, file replacement, digests, board identity and partition limits.
- `run-rootfs-delta-test.sh` checks `rootfs_delta.py` with a temporary ext4 image. It requires root and e2fsprogs 1.47 or newer.
- `run-rsync-fallback-test.sh` needs working local `rsync` to compare with the fallback. Avoid SpacemiT Studio instances where local copies stall.
- `run-new-board-layer-test.sh` checks example layers, device trees and model mappings. It needs the relevant kernel sources, Python 3, `tar`, `patch`, `gcc` or `cpp`, `device-tree-compiler`, `diff`, `grep` and `sed`.

## What the packaging test checks

The test builds two temporary Git repositories, one for upstream source and one for packaging. It runs `--prepare-only` and checks that the original archive excludes the upstream `debian/` directory. The prepared tree should contain the supplied rules instead. It checks the three recorded inputs, source and packaging patches, configuration changes, generated control files and rejection of incomplete inputs.

The test also checks local clones, a cached `file://` remote and a verified `orig_tarball`. A bad digest must stop `--source tarball`. Automatic selection can fall back to Git.

## What the filesystem and copy tests check

The filesystem test exports a 64 MiB ext4 image, changes files and directories, writes the changes back and exports it again. It checks file contents and metadata, including permissions, owners, symbolic and hard links, special files and extended attributes. It also checks that temporary changes under `/tmp` and `/dev` stay out of the image, then runs `e2fsck -fn` and inspects the result with `debugfs`.

The copy test compares the fallback with real `rsync` under umasks `022` and `077`. It covers header selection, directories, links, permissions, owners, timestamps, exit codes and forwarding unrecognized commands to the real program.

## Prepare the board tests

The test looks for `linux-spacemit_6.18.3.orig.tar.xz` and `linux-spacemit_6.6.63.orig.tar.gz` in the `orig/` directory of `PACKAGING_SOURCE_CACHE`. By default the cache is `debian-packaging-sources` under `$XDG_CACHE_HOME` or `$HOME/.cache`. Only the device tree inputs, required headers and the relevant reference configuration are needed from the archives.

Alternatively, pass `--k3-source-tree` or `--k1-source-tree` followed by a clean source directory from [the preparation step](../../docs/en/development/kernel_reference.md#build-the-kernel-by-hand). Use trees without the example patches applied. If neither board has any source, the test exits with status 2. If only one is available, it reports a skip for the other.

- **K3** checks that the generated example matches the supplied layer and that the previously disabled `asix` driver is selected as a module. After a real build, [check the module in the package](../../docs/en/development/board_adaptation.md#k3-example).
- **Derived K3 boards** cover nested includes, a patch that applies without fuzz, compilation with the expected device tree flags, the first `compatible`, the `machdb.txt` digest and elimination of duplicate include files.
- **K1** checks that the layer keeps `spacemit,k1-x`, omits `--firmware-model` and replaces the selected device tree.
- **Invalid inputs** cover duplicate identities, missing or invalid includes, unsuitable links and unsafe output locations.

Check the summary for failures and skips. To verify both platforms supply both source trees. The tests do not sign a product or flash a board.

## Cross-build a real kernel

When changing kernel rules or cross-build dependencies, also start from a clean Debian 13 `amd64` environment. Use Bash as an ordinary user. Installing tools and fetching sources for the first time requires network access. Build one board at a time. For K1 change the first line to `BOARD=k1 TAG=k1-bl-v2.2.11-release`.

```bash
BOARD=k3 TAG=k3-br-v1.0.11
(
    set -eu
    out="out/test-$BOARD-vcan1"
    ./builder kernel "$BOARD" --bsp-tag "$TAG" --cross --layer examples/vcan --setup --jobs 2 --output "$out"
    cd "$out"
    sha256sum -c SHA256SUMS
    grep -x 'kernel_build=cross' BUILD-INPUTS.txt
    grep -x "source_tag=$TAG" BUILD-INPUTS.txt
    ./kernel-on-board "$BOARD" verify --module vcan
)
```

Expect four boot packages on K3 and two on K1. Check the version and the path to `vcan.ko`. To retest with tools already installed, replace `--setup` with `--no-deps` and choose a new empty output directory. Missing dependencies should stop the build before compilation.

To exercise retry, make a patch fail in a disposable copy of the layer. Fix the patch, add `--dry-run` to the printed `./builder retry` command and confirm `--cross` and the work directory. Retry and check that the first log is still there.

## Test a real image

Acme is a fictional manufacturer named after the English word *acme*, meaning “peak.” The example package `acme-release` supplies `acme-info` to show your product name and version.

Follow [Make your first image](../../docs/en/development/integrate_image.md), then [reuse the settings](../../docs/en/development/integrate_image.md#reuse-the-settings-for-the-next-image) to build images with application versions 1.1 and 1.2. Compare checksums and package lists. Boot the new image, run `acme-info` and restore the original system.

After a kernel change, also check the boot menu, running kernel, selected device tree and peripherals. Record the platform, hardware revision, base archive, builder commit, changes and actual test coverage.

To test [root filesystem imports](../../docs/en/system_integration/import_rootfs.md), prepare archives with and without a board kernel. Check the preview with a wrong board and a missing kernel. Build with a matching kernel. Boot the image and check your account, file permissions, kernel, both mounts and the input digest. On K1 check `esos.elf` in the initramfs too.
