"""Exercise the real packaging import with tiny local source archives."""
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kernel_packaging as package


def archive(path, files):
    with tarfile.open(path, "w:gz" if path.suffix == ".gz" else "w:xz") as out:
        for name, body in files.items():
            entry = tarfile.TarInfo(name)
            if isinstance(body, str):
                entry.type, entry.linkname = tarfile.SYMTYPE, body
                out.addfile(entry)
            else:
                entry.size = len(body)
                entry.mode = 0o755 if name == "debian/rules" else 0o644
                out.addfile(entry, BytesIO(body))
    return dict(name=path.name, url="https://example.invalid/" + path.name, sha256=package.sha256(path))


class PackagingTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cache = self.root / "packaging"
        self.cache.mkdir()
        self.archive = self.cache / "linux.tar.xz"
        linux = archive(self.archive, {
            "debian/rules": b"rules\n",
            "debian/changelog": b"history\n",
            "debian/changelog.old": b"old\n",
            "debian/control": b"generated",
            "debian/certs/ci-test-sign/ci-test-sign-key.pem": b"omit",
            "debian/lib/base": b"base\n",
            "debian/bin/original": "../lib/base",
        })
        stub = archive(self.cache / "stub.tar.gz", {"stub/driver": b"input\n", "stub/unneeded": b"skip"})
        (self.root / "upstream.json").write_text(json.dumps(dict(k1=linux, k3=linux, stubble=stub)))
        (self.root / "stubble.COPYRIGHT").write_bytes(b"license\n")
        (self.root / "stubble.patch").write_text(
            "--- a/debian/lib/stubble/driver\n+++ b/debian/lib/stubble/driver\n@@ -1 +1 @@\n-input\n+fixed\n")
        for board in ("k1", "k3"):
            path = self.root / board
            dest = path / "debian/lib/stubble"
            dest.mkdir(parents=True)
            (dest / "SOURCE.json").write_text(json.dumps({"sha256": {"driver": sha256(b"fixed\n").hexdigest()}}))
            (path / "debian/changelog").write_bytes(b"local\n")
            (path / "debian.patch").write_text("--- a/debian/lib/base\n+++ b/debian/lib/base\n@@ -1 +1 @@\n-base\n+new\n")
        for replacement in (patch.object(package, "LINUX", self.root),
                            patch.dict(os.environ, PACKAGING_SOURCE_CACHE=str(self.root))):
            replacement.start()
            self.addCleanup(replacement.stop)

    def test_offline_import_and_board_link_behaviour(self):
        for board in ("k1", "k3"):
            result = self.root / ("out-" + board)
            files = package.fetch(board, True)
            package.assemble(board, files, result)
            self.assertEqual((result / "changelog").read_bytes(), b"local\nhistory\n")
            self.assertEqual((result / "changelog.old").read_bytes(), b"old\n")
            self.assertTrue(os.access(result / "rules", os.X_OK))
            self.assertFalse((result / "control").exists())
            self.assertFalse((result / "certs").exists())
            self.assertFalse((result / "lib/stubble/unneeded").exists())
            self.assertEqual((result / "lib/stubble/driver").read_bytes(), b"fixed\n")
            self.assertEqual((result / "bin/original").is_symlink(), board == "k3")
            self.assertEqual((result / "bin/original").read_bytes(), b"new\n" if board == "k3" else b"base\n")
            with self.assertRaisesRegex(ValueError, "already exists"):
                package.assemble(board, files, result)

    def test_missing_or_corrupt_cache_never_uses_network_offline(self):
        with patch.object(subprocess, "run", side_effect=AssertionError("network access")):
            self.archive.write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "SHA256"):
                package.fetch("k1", True)
            self.archive.unlink()
            with self.assertRaisesRegex(ValueError, "Missing offline"):
                package.fetch("k3", True)

    def test_wrong_stubble_hash_publishes_nothing(self):
        dest = self.root / "out"
        path = self.root / "k3/debian/lib/stubble/SOURCE.json"
        path.write_text(json.dumps({"sha256": {"driver": "0" * 64}}))
        with self.assertRaisesRegex(ValueError, "Unexpected stubble"):
            package.assemble("k3", package.fetch("k3", True), dest)
        self.assertFalse(dest.exists())

    def test_digest_is_required_even_with_a_populated_cache(self):
        manifest = self.root / "upstream.json"
        pins = json.loads(manifest.read_text())
        pins["k3"]["sha256"] = ""
        manifest.write_text(json.dumps(pins))
        with self.assertRaisesRegex(ValueError, "Invalid SHA256"):
            package.fetch("k3", True)

    def test_archive_link_cannot_escape_the_debian_tree(self):
        dest = self.root / "out"
        files = package.fetch("k3", True)
        archive(self.archive, {"debian/rules": b"valid", "debian/redirect": "../../upstream.json"})
        with self.assertRaisesRegex(ValueError, "Unexpected link"):
            package.assemble("k3", files, dest)
        self.assertFalse(dest.exists())

    def test_archive_cannot_write_through_parent(self):
        dest = self.root / "out"
        files = package.fetch("k3", True)
        archive(self.archive, {"debian/../../outside": b"escape"})
        with self.assertRaises(tarfile.FilterError):
            package.assemble("k3", files, dest)
        self.assertFalse((self.root / "outside").exists())
        self.assertFalse(dest.exists())
