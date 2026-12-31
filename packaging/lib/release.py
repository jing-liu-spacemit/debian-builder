"""Select one file from a signed, board-specific SpacemiT Debian release."""
import base64
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

ARCHIVE = "https://archive.spacemit.com"
KEY = "spacemit-rva22.gpg"
KEY_SHA256 = "2dc5158e12da241b8ce387ef410cbda3cc577149b3d114d4b3234952840e3543"
RELEASE = "v1.0.1"


class DownloadError(ValueError):
    """The server rejected a request for a release-specific file."""


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json(path):
    data = json.loads(path.read_text())
    require(isinstance(data, dict), f"Expected an object in {path}")
    return data


def download(path, url, offline, expected=None):
    """Keep completed downloads. Only publish a new payload after checking it."""
    require(not path.is_symlink(), f"Refusing to follow a link at {path}")
    if path.is_file():
        if expected:
            require(sha256(path) == expected, f"SHA256 mismatch. Move {path} aside and retry.")
        return
    require(not offline, f"Missing offline input: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {url}", flush=True)
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        cmd = ["curl", "-q", "--fail", "--location", "--proto", "=https",
               "--retry", "2", "--connect-timeout", "20", "--show-error",
               "--progress-bar" if os.isatty(2) else "--silent", url]
        status = subprocess.run(cmd, stdout=tmp).returncode
        if status in (60, 77):
            raise ValueError(
                f"Certificate check failed while downloading {url} (curl {status}). "
                "Check the clock and trusted certificates on the build host. "
                "Keep certificate checks enabled. With verified release files, "
                "use --downloads DIR --offline. See README.md or README_CN.md for the image guide."
            )
        if status:
            # Only an HTTP error for a release file could be fixed by choosing
            # another release. The archive key is shared by both releases.
            if status == 22 and path.name != KEY:
                raise DownloadError(f"Could not download {url}. Check the release and access "
                                    "to this file. No other version will be selected.")
            raise ValueError(f"Could not download {url} (curl {status}). "
                             "Check the download location, network and local disk. "
                             "Completed downloads are kept.")
        if expected:
            require(sha256(Path(tmp.name)) == expected, f"SHA256 mismatch for {url}")
        os.link(tmp.name, path)


def install_key(path, *, supplied=False):
    """Use the pinned archive key from this builder, also with an empty download cache."""
    if supplied or os.path.lexists(path):
        # A stale or unexpected key must never be silently replaced.
        download(path, f"{ARCHIVE}/debian/{KEY}", True, KEY_SHA256)
        return
    public_key = Path(__file__).with_name(KEY + ".b64")
    data = base64.b64decode(b"".join(public_key.read_bytes().splitlines()), validate=True)
    require(hashlib.sha256(data).hexdigest() == KEY_SHA256, f"SHA256 mismatch for {public_key}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(data)
        tmp.flush()
        os.link(tmp.name, path)


def verify(key, path):
    sig = path.with_name(path.name + ".sig")
    require(path.is_file() and sig.is_file(), f"Need both {path} and {sig}")
    subprocess.run(["gpgv", "--keyring", key.resolve(), sig, path], check=True)


def checksums(path):
    """Allow a subset download, but require an explicit digest for every file used."""
    result = {}
    for line in path.read_text().splitlines():
        match = re.fullmatch(r"([0-9a-f]{64}) [ *](?:\./)?(.+)", line)
        require(match and match[2] not in result, f"Invalid or duplicate entry in {path}")
        result[match[2]] = match[1]
    return result


def select(manifest, sums, board, version, role):
    require(manifest.get("schema_version") == 1 and manifest.get("board") == board
            and manifest.get("version") == version,
            f"Expected release {version} for {board}. Use a separate download directory per release and board.")
    files = manifest.get("files")
    require(isinstance(files, list), "Missing release file list")
    matches = [f for f in files if isinstance(f, dict) and f.get("role") == role]
    require(len(matches) == 1, f"Expected exactly one {role} archive for {board} {version}")
    item = matches[0]
    name = item.get("name", "")
    prefix = f"Debian-13-{role}-{board.upper()}-{version}-"
    require(isinstance(name, str) and re.fullmatch(re.escape(prefix) + r"[0-9]+\.tar\.gz", name),
            f"Unexpected {role} archive name: {name}")
    require(type(item.get("bytes")) is int and item["bytes"] > 0, f"Missing file size for {name}")
    require(name in sums and sums[name] == item.get("sha256"),
            f"SHA256SUMS and release-manifest.json disagree for {name}")
    return item


def fetch(args, role):
    board, version = args.board, args.release
    base = f"{ARCHIVE}/image/{board}/version/debian/{version}"
    dest = args.downloads or Path("build/downloads") / version / board
    # Offline caches may be mounted read-only. Never ignore an unexpected key in the cache.
    use_temp_key = args.offline and not os.path.lexists(dest / KEY)
    with (tempfile.TemporaryDirectory() if use_temp_key else nullcontext(dest)) as key_dir:
        key = Path(key_dir) / KEY
        install_key(key)
        for name in ("release-manifest.json", "SHA256SUMS"):
            for suffix in ("", ".sig"):
                download(dest / (name + suffix), base + "/" + name + suffix, args.offline)
            verify(key, dest / name)
    item = select(read_json(dest / "release-manifest.json"), checksums(dest / "SHA256SUMS"),
                  board, version, role)
    archive = dest / item["name"]
    # Construct the URL from the selected release. Do not follow a manifest's mirror URL.
    download(archive, base + "/" + archive.name, args.offline, item["sha256"])
    require(archive.stat().st_size == item["bytes"], f"Size mismatch for {archive}")
    print(f"Verified {archive} ({item['bytes']} bytes)", flush=True)
    return archive
