---
sidebar_position: 2
---

# Build a Debian 13 root filesystem

Build a Debian 13 `riscv64` command-line system with a serial login for K3 or K1. After exporting the root filesystem, [use it to build a flashable image](import_rootfs.md).

1. **On your computer**, create a workspace and start a container. The container sees `~/debian13-work` as `/work`.
2. **Inside the container**, choose packages, install the kernel, create a user and export `/work/debian-base/rootfs.tar.gz`.
3. **Back on your computer**, run `./builder image` and check `out/k3/custom.tar.gz` or `out/k1/custom.tar.gz`.

## 1. Start the build container

Steps 1–3 require Docker. On an x86-64 or Arm64 Debian 13 host, first install `qemu-user` and `qemu-user-binfmt`. On another distribution, enable RISC-V user-mode emulation. **On Arm64, copy the exported `debian-base` directory to a Debian 13 x86-64 or `riscv64` host for step 4.**

**On the host**, use a dedicated virtual machine or build machine. The container runs with privileges to mount filesystems. Share only the new working directory.

On a Debian 13 x86-64 host, install the tools once. Skip this if Docker and user-mode emulation are ready.

```bash
sudo apt-get --error-on=any update
sudo apt-get install docker.io docker-cli qemu-user qemu-user-binfmt
```

Run the next block to enter the container. Run it again to resume work later.

```bash
(
    set -eu
    mkdir -p "$HOME/debian13-work"
    cd "$HOME/debian13-work"
    sudo docker run --rm -it --platform linux/riscv64 --privileged \
      --ulimit nofile=4096:4096 \
      --mount "type=bind,source=$PWD,target=/work" \
      --env ROOT=/work/debian-rootfs --workdir /work debian:13-slim bash
)
```

Run `dpkg --print-architecture` in the container. It should print `riscv64`. If the container fails to start with `exec format error`, check the host's QEMU `binfmt_misc` registration.

`ROOT` is set to `/work/debian-rootfs`. Files under `/work` stay on the host after you exit. The `--ulimit` setting reduces delays before package installation under emulation.

## 2. Install the Debian base packages

**Inside the container**, follow the blocks in order through step 3. Stop if a block fails. If you re-enter the container, reinstall these tools first.

```bash
(
    set -eu
    test "$(pwd -P)" = /work
    test "$(dpkg --print-architecture)" = riscv64
    test "${ROOT:?}" = /work/debian-rootfs
    apt-get --error-on=any update
    apt-get install -y mmdebstrap debian-archive-keyring ca-certificates
)
```

`mmdebstrap` installs a minimal system from the Debian archive and configures the Debian updates and security repositories. Choose a fresh output directory and add any packages you want to preinstall to the comma-separated `--include` list.

```bash
(
    set -eu
    test "$(pwd -P)" = /work
    test "$(dpkg --print-architecture)" = riscv64
    test "${ROOT:?}" = /work/debian-rootfs
    test ! -e "$ROOT"
    mmdebstrap --mode=root --architectures=riscv64 --variant=minbase \
      --include=ca-certificates,initramfs-tools,iproute2,systemd-sysv,grub2-common,zstd,sudo,python3,systemd-resolved,e2fsprogs,dosfstools \
      trixie "$ROOT" \
      'deb https://deb.debian.org/debian trixie main' \
      'deb https://deb.debian.org/debian trixie-updates main' \
      'deb https://deb.debian.org/debian-security trixie-security main'
)
```

`grub2-common` keeps the boot menu up to date after kernel changes on the board. `sudo` lets the test user administer the system. Use the container’s name server settings to download the kernel. The export step restores the resolver managed by the target system.

The builder creates an ext4 root partition. The target drive is unavailable during the build, so specify the file system type now. This includes `fsck.ext4` in the initial RAM file system (initramfs) when you install the kernel, ready to check the root partition on first boot.

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    rm -f -- "$ROOT/etc/resolv.conf"
    cp -L /etc/resolv.conf "$ROOT/etc/resolv.conf"
    printf 'FSTYPE=ext4\n' > "$ROOT/etc/initramfs-tools/conf.d/rootfs"
)
```

**For wireless peripherals**, check the chip on your board. If you see `Possible missing firmware`, look up the exact filename. For example, [wireless-regdb](https://packages.debian.org/trixie/all/wireless-regdb/filelist) provides the regulatory database and [firmware-realtek](https://packages.debian.org/trixie/all/firmware-realtek/filelist) includes `rtl_bt/rtl8723a_fw.bin`. If you need both, append `,wireless-regdb,firmware-realtek` to `--include`, change `main` to `main non-free-firmware` on all three Debian lines and check the firmware redistribution terms.

### Add the board support repository to the target root file system (optional)

For your first reference board image, configure the board repository and install the kernel below. If you have built your own kernel with the builder, skip to [preparing the first login](#prepare-the-first-login) and supply `--kernel-dir` when building the image. For a [self-hosted repository](self_hosted_software_source.md), configure that repository first and return here to export. Keep Debian’s official and security repositories.

On the host, [download and verify the archive public key](../image.md#verify-downloads). Put `spacemit-rva22.gpg` in `$HOME/debian13-work/`. In the container run these commands in `/work`.

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    echo '2dc5158e12da241b8ce387ef410cbda3cc577149b3d114d4b3234952840e3543  /work/spacemit-rva22.gpg' | sha256sum -c -
    install -D -m 0644 /work/spacemit-rva22.gpg "$ROOT/usr/share/keyrings/spacemit-archive.gpg"
)
```

