"""Exercise the local firmware CLI in isolated Git repositories with a fake package build."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from .test_firmware_split import commit, firmware, firmware_pack, put, sha256, sums
else:
    from test_firmware_split import commit, firmware, firmware_pack, put, sha256, sums

ROOT = Path(__file__).resolve().parents[2]
git = firmware.git


class GitFixture:
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.builder, self.source, self.work = (self.root / p for p in ("builder", "vendor", "work"))
        tools = self.root / "tools"
        env = patch.dict(os.environ, PATH=f"{tools}:{os.environ['PATH']}", HOME=str(self.root),
                         GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", clear=True)
        env.start()
        self.addCleanup(env.stop)
        for repo in (self.builder, self.source):
            repo.mkdir()
            git(repo, "init", "-q")
        shutil.copy2(ROOT / "builder", self.builder / "builder")
        shutil.copytree(ROOT / "packaging/lib", self.builder / "packaging/lib")
        put(tools / "dpkg", "#!/bin/sh\necho amd64\n", True)
        put(tools / "dpkg-parsechangelog", "#!/bin/sh\nset -eu\ntest \"$*\" = '-S Timestamp'\ncat debian/changelog\n", True)
        put(tools / "dpkg-buildpackage", """#!/usr/bin/env python3
from pathlib import Path
from os import environ as env
import sys
assert '-ariscv64' in sys.argv and '-j2' in sys.argv
assert Path.cwd().is_relative_to(Path(env['OUTPUT']))
assert not Path('.git').exists() and not Path('untracked').exists()
assert 'KEY_DIR' not in env and not list(Path('.').rglob('placeholder'))
assert not Path('tools/binman/test/230_dev.key').exists()
assert Path('nested/debian/keep').is_file()
assert not Path('debian/factory').exists() and Path('debian/control').read_text() == 'builder'
assert env[env['BOARD'].upper() + '_PACKAGE_SOURCE_COMMIT'] == env['REV']
assert env['SOURCE_DATE_EPOCH'] == env['EPOCH']
if env['BOARD'] == 'k1':
    assert Path('debian/changelog').read_text() == env['REV']
    outputs = ['build/platform/generic/firmware/fw_dynamic.itb']
else:
    outputs = ['FSBL.bin', 'u-boot.itb']
for name in outputs + ['../fixture.deb']:
    Path(name).parent.mkdir(parents=True, exist_ok=True)
    Path(name).write_bytes(Path('input.c').read_bytes())
""", True)

    def fixture(self, board="k3", part="u-boot"):
        self.board, self.part = board, part
        self.output = self.work / "local-build" / part
        ref = self.work / "reference"
        put(ref / "firmware-bundle.json", json.dumps(dict(scope=f"{board}_nor_firmware_flash_bundle",
                                                        files=[], minimum_nor_bytes=4096)))
        put(ref / "build-receipts/opensbi_receipt.json", '{"release_version":8}')
        put(ref / "build-receipts/uboot_receipt.json",
            '{"spl_release_version":16,"components":{"bootinfo":{"release_version":65541}}}')
        sums(ref)
        for name in ("u-boot", "opensbi"):
            rules = self.builder / "packaging" / name / board / "debian"
            put(rules / "control", "builder")
            if board == "k3":
                put(rules / "changelog", "1780000000\n")
            put(rules / "rules", "#!/bin/sh\n", True)
            put(rules / "firmware/source-identity.py", """from pathlib import Path
