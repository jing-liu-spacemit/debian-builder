"""End-to-end file layout and offline checks, with a stub for detached signature verification."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import release
import source_kit as kits


class SourceKitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, HOME=str(self.home), PACKAGING_SOURCE_CACHE=str(self.home / "cache"))
        env.start()
        self.addCleanup(env.stop)
        self.key = self.home / "archive.gpg"
        self.key.write_bytes(b"fixture")
        key = patch.object(release, "KEY_SHA256", release.sha256(self.key))
        key.start()
        self.addCleanup(key.stop)
        verify = patch.object(release, "verify")
        self.verify = verify.start()
        self.addCleanup(verify.stop)
        self.args = argparse.Namespace(kit="firmware-k1", keyring=self.key, output=None, offline=True)

    def seed(self, kit):
        root = self.home / "debian-dev" / kit
        entries = []
        for name in sorted(kits.expected_files(kit)):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if name == "sources.json":
                path.write_text(json.dumps(dict(kit=kit, version="v1.0.1")))
            else:
                path.write_text(name)
            entries.append(release.sha256(path) + "  " + name + "\n")
        (root / "SHA256SUMS").write_text("".join(entries))
        (root / "SHA256SUMS.sig").write_bytes(b"signature fixture")
        return root

    def test_verify_one_board_at_a_time(self):
        for name in ("firmware-k1", "firmware-k3"):
            self.args.kit = name
            root = self.seed(name)
            with patch.object(release.subprocess, "run", side_effect=AssertionError("network")):
                kits.obtain(self.args)
            self.verify.assert_called_with(self.key, root / "SHA256SUMS")
            source = root / "sources" / name[-2:] / "firmware"
            self.assertFalse((root / "record-k1-edits.py").exists())
            self.assertTrue((source / "edk2-spacemit.copyright").is_file())
            for extra in ("esos-lite.bundle", "esos.copyright"):
                self.assertEqual((source / extra).is_file(), name == "firmware-k3")

    def test_incomplete_sources_or_stale_script_rejected_before_download(self):
        root = self.seed(self.args.kit)
        sums = root / "SHA256SUMS"
        original = sums.read_text()
        for change in (original + "0" * 64 + "  record-k1-edits.py\n",
                       "".join(line for line in original.splitlines(True) if ".copyright" not in line)):
            sums.write_text(change)
            with self.assertRaisesRegex(ValueError, "firmware-k1"):
                kits.obtain(self.args)

    def test_verify_signature_before_using_the_list(self):
        root = self.seed(self.args.kit)
        (root / "SHA256SUMS").write_text("invalid")
        self.verify.side_effect = ValueError("signature refused")
        with self.assertRaisesRegex(ValueError, "signature refused"):
            kits.obtain(self.args)

    def test_foreign_board_or_extra_entry_is_rejected(self):
        self.args.output = self.seed("firmware-k3")
        with self.assertRaisesRegex(ValueError, "firmware-k1"):
            kits.obtain(self.args)
        self.args.kit = "firmware-k3"
        with (self.args.output / "SHA256SUMS").open("a") as out:
            out.write("0" * 64 + "  ../extra\n")
        with self.assertRaisesRegex(ValueError, "firmware-k3"):
            kits.obtain(self.args)

    def test_partial_or_changed_download_does_not_pass(self):
        root = self.seed(self.args.kit)
        readme = root / "README.md"
        readme.write_text("changed")
        with self.assertRaisesRegex(ValueError, "mismatch"):
            kits.obtain(self.args)
        readme.unlink()
        with self.assertRaisesRegex(ValueError, "Missing offline input"):
            kits.obtain(self.args)
        self.args.offline = False
        with patch.object(release.subprocess, "run") as http:
            def serve(cmd, stdout):
                self.assertEqual(cmd[-1], "https://archive.spacemit.com/debian/integration/v1.0.1/firmware-k1/README.md")
                stdout.write(b"README.md")
                stdout.flush()
                return argparse.Namespace(returncode=0)
            http.side_effect = serve
            kits.obtain(self.args)
            self.assertEqual(http.call_count, 1)

    def test_kernel_cache_is_an_independent_copy_and_never_overwritten(self):
        self.args.kit = "kernel-k3"
        root = self.seed(self.args.kit)
        orig = root / kits.K3_ORIG
        target = self.home / "cache/orig" / orig.name
        real = release.read_json
        recipe = {"commit": "a", "orig_tarball": {"sha256": release.sha256(orig), "commit": "b"}}
        with patch.object(release, "read_json", side_effect=lambda path: real(path) if path.parent == root else recipe):
            with self.assertRaisesRegex(ValueError, "recipe differ"):
                kits.obtain(self.args)
            self.assertFalse(target.exists())
            recipe["commit"] = "b"
            kits.obtain(self.args)
            kits.obtain(self.args)
            self.assertEqual(target.read_bytes(), orig.read_bytes())
            target.write_bytes(b"local cache")
            with self.assertRaisesRegex(ValueError, "conflicting cache"):
                kits.obtain(self.args)
            self.assertEqual(target.read_bytes(), b"local cache")
            self.assertEqual(orig.read_text(), kits.K3_ORIG)


if __name__ == "__main__":
    unittest.main()
