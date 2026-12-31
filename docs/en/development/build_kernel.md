---
sidebar_position: 3
---

# Build and test a kernel

If Debian already boots and you need a driver, start here. Enable the virtual Controller Area Network (CAN) interface `vcan` on K3 or K1 with one setting. You can test it without a physical bus. **Keep your system, device tree and boot firmware.**

**On the board**, run `modinfo -n vcan`. If it prints a module path, [try the driver](#test-the-driver) first. If it works, you are done.

Build from a public GitHub tag below. If you have packages, [try them on the board](#try-it-on-a-board). To retain the driver fixes in v1.0.1, use the [matching sources](#repeat-the-build-with-the-v101-sources).

## 1. Inspect the setting

Open Bash in the [builder directory](development_environment.md). For K1 set `BOARD=k1` on the first line. The preview needs no administrator privileges or source download.

```bash
BOARD=k3
case "$BOARD" in
    k3) TAG=k3-br-v1.0.11 ;;
    k1) TAG=k1-bl-v2.2.11-release ;;
esac
./builder kernel "$BOARD" --bsp-tag "${TAG:?}" --layer examples/vcan --dry-run
```

Check the platform, the `+bsp1+vcan1` version suffix and the `Source` line. The commit starts with `010bb57f` for K3 and `31c449ae` for K1. **Keep the same `--bsp-tag` when previewing, preparing sources and compiling.**

The only setting in `examples/vcan/linux/k3/kernel.config` (under `linux/k1/` for K1) is `CONFIG_CAN_VCAN=m`. The `m` builds a module you can load on demand. The suffix `+vcan1` in `examples/vcan/layer.json` distinguishes your packages from the original build.

## 2. Build the packages

Stay in the same terminal. If you open another one, repeat [step 1](#1-inspect-the-setting). Allow at least 35 GiB of disk space. If the path contains spaces or colons, use `--work "$HOME/kernel-work"` to select a path without them.

Use a Debian 13 x86-64 computer to cross-compile. On the first run, `--setup` installs tools with administrator privileges. For a native `riscv64` build omit `--cross`. For an offline build, [prepare the files and adjust the flags](development_environment.md#preparing-to-work-offline).

For K3, allow about 12 GiB of memory for linking. If you use a container, check its [memory limit](kernel_reference.md#the-compiler-or-linker-stops) first.

```bash
kernel_dir="out/kernel-${BOARD:?}-bsp-vcan"
./builder kernel "${BOARD:?}" --bsp-tag "${TAG:?}" --layer examples/vcan \
    --cross --setup --jobs 2 --output "$kernel_dir"
```

`--jobs 2` runs two compilation jobs in parallel. The build can take several hours. At `3/3`, copy the printed `tail -f` command into a second terminal to follow `build.log`. Press `Ctrl+C` **in the log terminal** to stop watching. If the build fails, see [cleaning up and retrying](package_lists.md#if-a-build-fails).

Check the output in the same terminal. Keep the whole `kernel_dir` so you can [install this kernel in an image](integrate_image.md#replace-the-kernel) later.

```bash
(
    set -eu
    cd "${kernel_dir:?}"
    grep -E '^(source_tag|source_commit|version)=' BUILD-INPUTS.txt
    ./kernel-on-board "$BOARD" verify --module vcan
)
```

- **K3** — Look for the driver in `linux-image-6.18.3+deb13+18-k3-uefi`, version `6.18.3-1+spacemit21+dev1+bsp1+vcan1`.
- **K1** — Look for the driver in `linux-image-6.6.63+deb13+17-k1`, version `6.6.63-1+spacemit17+bsp1+vcan1`.

Look for `vcan.ko` or its compressed form on the last line. If it is missing, [check the configuration](#troubleshooting).

## Try it on a board

Test on the target board running SpacemiT Debian 13. Back up the system and check that you can restore it. Copy the **whole output directory** to your home directory on the board, preserving executable permissions. Use only packages and scripts you trust.

Open Bash **on the board**. The following example uses `kernel-k3-bsp-vcan`. For K1 change the first line. If you chose another `--output`, replace the directory name in the second line with the folder you copied. Use that same folder after rebooting.

```bash
BOARD=k3
tool="$HOME/kernel-$BOARD-bsp-vcan/kernel-on-board"
"$tool" "$BOARD" plan
```

`plan` simulates the operation. Check `Directory` and `Target` against the folder and kernel you intended to test. Expect four local packages on K3 or two on K1. Look for `upgrade` or a same-version `reinstall`. For `downgrade` see [Restore the previous kernel](#restore-an-earlier-kernel).

<details>
<summary>First kernel change? Keep a copy of the original packages</summary>

While the original kernel is running, use your regular account to download the exact versions of its installed boot packages. Do this before installation and use only package sources you trust.

```bash
"${tool:?}" "${BOARD:?}" save --directory "$HOME/kernel-$BOARD-original"
```

Expect `Saved 4 kernel packages` on K3 or `Saved 2 kernel packages` on K1. Keep the entire new folder on the board and copy it to another machine for [rollback](#restore-an-earlier-kernel). The helper leaves existing directories alone.

This saves kernel packages from the repository. If that version is unavailable, the board is offline or you built the kernel yourself, keep the original build or a working system drive. Always keep separate recovery media.

</details>

Once you have checked the plan and your recovery options, run this in the same terminal.

```bash
"${tool:?}" "${BOARD:?}" install
```

### Check the boot files before rebooting

After installation, `install` checks the module directory, kernel, initial file system (initramfs) and GRUB (GRand Unified Bootloader) menu. On K1 it also checks for `esos.elf`. To repeat the checks, run `"$tool" "$BOARD" check`.

**When you see `Checked`, make sure `root=` points to the intended drive.** Note the target release and directory. Resolve any errors while the current system is running. When ready, run `sudo reboot` and choose that release in the boot menu. The default may still point to another kernel. After logging back in, use the same board and directory as before in the first two lines.

```bash
BOARD=k3
tool="$HOME/kernel-$BOARD-bsp-vcan/kernel-on-board"
"$tool" "$BOARD" running
```

Check the root filesystem and the kernel version. Two builds can share a `uname -r` value. For example, if you installed `+vcan2` and `uname -v` still shows `+vcan1`, the old kernel is running. The `running` check fails. Confirm that you rebooted and selected the right drive and menu entry.

`uname -v` has room for 64 bytes. If the package version is cut off or missing, the helper reports `Cannot confirm`. Test the change itself to tell the builds apart.

### Test the driver

Create a temporary interface on the board. The commands remove only the interface they successfully created.

```bash
sudo modprobe vcan &&
    sudo ip link add vcan-test0 type vcan && {
        sudo ip link set vcan-test0 up
        ip -details link show vcan-test0
        sudo ip link del vcan-test0
    }
```

The output should show `vcan-test0`, `UP` and `vcan`. **If you only needed this driver on one board, you are done.** To ship it on more devices, [include the kernel in the factory image](integrate_image.md#replace-the-kernel).

<details>
<summary>Send and receive one frame without wiring (optional)</summary>

With Python 3 on the board, create a temporary virtual interface and send `vcan-ok!` to a second socket. The interface is removed when the example exits.

```bash
(
    set -eu
    dev="vcan$$"
    sudo modprobe vcan
    sudo modprobe can-raw
    sudo ip link add "$dev" type vcan
    trap 'sudo ip link del "$dev"' EXIT
    sudo ip link set "$dev" up
    python3 - "$dev" <<'PY'
import socket
import struct
import sys

address = (sys.argv[1],)
frame = struct.pack("=IB3x8s", 0x351, 8, b"vcan-ok!")
can = (socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
with socket.socket(*can) as rx, socket.socket(*can) as tx:
    rx.settimeout(2)
    rx.bind(address)
    tx.bind(address)
    tx.send(frame)
    ident, size, data = struct.unpack("=IB3x8s", rx.recv(16))
    if (ident, size, data) != (0x351, 8, b"vcan-ok!"):
        raise SystemExit("Unexpected CAN frame")
    print(hex(ident), data.decode())
PY
)
```

The expected result is `0x351 vcan-ok!`. This confirms virtual communication. Testing a physical controller, pin connections and transceiver requires a wired test on your board.

If the interface is `UP` but Python reports `Address family not supported by protocol`, check that `modprobe can-raw` succeeded. `vcan` supplies the virtual interface. `can-raw` lets the sockets send and receive frames. If you trimmed the kernel configuration, check that `CONFIG_CAN` and `CONFIG_CAN_RAW` are set to `y` or `m`.

</details>

### Restore an earlier kernel

**If the new kernel will not boot**, select the previous kernel in the boot menu. Packages with the same name replace the old files, so the old entry may also fail. In that case, [restore the backup](../image.md#flash).

**If the system boots**, use the directory created by `save`. Set `BOARD=k1` for K1. To go back to your previous custom build, replace `kernel-$BOARD-original` with the name of that build's complete output directory.

```bash
BOARD=k3
old="$HOME/kernel-$BOARD-original/kernel-on-board"
"$old" "$BOARD" plan
```

Check the directory and target version. Proceed with the rollback if the plan shows `downgrade`. If you see `reinstall`, check the installed version and boot entry first.

```bash
"${old:?}" "${BOARD:?}" rollback
```

After `Checked`, verify the root device and reboot. Select the earlier kernel manually. The default may still point to the newer one. Set `BOARD` and `old` again and run `"$old" "$BOARD" running`. Check the version, root filesystem and devices.

To use the latest helper with an older directory containing `BUILD-INPUTS.txt` and `SHA256SUMS`, run `./kernel-on-board k3 plan --directory ../old-build` from the new directory. Substitute the old folder's path and use `k1` for K1. After checking the plan, replace `plan` with `rollback`, then with `running` after reboot.

## Enable your own driver

Unsure which setting to use? [Start with a network adapter](kernel_reference.md#find-the-kernel-setting-for-a-network-adapter).

Return to the builder directory on the build machine with `BOARD` and `TAG` from [step 1](#1-inspect-the-setting). Store your settings in `$HOME/my-kernel`. If it already exists, keep your copy.

```bash
echo "${BOARD:?}  ${TAG:?}"
test ! -e "$HOME/my-kernel" && cp -R examples/vcan "$HOME/my-kernel"
```

With the [example container](development_environment.md#using-an-x86-computer), `debian-data/my-kernel` on the host is `$HOME/my-kernel` inside the container. Copy any existing configuration to this mounted location.

In `$HOME/my-kernel/linux/k3/kernel.config` (under `linux/k1/` for K1), replace the example line with your options and their dependencies, one per line. Each build starts from the reference configuration. Keep the original line if you still need `vcan`. Update the name and maintainer in `$HOME/my-kernel/layer.json`. For this example, change `version_suffix` from `+vcan1` to `+vcan2` now. Increment the number and use a fresh output directory for each release.

Check that `Source` matches step 1 and the version ends in `+bsp1+vcan2` before compiling. These commands use x86-64. On `riscv64` omit `--cross`. Add `--setup` on the first build.

```bash
./builder kernel "${BOARD:?}" --bsp-tag "${TAG:?}" --layer "$HOME/my-kernel" --dry-run
```

```bash
./builder kernel "${BOARD:?}" --bsp-tag "${TAG:?}" --layer "$HOME/my-kernel" \
    --cross --jobs 2 --output "out/kernel-$BOARD-bsp-vcan2"
```

For a new product based on the reference system, you can start with `+box1`. On the same base version, `+box1` is a downgrade from `+vcan1`. Check full versions with `dpkg --compare-versions` before changing prefixes.

To change driver code, [try a source patch](kernel_reference.md#try-a-driver-source-patch). For the default tag configuration, [build the kernel separately](maintain_sources.md#build-the-kernel-separately).

### Inspect the packaging files

Use the variables from step 1. This command verifies the source, adds the setting and prepares the packaging files without building packages.

```bash
./builder kernel "${BOARD:?}" --bsp-tag "${TAG:?}" --layer examples/vcan \
    --prepare-only --setup --output "out/source-$BOARD-$TAG"
```

Check the `linux-image-` entries in `debian/control` in the printed source directory. A build prepares a fresh tree, so keep edits in your configuration or patches. For headers or a full build, use [native `riscv64`](development_environment.md#when-you-need-a-build-environment). With tools preinstalled, replace `--setup` with `--no-deps` to stop on missing dependencies.

## Repeat the build with the v1.0.1 sources

Use the matching builder and [source kit](development_environment.md#get-the-sources-you-need) to retain the release’s driver fixes. The K3 development commit starts with `7ceb9535`, the K1 commit with `efee05b3`. Use `kernel` to build packages, then `image` to install them into a v1.0.1 system. Omit `--bsp-tag` in both steps.

Open the builder directory on x86-64. For K1 set `BOARD=k1` on the first line. If you already have the K3 development sources, run `./builder sources kernel-k3 --offline` to verify the archive first. Preview the commit and version before compiling. On `riscv64` omit `--cross`.

For offline builds, [prepare the archives and packaging files](development_environment.md#preparing-to-work-offline).

```bash
BOARD=k3
./builder kernel "$BOARD" --layer examples/vcan --dry-run
```

```bash
./builder kernel "${BOARD:?}" --layer examples/vcan --cross --setup --jobs 2 \
    --output "out/kernel-$BOARD-vcan1"
```

Check the result from the builder root. The parentheses keep your shell in that directory afterwards.

```bash
(cd "out/kernel-${BOARD:?}-vcan1" && ./kernel-on-board "$BOARD" verify --module vcan)
```

You can now [try the kernel on the board](#try-it-on-a-board) or [include it in a v1.0.1 image](integrate_image.md#replace-the-kernel).

To continue working on this driver, keep settings and patches for this release in a separate directory. Run the following commands once.

```bash
test ! -e "$HOME/my-kernel-v101" &&
    cp -R examples/vcan "$HOME/my-kernel-v101" &&
    sed -i 's/+vcan1/+vcan2/' "$HOME/my-kernel-v101/layer.json"
```

Edit `linux/k3/kernel.config` or `linux/k1/kernel.config` under `$HOME/my-kernel-v101`. Prepare a tree from these same sources to check the changes.

```bash
./builder kernel "${BOARD:?}" --layer "$HOME/my-kernel-v101" --prepare-only --setup \
    --output "out/source-$BOARD-v101"
```

Change to the printed source directory and run `dpkg-source --before-build .` to check your patches. Return to the builder directory. Use the same layer when compiling and keep patches from other tags separate.

```bash
./builder kernel "${BOARD:?}" --layer "$HOME/my-kernel-v101" --cross --jobs 2 \
    --output "out/kernel-$BOARD-vcan2"
```

Choose the directory you just built when [trying the kernel on the board](#try-it-on-a-board).
To [make a system archive](integrate_image.md#replace-the-kernel), use `--release v1.0.1` and the directory from this section.

## Troubleshooting

### Before and during compilation

- **The builder suggests `add --cross` or `omit --cross`.** Run `dpkg --print-architecture` on the **build machine**. Use `--cross` on `amd64` to build boot packages. Omit it on `riscv64`. Use `--prepare-only` for source inspection.

- **`--cross --no-deps` reports a missing tool such as `dpkg-dev` or `dh-exec`.** On the build machine, run `./builder setup kernel-cross` and repeat your command. Even a K1 boot package needs `dh-exec`. If packaging stops at `cannot run debian/linux-cpupower.install`, check `command -v dh-exec`.

- **A package index reports `Not live until` or `not valid yet`.** Check `date -u` on the board. A new board may still show 1970. Set the correct time, run `sudo apt-get update` and wait for signature verification to succeed before using `save`.

- **Download or patch failure.** See `prepare.log` for download or packaging errors. For `Hunk … FAILED` in a source patch, find the first affected file and line in `build.log` and check the base version. Fix the patch, then [preview and retry](package_lists.md#if-a-build-fails).
  The preview only lists patches. You can [test the patch first](kernel_reference.md#try-a-driver-source-patch).

- **The log says `Killed` or ends with a linker error.** [Check earlier errors and memory limits](kernel_reference.md#the-compiler-or-linker-stops) before reducing the number of jobs.

### Installation and first boot

- **Module missing from the package.** `kernel.config` records what you requested. Check driver dependencies and the resulting `/boot/config-RELEASE`. A driver built with `=y` has no separate `.ko` file.

- **`lsinitramfs` or `zstd` fails after installation.** Leave the board running. Use `"$tool" "$BOARD" check` in an interactive terminal to verify the **target** initramfs. If it still fails, check `df -h /boot` and the installation log. Keep a working kernel and repeat the checks after fixing the problem.

- **Linux starts but cannot mount the root filesystem.** Boot the old kernel or a recovery system. Compare `lsblk -f` with `root=` in the failed entry. The storage driver must be built in or present in the matching initial RAM filesystem. For hardware changes, check the [device tree](board_adaptation.md).

- **`modprobe` refuses to load the driver.** Check `sudo dmesg` and `modinfo -F signer vcan`. Systems enforcing signature checks need [trusted signatures](kernel_reference.md#module-signing).
