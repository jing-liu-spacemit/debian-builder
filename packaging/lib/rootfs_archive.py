"""Read a Debian root tree without running it. Used both before sudo and at import."""
import gzip
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zlib

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from board_kernel import FLAVOURS
from release import require, sha256

ESOS = "usr/lib/firmware/esos.elf"
HOOK = "usr/share/initramfs-tools/hooks/esos"


class RootfsMember(tarfile.TarInfo):
    @classmethod
    def fromtarfile(cls, archive):
        # tarfile can silently treat a bad final header as an end marker.
        try:
            return super().fromtarfile(archive)
        except tarfile.InvalidHeaderError as exc:
            raise tarfile.ReadError("Invalid rootfs member header") from exc


def relative(name):
    parts = name.split("/")
    require(not name.startswith("/") and ".." not in parts and not any(ord(c) < 32 for c in name),
            f"Unsafe rootfs path: {name!r}")
    return "/".join(p for p in parts if p and p != ".")


def installed(status):
    result = {}
    for stanza in status.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in stanza.splitlines()
                      if line and not line[0].isspace() and ": " in line)
        if fields.get("Status") in ("install ok installed", "hold ok installed"):
            result[fields["Package"]] = fields.get("Architecture")
    return result


def extra_mounts(text):
    """Check the imported file before downloading a template. Keep site mounts."""
    kept = []
    for line in text.splitlines():
        if line.strip() == "# UNCONFIGURED FSTAB FOR BASE SYSTEM":
            continue
        fields = line.split("#", 1)[0].split()
        if fields:
            require(4 <= len(fields) <= 6, "Invalid entry in /etc/fstab.")
            target = str(Path(fields[1]))
            require(target != "/boot", "A separate /boot is incompatible with this template.")
            if target in ("/", "/boot/efi"):
                continue
        kept.append(line)
    return kept


def check_stubble(image, board, release):
    parser = Path(__file__).resolve().parents[1] / "linux" / board / "debian/bin/stubble-image.py"
    try:
        sections = runpy.run_path(str(parser))["sections"](image)
    except ValueError as exc:
        raise ValueError(f"Invalid stubble kernel for {release}: {exc}") from exc
    tree, other = (".dtb", ".dtbauto") if board == "k1" else (".dtbauto", ".dtb")
    require(sections.get(".linux") and sections.get(tree) and other not in sections
            and ".initrd" not in sections and len(sections.get(".uname", [])) == 1
            and sections[".uname"][0].rstrip(b"\0") == release.encode(),
            f"Expected a stubble kernel with {tree}, matching .uname and a separate initramfs for {release}.")


