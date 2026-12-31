"""Fetch one signed v1.0.1 developer source kit or check a copy supplied offline."""
import os
from pathlib import Path
import shutil
import tempfile

import release
from release import require, sha256

KITS = ("kernel-k3", "firmware-k3", "firmware-k1")
K3_ORIG = "sources/k3/kernel/linux-spacemit_6.18.3.orig.tar.xz"


def expected_files(kit):
    names = {"README.md", "README_CN.md", "sources.json"}
    if kit == "kernel-k3":
        prefix = "sources/k3/kernel/linux-spacemit_6.18.3-1+spacemit21+dev1"
        return names | {K3_ORIG, prefix + ".dsc", prefix + ".debian.tar.xz"}
    require(kit in KITS, "Unknown firmware kit")
    prefix = f"sources/{kit[-2:]}/firmware/"
    names.update({"build-esos.sh", prefix + "commits.json", prefix + "edk2-spacemit.copyright"})
    if kit == "firmware-k3":
        names.update({prefix + "esos-lite.bundle", prefix + "esos.copyright"})
    return names | {prefix + part + ".bundle" for part in ("u-boot", "edk2-spacemit", "opensbi", "esos")}


def cache_kernel(source, digest):
    # Both the kernel and the new-board tool use this cache. Keep the verified kit independent.
    cfg = Path(__file__).resolve().parents[1] / "linux/k3/sources.json"
    recipe = release.read_json(cfg)
    archive = recipe["orig_tarball"]
    require(archive["sha256"] == digest and archive["commit"] == recipe["commit"],
            "The source kit and the K3 builder recipe differ. Use the matching v1.0.1 builder.")
    default = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "debian-packaging-sources"
    path = Path(os.environ.get("PACKAGING_SOURCE_CACHE") or default) / "orig" / source.name
    require(not path.is_symlink(), f"Refusing a cache link at {path}")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
            with source.open("rb") as stream:
                shutil.copyfileobj(stream, tmp)
            tmp.flush()
            require(sha256(Path(tmp.name)) == digest, "Failed to copy the verified archive")
            os.link(tmp.name, path)
    else:
        require(path.is_file() and sha256(path) == digest, f"Move the conflicting cache entry aside: {path}")
    print(f"Kernel cache: {path}")


def obtain(args):
    kit = args.kit
    root = args.output or Path.home() / "debian-dev" / kit
    key = args.keyring or Path.home() / f"debian-tools-{release.RELEASE}" / release.KEY
    base = f"{release.ARCHIVE}/debian/integration/{release.RELEASE}/{kit}"
    require(not root.is_symlink(), f"Use a directory for {root}")
    # A user-supplied key path is always a local input.
    release.install_key(key, supplied=bool(args.keyring))
    for name in ("SHA256SUMS", "SHA256SUMS.sig"):
        release.download(root / name, f"{base}/{name}", args.offline)
    release.verify(key, root / "SHA256SUMS")
    entries = release.checksums(root / "SHA256SUMS")
    require(entries.keys() == expected_files(kit),
            f"Expected the signed {kit} manifest. Keep each board and kit in a separate directory.")
    for name in sorted(entries):
        path = root / name
        require(path.resolve().is_relative_to(root.resolve()), f"Unexpected source path: {path}")
        release.download(path, f"{base}/{name}", args.offline, entries[name])
    row = release.read_json(root / "sources.json")
    require(row.get("kit") == kit and row.get("version") == release.RELEASE,
            f"Expected {kit} for {release.RELEASE}")
    if kit == "kernel-k3":
        cache_kernel(root / K3_ORIG, entries[K3_ORIG])
    print(f"Verified {kit}: {root.resolve()}\nRead README.md or README_CN.md in this directory.")
