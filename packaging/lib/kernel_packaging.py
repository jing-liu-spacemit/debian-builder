"""Cache the small upstream archives and assemble debian/ in a fresh build tree."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

from bsp import source_cache
from release import download, read_json, require, sha256

LINUX = Path(__file__).resolve().parents[1] / "linux"


def fetch(board, offline):
    pins = read_json(LINUX / "upstream.json")
    cache = source_cache() / "packaging"
    paths = []
    for key in (board, "stubble"):
        pin = pins[key]
        require(re.fullmatch(r"[0-9a-f]{64}", pin["sha256"]), f"Invalid SHA256 for {key}")
        require(Path(pin["name"]).name == pin["name"] and pin["name"] not in ("", ".."),
                f"Invalid archive name for {key}")
        path = cache / pin["name"]
        download(path, pin["url"], offline, pin["sha256"])
        paths.append(path)
    return paths


def keep(path, board):
    # Debian's source upload includes generated maintainer scripts and control
    # files for other kernel ABIs. Our own control generator must run instead.
    if path in {"control", "control.md5sum", "config.defines.dump", "tests/control", "rules.gen",
                "salsa-ci.yml", "gitlab-ci.yml", "certs/ci-test-sign/ci-test-sign-key.pem"}:
        return False
    if board == "k3" and path == "hyperv-daemons.maintscript":
        return False
    return not path.startswith(("generated.", "kernel-image-", "linux-doc.", "linux-source.",
                                "linux-base-", "linux-headers-", "linux-image-", "linux-libc-dev"))


def apply(work, patch):
    subprocess.run(["patch", "-p1", "--forward", "--batch", "--fuzz=0", "--quiet",
                    "--no-backup-if-mismatch", "-i", patch], cwd=work, check=True)


def install_stubble(work, archive):
    dest = work / "debian/lib/stubble"
    hashes = read_json(dest / "SOURCE.json")["sha256"]
    prefix = archive.name.removesuffix(".tar.gz") + "/"
    # Import only the files in the board recipe. Keep our machine table editable
    # without a download, including when generating a new board layer offline.
    with tarfile.open(archive, "r:gz") as tar:
        for name in hashes:
            require(not Path(name).is_absolute() and ".." not in Path(name).parts,
                    f"Invalid stubble path: {name}")
            if name in ("machdb.txt", "COPYRIGHT"):
                continue
            member = tar.getmember(prefix + name)
            require(member.isfile(), f"Expected a stubble source file: {name}")
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(tar.extractfile(member).read())
            target.chmod(0o755 if member.mode & 0o111 else 0o644)
    shutil.copyfile(LINUX / "stubble.COPYRIGHT", dest / "COPYRIGHT")
    apply(work, LINUX / "stubble.patch")
    for name, digest in hashes.items():
        require(sha256(dest / name) == digest, f"Unexpected stubble file: {name}")


def assemble(board, archives, output):
    require(not os.path.lexists(output), f"Output already exists: {output}")
    debian, stubble = archives
    recipe = LINUX / board
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        root = Path(folder).resolve()
        work = root / "work"
        dest = work / "debian"
        with tarfile.open(debian, "r:xz") as tar:
            files = [m for m in tar if m.name.startswith("debian/") and not m.isdir()
                     and keep(m.name[7:], board)]
            tar.extractall(root, members=(m for m in files if m.isfile()), filter="data")
        # Preserve the literal relative targets, including trailing slashes.
        # Link only to content already extracted inside this package.
        for m in files:
            if not m.isfile():
                link = root / m.name
                target = (link.parent / m.linkname).resolve()
                require(m.issym() and not os.path.isabs(m.linkname)
                        and link.parent.resolve().is_relative_to(root / "debian")
                        and target.is_relative_to(root / "debian") and target.exists(),
                        f"Unexpected link: {m.name}")
                link.parent.mkdir(exist_ok=True, parents=True)
                link.symlink_to(m.linkname)
        # The original K1 import expanded symlinks before modifying their targets.
        shutil.copytree(root / "debian", dest, symlinks=board == "k3")
        apply(work, recipe / "debian.patch")
        history = (dest / "changelog").read_bytes()
        shutil.copytree(recipe / "debian", dest, dirs_exist_ok=True)
        with (dest / "changelog").open("ab") as stream:
            stream.write(history)
        install_stubble(work, stubble)
        dest.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", choices=("k1", "k3"))
    parser.add_argument("--offline", action="store_true", help="only verify cached archives")
    parser.add_argument("--output", type=Path, help="create this debian/ directory after verification")
    args = parser.parse_args()
    archives = fetch(args.board, args.offline)
    if args.output:
        assemble(args.board, archives, args.output)
    print("Verified kernel packaging:", *archives)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, tarfile.TarError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Kernel packaging failed: {exc}")