Create the repository file in the target system.

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    cat > "$ROOT/etc/apt/sources.list.d/spacemit.sources" <<'EOF'
Types: deb
URIs: https://archive.spacemit.com/debian
Suites: trixie-rva22-stable
Components: main non-free-firmware
Architectures: riscv64
Signed-By: /usr/share/keyrings/spacemit-archive.gpg
EOF
)
```

### Install the reference kernel

Choose your board and system archive version inside the container. The example uses `BOARD=k3` and `RELEASE=v1.0`. Set `BOARD=k1` for K1. Switch to `RELEASE=v1.0.1` when you have the matching system archive and your package repository carries that release.

The block mounts `/proc` temporarily while installing the kernel. K3 requires both package versions to match. **For K1**, the builder adds the auxiliary firmware during image creation. To use the archive with a different tool, [copy the two K1 files](#copy-the-auxiliary-firmware-for-k1) first.

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    BOARD=k3
    RELEASE=v1.0
    case "$BOARD/$RELEASE" in
        k3/v1.0)   packages=( linux-image-k3-uefi=6.18.3-1+spacemit18 linux-base-k3-uefi=6.18.3-1+spacemit18 ) ;;
        k1/v1.0)   packages=( linux-image-k1=6.6.63-1+spacemit16 ) ;;
        k3/v1.0.1) packages=( linux-image-k3-uefi=6.18.3-1+spacemit21 linux-base-k3-uefi=6.18.3-1+spacemit21 ) ;;
        k1/v1.0.1) packages=( linux-image-k1=6.6.63-1+spacemit17 ) ;;
        *) echo "Check BOARD and RELEASE" >&2; exit 1 ;;
    esac
    export TMPDIR=/tmp TMP=/tmp TEMP=/tmp
    chroot "$ROOT" apt-get --error-on=any update
    mount -t proc proc "$ROOT/proc"
    trap 'umount "$ROOT/proc"' EXIT
    chroot "$ROOT" apt-get -o Dpkg::Use-Pty=0 install zstd "${packages[@]}"
    chroot "$ROOT" dpkg --audit
    ls -lh "$ROOT"/boot/vmlinux-* "$ROOT"/boot/initrd.img-*
)
```

Expect no output from `dpkg --audit`. Look for `vmlinux-…` and `initrd.img-…` with the same version.

For v1.0, look for `6.18.3+deb13+13-k3-uefi` on K3 or `6.6.63+deb13+15-k1` on K1. For v1.0.1, compare the [reference kernel](../development/index.md).

**If installation stops**

- **Certificate error.** Check the clock and the host named in the error. If the main mirror redirects to an unreachable host, set `URIs` to `https://archive2.spacemit.com/debian` in the repository block. Keep the same key, run that block again and retry. Keep both certificate and signature checks enabled.
- **Version not found.** Mirrors can lag. Run `chroot "${ROOT:?}" apt-cache policy linux-image-k3-uefi linux-base-k3-uefi linux-image-k1` to list the available versions. Use a [repository snapshot](self_hosted_software_source.md) with the matching packages or supply your own kernel during import.
- **Container closed.** Re-enter it and check for `/work/debian-rootfs/etc/debian_version`. If the base system is complete, resume at the failed step. If `mmdebstrap` failed partway through, start in a fresh host working directory.

### Prepare the first login

A minimal system has no graphical account wizard. Create a `developer` account for this test board and enter the password twice when prompted. The last line should include `sudo`. Skip this example if you provide your own first-boot account setup. **Do not ship a shared test password on production devices.**

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    chroot "$ROOT" useradd -m -s /bin/bash -G sudo developer
    chroot "$ROOT" passwd developer
    chroot "$ROOT" id developer
)
```

This example automatically obtains an address on wired interfaces. If you already use another network manager, keep your own configuration and resolver settings when exporting.

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    install -d -m 0755 "$ROOT/etc/systemd/network"
    cat > "$ROOT/etc/systemd/network/20-wired.network" <<'EOF'
[Match]
Name=en* eth*

[Network]
DHCP=yes
EOF
    chroot "$ROOT" systemctl enable systemd-networkd.service systemd-resolved.service
)
```

## 3. Export the root filesystem

