"""Offline regression tests for the customer entry point. Run with python3."""
import argparse
import json
import os
from pathlib import Path
import platform
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "builder"
cli = runpy.run_path(str(BUILDER))
import firmware
import release


class BuilderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.name = "Debian-13-GNOME-K3-v1.0.1-202612171212.tar.gz"
        self.archive = self.root / self.name
        self.archive.write_bytes(b"test")
        self.digest = release.sha256(self.archive)
        self.item = dict(role="GNOME", name=self.name, bytes=4, sha256=self.digest)
        self.data = dict(schema_version=1, board="k3", version="v1.0.1", files=[self.item])
        self.sums = {self.name: self.digest}
        self.args = argparse.Namespace(board="k3", release="v1.0.1", offline=True, downloads=self.root)

    def select(self):
        return release.select(self.data, self.sums, "k3", "v1.0.1", "GNOME")

    def invoke(self, *args, ok=True):
        result = subprocess.run([BUILDER, *args], cwd=self.root, text=True, capture_output=True)
        self.assertEqual(ok, result.returncode == 0, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout + result.stderr

    def test_version(self):
        self.assertEqual(self.invoke("--version").strip(), "Debian v1.0.1")

    def test_no_arguments_shows_the_starting_points(self):
        help_text = self.invoke()
        for item in ("./builder image k3 --demo --dry-run", "./builder kernel k3 --layer examples/vcan --dry-run",
                     "./builder board k3 --help", "./builder firmware k3 --help", "clean", "retry",
                     "./builder sources firmware-k1", "./builder sources firmware-k3",
                     "./builder sources kernel-k3", "K1 kernel builds fetch their own sources"):
            self.assertIn(item, help_text)

    def test_help_explains_examples_and_output_paths(self):
        before = set(self.root.iterdir())
        for task, phrases in {
            "image": ["fictional manufacturer", "out/<board>/acme-app.tar.gz", "build/integrate",
                      "out/<board>/custom.tar.gz", "./builder image k1 --deb", "even with --offline"],
            "board": ["fictional manufacturer", "out/layer-<board>",
                      "board k3 --bsp-tag k3-br-v1.0.11", "board k1 --bsp-tag k1-bl-v2.2.11-release"],
            "kernel": ["kernel k3 --bsp-tag k3-br-v1.0.11", "kernel k1 --bsp-tag k1-bl-v2.2.11-release",
                       "For the v1.0.1 kit, omit --bsp-tag"],
            "example": ["fictional manufacturer", "out/acme-packages"],
            "firmware": ["~/debian-dev/firmware-<board>", "out/firmware-<board>", "out/reference-<board>"],
            "sources": ["kernel-k3", "firmware-k3", "firmware-k1", "~/debian-dev/<kit>", "--offline"],
            "pack-firmware": ["--replace edk2", "--layout", "out/<board>/board-fw.tar.gz"],
        }.items():
            with self.subTest(task=task):
                with patch.dict(os.environ, COLUMNS="80", PYTHON_COLORS="0"):
                    help_text = " ".join(self.invoke(task, "--help").split())
                for phrase in phrases:
                    self.assertIn(phrase, help_text)
        self.assertEqual(set(self.root.iterdir()), before)

    def test_manifest(self):
        self.assertEqual(self.select(), self.item)
        for key, value in [("schema_version", 2), ("board", "k1"), ("version", "v1.0"),
                           ("files", []), ("files", [self.item, self.item])]:
            with self.subTest(key=key), patch.dict(self.data, {key: value}):
                with self.assertRaises(ValueError):
                    self.select()

    def test_rejects_firmware_as_system_and_ambiguous_names(self):
        for key, value in [("role", "Firmware"), ("name", "../" + self.name),
                           ("name", self.name.replace("K3", "K1")), ("bytes", 0),
                           ("bytes", "4"), ("sha256", "0" * 64)]:
            with self.subTest(key=key), patch.dict(self.item, {key: value}):
                with self.assertRaises(ValueError):
                    self.select()

    def test_checksum_must_name_the_selected_file_once(self):
        sums = self.root / "SHA256SUMS"
        sums.write_text(f"{self.digest}  ./{self.name}\n")
        self.assertEqual(release.checksums(sums), self.sums)
        sums.write_text(sums.read_text() + f"{self.digest}  {self.name}\n")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            release.checksums(sums)
        self.sums.clear()
        with self.assertRaisesRegex(ValueError, "disagree"):
            self.select()

    def test_only_a_release_http_error_can_suggest_an_older_version(self):
        for name, status, hint, error in (
            (self.name, 60, "Certificate check failed", ValueError),
            (release.KEY, 77, "Certificate check failed", ValueError),
            (release.KEY, 22, "curl 22", ValueError),
            (self.name, 28, "curl 28", ValueError),
            (self.name, 22, "Check the release", release.DownloadError),
        ):
            with self.subTest(name=name, status=status):
                dest = self.root / "downloads" / name
                with patch.object(release.subprocess, "run", return_value=Mock(returncode=status)):
                    with self.assertRaisesRegex(ValueError, hint) as caught:
                        release.download(dest, f"https://example.org/{name}", False)
                self.assertIs(type(caught.exception), error)
                if status in (60, 77):
                    self.assertIn("--downloads DIR --offline", str(caught.exception))
                self.assertEqual(list(dest.parent.iterdir()), [])

    def test_rejects_untrusted_key_before_signed_files(self):
        (self.root / release.KEY).write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "SHA256 mismatch"):
            release.fetch(self.args, "GNOME")

    def test_signature_failure_stops_selection(self):
        key = self.root / release.KEY
        key.write_bytes(b"test key")
        (self.root / "release-manifest.json").write_text(json.dumps(self.data))
        (self.root / "release-manifest.json.sig").write_bytes(b"bad signature")
        with patch.object(release, "KEY_SHA256", release.sha256(key)):
            with self.assertRaises(subprocess.CalledProcessError):
                release.fetch(self.args, "GNOME")

    def test_offline_uses_a_temporary_pinned_key_without_writing_to_the_cache(self):
        (self.root / "release-manifest.json").write_text(json.dumps(self.data))
        (self.root / "SHA256SUMS").write_text(f"{self.digest}  {self.name}\n")
        for name in ("release-manifest.json.sig", "SHA256SUMS.sig"):
            (self.root / name).touch()
        original = set(self.root.iterdir())
        keys = []

        def verify(key, signed):
            self.assertNotEqual(key.parent, self.root)
            self.assertEqual(release.sha256(key), release.KEY_SHA256)
            keys.append(key)

        with patch.object(release, "verify", side_effect=verify), patch.object(release.subprocess, "run") as run:
            self.assertEqual(release.fetch(self.args, "GNOME"), self.archive)
            run.assert_not_called()
        self.assertEqual(len(keys), 2)
        self.assertFalse(any(path.exists() for path in keys))
        self.assertEqual(set(self.root.iterdir()), original)

    def test_offline_refuses_dangling_key_instead_of_falling_back(self):
        (self.root / release.KEY).symlink_to("missing.gpg")
        with self.assertRaisesRegex(ValueError, "Refusing to follow"):
            release.fetch(self.args, "GNOME")

    def test_offline_checks_both_lists_size_and_contents(self):
        key = self.root / release.KEY
        key.write_bytes(b"test key")
        for name in ["release-manifest.json.sig", "SHA256SUMS.sig"]:
            (self.root / name).touch()
        (self.root / "SHA256SUMS").write_text(f"{self.digest}  {self.name}\n")
        manifest = self.root / "release-manifest.json"
        manifest.write_text(json.dumps(self.data))
        with patch.object(release, "KEY_SHA256", release.sha256(key)), patch.object(release, "verify") as verify:
            self.assertEqual(release.fetch(self.args, "GNOME"), self.archive)
            self.assertEqual([c.args[1].name for c in verify.call_args_list], [manifest.name, "SHA256SUMS"])
            self.item["bytes"] = 5
            manifest.write_text(json.dumps(self.data))
            with self.assertRaisesRegex(ValueError, "Size"):
                release.fetch(self.args, "GNOME")
            self.archive.write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "SHA256 mismatch"):
                release.fetch(self.args, "GNOME")
            self.archive.unlink()
            with self.assertRaisesRegex(ValueError, "offline input"):
                release.fetch(self.args, "GNOME")

    def test_example_and_rebuild_after_edit(self):
        self.invoke("example")
        packages = self.root / "out/acme-packages"
        self.invoke("example")
        subprocess.run(["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=packages, check=True)
        for v in ["1.1", "1.2"]:
            deb = packages / f"acme-release_{v}_all.deb"
            dest = self.root / v
            subprocess.run(["dpkg-deb", "-x", deb, dest], check=True)
            self.assertEqual((dest / "usr/share/acme-release/version").read_text().strip(), v)
            self.assertTrue(os.access(dest / "usr/bin/acme-info", os.X_OK))
        self.assertIn("single version", self.invoke("image", "k3", "--demo", "--deb", str(deb), ok=False))
        self.assertIn("single version", self.invoke("image", "k1", "--deb", str(deb), "--deb", str(deb), ok=False))
        deb.write_bytes(b"customer")
        self.assertIn("Choose another", self.invoke("example", ok=False))
        self.assertEqual(deb.read_bytes(), b"customer")

    def test_checks_before_downloading(self):
        self.assertIn("Choose", self.invoke("image", "k3", ok=False))
        self.assertIn("before going offline", self.invoke("image", "k3", "--demo", "--setup", "--offline", ok=False))
        self.assertIn("Use v1.0.1", self.invoke("image", "k3", "--kernel-dir", ".", "--release", "v1.0", ok=False))
        self.assertIn("Missing .deb", self.invoke("image", "k1", "--deb", "missing.deb", ok=False))
        for suffix in [".tar.gz", ".tar.gz.sha256", ".tar.gz.partial", ".packages.tsv", ".integration.txt"]:
            f = self.root / ("my" + suffix)
            f.touch()
            message = self.invoke("image", "k3", "--demo", "--output", "my.tar.gz", ok=False)
            self.assertIn("Choose another", message)
            f.unlink()

    def test_product_example_selects_one_version_and_stops_on_failure(self):
        product = self.root / "my product"
        shutil.copytree(ROOT / "examples/acme-release", product)
        recipe = product / "build-image.sh"
        template = recipe.read_text()
        # Exercise the real package builder, stopping before system integration.
        stub = self.root / "builder"
        stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > arguments\nexit 23\n')
        stub.chmod(0o755)
        for board, release_name, version in [("k3", "v1.0.1", "1.1"), ("k1", "v1.0", "1.2")]:
            with self.subTest(board=board, version=version):
                recipe.write_text(template.replace("board=k3", f"board={board}")
                                  .replace("release=v1.0.1", f"release={release_name}")
                                  .replace("version=1.1", f"version={version}"))
                result = subprocess.run([recipe], cwd=self.root, capture_output=True, text=True)
                self.assertEqual(result.returncode, 23, result.stderr)
                deb = f"out/{board}/packages-{version}/acme-release_{version}_all.deb"
                self.assertTrue((self.root / deb).is_file())
                self.assertEqual((self.root / "arguments").read_text().splitlines(),
                                 ["image", board, "--release", release_name, "--deb", deb, "--output",
                                  f"out/{board}/my-box-{board}-{release_name}-{version}.tar.gz"])

    def test_local_image_errors_precede_setup(self):
        output = self.root / "old.tar.gz"
        output.write_bytes(b"keep")
        for flags, message in [
            (["--demo", "--output", str(output)], "Choose another"),
            (["--deb", str(self.root / "missing.deb")], "Missing .deb"),
            (["--kernel-dir", ".", "--release", "v1.0"], "Use v1.0.1"),
            (["--demo", "--keep-old-kernel"], "with --kernel-dir"),
        ]:
            with self.subTest(flags=flags):
                setup, run, fetch = Mock(), Mock(), Mock()
                with patch.dict(cli["main"].__globals__, setup=setup, run=run, fetch=fetch), \
                     patch.object(sys, "argv", ["builder", "image", "k3", "--setup", *flags]):
                    with self.assertRaisesRegex(ValueError, message):
                        cli["main"]()
                setup.assert_not_called()
                run.assert_not_called()
                fetch.assert_not_called()
        self.assertEqual(output.read_bytes(), b"keep")

    def test_cross_setup_includes_k1_image_tools_without_requiring_emulation(self):
        calls = []
        with patch.dict(cli["main"].__globals__, run=lambda *cmd: calls.append(cmd),
                        admin=lambda: [], capture=lambda *cmd: "amd64"), \
             patch.object(platform, "freedesktop_os_release", return_value={"ID": "debian", "VERSION_ID": "13"}), \
             patch.object(sys, "argv", ["builder", "setup", "kernel-cross"]):
            cli["main"]()
        self.assertEqual([cmd[0] for cmd in calls], ["apt-get", "apt-get"])
        # K1's dh_install executes linux-cpupower.install even for the image-only target.
        for package in ("gcc-riscv64-linux-gnu", "libc6-dev-riscv64-cross", "pahole",
                        "u-boot-tools", "debhelper", "dh-exec"):
            self.assertIn(package, calls[-1])
        self.assertNotIn("qemu-user", calls[-1])

    def test_firmware_cross_setup_installs_compiler_without_enabling_foreign_architectures(self):
        calls = []
        with patch.dict(cli["main"].__globals__, run=lambda *cmd: calls.append(cmd),
                        admin=lambda: [], capture=lambda *cmd: "amd64"), \
             patch.object(platform, "freedesktop_os_release", return_value={"ID": "debian", "VERSION_ID": "13"}), \
             patch.object(sys, "argv", ["builder", "setup", "firmware-cross"]):
            cli["main"]()
        self.assertEqual([cmd[0] for cmd in calls], ["apt-get", "apt-get"])
        for package in ("gcc-riscv64-linux-gnu", "libc6-dev-riscv64-cross", "dpkg-dev", "debhelper"):
            self.assertIn(package, calls[1])
        self.assertNotIn("qemu-user", calls[1])

    def test_setup_yes_is_opt_in_and_never_permits_removals(self):
        for uid, interactive in [(0, False), (1000, False), (1000, True)]:
            calls = []
            flags = ["builder", "setup", "image"] + ([] if interactive else ["--yes"])
            with self.subTest(uid=uid, interactive=interactive), \
                 patch.dict(cli["main"].__globals__, run=lambda *cmd: calls.append(cmd),
                            capture=lambda *cmd: "amd64"), \
                 patch.object(os, "geteuid", return_value=uid), \
                 patch.object(shutil, "which", return_value="/usr/bin/sudo"), \
                 patch.object(platform, "freedesktop_os_release", return_value={"ID": "debian", "VERSION_ID": "13"}), \
                 patch.object(sys, "argv", flags):
                cli["main"]()
                sudo = (["sudo", "--"] if interactive else ["sudo", "-n", "--"]) if uid else []
                prefix = sudo + ([] if interactive else ["env", "DEBIAN_FRONTEND=noninteractive"])
                self.assertEqual(calls[0], (*prefix, "apt-get", "--error-on=any", "update"))
                start = (*prefix, "apt-get", "install", "--no-remove", "--no-install-recommends")
                self.assertEqual(calls[1][:len(start)], start)
                self.assertEqual("--assume-yes" in calls[1], not interactive)
                self.assertIn("qemu-user-binfmt", calls[1])
                self.assertEqual(calls[2:], [(cli["INTEGRATE"], "--check")])

    def test_noninteractive_setup_stops_when_apt_update_fails(self):
        failure = subprocess.CalledProcessError(100, "apt-get")
        run = Mock(side_effect=failure)
        with patch.dict(cli["main"].__globals__, run=run, capture=lambda *cmd: "riscv64"), \
             patch.object(os, "geteuid", return_value=0), \
             patch.object(platform, "freedesktop_os_release", return_value={"ID": "debian", "VERSION_ID": "13"}), \
             patch.object(sys, "argv", ["builder", "setup", "image", "--yes"]):
            with self.assertRaises(subprocess.CalledProcessError):
                cli["main"]()
            run.assert_called_once_with("env", "DEBIAN_FRONTEND=noninteractive", "apt-get",
                                        "--error-on=any", "update")

    def test_image_setup_checks_host_once_before_download(self):
        flags = ["builder", "image", "k1", "--demo", "--setup", "--work", str(self.root),
                 "--output", str(self.root / "new.tar.gz")]
        calls = []

        def record(*cmd):
            calls.append(cmd)

        def stop_at_download(*args):
            calls.append(("download",))
            raise release.DownloadError("test download")

        with patch.dict(cli["main"].__globals__, run=record, fetch=stop_at_download,
                        admin=lambda: [], capture=lambda *cmd: "amd64"), \
             patch.object(platform, "freedesktop_os_release", return_value={"ID": "debian", "VERSION_ID": "13"}), \
             patch.object(sys, "argv", flags):
            with self.assertRaisesRegex(ValueError, "test download"):
                cli["main"]()
        self.assertEqual([cmd[0] for cmd in calls],
                         ["apt-get", "apt-get", cli["INTEGRATE"], cli["EXAMPLE"], "download"])
        self.assertIn("--error-on=any", calls[0])
        self.assertIn("--no-remove", calls[1])
        self.assertEqual(calls[2][1:], ("--check",))

    def test_missing_release_never_falls_back(self):
        for release_name, expected in [(release.RELEASE, "use --release v1.0"),
                                       ("v1.0", "Could not download")]:
            args = argparse.Namespace(board="k3", release=release_name, keep_old_kernel=False,
                                      kernel_dir=None, rootfs=None, grow_rootfs=None, demo=True, deb=[], package_list=[],
                                      setup=False, use_apt=False, offline=False, dry_run=False,
                                      output=self.root / "test.tar.gz", work=self.root)
            fetch = Mock(side_effect=release.DownloadError("Could not download the release"))
            with patch.dict(cli["image"].__globals__, {"run": Mock(), "fetch": fetch}):
                with self.assertRaisesRegex(ValueError, expected):
                    cli["image"](args)
            fetch.assert_called_once_with(args, "GNOME")
            self.assertEqual(args.release, release_name)
            self.assertFalse(args.output.exists())

    def test_kernel_must_match_board_and_source(self):
        pin = release.read_json(ROOT / "packaging/linux/k3/sources.json")
        inputs = self.root / "BUILD-INPUTS.txt"
        inputs.write_text(f"component=linux\nboard=k3\nsource_commit={pin['commit']}\n"
                          "version=6.18.3-1+spacemit21+dev1+acme1\n")
        with self.assertRaisesRegex(ValueError, "Expected k1"):
            cli["check_kernel"](self.root, "k1")
        sums = self.root / "SHA256SUMS"
        sums.write_text("")
        with self.assertRaisesRegex(ValueError, "image package"):
            cli["check_kernel"](self.root, "k3")
        name = "linux-image-6.18.3+deb13+18-k3-uefi_6.18.3-1+spacemit21+dev1+acme1_riscv64.deb"
        image = self.root / name
        image.write_bytes(b"fixture")
        sums.write_text(f"{release.sha256(image)}  {name}\n")
        with self.assertRaisesRegex(ValueError, "Cannot read kernel package"):
            cli["check_kernel"](self.root, "k3")  # A matching name and checksum do not make this a Debian package.
        image.write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "Unverified"):
            cli["check_kernel"](self.root, "k3")
        inputs.write_text(inputs.read_text().replace(pin["commit"], "f" * 40))
        with self.assertRaisesRegex(ValueError, "Expected k3"):
            cli["check_kernel"](self.root, "k3")

    def test_missing_firmware_mapping_and_unsigned_inputs(self):
        base = self.root / "sources/k1/firmware"
        base.mkdir(parents=True)
        sums = self.root / "SHA256SUMS"
        sums.write_text(f"{self.digest}  sources/k1/firmware/commits.json\n")
        pins = {"u-boot": "a" * 40}
        with patch.object(firmware, "verify"):
            with self.assertRaises(FileNotFoundError):
                firmware.checkout(self.root, "k1", None, pins, self.root)
            mapping = base / "commits.json"
            mapping.write_text(json.dumps({"u-boot": {"original": "f" * 40, "published": "e" * 40}}))
            with self.assertRaisesRegex(ValueError, "SHA256 mismatch"):
                firmware.checkout(self.root, "k1", None, pins, self.root)
            sums.write_text(f"{release.sha256(mapping)}  sources/k1/firmware/commits.json\n")
            with self.assertRaisesRegex(ValueError, "Wrong firmware revision"):
                firmware.checkout(self.root, "k1", None, pins, self.root)
            sums.write_text("")
            with self.assertRaisesRegex(ValueError, "u-boot.bundle"):
                firmware.checkout(self.root, "k1", None, pins, self.root)

    def test_firmware_preserves_working_tree(self):
        folder = self.root / "out/firmware-k1"
        folder.mkdir(parents=True)
        self.assertIn("Keep your edits", self.invoke("firmware", "k1", "--offline", ok=False))
        self.assertIn("Missing offline input", self.invoke(
            "firmware", "k1", "--reference-only", "--offline", ok=False))
        folder.with_name("reference-k1").mkdir()
        self.assertIn("Keep your edits", self.invoke(
            "firmware", "k1", "--reference-only", "--offline", ok=False))


if __name__ == "__main__":
    unittest.main()
