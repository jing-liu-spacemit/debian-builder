"""Local Git bundles and a stand-in package build. No downloads, dpkg or board required."""
from contextlib import ExitStack, redirect_stdout
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

runpy.run_path(str(Path(__file__).resolve().parents[2] / "builder"))
import firmware
import firmware_pack
from release import sha256


def put(path, text, executable=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if executable:
        path.chmod(0o755)


def commit(repo):
    firmware.git(repo, "add", "--all")
    firmware.git(repo, "-c", "user.name=Fixture", "-c", "user.email=test@example.org",
                 "commit", "--no-gpg-sign", "-qm", "local change")
    return firmware.git(repo, "rev-parse", "HEAD")


def sums(root):
    put(root / "SHA256SUMS", "".join(f"{sha256(p)}  {p.relative_to(root)}\n"
        for p in root.rglob("*") if p.is_file() and p.name != "SHA256SUMS"))


class SplitFirmware(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.builder = self.root / "builder"
        self.kit = self.root / "kit"
        self.work = self.root / "work"
        self.work.mkdir()
        context = ExitStack()
        self.addCleanup(context.close)
        context.enter_context(redirect_stdout(io.StringIO()))
        for module in (firmware, firmware_pack):
            context.enter_context(patch.object(module, "BUILDER", self.builder))
        context.enter_context(patch.object(firmware, "verify"))
        tools = self.root / "tools"
        put(tools / "dpkg", "#!/bin/sh\necho riscv64\n", True)
        put(tools / "dpkg-parsechangelog", "#!/bin/sh\ncat debian/changelog\n", True)
        put(tools / "dpkg-buildpackage", """#!/bin/sh
set -eu
test -x debian/rules && test -f debian/control
test -f include.h && test ! -e local.o && test ! -e debian/local.o
test ! -f .git/objects/info/alternates
test -z "$(git status --porcelain --untracked-files=no)"
test -z "${K3_PACKAGE_SOURCE_COMMIT:-}" || exit 12
git rev-parse HEAD > ../test.deb
echo metadata > ../test.changes
echo metadata > ../test.buildinfo
if test -f debian/vendor/k1-source-lock.json; then
    test "$(cat debian/copyright)" = "license"
    mkdir -p debian/k1-edk2-logs
    echo diagnostics > debian/k1-edk2-logs/round-01.log
    test ! -f stop-build
    mkdir -p debian/.firmware
    cp debian/vendor/k1-source-lock.json debian/.firmware/k1-build-verification.json
    cp include.h edk2.itb
elif test -f u-boot.c; then
    cp include.h FSBL.bin
    cp include.h u-boot.itb
else
    mkdir -p build/platform/generic/firmware
    cat include.h debian/control > build/platform/generic/firmware/fw_dynamic.itb
fi
""", True)
        context.enter_context(patch.dict(os.environ, PATH=f"{tools}:{os.environ['PATH']}",
                                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                                        K3_PACKAGE_SOURCE_COMMIT="old-value"))

    def fixture(self, part="opensbi", board="k3", *, mixed=False):
        self.args = SimpleNamespace(board=board, component=part, dry_run=False, setup=False, jobs=1,
                                    workspace=self.work, cross=False)
        self.repo = firmware.SOURCES[part]
        self.source = self.work / self.repo
        self.output = self.work / "build" / self.repo
        self.rules = self.builder / "packaging" / self.repo / board / "debian"
        self.base = self.kit / "sources" / board / "firmware"
        self.base.mkdir(parents=True)
        ref = self.work / "reference"
        put(ref / "firmware-bundle.json", json.dumps(dict(scope=f"{board}_nor_firmware_flash_bundle",
                                                        files=[], minimum_nor_bytes=4096)))
        put(ref / "build-receipts/opensbi_receipt.json", '{"release_version":18}')
        put(ref / "build-receipts/uboot_receipt.json",
            '{"spl_release_version":16,"components":{"bootinfo":{"release_version":65541}}}')
        sums(ref)
        upstream = self.root / "upstream"
        for root in (self.builder, upstream):
            root.mkdir()
            firmware.git(root, "init", "-q")
            put(root / ".gitignore", "*.o\n")
        put(upstream / "include.h", "original\n")
        put(upstream / ".gitattributes", "include.h export-ignore\n")
        put(self.rules / "control", "package\n")
        put(self.rules / ".gitattributes", "control export-ignore\n")
        put(self.rules / "rules", "#!/bin/sh\n", True)
        if mixed:
            put(upstream / "debian/rules", "#!/bin/sh\n", True)
            put(upstream / "debian/control", "local\n")
        if part == "u-boot":
            put(upstream / "u-boot.c", "main\n")
        if part == "edk2":
            for directory in ("edk2", "edk2-platforms"):
                put(upstream / directory / "code.c", "source\n")
            put(self.base / firmware.EDK2_COPYRIGHT, "license\n")
            put(self.rules / "changelog", "0.0.25+spacemitk1\n")
            put(self.rules / "vendor/k1-source-lock.json", '"upstream"\n')
            put(self.rules / "record-k1-edits.py", """import json, pathlib, sys
assert sys.argv[1] == "--source-commit"
pathlib.Path("debian/vendor/k1-source-lock.json").write_text(json.dumps(sys.argv[2]))
""")
        commit(self.builder)
        rev = commit(upstream)
        firmware.git(upstream, "bundle", "create", self.base / (self.repo + ".bundle"), "--all")
        self.mapping = dict(original="a" * 40, published=rev,
                            packaging_tree=firmware.git(self.builder, "rev-parse",
                                                        "HEAD:" + str(self.rules.relative_to(self.builder))))

    def checkout(self):
        put(self.base / "commits.json", json.dumps({self.repo: self.mapping}))
        sums(self.kit)
        firmware.checkout(self.kit, self.args.board, None, {self.repo: self.mapping["original"]}, self.work)

    def build(self, preview=False):
        self.args.dry_run = preview
        firmware.build(self.args, self.fail, self.fail)

    def payload(self, part=None):
        name = firmware.COMPONENTS[part or self.args.component][0]
        return firmware_pack.built_payload(self.work, self.args.board, name)

    def test_export_from_worktree_dotgit_and_bare_without_changing_the_index(self):
        upstream = self.root / "vendor"
        upstream.mkdir()
        firmware.git(upstream, "init", "-q")
        put(upstream / "debian/rules", "old\n")
        put(upstream / "nested/debian/rules", "keep\n", True)
        put(upstream / "debian-dist/file", "keep\n")
        put(upstream / ".gitattributes", "include.h export-ignore\n")
        put(upstream / "include.h", "public\n")
        (upstream / "header").symlink_to("include.h")
        rev = commit(upstream)
        put(upstream / "include.h", "staged edits\n")
        firmware.git(upstream, "add", "include.h")
        put(upstream / "include.h", "worktree edits\n")
        bare = self.root / "upstream.git"
        firmware.git(self.root, "clone", "--bare", "-q", "--no-local", upstream, bare)
        index = upstream / ".git/index"
        before = sha256(index), index.stat().st_mtime_ns
        for num, repo in enumerate((upstream, upstream / ".git", bare)):
            with self.subTest(repo=repo):
                dest = self.root / f"result{num}"
                firmware.export_tree(repo, rev, dest, exclude_debian=True)
                self.assertFalse((dest / "debian").exists() or (dest / ".git").exists())
                self.assertTrue((dest / "header").is_symlink())
                self.assertEqual((dest / "header").read_text(), "public\n")
                self.assertTrue(os.access(dest / "nested/debian/rules", os.X_OK))
                self.assertTrue((dest / "debian-dist/file").is_file())
                with self.assertRaisesRegex(ValueError, "empty directory"):
                    firmware.export_tree(repo, rev, dest)
        self.assertEqual(before, (sha256(index), index.stat().st_mtime_ns))
        self.assertEqual((upstream / "include.h").read_text(), "worktree edits\n")
        self.assertFalse((bare / "index").exists())

    def test_split_build_committed_changes_and_read_only_preview(self):
        self.fixture()
        self.checkout()
        for root in (self.source, self.rules):
            put(root / "local.o", "unrelated\n")
        put(self.source / "include.h", "custom\n")
        with self.assertRaisesRegex(ValueError, "Commit your changes"):
            self.build()
        rev = commit(self.source)
        put(self.rules / "control", "custom package\n")
        with self.assertRaisesRegex(ValueError, "Commit your packaging"):
            self.build()
        builder = commit(self.builder)

        def snapshot():
            return {p: p.stat().st_mtime_ns for root in (self.work, self.builder) for p in root.rglob("*")}
        before = snapshot()
        self.build(preview=True)
        self.assertEqual(snapshot(), before)
        self.assertFalse(self.output.parent.exists())
        self.build()
        self.assertEqual(self.payload().read_text(), "custom\ncustom package\n")
        self.assertEqual((self.output / "test.deb").read_text().strip(), rev)
        record = json.loads((self.output / "BUILD-INPUTS.json").read_text())
        self.assertEqual(record["builder_commit"], builder)
        self.assertEqual(record["source_commit"], rev)
        self.assertFalse((self.output / "debian").exists() or (self.source / "debian").exists())
        self.assertFalse((self.output / ".git").exists())
        self.assertEqual(before, {p: t for p, t in snapshot().items() if self.output.parent not in (p, *p.parents)})
        put(self.builder / "README", "unrelated\n")
        commit(self.builder)
        self.payload()
        put(self.rules / "control", "changed again\n")
        commit(self.builder)
        with self.assertRaisesRegex(ValueError, "packaging changed"):
            self.payload()

    def test_retry_preserves_previous_results_and_never_reuses_failed_outputs(self):
        self.fixture("u-boot")
        self.checkout()
        put(self.output / "notes", "private\n")
        with self.assertRaisesRegex(ValueError, "Move .* aside"):
            self.build()
        self.assertEqual((self.output / "notes").read_text(), "private\n")
        self.output.rename(self.root / "saved")
        self.build()
        self.assertEqual(self.payload("loader").read_text(), "original\n")
        self.payload("spl").write_text("edited\n")
        with self.assertRaisesRegex(ValueError, "Changed output"):
            self.payload("spl")
        with patch.object(firmware, "build_package", side_effect=ValueError("interrupted")):
            with self.assertRaisesRegex(ValueError, "interrupted"):
                self.build()
        self.assertFalse(self.output.exists())
        saved, = self.output.parent.glob("previous-*/u-boot/FSBL.bin")
        self.assertEqual(saved.read_text(), "edited\n")
        put(self.source / "u-boot.itb", "leftover\n")
        with self.assertRaises(ValueError):
            self.payload("loader")
        (self.source / "u-boot.itb").unlink()
        with self.assertRaisesRegex(ValueError, "No completed build"):
            self.payload("loader")
        self.build()
        self.assertEqual(self.payload("spl").read_text(), "original\n")
        self.assertEqual(len(list(self.output.parent.glob("*.log"))), 2)

    def test_pack_replaces_only_from_the_verified_result(self):
        self.fixture()
        self.checkout()
        self.build()
        name = firmware.COMPONENTS["opensbi"][1]
        args = SimpleNamespace(board="k3", output=self.root / "flash.tar.gz", workspace=self.work,
                               dry_run=True, replace=["opensbi"], layout=None, flash_bytes=None)
        files = {name: self.root / "reference.itb"}
        with patch.object(firmware_pack, "reference", return_value=(files, 4096)), \
                patch.object(firmware_pack, "validate"):
            firmware_pack.pack(args)
            self.assertEqual(files[name], self.payload())
            self.assertFalse(args.output.exists())
            (self.work / firmware.SOURCE_MAP).unlink()
            with self.assertRaisesRegex(ValueError, "Missing .*firmware-sources.json"):
                firmware_pack.pack(args)

    def test_unrelated_source_or_packaging_cannot_replace_pinned_history(self):
        self.fixture()
        self.checkout()
        for root, path in ((self.source, self.source / "include.h"), (self.builder, self.rules / "control")):
            with self.subTest(root=root):
                original = firmware.git(root, "rev-parse", "HEAD")
                firmware.git(root, "checkout", "-q", "--orphan", "unrelated")
                put(path, "different source\n")
                commit(root)
                with self.assertRaisesRegex(ValueError, "or a commit based on it"):
                    self.build(preview=True)
                firmware.git(root, "checkout", "-q", "--detach", original)
        self.assertFalse(self.output.parent.exists())

    def test_k1_lock_is_updated_only_inside_temporary_build_after_local_commit(self):
        self.fixture("edk2", "k1")
        self.checkout()
        self.build()
        report = self.output / "k1-build-verification.json"
        self.assertEqual(json.loads(report.read_text()), "upstream")
        put(self.source / "include.h", "local edits\n")
        rev = commit(self.source)
        with self.assertRaisesRegex(ValueError, "Source or packaging changed"):
            self.payload()
        self.build()
        self.assertEqual(json.loads(report.read_text()), rev)
        self.assertEqual(json.loads((self.rules / "vendor/k1-source-lock.json").read_text()), "upstream")
        self.assertFalse((self.source / "debian").exists())
        self.assertEqual(self.payload().read_text(), "local edits\n")
        put(self.source / "stop-build", "stop\n")
        commit(self.source)
        with patch("sys.stderr", io.StringIO()), self.assertRaisesRegex(ValueError, "edk2 build failed"):
            self.build()
        rounds = list(self.output.parent.glob("*.rounds/round-01.log"))
        self.assertEqual(len(rounds), 3)
        self.assertTrue(all(path.read_text().strip() == "diagnostics" for path in rounds))
        self.assertFalse(self.output.exists())
        put(self.work / firmware.EDK2_COPYRIGHT, "tampered\n")
        with self.assertRaisesRegex(ValueError, "Restore .*copyright"):
            self.build()

    def test_reject_mixed_source_and_recipe(self):
        self.fixture(mixed=True)
        with self.assertRaisesRegex(ValueError, "Unexpected debian"):
            self.checkout()

    def test_edk2_needs_the_copyright_from_the_verified_kit(self):
        self.fixture("edk2", "k1")
        (self.base / firmware.EDK2_COPYRIGHT).unlink()
        with self.assertRaisesRegex(ValueError, "Missing .*copyright"):
            self.checkout()

    def test_reject_mismatched_packaging_before_cloning(self):
        self.fixture()
        self.mapping["packaging_tree"] = "a" * 40
        with self.assertRaisesRegex(ValueError, "Wrong packaging_tree"):
            self.checkout()
        self.assertFalse(self.source.exists())

    def test_older_kit_preserves_source_packaging(self):
        self.fixture(mixed=True)
        del self.mapping["packaging_tree"]
        self.checkout()
        self.assertFalse((self.work / firmware.SOURCE_MAP).exists())
        self.assertTrue((self.source / "debian/control").is_file())
