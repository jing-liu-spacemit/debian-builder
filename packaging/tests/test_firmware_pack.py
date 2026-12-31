"""Offline packaging tests. Small fake payloads exercise layout checks, never hardware."""
import io
import json
import os
from pathlib import Path
import runpy
import struct
import subprocess
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

BUILDER = Path(__file__).resolve().parents[2] / "builder"
runpy.run_path(str(BUILDER))
import firmware
import release


class FirmwarePack(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.layout = self.root / "board files"
        (self.layout / "factory").mkdir(parents=True)
        boot = bytearray(80)
        struct.pack_into("<II4s", boot, 0, 0xb00714f0, 0x00010001, b"NORF")
        struct.pack_into("<III", boot, 32, 1024, 4096, 128)
        struct.pack_into("<I", boot, 64, zlib.crc32(boot[:64]))
        (self.layout / "factory/bootinfo_spinor.bin").write_bytes(boot)
        (self.layout / "factory/FSBL.bin").write_bytes(b"sample SPL")
        (self.layout / "u-boot.itb").write_bytes(b"flashing loader")
        (self.layout / "edk2.itb").write_bytes(b"original")
        self.slots = [
            dict(name="bootinfo", offset=0, size="1K", image="factory/bootinfo_spinor.bin"),
            dict(name="fsbl", offset="1K", size="1K", image="factory/FSBL.bin"),
            dict(name="uboot", offset="2K", size="2K", image="edk2.itb"),
        ]
        self.recipe = dict(support=["k3"], actions=[
            dict(stage=dict(file="u-boot.itb")), dict(multi_flash=dict(relate_partition=["partition_nor.json"]))])
        self.write_layout()
        self.options = ("--layout", self.layout, "--flash-bytes", "4096")
        self.archive = self.root / "out/k3/board-fw.tar.gz"

    def write_layout(self):
        (self.layout / "partition_nor.json").write_text(json.dumps(dict(format="mtd", partitions=self.slots)))
        (self.layout / "fastboot.yaml").write_text(json.dumps(self.recipe))

    def workspace(self):
        workspace = self.root / "firmware"
        workspace.mkdir()
        ref = workspace / "reference"
        self.layout.rename(ref)
        files = [dict(path=str(p.relative_to(ref)), sha256=release.sha256(p), bytes=p.stat().st_size)
                 for p in ref.rglob("*") if p.is_file()]
        meta = dict(scope="k3_nor_firmware_flash_bundle", files=files, minimum_nor_bytes=4096)
        (ref / "firmware-bundle.json").write_text(json.dumps(meta))
        (ref / "SHA256SUMS").write_text("".join(
            f"{release.sha256(p)}  {p.relative_to(ref)}\n" for p in ref.rglob("*") if p.is_file()))
        return workspace

    def invoke(self, *args, ok=True):
        proc = subprocess.run([BUILDER, "pack-firmware", "k3", *args], cwd=self.root,
                              capture_output=True, text=True)
        result = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode == 0, ok, result)
        self.assertNotIn("Traceback", result)
        return result

    def test_reference_excludes_old_receipts_and_replaces_one_component(self):
        workspace = self.workspace()
        (workspace / "edk2-spacemit").mkdir()
        (workspace / "edk2-spacemit/edk2.itb").write_bytes(b"new firmware")
        opts = ("--workspace", workspace, "--replace", "edk2")
        self.assertIn("Using reference firmware only", self.invoke("--workspace", workspace, "--dry-run"))
        self.assertIn("Replace edk2.itb", self.invoke(*opts, "--dry-run"))
        self.assertFalse(self.archive.parent.exists())
        self.invoke(*opts)
        with tarfile.open(self.archive) as archive:
            self.assertNotIn("./firmware-bundle.json", archive.getnames())
            self.assertEqual(archive.extractfile("./edk2.itb").read(), b"new firmware")
            self.assertEqual(archive.extractfile("./u-boot.itb").read(), b"flashing loader")
            archive.extractall(self.root / "result", filter="data")
        for cmd, name, directory in (("sha256sum", self.archive.name + ".sha256", self.archive.parent),
                                     ("sha256sum", "SHA256SUMS", self.root / "result"),
                                     ("md5sum", "md5sums.txt", self.root / "result")):
            subprocess.run([cmd, "--quiet", "-c", name], cwd=directory, check=True)
        self.assertIn("Choose another", self.invoke(*opts, ok=False))
        self.assertEqual((workspace / "reference/edk2.itb").read_bytes(), b"original")

    def test_uboot_replaces_spl_and_loader_together_and_keeps_edk2(self):
        workspace = self.workspace()
        (workspace / "u-boot").mkdir()
        (workspace / "u-boot/FSBL.bin").write_bytes(b"new SPL")
        (workspace / "u-boot/u-boot.itb").write_bytes(b"new loader")
        opts = ("--workspace", workspace, "--replace", "u-boot")
        self.assertIn("once", self.invoke(*opts, "--replace", "spl", ok=False))
        self.invoke(*opts)
        with tarfile.open(self.archive) as archive:
            self.assertEqual(archive.extractfile("./factory/FSBL.bin").read(), b"new SPL")
            self.assertEqual(archive.extractfile("./u-boot.itb").read(), b"new loader")
            self.assertEqual(archive.extractfile("./edk2.itb").read(), b"original")

    def test_changed_reference_rejected_before_packing(self):
        workspace = self.workspace()
        (workspace / "reference/edk2.itb").write_text("modified")
        self.assertIn("Changed reference", self.invoke("--workspace", workspace, ok=False))
        self.assertFalse(self.archive.exists())

    def test_build_preview_needs_only_the_selected_source_and_pinned_receipt(self):
        workspace = self.workspace()
        repo = workspace / "opensbi"
        rules = repo / "debian/rules"
        rules.parent.mkdir(parents=True)
        rules.write_text("#!/bin/sh\nexit 73\n")
        rules.chmod(0o755)
        subprocess.run(["git", "init", "-q", repo], check=True)
        subprocess.run(["git", "-C", repo, "add", "debian/rules"], check=True)
        subprocess.run(["git", "-C", repo, "-c", "user.name=Fixture", "-c", "user.email=test@example.org",
                        "commit", "-qm", "example"], check=True)
        ref = workspace / "reference"
        receipt = ref / "build-receipts/opensbi_receipt.json"
        receipt.parent.mkdir()
        receipt.write_text('{"release_version":18}')
        with (ref / "SHA256SUMS").open("a") as sums:
            sums.write(f"{release.sha256(receipt)}  {receipt.relative_to(ref)}\n")

        def preview(*extra, ok=True):
            env = dict(os.environ)
            env.pop("K3_OPENSBI_RELEASE_VERSION", None)
            proc = subprocess.run([BUILDER, "build-firmware", "k3", "--component", "opensbi",
                                   "--workspace", workspace, "--dry-run", *extra], cwd=self.root,
                                  env=env, capture_output=True, text=True)
            result = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode == 0, ok, result)
            self.assertNotIn("Traceback", result)
            return result

        checked = preview()
        self.assertIn("K3_OPENSBI_RELEASE_VERSION=18", checked)
        self.assertIn("Legacy workspace", checked)
        self.assertIn(str(workspace / "opensbi/debian"), checked)
        self.assertIn("amd64 → riscv64", preview("--cross"))
        self.assertIn("Omit --setup", preview("--setup", ok=False))
        self.assertIn("positive", preview("--jobs", "0", ok=False))
        receipt.write_text('{"release_version":19}')
        self.assertIn("Changed reference receipt", preview(ok=False))
        rules.write_text("changes")
        self.assertIn("Commit your changes", preview(ok=False))

    def test_firmware_build_passes_matching_architecture_to_apt_and_dpkg(self):
        repo = self.root / "opensbi"
        (repo / ".git").mkdir(parents=True)
        (repo / "debian").mkdir()
        rules = repo / "debian/rules"
        rules.touch(mode=0o755)
        result = self.root / firmware.COMPONENTS["opensbi"][0]
        result.parent.mkdir(parents=True)
        result.write_bytes(b"firmware")
        args = SimpleNamespace(board="k3", component="opensbi", dry_run=False, setup=True,
                               jobs=2, workspace=self.root)
        for args.cross, arch in ((True, "amd64"), (False, "riscv64")):
            tasks = []
            with self.subTest(arch=arch), patch.object(firmware, "reference"), \
                    patch.object(firmware, "build_versions", return_value={}), \
                    patch.object(subprocess, "check_output", side_effect=["a" * 40, "", arch]), \
                    patch.object(subprocess, "run") as run:
                firmware.build(args, tasks.append, lambda: ["sudo"])
                self.assertEqual(tasks, ["firmware-cross" if args.cross else "firmware"])
                apt, package = [call.args[0] for call in run.call_args_list]
                self.assertEqual(apt[:3], ["sudo", "apt-get", "--no-remove"])
                self.assertEqual(apt[-2:], ["build-dep", "./"])
                self.assertEqual(package[0], "dpkg-buildpackage")
                self.assertEqual("--host-architecture=riscv64" in apt, args.cross)
                self.assertEqual("-ariscv64" in package, args.cross)

    def test_failed_firmware_build_keeps_log_across_retry_outside_source(self):
        repo = self.root / "my product" / "opensbi"
        repo.mkdir(parents=True)
        args = SimpleNamespace(board="k3", cross=True, jobs=2)
        versions = {"K3_OPENSBI_RELEASE_VERSION": "18"}

        def fail(cmd, **options):
            options["stdout"].write(b"first error\n" + b"more\n" * 20 + b"final error\n")
            options["stdout"].flush()
            raise subprocess.CalledProcessError(2, cmd)

        def compile_component():
            firmware.build_package(args, "opensbi", repo, "a" * 40, versions, {"EXTRA": "unrelated"})

        with patch.object(subprocess, "run", side_effect=fail), patch("sys.stderr", new_callable=io.StringIO) as err:
            with self.assertRaisesRegex(ValueError, "opensbi build failed.*--component opensbi"):
                compile_component()
            self.assertIn("final error", err.getvalue())
            self.assertNotIn("first error", err.getvalue())
        log, = repo.parent.glob("build-k3-opensbi-*.log")
        before = log.read_text()
        self.assertIn("K3_OPENSBI_RELEASE_VERSION=18", before)
        self.assertIn("first error", before)
        self.assertNotIn("unrelated", before)
        with patch.object(subprocess, "run"):
            compile_component()
        self.assertEqual(log.read_text(), before)
        self.assertEqual(len(list(repo.parent.glob("*.log"))), 2)
        self.assertEqual(list(repo.iterdir()), [])

    def test_k1_uboot_checks_multiarch_before_setup_without_changing_it(self):
        repo = self.root / "u-boot"
        (repo / ".git").mkdir(parents=True)
        (repo / "debian").mkdir()
        (repo / "debian/rules").touch(mode=0o755)
        args = SimpleNamespace(board="k1", component="u-boot", dry_run=False, setup=True,
                               jobs=2, workspace=self.root, cross=True)
        tasks = []
        with patch.object(firmware, "reference"), patch.object(firmware, "build_versions", return_value={}), \
                patch.object(subprocess, "check_output", side_effect=["a" * 40, "", "amd64", "i386\n"]) as read, \
                patch.object(subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "K1 U-Boot requires riscv64"):
                firmware.build(args, tasks.append, lambda: ["sudo"])
            self.assertEqual(read.call_args.args[0], ["dpkg", "--print-foreign-architectures"])
            self.assertEqual(tasks, [])
            run.assert_not_called()

    def test_firmware_build_detects_make_path_before_running_clean_or_setup(self):
        checkout = self.root / "board lab"
        checkout.mkdir()
        link = self.root / "workspace"
        link.symlink_to(checkout, target_is_directory=True)
        args = SimpleNamespace(board="k1", component="opensbi", dry_run=False, setup=True,
                               jobs=2, workspace=link, cross=True)
        with self.assertRaisesRegex(ValueError, "--workspace path without spaces"):
            firmware.build(args, self.fail, self.fail)
        self.assertEqual(list(checkout.iterdir()), [])

    def test_interrupted_uboot_build_keeps_its_marker_and_stops_before_setup(self):
        workspace = self.workspace()
        repo = workspace / "u-boot"
        (repo / "debian").mkdir(parents=True)
        (repo / ".git").mkdir()
        rules = repo / "debian/rules"
        rules.write_text("#!/bin/sh\nexit 73\n")
        rules.chmod(0o755)
        marker = repo / ".scmversion"
        marker.write_text("-g1234567890\n")
        for flag in ("--dry-run", "--setup"):
            proc = subprocess.run([BUILDER, "build-firmware", "k3", "--component", "u-boot",
                                   "--workspace", workspace, flag], cwd=self.root, capture_output=True, text=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(str(marker), proc.stderr)
            self.assertIn("running U-Boot build", proc.stderr)
            self.assertTrue(os.path.lexists(marker))
            if flag == "--dry-run":
                self.assertEqual(marker.read_text(), "-g1234567890\n")
                marker.unlink()
                marker.symlink_to(repo / "missing")
        self.assertTrue(marker.is_symlink())

    def test_edk2_version_comes_from_the_matching_package(self):
        for board, package, key, numeric in (("k3", "0.0.58", "K3_FMP_VERSION", "58"),
                                             ("k1", "0.0.25+spacemitk1", "K1_FMP_EDK2_VERSION", "25")):
            with patch.dict(os.environ, {key: numeric}), \
                    patch.object(subprocess, "check_output", return_value=package + "\n"):
                self.assertEqual(firmware.build_versions(board, "edk2", self.root, None), {key: numeric})
                os.environ[key] = "24"
                with self.assertRaisesRegex(ValueError, "differs"):
                    firmware.build_versions(board, "edk2", self.root, None)

    def test_replace_spl_must_change_the_partition_not_just_a_loader(self):
        workspace = self.workspace()
        (workspace / "u-boot").mkdir()
        (workspace / "u-boot/FSBL.bin").write_bytes(b"new")
        (self.layout / "factory").mkdir(parents=True)
        for name in ("factory/bootinfo_spinor.bin", "factory/FSBL.bin", "u-boot.itb", "edk2.itb"):
            (self.layout / name).write_bytes((workspace / "reference" / name).read_bytes())
        self.recipe["actions"].insert(0, dict(stage=dict(file="factory/FSBL.bin")))
        self.slots[1]["image"] = "factory/custom.bin"
        (self.layout / "factory/custom.bin").write_bytes(b"old")
        self.write_layout()
        opts = (*self.options, "--workspace", workspace)
        self.assertIn("--replace", self.invoke(*opts, ok=False))
        self.assertIn("not the expected spl", self.invoke(*opts, "--replace", "spl", ok=False))
        self.assertFalse(self.archive.exists())

    def test_custom_layout_is_checked_without_writes(self):
        self.recipe["actions"].insert(1, {"oem": {"args": "ec:flash"}})
        self.write_layout()
        self.assertIn("Warning: ec:flash", self.invoke(*self.options, "--dry-run"))
        self.assertIn("--flash-bytes", self.invoke("--layout", self.layout, ok=False))
        self.assertIn("NOR capacity", self.invoke("--layout", self.layout, "--flash-bytes", "4095", ok=False))
        self.assertIn("outside", self.invoke(*self.options, "--output", self.layout / "oops.tar.gz", ok=False))
        self.assertFalse(self.archive.parent.exists())

    def test_wrong_board_and_damaged_recipe(self):
        self.recipe["support"] = ["k1pro", "k1x"]
        self.write_layout()
        self.assertIn("Wrong fastboot.yaml", self.invoke(*self.options, ok=False))
        self.recipe["support"] = ["product"]
        self.recipe["actions"] = self.recipe["actions"][:1]
        self.write_layout()
        self.assertIn("multi_flash", self.invoke(*self.options, ok=False))
        self.assertFalse(self.archive.exists())

    def test_partition_bounds_and_bootinfo_are_independent(self):
        self.slots[-1]["offset"] = "1K"
        self.write_layout()
        self.assertIn("Overlap", self.invoke(*self.options, ok=False))
        self.slots[-1]["offset"] = "2K"
        self.write_layout()
        for length, expected in ((129, "BootInfo"), (1025, "exceeds partition")):
            (self.layout / "factory/FSBL.bin").write_bytes(b"x" * length)
            self.assertIn(expected, self.invoke(*self.options, ok=False))
        (self.layout / "factory/FSBL.bin").write_bytes(b"x")
        (self.layout / "factory/bootinfo_spinor.bin").write_bytes(bytes(80))
        self.assertIn("checksum", self.invoke(*self.options, ok=False))
        self.assertFalse(self.archive.exists())

    def test_only_selected_flash_files_are_allowed(self):
        stray = self.layout / "unrelated.txt"
        stray.write_text("keep out")
        self.assertIn("unreferenced", self.invoke(*self.options, ok=False))
        stray.unlink()
        stray.symlink_to(self.root)
        self.assertIn("links", self.invoke(*self.options, ok=False))
        stray.unlink()
        (self.layout / "edk2.itb").unlink()
        self.assertIn("Missing recipe or payload", self.invoke(*self.options, ok=False))
        self.assertFalse(self.archive.exists())

    def test_one_source_uses_its_own_pin_and_does_not_need_the_other_repositories(self):
        base = self.root / "sources/k1/firmware"
        base.mkdir(parents=True)
        pins = {"u-boot": "a" * 40, "opensbi": "b" * 40, "edk2-spacemit": "c" * 40}
        mapping = base / "commits.json"
        mapping.write_text(json.dumps({key: dict(original=rev, published=rev) for key, rev in pins.items()}))
        sums = self.root / "SHA256SUMS"
        sums.write_text(f"{release.sha256(mapping)}  {mapping.relative_to(self.root)}\n")
        with patch.object(firmware, "verify") as verify:
            for component, repo in firmware.SOURCES.items():
                with self.subTest(component=component), self.assertRaisesRegex(ValueError, repo + ".bundle"):
                    firmware.checkout(self.root, "k1", None, pins, self.root, component)
            self.assertEqual(verify.call_count, 3)


if __name__ == "__main__":
    unittest.main()