def scan(stream, board):
    """An absolute link *target* can be legitimate inside Debian. Never unpack through it."""
    kinds, metadata, images = {}, {}, {}
    boot_image = re.compile(r"boot/vmlinux-([0-9][a-z0-9.+~-]*-" + FLAVOURS[board] + ")")
    with tarfile.open(fileobj=stream, mode="r|", bufsize=256 * 1024, tarinfo=RootfsMember) as tar:
        for item in tar:
            name = relative(item.name)
            require(name or item.isdir(), "The archive root must be a directory.")
            require(kinds.get(name) in (None, "parent"), f"Duplicate rootfs entry: {name!r}")
            require(item.isdir() or name not in kinds, f"Non-directory above another entry: {name!r}")
            parent = name
            while "/" in parent:
                parent = parent.rsplit("/", 1)[0]
                require(kinds.setdefault(parent, "parent") in ("dir", "parent"),
                        f"Cannot extract {name!r} through a link or file.")
            if item.isdir():
                kinds[name] = "dir"
            elif item.isreg():
                kinds[name] = "file"
            elif item.islnk():
                target = relative(item.linkname)
                require(kinds.get(target) == "file", f"Invalid rootfs hard link: {name!r} -> {target!r}")
                kinds[name] = "file"
            elif item.issym():
                kinds[name] = "link"
            else:
                require(item.isfifo() or (name.startswith("dev/") and item.isdev()),
                        f"Unexpected special file: {name!r}")
                kinds[name] = "special"
            require(not name.startswith(("proc/", "sys/")), f"Unmount /proc and /sys before exporting: {name!r}")
            if board == "k1" and name in (ESOS, HOOK):
                require(item.isreg() and item.size > 0, f"Expected a nonempty regular file at /{name}.")
                require(name != HOOK or item.mode & 0o111, f"Make /{HOOK} executable before export.")
            # The package database may follow /boot in a streaming archive. Keep only
            # the verdict, and apply it later to installed kernels, not rescue files.
            match = boot_image.fullmatch(name)
            if match and item.isreg():
                with tempfile.NamedTemporaryFile() as image:
                    shutil.copyfileobj(tar.extractfile(item), image)
                    image.flush()
                    try:
                        check_stubble(image.name, board, match[1])
                        images[name] = None
                    except ValueError as exc:
                        images[name] = str(exc)
            if name == "etc/fstab":
                require(item.isreg() and item.size <= 64 * 1024 * 1024, "Expected a regular file at /etc/fstab.")
                extra_mounts(tar.extractfile(item).read().decode("utf-8"))
            if name in ("etc/debian_version", "var/lib/dpkg/status", "etc/passwd") and item.isreg():
                require(0 < item.size <= 64 * 1024 * 1024, f"Invalid /{name}")
                metadata[name] = tar.extractfile(item).read().decode("utf-8", errors="replace")
            tar.members.clear()
        # tarfile also accepts EOF at a member boundary. A truncated export
        # can still contain all the metadata we need. Require the two end
        # blocks and read through the gzip footer before accepting it.
        block = tarfile.BLOCKSIZE
        require(tar.fileobj.tell() == tar.offset + block and tar.fileobj.read(block) == b"\0" * block,
                "Incomplete rootfs tar archive. Verify its checksum or repeat the export.")
        while padding := tar.fileobj.read(1024 * 1024):
            require(not padding.strip(b"\0"), "Unexpected data after the end of the rootfs archive.")
    return kinds, metadata, images