import os, sys
assert sys.argv[1:] == ['--prepare-changelog', '--source-commit', os.environ['REV']]
Path('debian/changelog').write_text(os.environ['REV'])
""")
        self.builder_rev = commit(self.builder)
        put(self.source / ".gitattributes", "input.c export-ignore\n")
        put(self.source / "input.c", "selected")
        put(self.source / "nested/debian/keep", "source")
        for path in ("board/broadcom/bcmns3/fit/keys", "board/spacemit/k1-x/configs/key",
                     "board/spacemit/k3/configs/key", "platform/generic/spacemit/key"):
            put(self.source / path / "placeholder", "fixture")
        put(self.source / "tools/binman/test/230_dev.key", "fixture")
        if part == "u-boot":
            put(self.source / "configs/k3_defconfig", "CONFIG_TARGET_SPACEMIT_K3=y\n")
            put(self.source / "debian/factory", "upstream packaging")
        else:
            put(self.source / "platform/generic/configs/k1_defconfig", "fixture")
        self.rev = commit(self.source)
        self.options = ["--from-git", self.source, "--commit", self.rev]
        os.environ.update(BOARD=board, OUTPUT=str(self.output.parent), REV=self.rev,
                          EPOCH=git(self.source, "show", "-s", "--format=%ct", self.rev) if board == "k1" else "1780000000",
                          SOURCE_DATE_EPOCH="13", K3_PACKAGE_SOURCE_COMMIT="f" * 40, KEY_DIR="unused")

    def invoke(self, *args, part=None, ok=True):
        cmd = [self.builder / "builder", "build-firmware", self.board, "--workspace", self.work,
               "--component", part or self.part, "--cross", "--jobs", "2", *args]
        proc = subprocess.run(cmd, cwd=self.builder, text=True, capture_output=True)
        self.assertEqual(proc.returncode == 0, ok, proc.stdout + proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        return proc.stdout + proc.stderr


class LocalFirmware(GitFixture, unittest.TestCase):
    def check_result(self, relative, versions):
        data = json.loads((self.output / "BUILD-INPUTS.json").read_text())
        self.assertEqual((data["source_commit"], data["builder_commit"], data["board"]),
                         (self.rev, self.builder_rev, self.board))
        self.assertEqual((data["source_kind"], data["source_date_epoch"]), ("local-git", os.environ["EPOCH"]))
        tree = git(self.builder, "rev-parse", f"HEAD:packaging/{self.part}/{self.board}/debian")
        self.assertEqual(data["packaging_tree"], tree)
        self.assertEqual(data["versions"], versions)
        self.assertEqual(data["outputs"][relative], sha256(self.output / relative))
        self.assertEqual((self.output / relative).read_text(), "selected")
        self.assertEqual((self.output / "fixture.deb").read_text(), "selected")
        self.assertFalse((self.output / ".git").exists() or (self.output / "debian").exists())
        with self.assertRaises(ValueError):
            firmware_pack.built_payload(self.work, self.board, f"{self.part}/{relative}")

    def test_specific_uboot_commit_leaves_dirty_source_and_workspace_untouched(self):
        self.fixture()
        os.environ["BUILD_TAG"] = "dev-board-7"
        put(self.source / "input.c", "newer commit")
        commit(self.source)
        put(self.source / "input.c", "staged")
        git(self.source, "add", "input.c")
        put(self.source / "input.c", "unsaved")
        put(self.source / "untracked", "local")
        put(self.work / "build/u-boot/FSBL.bin", "previous")
        put(self.work / "u-boot/notes", "unrelated")

        def snapshot():
            return {p: (sha256(p), p.stat().st_mtime_ns) for p in self.root.rglob("*")
                    if p.is_file() and self.output.parent not in p.parents}
        before = snapshot()
        self.invoke(*self.options, "--dry-run")
        self.assertEqual(snapshot(), before)
        self.assertFalse(self.output.parent.exists())
        self.invoke(*self.options)
        self.assertEqual(snapshot(), before)
        self.check_result("FSBL.bin", {"K3_SPL_RELEASE_VERSION": "16", "K3_BOOTINFO_RELEASE_VERSION": "65541"})
        record = json.loads((self.output / "BUILD-INPUTS.json").read_text())
        self.assertEqual(record["build_tag"], "dev-board-7")
        self.assertEqual((self.output / "u-boot.itb").read_text(), "selected")

    def test_bare_k1_opensbi_without_any_debian_packaging_in_the_source(self):
        self.fixture("k1", "opensbi")
        bare = self.root / "opensbi.git"
        git(self.root, "clone", "-q", "--bare", "--no-local", self.source, bare)
        self.invoke("--from-git", bare, "--commit", self.rev)
        self.check_result("build/platform/generic/firmware/fw_dynamic.itb", {"K1_OPENSBI_VERSION": "8"})
        self.assertFalse((bare / "index").exists() or (self.work / "build").exists())

    def test_reject_wrong_board_component_and_incomplete_or_noncommit_selection(self):
        self.fixture()
        self.invoke(*self.options, "--dry-run")
        tree = git(self.source, "rev-parse", "HEAD^{tree}")
        invalid = [self.options[:2], self.options[2:]]
        invalid.extend(self.options[:3] + [rev] for rev in (self.rev[:12], "HEAD", "z" * 40, "a" * 40, tree))
        for options in invalid:
            with self.subTest(options=options):
                self.invoke(*options, "--dry-run", ok=False)
        for wrong in ("all", "edk2", "opensbi"):
            with self.subTest(component=wrong):
                self.invoke(*self.options, "--dry-run", part=wrong, ok=False)
        self.invoke("--from-git", self.source / "configs", "--commit", self.rev, "--dry-run", ok=False)
        (self.source / "configs/k3_defconfig").rename(self.source / "configs/k1_defconfig")
        self.invoke("--from-git", self.source, "--commit", commit(self.source), "--dry-run", ok=False)
        put(self.builder / "packaging/u-boot/k3/debian/control", "uncommitted")
        self.invoke(*self.options, "--dry-run", ok=False)
        self.assertFalse(self.output.parent.exists())