**Still in the container**, export to a new directory. The block checks for leftover mounts, resets the machine identity and restores the resolver configuration. It preserves ownership, permissions and extended attributes. Use a new `OUT` path for a second export and adjust the verification path below.

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    test -r /proc/self/mountinfo
    if grep -qE ' /work/debian-rootfs(/| )' /proc/self/mountinfo; then
        echo 'Unmount filesystems below /work/debian-rootfs first.' >&2
        exit 1
    fi
    OUT=/work/debian-base
    mkdir "$OUT"
    rm -f "$ROOT/etc/machine-id" "$ROOT/var/lib/dbus/machine-id"
    touch "$ROOT/etc/machine-id"
    rm -f -- "$ROOT/etc/resolv.conf"
    ln -s ../run/systemd/resolve/stub-resolv.conf "$ROOT/etc/resolv.conf"
    printf '%s\n' debian > "$ROOT/etc/hostname"
    grep -qw debian "$ROOT/etc/hosts" || printf '127.0.1.1\tdebian\n' >> "$ROOT/etc/hosts"
    chroot "$ROOT" dpkg-query -W -f='${binary:Package}\t${Version}\n' > "$OUT/packages.tsv"
    tar --numeric-owner --acls --xattrs --xattrs-include='*' \
        -C "$ROOT" -czf "$OUT/rootfs.tar.gz" .
    (cd "$OUT" && sha256sum rootfs.tar.gz packages.tsv > SHA256SUMS)
)
```

After a successful export, type `exit` to leave the container. **Back on the host**, both files should report `OK`.

```bash
(cd "$HOME/debian13-work/debian-base" && sha256sum -c SHA256SUMS)
```

## 4. Build the flashable image

Continue with [Import the root filesystem](import_rootfs.md). Use the same board and release as above. Keep all three files under `debian-base/`. The builder reads `rootfs.tar.gz` from this directory. **Flash the generated `out/k3/custom.tar.gz` or `out/k1/custom.tar.gz`.**

## Copy the auxiliary firmware for K1

**Skip this section if you only need `./builder image --rootfs`.** Use `esos.elf` and the script from the matching K1 reference system. If you only replace the kernel on an existing system, both files are already on the board. Follow the [kernel installation checks](../development/build_kernel.md#try-it-on-a-board) instead.

**On the host**, open a second terminal. [Verify and extract the K1 system archive](assemble_debian_image.md#1-extract-the-system-archive) through step 1. Keep that terminal open so `work` still points to the extracted files. Use an unmodified K1 system archive. The commands below read two files with `debugfs`. Start with no `k1` directory in the workspace.

```bash
(
    set -eu
    image="${work:?}/system/rootfs.ext4"
    test -s "$image"
    cd "$HOME/debian13-work"
    mkdir k1
    cd k1
    debugfs -R 'dump /usr/lib/firmware/esos.elf esos.elf' "$image"
    debugfs -R 'dump /usr/share/initramfs-tools/hooks/esos esos' "$image"
    test -s esos.elf && test -s esos || exit 1
    sha256sum esos.elf esos > SHA256SUMS
)
```

**Back in the build container**, install both files before you install the kernel. The second is a script that runs when the initramfs is built. It must be executable.

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    cd /work/k1
    sha256sum -c SHA256SUMS
    install -D -m 0644 esos.elf "$ROOT/usr/lib/firmware/esos.elf"
    install -D -m 0755 esos "$ROOT/usr/share/initramfs-tools/hooks/esos"
)
```

Return to [Install the reference kernel](#install-the-reference-kernel) and select `BOARD=k1`. After installation, check the result inside the container.

```bash
(
    set -eu
    test "${ROOT:?}" = /work/debian-rootfs
    test "$(realpath -e "$ROOT/etc")" = "$ROOT/etc"
    test -f "$ROOT/etc/debian_version"
    chroot "$ROOT" sh -ec 'lsinitramfs /boot/initrd.img-*-k1 | grep -E "(^|/)lib/firmware/esos\.elf$"'
)
```

Look for a path ending in `lib/firmware/esos.elf`. If it is missing, check the firmware file and the script permissions. After correcting them, run `chroot "$ROOT" update-initramfs -u -k all` and check again. Then [prepare the first login](#prepare-the-first-login) before exporting.

For a custom board, check your [device tree](../development/board_adaptation.md) and [boot firmware](../development/firmware_customization.md). Test updates and recovery on the target hardware before shipping. Keep the build scripts, package list, checksums and recovery media.

## Using 256-bit vectors by default

The QEMU version in Debian 13 is sufficient for the base system. If a program requires a default vector length of 256 bits, review the [SpacemiT installer](https://archive.spacemit.com/qemu/install_qemu_user_riscv64.sh) on a dedicated emulation host. It modifies the host’s `binfmt_misc` registration. Verify the source, record the existing registration and prepare a recovery method before executing it.
