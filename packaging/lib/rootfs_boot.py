"""Carry only the board boot contract from a verified system into a new Debian tree."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import rootfs_delta
from board_kernel import FLAVOURS, boot_entry
from release import read_json, require
from rootfs_archive import ESOS, HOOK, check_stubble, extra_mounts

DEFAULTS = ("etc/default/grub.d/99-debian-kernel.cfg", "etc/default/grub.d/zzzzzzzz-debian-kernel-arguments.cfg")
SERIAL_CONSOLE = "etc/systemd/system/serial-getty@hvc0.service.d/only-when-selected.conf"
MENU = "boot/grub/grub.cfg"
REF = "boot-reference.json"


def read_volume(image, name):
    # debugfs can exit successfully after an error. Only request constant paths.
    result = subprocess.run(["debugfs", "-R", f"cat /{name}", image], capture_output=True, check=True,
                            env=rootfs_delta.debugfs_env())
    errors = rootfs_delta.stderr_errors(result.stderr.decode(errors="replace"))
    require(not errors and result.stdout, f"Cannot read /{name} from {image.name}: {' '.join(errors)}")
    return result.stdout


def volume_id(image):
    return subprocess.check_output(["blkid", "-p", "-s", "UUID", "-o", "value", image], text=True).strip()


def destination(root, name):
    """Do not follow links in the imported tree when writing from the host."""
    path = root / name
    for parent in reversed(path.relative_to(root).parents):
        folder = root / parent
        require(not folder.is_symlink(), f"Expected directory /{parent}, found a link.")
        folder.mkdir(mode=0o755, exist_ok=True)
    require(not path.is_symlink() and (not path.exists() or path.is_file()),
            f"Expected regular file /{name}.")
    return path


def put(root, name, contents, mode=0o644):
    path = destination(root, name)
    path.unlink(missing_ok=True)  # A hard link must not change a second file.
    with path.open("xb") as out:
        out.write(contents)
    path.chmod(mode)


def mounts(text, template, root_uuid, esp_uuid):
    # Keep release-specific flags such as x-systemd.growfs. Do not bring
    # additional desktop mounts, users or services into the customer tree.
    wanted = {"/": ("UUID=" + root_uuid, "ext4"), "/boot/efi": ("UUID=" + esp_uuid, "vfat")}
    entries = {}
    for line in template.splitlines():
        fields = line.split("#", 1)[0].split()
        if len(fields) >= 4 and fields[1] in wanted:
            require(fields[1] not in entries and (fields[0], fields[2]) == wanted[fields[1]],
                    f"Wrong or duplicate reference mount: {fields[1]}")
            entries[fields[1]] = line
    require(entries.keys() == wanted.keys(), "Missing / or /boot/efi in the reference /etc/fstab.")
    return "\n".join([*extra_mounts(text), entries["/"], entries["/boot/efi"], ""])


def prepare(root, stage, board):
    image = stage / "rootfs.ext4"
    ref = read_json(stage / REF)
    root_uuid, esp_uuid = volume_id(image), volume_id(stage / "esp.vfat")
    require(ref.get("boot_layout") == "root" and ref.get("kernel_image_format") == "stubble"
            and ref.get("kernel_metapackage") == "linux-image-" + FLAVOURS[board]
            and root_uuid == ref.get("root_uuid") == ref.get("boot_uuid"),
            f"Use a matching {board} system archive with /boot on the root volume.")
    menu = read_volume(image, MENU).decode()
    require(f"root=UUID={root_uuid}" in boot_entry(menu, ref["kernel_release"]),
            "The reference menu and root volume do not match.")
    fstab = destination(root, "etc/fstab")
    template = read_volume(image, "etc/fstab").decode()
    put(root, "etc/fstab", mounts(fstab.read_text() if fstab.exists() else "", template, root_uuid, esp_uuid).encode())
    (root / "boot/efi").mkdir(parents=True, exist_ok=True)
    put(root, MENU, menu.encode(), 0o600)
    for name in DEFAULTS:
        put(root, name, read_volume(image, name))
    # On these boards the firmware and Linux can share one serial port. Two
    # independent gettys split keystrokes and can make the first login fail.
    if not os.path.lexists(root / SERIAL_CONSOLE):
        put(root, SERIAL_CONSOLE, read_volume(image, SERIAL_CONSOLE))
    destination(root, "etc/debian-builder-integration").unlink(missing_ok=True)
    if board == "k1":
        firmware, hook = destination(root, ESOS), destination(root, HOOK)
        if not firmware.exists() and not hook.exists():
            print("Using the reference K1 ESOS firmware and initramfs hook.")
            put(root, ESOS, read_volume(image, ESOS))
            put(root, HOOK, read_volume(image, HOOK), 0o755)
            (root.parent / "esos-from-template").touch()
        require(firmware.stat().st_size and hook.stat().st_size and os.access(hook, os.X_OK),
                "K1 requires nonempty esos.elf and an executable esos hook.")
    # Keep build-only device nodes, package scripts and resolver settings out
    # of the final tree. In particular preserve a dangling resolv.conf link.
    for name, mode in (("dev", 0o755), ("tmp", 0o1777)):
        path = root / name
        if path.exists():
            path.rename(root.parent / name)
        path.mkdir()
        path.chmod(mode)
    resolver = root / "etc/resolv.conf"
    if os.path.lexists(resolver):
        resolver.rename(root.parent / "resolv.conf")
    for name in ("proc", "sys", "run"):
        (root / name).mkdir(exist_ok=True)


def check_kernel(root, board, release):
    require(re.fullmatch(r"[0-9][a-z0-9.+~-]*-" + FLAVOURS[board], release),
            f"Kernel {release} does not match {board}.")
    check_stubble(destination(root, "boot/vmlinux-" + release), board, release)


def reference(root, stage, board, kernels, size):
    ref = read_json(stage / REF)
    menu = (root / MENU).read_text()
    for release in kernels:
        check_kernel(root, board, release)
        require("root=UUID=" + ref["root_uuid"] in boot_entry(menu, release),
                f"Wrong root volume for {release}.")
    for key in ("initial_account_setup", "precreated_user", "first_boot_user_creation_verified", "source_set_id"):
        ref.pop(key, None)
    installed = {line.partition("\t")[0] for line in (root.parent / "packages.tsv").read_text().splitlines()}
    if ref.get("kernel_metapackage") not in installed:
        ref.pop("kernel_metapackage", None)
    ref.update(profile="custom-rootfs", kernel_release=kernels[0],
               rootfs_sha256=(root.parent / "rootfs.sha256").read_text().strip(),
               qualification="image_files_prepared_not_boot_tested")
    volumes = [volume for volume in ref["os_volumes"] if volume["file"] == "rootfs.ext4"]
    require(len(volumes) == 1 and volumes[0]["uuid"] == ref["root_uuid"],
            "Missing or mismatched root volume in boot-reference.json.")
    volumes[0]["size_mib"] = size // (1024 * 1024)
    contents = (json.dumps(ref, indent=2) + "\n").encode()
    put(root, "boot/" + REF, contents)
    (stage / REF).write_bytes(contents)
    return ref["root_uuid"]


def build(root, stage, board, grow, kernels):
    for name in ("dev", "tmp"):
        saved = root.parent / name
        shutil.rmtree(root / name)
        if saved.exists():
            saved.rename(root / name)
        else:
            (root / name).mkdir()
            (root / name).chmod(0o1777 if name == "tmp" else 0o755)
    (root / "etc/resolv.conf").unlink(missing_ok=True)
    if os.path.lexists(root.parent / "resolv.conf"):
        (root.parent / "resolv.conf").rename(root / "etc/resolv.conf")
    image = stage / "rootfs.ext4"
    new = root.parent / "new.ext4"
    with new.open("xb") as out:
        out.truncate(image.stat().st_size)
    if grow:
        subprocess.run(["truncate", "-s", "+" + grow, new], check=True)
    size = new.stat().st_size
    require(size % (1024 * 1024) == 0, "Use a whole number of MiB for --grow-rootfs with --rootfs.")
    uuid = reference(root, stage, board, kernels, size)
    label = subprocess.check_output(["blkid", "-p", "-s", "LABEL", "-o", "value", image], text=True).strip()
    # Always start on an empty sparse file. Reformatting the old volume in
    # place could ship unallocated blocks from the reference desktop.
    subprocess.run(["mke2fs", "-q", "-t", "ext4", "-F", "-b", "4096", "-L", label,
                    "-U", uuid, "-d", root, new], check=True)
    require(volume_id(new) == uuid, "Unexpected UUID after creating rootfs.ext4.")
    work = root.parent / "verify"
    work.mkdir()
    listing, dots = rootfs_delta.list_image(new, rootfs_delta.tree_dirs(root), work, "rootfs")
    if not (root / "lost+found").exists():
        listing[""].pop("lost+found", None)
    count = rootfs_delta.compare_with_image(root, listing, dots, "Import")
    for name in ("etc/fstab", "etc/debian-builder-integration", "boot/" + REF, MENU, "var/lib/dpkg/status"):
        require(read_volume(new, name) == (root / name).read_bytes(), f"Failed to read back /{name}.")
    print(f"Checked {count} paths in the new root volume ({size // 1048576} MiB).")
    new.replace(image)


if __name__ == "__main__":
    try:
        _, action, root, stage, board, *args = sys.argv
        if action == "prepare":
            prepare(Path(root), Path(stage), board)
        elif action == "build":
            build(Path(root), Path(stage), board, args[0], args[1:])
        else:
            sys.exit("Expected prepare or build.")
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(f"rootfs: {exc}")
