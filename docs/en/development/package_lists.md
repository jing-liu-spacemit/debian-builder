---
sidebar_position: 6
---

# Manage package lists and retry failed builds

Suppose both boards ship with your app, but only one needs an extra tool. Put the app in `common.list` and the tool in `k3.list` or `k1.list`. When you update a version, the lists show which products change. For one package, [`--deb`](integrate_image.md#preinstall-your-application-in-the-image) also works.

**Lists install packages and request versions.** Removing a line drops that request. It leaves software in the base image installed. The builder also refuses to remove other packages to satisfy a new dependency. To omit the desktop or keep only a few services, [choose your own base system](../system_integration/build_debian_image.md) and import it.

Build already failed? [Keep the logs, clean up and retry](#if-a-build-fails).

## 1. Preview a list without building an image

Open Bash in the [builder directory](development_environment.md) on Debian 13. Preview the app from our fictional manufacturer Acme without downloading an image.

Run this block once. Set `BOARD=k1` for K1 or `RELEASE=v1.0.1` to use the v1.0.1 archive. If `out/list-demo` already exists, run only the first two lines to select a board and release, then preview your existing list.

```bash
BOARD=k3
RELEASE=v1.0
(
    set -eu
    mkdir -p out
    mkdir out/list-demo
    ./builder example --output out/list-demo/packages
    cd out/list-demo
    printf '%s\n' '# All boards' 'packages/acme-release_1.1_all.deb' > common.list
)
```

Preview the list in the same terminal. In a new terminal, set `BOARD` and `RELEASE` again.

```bash
./builder image "${BOARD:?}" --release "${RELEASE:?}" \
    --package-list out/list-demo/common.list --output "out/$BOARD/product.tar.gz" --dry-run
```

Look for `acme-release=1.1` and `common.list:2`. That package came from line two. `--dry-run` checks local files, architecture, duplicates and output paths without installing or downloading anything. Dependencies and repository versions are checked during the build.

Change `1.1` to `1.2` on line two and preview again. **Choose one version per package.** If you keep both lines, the builder shows both locations.

## 2. Choose what to install

### Build the first system archive

The `common.list` you just created is enough to make an image. Stay in the same terminal in the builder directory. Allow about 40 GiB (gibibytes) of free space. Use `--setup` on the first run to install the tools. To preview a board-specific selection first, skip to the next subsection.

```bash
./builder image "${BOARD:?}" --release "${RELEASE:?}" \
    --package-list out/list-demo/common.list \
    --output "out/$BOARD/product.tar.gz" --setup
```

When you see `System image:`, [check the result](#3-check-the-result-and-keep-it-for-the-next-release). Skip the next two examples if this is the only image you need.

### Optional — add a tool for one board

**Install from a repository.** Suppose only this board needs the `hello` program. The supplied `hello.list` contains just the word `hello`. Pass `--package-list` once for each list.

```bash
./builder image "${BOARD:?}" --release "${RELEASE:?}" \
    --package-list out/list-demo/common.list \
    --package-list examples/acme-release/package-lists/hello.list \
    --use-apt --output "out/$BOARD/product-online.tar.gz" --dry-run
```

Check that both `acme-release` and `hello` appear. To install them, run `./builder setup image` once, remove `--dry-run` and run the command again. The build needs access to the repositories configured in the image.

**Install from a local file.** If you have a board-specific `.deb`, put it in `out/list-demo/packages/`. Add its real path to `out/list-demo/k3.list` or `out/list-demo/k1.list`. For example, if the file is called `board-tools_2.0_riscv64.deb`, use this list.

```text
# Board utility
packages/board-tools_2.0_riscv64.deb
```

```bash
./builder image "${BOARD:?}" --release "${RELEASE:?}" \
    --package-list out/list-demo/common.list \
    --package-list "out/list-demo/$BOARD.list" \
    --output "out/$BOARD/product-local.tar.gz" --dry-run
```

Check that only the intended board’s utility appears. Once the tools and base archive are ready, remove `--dry-run` to build the image.

### List format

| What goes in the list | How the builder reads it |
| --- | --- |
| `packages/my-app.deb` | Resolve paths relative to the list. Leave paths containing spaces unquoted in a list. On the command line, `--deb` uses the current working directory. |
| `hello` or `hello=2.10-5` | Add `--use-apt` to refresh indexes inside the image and fetch named packages and dependencies. Replace the sample version with an available one. |
| Blank lines and lines starting with `#` | Ignored. Put each entry and comment on its own line. Omit an empty list. |

- By default, dependencies must already be in the image or supplied as local packages. If you want to download missing dependencies, use `--use-apt` even for a list of local files. The **original system archive** may still need to be downloaded. With all inputs and tools ready, use [`--offline`](development_environment.md#preparing-to-work-offline). It cannot be combined with `--use-apt`.
- Use trusted `riscv64` or `all` packages only. Package scripts run as root and may contact the network. Isolate the build environment if it must stay offline. For kernels use a [separate kernel directory](integrate_image.md#replace-the-kernel).

## 3. Check the result and keep it for the next release

Check the files in `out/k3/` or `out/k1/`. Keep `name=product` for the first image. For the optional examples use `name=product-online` or `name=product-local` to match your output.

```bash
(
    set -eu
    cd "out/${BOARD:?}"
    name=product
    sha256sum -c "$name.tar.gz.sha256"
    grep '^acme-release' "$name.packages.tsv"
    grep -E '^(installed|repository)=' "$name.integration.txt"
)
```

A `.list` file records **what you requested**. The `.packages.tsv` file records **what ended up in the image**. Use `.integration.txt` to trace the base archive, local package versions and checksums, and the installed versions of named repository packages. Dependencies can change. Keep the original archive, signed manifests, packages or a repository snapshot, and the builder commit for each release.

[Flash the system image](../image.md#flash). After boot, run `acme-info`. If you switched to version 1.2 in step 1, expect `Acme Box 1.2`. For the online example, also run `hello`.

<details>
<summary>Before shipping, how do I see which packages changed?</summary>

If you built both `product` and `product-online`, compare their installed package lists from the builder directory. To compare releases, use the filenames from two builds for the same board.

```bash
(
    set -eu
    cd "out/${BOARD:?}"
    diff -u product.packages.tsv product-online.packages.tsv || test "$?" -eq 1
)
```

Ignore the filenames and line numbers. A lone `+hello` means the second image gained `hello`. A lone `-hello` means it was removed. If you see the same package on a `-` and a `+` line, compare the versions. No output means the lists of names and versions match. Check configuration, firmware and file contents separately.

</details>

<details>
<summary>Where do the lists go when I use the product script?</summary>

First [make a product copy](integrate_image.md#reuse-the-settings-for-the-next-image) in `../my-product`. Keep extra lists in `package-lists/` beside the script. The script automatically reads only `common.list` and the selected board’s `k3.list` or `k1.list`. It already adds `acme-release`, so omit this package from your lists.

For example, to add `hello` to K3 only, copy `package-lists/hello.list` to `package-lists/k3.list`. If `k3.list` exists, add just the line `hello` and keep its other entries. Check `board=k3`, `release` and `version` in the script. If the output already exists, give `name` a new suffix such as `-tools`.

Run `../my-product/build-image.sh --use-apt --dry-run` from the builder directory. The script builds the example packages in a temporary directory, lists the selected apps and tools, then removes the temporary files. Remove `--dry-run` to build the image. Omit `--use-apt` when all dependencies are available locally.

</details>

## If a build fails

**Read the last few lines of the error.** If they include a `./builder retry` command, fix the input and paste that command in the original builder directory. It cleans up that attempt and rebuilds from the beginning. You can skip a separate `clean`. Add `--dry-run` to preview the command and the directory it would clean.

| What you see | What to do |
| --- | --- |
| `common.list:2` or `Missing .deb` | Check the path on that line relative to the list. If there is no `run-` directory yet, fix it and repeat the original command. |
| `apt.log` says 1.2 is required but the list selects 1.1 | Change the existing line to 1.2. Check that the file exists and use the printed `retry` command. The list will be read again. |
| Kernel preparation or compilation failed | Start with `prepare.log`. Once compilation begins, check `build.log` too. Copy any changes you want to keep out of the temporary source tree. Fix your settings or patch and retry. |
| You already built the kernel, but image creation failed | Keep the complete kernel directory. [Reuse the packages](maintain_sources.md#resume-a-failed-build) to finish the image. |
| `Choose another --output` or a change of input path | Keep your previous output. Run the original command with a new path. `retry` reuses the original options. For a kernel build, you can [change the number of jobs](kernel_reference.md#the-compiler-or-linker-stops). |
| `Unmount … first` | A directory in this build is still mounted. Run `findmnt -M "path"` with the path from the error. Once the mount is idle, have the person who set it up unmount it. Keep the work directory and retry. |

**To free space first**, list failed runs. This command deletes nothing.

```bash
./builder clean
```

Copy the matching directory from the output. Replace the example below with your path. For a custom `--work` directory, use the path from the error.

```bash
run=build/integrate/run-20260101T000000Z-a9D1xy
./builder clean "$run" --dry-run
```

If the preview shows just this run’s `scratch/`, use `./builder clean "$run"`. Logs and retry settings remain, along with downloads, configuration, other builds and finished images. Later, run `./builder retry "$run"`.

`retry` works with `./builder image` and `./builder kernel`, including `--prepare-only`. It starts in a new work directory, reuses installed tools and skips `--setup`. If you set `--work` or used `--output` with `--prepare-only`, use the full path in the error message. Rerun the product script to rebuild your application or change the product version.
