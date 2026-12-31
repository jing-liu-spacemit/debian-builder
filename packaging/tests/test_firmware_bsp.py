"""Use local release tags, synthetic payloads and the normal build and pack commands."""
import json
import os
import subprocess
import unittest

if __package__:
    from .test_firmware_git import GitFixture, commit, git, put, sha256, sums
else:
    from test_firmware_git import GitFixture, commit, git, put, sha256, sums


class TaggedFirmware(GitFixture, unittest.TestCase):
    def prepare(self, board="k3", part="u-boot"):
        self.fixture(board, part)
        self.output = self.work / "build" / part
        os.environ["OUTPUT"] = str(self.output.parent)
        self.tag = board + "-release"
        if board == "k3":
            git(self.source, "-c", "user.name=Fixture", "-c", "user.email=test@example.org",
                "tag", "-a", self.tag, "-m", "release")
        else:
            git(self.source, "tag", self.tag)
        self.layer = self.builder / f"packaging/patch-layer/bsp/{part}/{board}"
        self.object = git(self.source, "rev-parse", self.tag)
        name = "uboot-2022.10" if part == "u-boot" else "opensbi"
        put(self.layer / "source.json", json.dumps(dict(repository="https://github.com/spacemit-com/" + name,
            tag=self.tag, tag_object=self.object, commit=self.rev)))
        put(self.layer / "source.patch", r"""--- a/input.c
+++ b/input.c
@@ -1 +1 @@
-selected
\ No newline at end of file
+patched
""")
        self.builder_rev = commit(self.builder)
        self.options = ["--from-git", self.source, "--bsp-tag", self.tag, "--offline"]

    def pack_preview(self, error):
        proc = subprocess.run([self.builder / "builder", "pack-firmware", self.board, "--workspace", self.work,
                               "--replace", self.part, "--dry-run"], cwd=self.builder, text=True, capture_output=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(error, proc.stderr)

    def test_annotated_uboot_tag_ignores_uncommitted_edits_and_all_signing_inputs(self):
        self.prepare()
        put(self.source / "input.c", "keep this")
        git(self.source, "add", "input.c")
        before = git(self.source, "ls-files", "--stage")
        objects = git(self.source, "count-objects", "-v")
        self.invoke(*self.options)
        self.assertEqual(git(self.source, "ls-files", "--stage"), before)
        self.assertEqual(git(self.source, "count-objects", "-v"), objects)
        self.assertEqual((self.source / "input.c").read_text(), "keep this")
        self.assertEqual((self.output / "FSBL.bin").read_text(), "patched\n")
        data = json.loads((self.output / "BUILD-INPUTS.json").read_text())
        self.assertNotEqual(self.object, self.rev)
        self.assertEqual(data["tag_object"], self.object)
        self.assertEqual(data["source_commit"], self.rev)
        self.assertEqual(data["reference_sha256"], sha256(self.work / "reference/SHA256SUMS"))
        self.assertEqual(data["patch_tree"], git(self.builder, "rev-parse",
                                                   "HEAD:packaging/patch-layer/bsp/u-boot/k3"))
        # Replacing the annotated tag with a lightweight tag must fail even if the commit agrees.
        git(self.source, "tag", "-f", self.tag, self.rev)
        self.assertIn("pinned object", self.invoke(*self.options, ok=False))

    def test_lightweight_tag_build_from_offline_cache(self):
        self.prepare("k1", "opensbi")
        os.environ["PACKAGING_SOURCE_CACHE"] = str(self.root)
        git(self.root, "clone", "-q", "--bare", str(self.source), f"opensbi-k1-{self.rev}.git")
        self.invoke("--offline", "--bsp-tag", self.tag)
        self.assertEqual((self.output / "build/platform/generic/firmware/fw_dynamic.itb").read_text(), "patched\n")
        self.assertEqual(self.object, self.rev)

    def test_preview_and_invalid_requests_do_not_create_a_cache_or_build(self):
        self.prepare()
        self.assertIn("Would fetch", self.invoke("--dry-run", "--bsp-tag", self.tag))
        self.assertIn("Missing repository", self.invoke("--offline", "--bsp-tag", self.tag, ok=False))
        self.invoke(*self.options, "--commit", self.rev, ok=False)
        self.invoke(*self.options, part="edk2", ok=False)
        self.invoke(*self.options, part="all", ok=False)
        self.invoke("--bsp-tag", "k1-release", ok=False)
        self.assertFalse((self.root / ".cache").exists())
        self.assertFalse(self.output.parent.exists())

    def test_uncached_preview_shows_the_same_versions_as_the_local_tag(self):
        self.prepare()
        os.environ["K3_SPL_RELEASE_VERSION"] = "23"
        preview = self.invoke("--dry-run", "--bsp-tag", self.tag)
        self.assertIn("Would fetch", preview)
        local = self.invoke("--dry-run", *self.options)
        for output in (preview, local):
            self.assertIn("K3_SPL_RELEASE_VERSION=23 K3_BOOTINFO_RELEASE_VERSION=65541", output)
        self.assertFalse(self.output.parent.exists())

    def test_pack_checks_patch_identity_and_payload_digest(self):
        self.prepare()
        # A synthetic layout only needs to include these two payloads to reach the input checks.
        reference = self.work / "reference"
        meta = reference / "firmware-bundle.json"
        data = json.loads(meta.read_text())
        for path in ("factory/FSBL.bin", "u-boot.itb"):
            put(reference / path, "base")
            data["files"].append(dict(path=path, bytes=4, sha256=sha256(reference / path)))
        put(meta, json.dumps(data))
        sums(reference)
        self.invoke(*self.options)
        put(self.output / "u-boot.itb", "unexpected")
        self.pack_preview("Changed output")
        put(self.layer / "source.patch", "another patch")
        self.pack_preview("Commit your changes")
        commit(self.builder)
        self.pack_preview("Source or packaging changed")

    def test_patch_cannot_restore_vendor_packaging(self):
        self.prepare()
        put(self.layer / "source.patch", """--- /dev/null
+++ b/debian/control
@@ -0,0 +1 @@
+foreign
""")
        commit(self.builder)
        self.assertIn("out of source.patch", self.invoke(*self.options, ok=False))
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
