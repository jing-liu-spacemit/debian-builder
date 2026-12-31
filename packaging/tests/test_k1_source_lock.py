"""Exercise the K1 EDK2 source lock in a real, isolated Git build copy."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


RULES = Path(__file__).resolve().parents[1] / "edk2-spacemit/k1/debian"
COMPONENTS = ("edk2", "edk2-platforms")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def tree_digest(directory):
    # Independently describe the fixture's regular files and relative links.
    entries = []
    for path in sorted(directory.rglob("*")):
        name = path.relative_to(directory).as_posix()
        if path.is_symlink():
            entries.append([name, "symlink", os.readlink(path)])
        elif path.is_file():
            entries.append([name, "100644", digest(path.read_bytes())])
    return digest(json.dumps(entries, separators=(",", ":")).encode())


class K1SourceLock(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "build-copy"
        self.root.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q", "--template=")
        (self.root / ".gitignore").write_text("*.o\n")
        self.nested = []
        for i in range(13):
            component = COMPONENTS[0] if i < 12 else COMPONENTS[1]
            path = self.root / component / "Library" / f"dep{i:02}"
            path.mkdir(parents=True)
            (path / "dep.h").write_text(f"#define VALUE {i}\n")
            self.nested.append(path)
        self.source = self.root / "edk2/entry.c"
        self.source.write_text("int board;\n")
        self.base = self.commit()

        # Only the build copy has packaging. No original builder history is needed.
        vendor = self.root / "debian/vendor"
        vendor.mkdir(parents=True)
        for name in ("record-k1-edits.py", "verify-k1-source.py"):
            shutil.copyfile(RULES / name, vendor.parent / name)
        self.lock = vendor / "k1-source-lock.json"
        self.original = self.expected_lock()
        self.lock.write_text(json.dumps(self.original))
        for name, row in self.original["components"].items():
            (vendor / name).write_text(f"Repository: {row['repository']}\nCommit: {row['commit']}\n")

    def expected_lock(self):
        def imported(path, number):
            return dict(repository=path.name + "/", commit=f"{number:040x}",
                        archive_bytes=100 + number, archive_sha256=digest(str(number).encode()),
                        materialized_tree_sha256=tree_digest(path))

        components = {name: dict(imported(self.root / name, i), upstream_tree=f"{i + 30:040x}")
                      for i, name in enumerate(COMPONENTS, 1)}
        rows = [dict(imported(path, i), component=path.parents[1].name,
                     path=path.relative_to(path.parents[1]).as_posix())
                for i, path in enumerate(self.nested, 3)]
        return dict(schema_version=1, scope="k1_committed_vendor_source", components=components,
                    submodules=rows)

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, env=self.env, text=True).strip()

    def commit(self):
        self.git("add", "--", ".gitignore", *COMPONENTS)
        self.git("-c", "user.name=Fixture", "-c", "user.email=test@example.org",
                 "commit", "--no-gpg-sign", "-qm", "K1 source")
        return self.git("rev-parse", "HEAD")

    def invoke(self, name, *args):
        return subprocess.run([sys.executable, "-B", "debian/" + name, *args], cwd=self.root,
                              env=self.env, text=True, capture_output=True)

    def rejected(self, commit):
        before = self.lock.read_bytes()
        result = self.invoke("record-k1-edits.py", "--source-commit", commit)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertTrue(result.stderr.strip(), "No reason given for rejecting the build copy")
        self.assertEqual(self.lock.read_bytes(), before)

    def test_refresh_only_materialized_digests_and_record_local_commit(self):
        initial = self.invoke("verify-k1-source.py")
        self.assertEqual(initial.returncode, 0, initial.stderr)
        self.source.write_text("int local_board;\n")
        (self.nested[0] / "dep.h").write_text("#define VALUE 42\n")
        (self.nested[-1] / "alias.h").symlink_to("dep.h")
        revision = self.commit()
        self.assertNotEqual(self.invoke("verify-k1-source.py").returncode, 0)
        result = self.invoke("record-k1-edits.py", "--source-commit", revision)
        self.assertEqual(result.returncode, 0, result.stderr)
        expected = self.expected_lock()
        expected["local_source_commit"] = revision
        self.assertEqual(json.loads(self.lock.read_bytes()), expected)
        changed = [i for i, row in enumerate(expected["submodules"])
                   if row != self.original["submodules"][i]]
        self.assertEqual(changed, [0, 12])
        verified = self.invoke("verify-k1-source.py")
        self.assertEqual(verified.returncode, 0, verified.stderr)
        report = json.loads(verified.stdout)
        self.assertEqual(report, json.loads(result.stdout.splitlines()[-1]))
        self.assertTrue(report["passed"])
        self.assertEqual((report["components"], report["submodule_paths"]), (2, 13))
        self.assertEqual(report["source_lock_sha256"], digest(self.lock.read_bytes()))
        self.assertEqual(self.git("rev-parse", "HEAD"), revision)
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no"), "")
        self.rejected(revision)

    def test_verifier_compares_vendor_identity(self):
        vendor = self.lock.parent / "edk2"
        vendor.write_text(f"Repository: edk2/\nCommit: {self.base}\n")
        result = self.invoke("verify-k1-source.py")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("vendor identity", result.stderr)

    def test_mismatched_vendor_metadata_preserves_lock_for_retry(self):
        vendor = self.lock.parent / "edk2-platforms"
        original = vendor.read_bytes()
        vendor.write_text(f"Repository: edk2-platforms/\nCommit: {self.base}\n")
        self.source.write_text("int local_board;\n")
        revision = self.commit()
        self.rejected(revision)
        vendor.write_bytes(original)
        retry = self.invoke("record-k1-edits.py", "--source-commit", revision)
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(json.loads(self.lock.read_bytes())["local_source_commit"], revision)

    def test_verifier_checks_nested_tree_even_when_parent_matches(self):
        (self.nested[-1] / "dep.h").write_text("int changed;\n")
        lock = self.expected_lock()
        lock["submodules"][-1] = self.original["submodules"][-1]
        self.lock.write_text(json.dumps(lock))
        result = self.invoke("verify-k1-source.py")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Library/dep12", result.stderr)

    def test_uncommitted_or_staged_edits(self):
        self.source.write_text("int pending;\n")
        self.rejected(self.base)
        self.git("add", "edk2/entry.c")
        self.rejected(self.base)

    def test_untracked_and_ignored_files_in_vendor_sources(self):
        for filename in ("local.h", "ignored.o"):
            with self.subTest(filename=filename):
                extra = self.nested[-1] / filename
                extra.write_text("extra\n")
                self.rejected(self.base)
                extra.unlink()

    def test_selected_commit_must_match_head(self):
        self.source.write_text("int other;\n")
        self.commit()
        self.rejected(self.base)

    def test_tracked_packaging_is_not_a_separate_build_copy(self):
        self.git("add", "--", "debian")
        self.rejected(self.commit())

    def test_missing_nested_source_record(self):
        self.original["submodules"].pop()
        self.lock.write_text(json.dumps(self.original))
        self.rejected(self.base)

    def test_redirected_lock_file(self):
        outside = self.root.parent / "outside.json"
        self.lock.rename(outside)
        self.lock.symlink_to(outside)
        self.rejected(self.base)

    def test_committed_link_redirects_nested_source(self):
        outside = self.root.parent / "outside"
        self.nested[0].rename(outside)
        self.nested[0].symlink_to(outside, target_is_directory=True)
        self.rejected(self.commit())

    def test_committed_relative_link_escapes_build_copy(self):
        outside = self.root.parent / "outside.h"
        outside.write_text("int external;\n")
        link = self.nested[0] / "alias.h"
        link.symlink_to(os.path.relpath(outside, link.parent))
        self.rejected(self.commit())


if __name__ == "__main__":
    unittest.main()