def inspect_archive(path, board, *, kernel_dir=False, use_apt=False):
    require(path.is_file(), f"Missing --rootfs archive: {path}")
    require(not any(ord(c) < 32 for c in path.name), "Invalid --rootfs file name.")
    try:
        with path.open("rb") as raw:
            if raw.peek(2)[:2] == b"\x1f\x8b":
                with gzip.GzipFile(fileobj=raw) as stream:
                    kinds, meta, images = scan(stream, board)
            else:
                kinds, meta, images = scan(raw, board)
    except (EOFError, tarfile.TarError, gzip.BadGzipFile, zlib.error) as exc:
        raise ValueError(f"Cannot read {path}. Check the .tar or .tar.gz archive and its checksum.") from exc
    require("var/lib/dpkg/status" in meta and "etc/debian_version" in meta,
            "Expected etc/ and var/lib/dpkg/status at the archive root. "
            "Export with tar -C \"$ROOT\" -czf rootfs.tar.gz . (no wrapper directory or rootfs.ext4).")
    require(re.fullmatch(r"13(?:\.\d+)*", meta["etc/debian_version"].strip()),
            "Use a Debian 13 (trixie) root file system.")
    pkgs = installed(meta["var/lib/dpkg/status"])
    require(pkgs.get("dpkg") == "riscv64" and kinds.get("usr/bin/dpkg") == "file",
            "Expected a Debian 13 riscv64 root file system with dpkg installed.")
    require(any(kinds.get(name) in ("link", "file") for name in ("usr/sbin/init", "sbin/init")),
            "Missing /sbin/init. Install systemd-sysv in the root file system and export it again.")
    require("initramfs-tools" in pkgs, "Install initramfs-tools in the root file system before export.")
    for name in ("etc", "usr", "usr/bin", "usr/sbin", "usr/lib", "var", "boot", "boot/grub", "boot/efi",
                 "dev", "tmp", "run", "proc", "sys"):
        require(kinds.get(name) in (None, "dir", "parent"), f"Expected a directory at /{name}.")
    require(not any(n.startswith("boot/efi/") for n in kinds),
            "Unmount /boot/efi before export. The system template supplies the EFI system partition.")
    if board == "k1":
        require((ESOS in kinds) == (HOOK in kinds),
                "Supply both K1 esos.elf and the esos hook, or omit both to use the reference pair.")
    flavour = FLAVOURS[board]
    kernels = []
    for name, arch in pkgs.items():
        if not re.match(r"linux-image-\d", name) or name.endswith("-dbg"):
            continue
        release = name.removeprefix("linux-image-")
        require(arch == "riscv64" and re.fullmatch(r"[0-9][a-z0-9.+~-]*-" + flavour, release),
                f"{name} does not match {board}. Use linux-image-{flavour}.")
        require(kinds.get("boot/vmlinux-" + release) == "file" and
                any(kinds.get(f"{prefix}lib/modules/{release}/modules.dep") == "file" for prefix in ("usr/", "")),
                f"Incomplete {name}. Include /boot/vmlinux-{release} and /lib/modules/{release}/modules.dep.")
        image = "boot/vmlinux-" + release
        if image not in images:
            # A hard link can target a file already passed by the stream reader.
            print(f"Warning: /{image} is a hard link. Its boot format will be checked after extraction.",
                  file=sys.stderr)
        elif images[image]:
            raise ValueError(f"/{image}: {images[image]} Install linux-image-{flavour} before exporting, "
                             "or export without the incompatible kernel and use --kernel-dir.")
        kernels.append(release)
    require(kernels or kernel_dir or use_apt,
            f"No {board} kernel. Install linux-image-{flavour} before export, use --kernel-dir, "
            "or add --use-apt with the board repository configured inside the archive.")
    accounts = (line.split(":") for line in meta.get("etc/passwd", "").splitlines())
    if not any(len(fields) == 7 and fields[2].isdigit() and 1000 <= int(fields[2]) < 65534
               and not fields[-1].endswith(("/nologin", "/false")) for fields in accounts):
        print("Warning: No regular login user found in the archive. Set up an account or your own "
              "first-boot login before flashing. The reference desktop setup will not be copied.", file=sys.stderr)
    return kernels


def unpack(path, root, board, kernel_dir, use_apt, expected):
    # Validate the very same private copy that GNU tar will extract, even for
    # direct invocations without a prior preview, or a download replacing path.
    archive = root.parent / "input.tar"
    require(path.is_file() and not any(root.iterdir()), "Need a rootfs file and an empty extraction directory.")
    shutil.copyfile(path, archive)
    digest = sha256(archive)
    require(not expected or expected == digest, "The rootfs archive changed after the input check. Retry.")
    kernels = inspect_archive(archive, board, kernel_dir=kernel_dir, use_apt=use_apt)
    subprocess.run(["tar", "--extract", "--file", archive, "--directory", root, "--numeric-owner",
                    "--same-owner", "--same-permissions", "--delay-directory-restore", "--acls", "--xattrs",
                    "--xattrs-include=user.*", "--xattrs-include=security.capability"], check=True)
    archive.unlink()
    (root.parent / "rootfs.sha256").write_text(digest + "\n")
    if not kernels and not kernel_dir:
        print("linux-image-" + FLAVOURS[board])


if __name__ == "__main__":
    try:
        _, source, dest, board, kernel_dir, refresh, expected = sys.argv
        unpack(Path(source), Path(dest), board, bool(kernel_dir), refresh == "1", expected)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(f"rootfs: {exc}")
