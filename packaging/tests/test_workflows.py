"""Exercise the same commands a customer uses. Never install packages on the test host."""
import contextlib
import errno
import fcntl
import io
import json
import os
from pathlib import Path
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
import board_kernel
import build_run
import release
from stubble_fixture import boot_payload


class Workspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        old = Path.cwd()
        self.addCleanup(os.chdir, old)
        os.chdir(self.root)

    def invoke(self, *args, ok=True):
        proc = subprocess.run([BUILDER, *args], text=True, capture_output=True)
        self.assertEqual(ok, proc.returncode == 0, proc.stdout + proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        return proc.stdout + proc.stderr

    def deb(self, path, name, version="1.0", arch="all", *, payload=None):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            control = Path(folder) / "DEBIAN/control"
            control.parent.mkdir()
            control.write_text(f"Package: {name}\nVersion: {version}\nArchitecture: {arch}\n"
                               "Description: test only\nMaintainer: Test <test@example.invalid>\n")
            for relative, content in (payload or {}).items():
                target = Path(folder) / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            subprocess.run(["dpkg-deb", "--root-owner-group", "-b", folder, path.absolute()],
                           check=True, stdout=subprocess.DEVNULL)
        return path

    def request(self, *args, **mocks):
        run = Mock()
        with patch.dict(cli["main"].__globals__, run=run, **mocks), \
                patch.object(sys, "argv", ["builder", *map(str, args)]), contextlib.redirect_stdout(io.StringIO()):
            cli["main"]()
        return run.call_args.args


class ProductionCards(Workspace):
    def test_detects_the_embedded_payload_even_when_the_archive_is_renamed(self):
        script = r"""
            set -eu
            source "$1"
            sha256sum() { printf '%s  -\n' "$test_digest"; }
            older_card_firmware "$2"
        """

        def detect(digest):
            return subprocess.check_output(
                ["bash", "-c", script, "test", ROOT / "packaging/lib/build-run.sh", self.root],
                env=dict(os.environ, test_digest=digest), text=True).strip()

        k1 = "30160d45001268913f34ecc1b30c4d42ee35ca032da193dd2c4eede179490853"
        k3 = "20fc4b69f2df8a0d6c897974814086b86bf4aeb7a47bc0e1360903ac48d9173c"
        (self.root / "edk2.itb").touch()
        self.assertEqual(detect(k1), "")
        (self.root / "partition_flash.json").touch()
        self.assertEqual(detect(k1), "K1")
        self.assertEqual(detect(k3), "K3")
        self.assertEqual(detect("5ca5f71d7f42b716093a84558c3352de378399fe18c710ce5a1556c291456e60"), "")
        (self.root / "edk2.itb").unlink()
        self.assertEqual(detect(k3), "")


class Lists(Workspace):
    def test_image_apt_bounds_the_file_limit_inside_the_chroot_only(self):
        # A minimal rootfs has no /proc/self/fd. Reproduce Docker's unusually
        # high soft limit without mounting or changing anything on the host.
        script = r"""
            set -eu
            source "$1"
            root="/test root"
            chroot() {
                test "$1" = "$root" || return 99
                test "${!#}" = "one package" || return 99
                ulimit -Sn
                return 17
            }
            ulimit -Sn "$2"
            status=0
            chroot_run apt-get install "one package" || status=$?
            echo "$status"
            ulimit -Sn
        """
        hard = subprocess.check_output(["bash", "-c", "ulimit -Hn"], text=True).strip()
        for limit in (512, 4096, 65536):
            if hard != "unlimited" and int(hard) < limit:
                continue
            with self.subTest(limit=limit):
                result = subprocess.check_output(
                    ["bash", "-c", script, "test", ROOT / "packaging/lib/build-run.sh", str(limit)],
                    text=True,
                )
                self.assertEqual(result.splitlines(), [str(min(limit, 4096)), "17", str(limit)])

    def test_refresh_uses_package_indexes_without_rebuilding_the_desktop_catalog(self):
        # Reproduce Debian 13 GNOME's apt hook without a network, root or an image.
        parts = self.root / "etc/apt/apt.conf.d"
        parts.mkdir(parents=True)
        (parts / "50appstream").write_text(
            'APT::Update::Post-Invoke-Success { "appstreamcli refresh --source=os"; };\n'
            'Acquire::IndexTargets::deb::DEP-11::MetaKey "dep11/Components";\n')
        (parts / "60icons").write_text('Acquire::IndexTargets::deb::DEP-11-icons::DefaultEnabled "true";\n')
        (parts / "99custom").write_text('APT::Update::Post-Invoke-Success { "other-hook"; };\n')
        before = {f: (f.stat().st_ino, f.read_bytes()) for f in parts.iterdir()}
        tmp = self.root / "tmp/integrate-debs"
        tmp.mkdir(parents=True)
        subprocess.run(["bash", ROOT / "packaging/lib/image-apt.sh", self.root], check=True)
        # Point apt-config to the test tree instead of chrooting into it.
        config = tmp / "indexes.conf"
        config.write_text(config.read_text().replace('"/tmp/', f'"{self.root}/tmp/'))
        settings = subprocess.check_output(["apt-config", "dump"], text=True,
                                           env=dict(os.environ, APT_CONFIG=str(config)))
        self.assertNotIn("appstreamcli", settings)
        self.assertNotIn("dep11/Components", settings)
        self.assertIn("other-hook", settings)
        self.assertIn("IndexTargets::deb::Packages::MetaKey", settings)
        self.assertEqual(before, {f: (f.stat().st_ino, f.read_bytes()) for f in parts.iterdir()})

    def test_preview_combines_lists_debs_and_names_without_writing(self):
        self.deb("my product/pkgs/item one.deb", "product", "1.2", "riscv64")
        self.deb("extra.deb", "extra")
        common = Path("my product/common.list")
        common.write_bytes(b"\xef\xbb\xbf # optional\r\n\r\npkgs/item one.deb\r\n")
        Path("k3.list").write_text("# Image repositories\nhello=2.10-3\ng++\n")
        before = set(self.root.rglob("*"))
        out = self.invoke("image", "k3", "--demo", "--deb", "extra.deb", "--package-list", common,
                          "--package-list", "k3.list", "--use-apt", "--dry-run")
        for text in ("--demo", "product=1.2", "common.list:3", "extra=1.0", "hello=2.10-3", "k3.list:2", "g++"):
            self.assertIn(text, out)
        self.assertEqual(set(self.root.rglob("*")), before)

    def test_rejects_ambiguous_or_invalid_entries_before_downloading(self):
        self.deb("pkg.deb", "example", arch="amd64")
        for entry, error in [
            (b"", "Empty"), (b"  # comment", "Empty"), (b"\xff", "UTF-8"),
            (b"pkg.deb", "amd64"), (b"missing.deb", "Missing"), (b"--help", "one .deb"),
            (b"pkg-", "one .deb"), (b"$(date)", "one .deb"), (b"aa;true", "one .deb"),
            (b"ii=bad", "one .deb"), (b"foo bar", "one .deb"), (b"ii=", "one .deb"),
            (b"linux-image-k1", "--kernel-dir"), (b"linux-base-k3-uefi", "--kernel-dir"),
            (b"hello", "--use-apt"), (b"hello=2.10-5", "--use-apt"),
        ]:
            with self.subTest(entry=entry):
                Path("packages").write_bytes(b"# comment\n" + entry)
                result = self.invoke("image", "k1", "--package-list", "packages", "--setup", ok=False)
                self.assertIn(error, result)
                if error != "Empty":
                    self.assertIn("packages:2", result)
        self.assertIn("Missing package list", self.invoke("image", "k3", "--package-list", "absent", ok=False))
        self.assertFalse(Path("build").exists())

    def test_no_implicit_repository_access(self):
        self.deb("item.deb", "item")
        Path("local.list").write_text("item.deb\n")
        Path("repo.list").write_text("hello=2.10-5\n")
        opts = ("image", "k1", "--package-list", "local.list")
        with patch.dict(cli["main"].__globals__, fetch=Mock(return_value="signed.tar.gz"), admin=lambda: []):
            local = self.request(*opts)
            self.assertIn("--no-network", local)
            self.assertIn(Path("item.deb"), local)
            deps = self.request(*opts, "--use-apt")
            self.assertIn("--use-apt", deps)
            self.assertNotIn("--no-network", deps)
            self.assertNotIn("--package", deps)
            remote = self.request(*opts, "--package-list", "repo.list", "--use-apt")
            self.assertNotIn("--no-network", remote)
            self.assertEqual(remote[remote.index("--package") + 1], "hello=2.10-5")
        self.assertIn("download missing dependencies", self.invoke(*opts, "--use-apt", "--dry-run"))
        self.assertIn("network", self.invoke(*opts, "--use-apt", "--offline", ok=False))
        self.assertIn("Omit --setup", self.invoke(*opts, "--setup", "--dry-run", ok=False))

    def test_conflicts_name_both_locations(self):
        self.deb("v1.deb", "my-app")
        self.deb("v2.deb", "my-app", "2.0")
        self.deb("other/v1.deb", "different")
        Path("common.list").write_text("# app\nv1.deb\n")
        opts = ("image", "k1", "--package-list", "common.list")
        for other, why in [("v2.deb", "my-app"), ("my-app=2", "my-app"), ("other/v1.deb", "File name")]:
            Path("k1.list").write_text(other + "\n")
            msg = self.invoke(*opts, "--package-list", "k1.list", "--use-apt", ok=False)
            for part in ("common.list:2", "k1.list:1", why):
                self.assertIn(part, msg)
        self.assertIn("--deb v2.deb", self.invoke(*opts, "--deb", "v2.deb", ok=False))
        self.deb("app.deb", "acme-release")
        self.assertIn("--demo", self.invoke("image", "k1", "--demo", "--deb", "app.deb", ok=False))

    def test_product_uses_only_its_board_and_shared_lists(self):
        product = Path("custom product")
        shutil.copytree(ROOT / "examples/acme-release", product)
        for name in ("common", "k3", "k1"):
            (product / f"package-lists/{name}.list").write_text("hello\n")
        stub = Path("builder")
        stub.write_text('#!/bin/bash\nprintf "%s\\n" "$@" > argv\nexit 45\n')
        stub.chmod(0o755)
        status = subprocess.run([product / "build-image.sh", "--use-apt"], stdout=subprocess.DEVNULL)
        self.assertEqual(status.returncode, 45)
        argv = Path("argv").read_text().splitlines()
        self.assertEqual(argv.count("--package-list"), 2)
        self.assertIn("--use-apt", argv)
        self.assertEqual([Path(p).name for p in argv if p.endswith(".list")], ["common.list", "k3.list"])

    def test_product_preview_checks_actual_lists_without_leaving_outputs(self):
        product = Path("custom product")
        shutil.copytree(ROOT / "examples/acme-release", product)
        Path("builder").symlink_to(BUILDER)
        lists = product / "package-lists"
        (lists / "common.list").write_text("hello\n")
        (lists / "k3.list").write_text("g++\n")
        (lists / "k1.list").write_text("missing.deb\n")
        for args, expected, success in (
            (["--use-apt"], "k3.list:1", True),
            ([], "needs --use-apt", False),
            (["--use-apt", "--offline"], "needs network access", False),
        ):
            result = subprocess.run([product / "build-image.sh", "--dry-run", *args],
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode == 0, success, result.stderr)
            self.assertIn(expected, result.stdout + result.stderr)
            if success:
                self.assertIn("acme-release=1.1", result.stdout)
                self.assertIn("common.list:1", result.stdout)
                self.assertNotIn("k1.list", result.stdout)
            self.assertFalse(Path("out").exists())


class Kernel(Workspace):
    def build(self, board, payload=None):
        pins = release.read_json(ROOT / f"packaging/linux/{board}/sources.json")
        version = pins["upstream_version"] + "-" + pins["debian_revision"] + "+vcan1"
        flavour = {"k1": "k1", "k3": "k3-uefi"}[board]
        self.release = pins["upstream_version"] + "+deb13+17-" + flavour
        self.version = version
        self.folder = Path("kernel " + board)
        self.folder.mkdir()
        (self.folder / "BUILD-INPUTS.txt").write_text(
            f"component=linux\nboard={board}\nversion={version}\nsource_commit={pins['commit']}\n")
        for prefix in (["image", "base"] if board == "k3" else ["image"]):
            for suffix in (flavour, self.release):
                name = f"linux-{prefix}-{suffix}"
                files = payload(self.release) if payload and name == "linux-image-" + self.release else None
                self.deb(self.folder / f"{name}_{version}_riscv64.deb", name, version, "riscv64", payload=files)
        self.deb(self.folder / "linux-headers-test.deb", "linux-headers-test", version, "riscv64")
        shutil.copyfile(ROOT / "packaging/lib/board_kernel.py", self.folder / "kernel-on-board")
        (self.folder / "kernel-on-board").chmod(0o755)
        self.sums()

    def sums(self):
        (self.folder / "SHA256SUMS").write_text("".join(
            f"{release.sha256(p)}  {p.name}\n" for p in sorted(self.folder.iterdir()) if p.name != "SHA256SUMS"))

    @unittest.skipUnless(shutil.which("dtc"), "requires device-tree-compiler")
    def test_inspect_reads_embedded_device_trees_in_image_order_on_both_boards(self):
        def tree(name):
            dts = f'/dts-v1/; / {{ model = "Acme {name}"; compatible = "acme,{name}", "spacemit,test"; }};'
            return subprocess.check_output(["dtc", "-I", "dts", "-O", "dtb"], input=dts.encode())

        for board, key, names in [("k1", b".dtb", ["one"]), ("k3", b".dtbauto", ["second", "first"])]:
            db = (b"# Different names in firmware and Linux\r\n"
                  b"Model: Firmware One\nCompatible: acme,one\n"
                  b"Model: Firmware Two\rCompatible: acme,second\r"
                  b"  Model:  Another name\nCompatible: acme,second \t\n"
                  b"Model: Generic\nCompatible: spacemit,test\n")
            sections = [(key, tree(n)) for n in names] + [(b".machdb", db)]
            self.build(board, lambda r: boot_payload(r, sections))
            before = sorted(self.folder.iterdir())
            result = self.invoke("board", board, "--inspect", self.folder)
            self.assertIn(self.release, result)
            for i, name in enumerate(names, 1):
                self.assertIn(f"{i}. Acme {name}\n   compatible: acme,{name} spacemit,test", result)
            if board == "k3":
                self.assertIn("   Firmware model: Firmware Two\n   Firmware model: Another name\n2. Acme first", result)
                self.assertIn("   Firmware model: (no entry in .machdb)", result)
                self.assertNotIn("Generic", result)
            else:
                self.assertNotIn("Firmware model:", result)
            self.assertNotIn("Firmware One", result)
            self.assertEqual(before, sorted(self.folder.iterdir()))
            self.assertFalse(Path("out").exists())
            self.assertIn("not allowed", self.invoke("board", board, "--inspect", self.folder,
                                                     "--output", "new", ok=False))
            self.assertFalse(Path("new").exists())

    def test_inspect_rejects_mismatched_boot_images(self):
        self.build("k3", lambda r: boot_payload(r, [(b".dtb", b"wrong section")]))
        self.assertIn("Expected embedded .dtbauto", self.invoke("board", "k3", "--inspect", self.folder, ok=False))
        self.assertIn("Expected k1 kernel", self.invoke("board", "k1", "--inspect", self.folder, ok=False))
        self.build("k1", lambda r: boot_payload(r, [(b".dtb", b"tree")], uname="wrong"))
        self.assertIn("Expected a boot image", self.invoke("board", "k1", "--inspect", self.folder, ok=False))

    @unittest.skipUnless(shutil.which("dtc"), "requires device-tree-compiler")
    def test_inspect_does_not_substitute_models_from_the_build_tree(self):
        dts = b'/dts-v1/; / { model = "Custom"; compatible = "spacemit,k3-pico-itx"; };'
        tree = subprocess.check_output(["dtc", "-I", "dts", "-O", "dtb"], input=dts)
        self.build("k3", lambda r: boot_payload(r, [(b".dtbauto", tree)]))
        result = self.invoke("board", "k3", "--inspect", self.folder)
        self.assertIn("   Firmware model: (no entry in .machdb)", result)
        self.assertNotIn("SpacemiT K3 Pico ITX", result)

    def test_inspect_cannot_install_dependencies(self):
        setup = Mock()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.request("board", "k3", "--inspect", "output", "--setup", setup=setup)
        setup.assert_not_called()

    def test_cross_output_contains_only_boot_packages_and_native_keeps_all_outputs(self):
        for board in ("k1", "k3"):
            self.build(board)
            for name in ("linux-image-test-dbg_1_riscv64.deb", "linux.buildinfo", "linux.changes"):
                (self.folder / name).touch()
            for cross in (0, 1):
                with self.subTest(board=board, cross=cross):
                    src, dest = self.root / f"src {board} {cross}", self.root / f"dest {board} {cross}"
                    shutil.copytree(self.folder, src)
                    dest.mkdir()
                    subprocess.run(["bash", "-ec", 'source "$1"; collect_kernel_packages "$2" "$3" "$4"',
                                    "test", ROOT / "packaging/lib/build-run.sh", src, dest, str(cross)], check=True)
                    if cross:
                        expected = {f"{p}_{self.version}_riscv64.deb"
                                    for p in board_kernel.boot_packages(board, self.release)}
                        self.assertTrue((src / "linux-headers-test.deb").is_file())
                    else:
                        expected = {p.name for p in self.folder.iterdir()
                                    if p.suffix in (".deb", ".changes", ".buildinfo")}
                    self.assertEqual({p.name for p in dest.iterdir()}, expected)

    def test_kernel_only_on_a_laptop(self):
        layer = ROOT / "examples/vcan"
        setup = Mock()
        cmd = self.request("kernel", "k3", "--layer", layer, "--prepare-only", "--setup", setup=setup)
        setup.assert_called_once_with("kernel")
        self.assertEqual(cmd, (ROOT / "packaging/build-kernel.sh", "k3", "--prepare-only",
                               "--layer", layer))
        setup.reset_mock()
        with self.assertRaisesRegex(ValueError, "prepare-only"):
            self.request("kernel", "k1", "--setup", setup=setup, capture=lambda *_: "amd64")
        setup.assert_not_called()
        native = self.request("kernel", "k1", "--layer", layer, "--output", "out/kernel-k1-vcan1",
                              "--jobs", "2", capture=lambda *_: "riscv64")
        self.assertEqual(native, (ROOT / "packaging/build-kernel.sh", "k1", "--jobs", "2",
                                  "--layer", layer, "--output", Path("out/kernel-k1-vcan1")))
        self.assertFalse(Path("out").exists())

    def test_cross_boot_packages_are_opt_in_and_validate_before_installing_tools(self):
        setup = Mock()
        for extra in ("--prepare-only", "--full"):
            with self.assertRaisesRegex(ValueError, "--cross"):
                self.request("kernel", "k3", "--cross", extra, "--setup", setup=setup)
        with self.assertRaisesRegex(ValueError, "amd64"):
            self.request("kernel", "k1", "--cross", "--setup", setup=setup, capture=lambda *_: "riscv64")
        setup.assert_not_called()
        layer = ROOT / "examples/vcan"
        cmd = self.request("kernel", "k1", "--cross", "--setup", "--layer", layer, "--jobs", 2,
                           setup=setup, capture=lambda *_: "amd64")
        setup.assert_called_once_with("kernel-cross")
        self.assertEqual(cmd, (ROOT / "packaging/build-kernel.sh", "k1", "--cross", "--jobs", "2",
                               "--layer", layer))
        for board in ("k1", "k3"):
            preview = self.invoke("kernel", board, "--cross", "--dry-run", "--layer", layer)
            self.assertTrue(preview.startswith(board + " "))
            self.assertIn("riscv64 boot packages only", preview)
            self.assertIn("35 GiB", preview)
            self.assertEqual("12 GiB" in preview, board == "k3")
            self.assertIn("CONFIG_CAN_VCAN=m", preview)
        self.assertFalse(Path("out").exists())

    def test_kernel_checks_resolved_work_path_but_accepts_spaces_in_input_and_output(self):
        setup = Mock()
        for directory in ("build on disk", "build:one"):
            with self.assertRaisesRegex(ValueError, "--work"):
                self.request("kernel", "k3", "--cross", "--setup", "--work", directory,
                             setup=setup, capture=lambda *_: "amd64")
        setup.assert_not_called()
        layer = self.root / "my patches"
        shutil.copytree(ROOT / "examples/vcan", layer)
        self.invoke("kernel", "k3", "--cross", "--layer", layer, "--output", "my output", "--dry-run")

    def test_kernel_preview_validates_the_selected_board_without_fetching_sources(self):
        layer = Path("my driver")
        shutil.copytree(ROOT / "examples/vcan", layer)
        k3 = layer / "linux/k3"
        shutil.copy(layer / "driver-description.patch", k3)
        (k3 / "debian").mkdir()
        (k3 / "debian/board.patch").write_text("only listed, not applied\n")
        for board in ("k3", "k1"):
            pins = release.read_json(ROOT / f"packaging/linux/{board}/sources.json")
            version = pins["upstream_version"] + "-" + pins["debian_revision"] + "+vcan1"
            args = ("kernel", board, "--layer", layer, "--dry-run", "--output", "out/test")
            trace = self.invoke(*args)
            self.assertIn(version, trace)
            self.assertIn("CONFIG_CAN_VCAN=m", trace)
            self.assertEqual("driver-description.patch" in trace, board == "k3")
            self.assertEqual("debian/board.patch" in trace, board == "k3")
            self.assertIn("No files written", trace)
            self.assertIn("Omit --setup", self.invoke(*args, "--setup", ok=False))
        (k3 / "kernel.config").write_text("CONFIG_CAN_VCAN=m\nCONFIG_CAN_VCAN=y\n")
        self.assertIn("kernel.config:2", self.invoke("kernel", "k3", "--layer", layer, "--dry-run", ok=False))
        self.assertFalse(Path("out").exists())
        self.assertFalse(Path("build").exists())

    def test_standalone_verifier_and_image_use_the_same_packages(self):
        for board, count in (("k3", 4), ("k1", 2)):
            self.build(board)
            output = subprocess.check_output(["./kernel-on-board", board, "verify"], cwd=self.folder, text=True)
            self.assertEqual(output.count(".deb"), count)
            self.assertNotIn("headers", output)
            preview = self.invoke("image", board, "--kernel-dir", self.folder, "--dry-run")
            self.assertIn("Kernel: " + self.release, preview)
            self.assertIn(self.version, preview)
            self.invoke("image", "k1" if board == "k3" else "k3", "--kernel-dir", self.folder, "--dry-run",
                        ok=False)

    def test_missing_mixed_or_corrupt_kernel_files(self):
        self.build("k3")
        meta = next(self.folder.glob("linux-image-k3-uefi_*.deb"))
        opts = ("image", "k3", "--kernel-dir", self.folder, "--dry-run")
        meta.unlink()
        self.assertIn("missing", self.invoke(*opts, ok=False))
        self.sums()
        self.assertIn("Missing or mixed", self.invoke(*opts, ok=False))
        for arch, version in (("amd64", self.version), ("riscv64", self.version + "2")):
            self.deb(meta, "linux-image-k3-uefi", version, arch)
            self.sums()
            self.assertIn("architecture", self.invoke(*opts, ok=False))
        meta.write_bytes(b"corrupt")
        self.assertIn("Unverified", self.invoke(*opts, ok=False))

    def test_save_downloads_only_the_installed_boot_packages(self):
        for board, expected in (("k1", 2), ("k3", 4)):
            with self.subTest(board=board):
                self.build(board)
                dest = self.root / f"factory {board}"
                helper = self.folder / "kernel-on-board"
                uname = Mock(release=self.release, version=f"#1 SMP Debian {self.version} (2026-12-27)")

                def download(*args, cwd):
                    self.assertEqual(args[:2], ("apt-get", "download"))
                    self.assertEqual(len(args[2:]), expected)
                    for request in args[2:]:
                        name, version = request.split("=")
                        self.assertEqual(version, self.version)
                        shutil.copy(self.folder / f"{name}_{version}_riscv64.deb", cwd)

                with patch.object(sys, "argv", [str(helper), board, "save", "--directory", str(dest)]), \
                        patch.object(board_kernel, "__file__", str(helper.resolve())), \
                        patch.object(board_kernel, "capture", return_value="riscv64"), \
                        patch.object(os, "uname", return_value=uname), \
                        patch.object(board_kernel, "installed_version", return_value=self.version), \
                        patch.object(board_kernel, "run", side_effect=download) as calls, \
                        contextlib.redirect_stdout(io.StringIO()) as output:
                    board_kernel.main()
                    self.assertIn(f"Saved {expected} kernel packages", output.getvalue())
                    with self.assertRaisesRegex(ValueError, "new directory"):
                        board_kernel.main()
                    calls.assert_called_once()
                self.assertEqual(len(list(dest.glob("*.deb"))), expected)
                self.assertEqual(board_kernel.inputs(dest)["saved_release"], self.release)
                subprocess.run([dest / "kernel-on-board", board, "verify"], check=True, capture_output=True)

    def test_save_leaves_no_directory_after_an_incomplete_or_unavailable_download(self):
        self.build("k1")
        uname = Mock(release=self.release, version=f"#1 SMP Debian {self.version} (2026-12-27)")
        dest = self.root / "factory"
        with patch.object(board_kernel, "running_kernel", return_value=uname), \
                patch.object(board_kernel, "installed_version", return_value=self.version) as installed, \
                patch.object(board_kernel, "run") as download, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, "Expected one"):
                board_kernel.save("k1", dest)
            download.side_effect = subprocess.CalledProcessError(100, "apt-get")
            with self.assertRaisesRegex(ValueError, "Cannot download"):
                board_kernel.save("k1", dest)
            download.reset_mock()
            uname.version = f"#1 SMP Debian {self.version}.2 (2026-12-27)"
            with self.assertRaisesRegex(ValueError, "running kernel reports"):
                board_kernel.save("k1", dest)
            installed.side_effect = lambda pkg: None if pkg == "linux-image-k1" else self.version
            with self.assertRaisesRegex(ValueError, "Expected linux-image-k1"):
                board_kernel.save("k1", dest)
            download.assert_not_called()
        self.assertFalse(dest.exists())
        self.assertFalse(list(self.root.glob(".kernel-save-*")))

    def test_plan_install_check_and_rollback_are_distinct(self):
        self.build("k1")
        os.chdir(self.folder)
        run = Mock()
        capture = Mock(return_value="riscv64")
        uname = Mock(release=self.release, version=f"#1 SMP Debian {self.version} (2026-12-27)")

        def action(*args, current=None):
            run.reset_mock()
            output = io.StringIO()
            with patch.object(sys, "argv", ["kernel-on-board", "k1", *args]), \
                    patch.object(board_kernel, "__file__", str(Path.cwd() / "kernel-on-board")), \
                    contextlib.redirect_stdout(output), patch.object(os, "uname", return_value=uname), \
                    patch.object(board_kernel, "installed_version", return_value=current), \
                    patch.object(board_kernel, "capture", capture), patch.object(board_kernel, "run", run), \
                    patch.object(board_kernel, "check_installed"), patch.object(board_kernel, "check_boot"):
                board_kernel.main()
            return output.getvalue()

        self.assertIn("new install", action())
        self.assertIn("-s", run.call_args.args)
        self.assertNotIn("sudo", run.call_args.args)
        self.assertIn("--reinstall", run.call_args.args)
        plan = run.call_args.args[2:]
        self.assertIn("reinstall", action("install", current=self.version))
        self.assertEqual(run.call_args.args[-len(plan):], plan)
        self.assertNotIn("--allow-downgrades", run.call_args.args)
        newer = self.version + ".1"
        older = self.version.split("+vcan")[0]
        self.assertIn("upgrade", action("plan", current=older))
        self.assertNotIn("--allow-downgrades", run.call_args.args)
        for installed in (older, self.version, None):
            with self.assertRaisesRegex(ValueError, "older build"):
                action("rollback", current=installed)
            run.assert_not_called()
        self.assertIn("downgrade", action("plan", current=newer))
        self.assertEqual(run.call_args.args[:2], ("apt-get", "-s"))
        downgrade_plan = run.call_args.args[2:]
        self.assertIn("--allow-downgrades", downgrade_plan)
        self.assertNotIn("-y", downgrade_plan)
        with self.assertRaisesRegex(ValueError, "rollback"):
            action("install", current=newer)
        run.assert_not_called()
        report = action("rollback", current=newer)
        self.assertEqual(run.call_args.args[-len(downgrade_plan):], downgrade_plan)
        self.assertIn(f"Select {self.release}", report)
        self.assertIn(str(Path.cwd()), report)
        self.assertIn("--allow-downgrades", run.call_args.args)
        self.assertIn("--reinstall", run.call_args.args)
        self.assertIn("--no-remove", run.call_args.args)
        self.assertNotIn("-y", run.call_args.args)
        action("check")
        run.assert_not_called()
        action("running")
        run.assert_called_once_with("findmnt", "/")
        # A same-release update changes dpkg's records before the reboot.
        uname.version = f"#1 SMP PREEMPT_DYNAMIC Debian {newer} (2026-12"
        with self.assertRaisesRegex(ValueError, "running.*Debian") as wrong:
            action("running")
        self.assertIn(newer, str(wrong.exception))
        run.assert_not_called()
        uname.version = f"#1 SMP Debian {self.version} (2026-12-27)"
        self.assertIn(uname.version, action("running"))
        # A long custom suffix may be cut off by the kernel's 64-byte limit.
        uname.version = (f"#1 SMP PREEMPT_DYNAMIC Debian {self.version}" + "x" * 40)[:64]
        self.assertIn("Cannot confirm", action("running"))
        uname.version = "#1 SMP custom build"
        self.assertIn("Cannot confirm", action("running"))
        uname.release = "6.6.63+deb13+16-k1"
        with self.assertRaisesRegex(ValueError, "Running"):
            action("running")
        uname.release = "6.18.3+deb13+17-k3-uefi"
        with self.assertRaisesRegex(ValueError, "matching"):
            action("install")
        run.assert_not_called()

    def test_boot_inspection_has_an_open_stdin_even_in_a_detached_session(self):
        # Close only the test child's stdin. A read-only probe needs an open
        # descriptor at EOF, not the caller's pipe or an invalid descriptor.
        script = ("import os, board_kernel; os.close(0); "
                  "print(board_kernel.capture('sh', '-ec', "
                  "'test -e /proc/self/fd/0 && cat && echo readable'))")
        self.assertEqual(subprocess.check_output([sys.executable, "-B", "-c", script],
                                                 cwd=ROOT / "packaging/lib", text=True), "readable\n")
        with patch("subprocess.run") as run:
            board_kernel.run("apt-get", "install", "./example.deb")
            self.assertNotIn("stdin", run.call_args.kwargs)

    def test_require_one_consistent_boot_entry_and_k1_firmware(self):
        self.build("k1")
        menu = "menuentry 'ok' {{\n linux /boot/vmlinux-{} root=LABEL=rootfs\n initrd /boot/initrd.img-{}\n}}\n"
        bad = menu.format(self.release, "old") + menu.format("old", self.release)
        with self.assertRaisesRegex(ValueError, "GRUB entry"):
            board_kernel.boot_entry(bad, self.release)
        good = menu.format(self.release, self.release)
        for entry in (good.replace("root=LABEL=rootfs", "ro"), good.replace("/boot/", "/wrong/"),
                      good.replace("/boot/initrd.", "/initrd."), good.replace("root=LABEL=rootfs", "root=")):
            with self.assertRaisesRegex(ValueError, "GRUB entry"):
                board_kernel.boot_entry(entry, self.release)
        with patch.object(Path, "is_dir", return_value=True), patch.object(board_kernel, "run"), \
                patch.object(board_kernel, "capture", side_effect=[good, "missing", good, "usr/lib/firmware/esos.elf"]), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, "esos.elf"):
                board_kernel.check_boot("k1", self.release, [])
            board_kernel.check_boot("k1", self.release, [])

    def test_module_must_match_the_kernel_and_file_name(self):
        path = Path("image.deb")
        listing = ("-rw-r--r-- root/root ./lib/modules/old/kernel/vcan.ko\n"
                   "-rw-r--r-- root/root ./usr/lib/modules/current/kernel/vcan.ko.zst\n")
        with patch.object(board_kernel, "capture", return_value=listing), contextlib.redirect_stdout(io.StringIO()):
            board_kernel.check_module(path, "current", "vcan")
            board_kernel.check_module(path, "old", "vcan")
            for version, name in (("other", "vcan"), ("current", "can"), ("current", "vcan.ko")):
                with self.assertRaises(ValueError):
                    board_kernel.check_module(path, version, name)


class Runs(Workspace):
    def new_run(self, *args, kind="image"):
        self.folder = Path("build/integrate/run-20260101T000000Z-a9D1xy")
        self.folder.mkdir(parents=True)
        self.output = Path("out/k3/box 1.tar.gz")
        self.output.parent.mkdir(parents=True)
        build_run.start(self.folder, kind, self.output, [json.dumps(args)] if kind == "image" else list(args))
        self.scratch = self.folder / "scratch"
        self.log = self.folder / "error.log"
        self.log.write_text("diagnostic")
        self.stage = self.scratch / "result"
        (self.scratch / "half.tar.gz.partial").write_text("unfinished")

    def test_clean_is_targeted_and_repeatable(self):
        self.new_run()
        protected = [self.log, self.folder / "run.json", self.folder.parent / "neighbour",
                     Path("build/downloads/release"), self.output]
        for path in protected[2:]:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("keep")
        (self.scratch / "link").symlink_to(self.output.resolve())
        before = {p: p.read_bytes() for p in protected}
        self.assertIn(str(self.folder), self.invoke("clean"))
        self.assertIn("Would remove only", self.invoke("clean", self.folder, "--dry-run"))
        self.assertTrue(self.scratch.exists())
        self.invoke("clean", self.folder)
        self.assertFalse(self.scratch.exists())
        self.assertIn("Already clean", self.invoke("clean", self.folder))
        self.assertEqual({p: p.read_bytes() for p in protected}, before)

    def test_preview_and_cleanup_report_mounted_directory(self):
        self.new_run("image", "k3", "--demo")
        mounted = self.scratch.resolve() / "board files"
        mounted.mkdir()
        source = self.folder / "run.json"
        saved = source.read_bytes()
        read_text = Path.read_text

        def with_mount(path, *args, **kwargs):
            if path == Path("/proc/self/mountinfo"):
                escaped = str(mounted).replace(" ", r"\040")
                return f"10 1 0:1 / {escaped} rw - tmpfs tmpfs rw\n"
            return read_text(path, *args, **kwargs)

        with patch.object(Path, "read_text", with_mount), contextlib.redirect_stdout(io.StringIO()), \
                patch.dict(cli["main"].__globals__, fetch=Mock(side_effect=AssertionError("download attempted")),
                           run=Mock(side_effect=AssertionError("build attempted"))):
            for action in ("clean", "retry"):
                for flags in (["--dry-run"], []):
                    argv = ["builder", action, str(self.folder), *flags]
                    with self.subTest(argv=argv), patch.object(sys, "argv", argv), \
                            self.assertRaisesRegex(ValueError, "Unmount .*board files first"):
                        cli["main"]()
        self.assertTrue(mounted.is_dir())
        self.assertEqual(saved, source.read_bytes())
        self.assertEqual(self.log.read_text(), "diagnostic")

    def test_rejects_active_or_changed_work(self):
        self.new_run()
        fd = os.open(self.folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self.assertIn("still running", self.invoke("clean", self.folder, ok=False))
            self.assertIn("still running", self.invoke("retry", self.folder, ok=False))
        finally:
            os.close(fd)
        for wrong in (".", self.folder.parent, self.scratch, self.output.parent):
            self.invoke("clean", wrong, ok=False)
        link = self.folder.with_name("run-20260101T000000Z-ssssss")
        link.symlink_to(self.folder.resolve())
        self.invoke("clean", link, ok=False)
        original = self.scratch.rename(self.folder / "old")
        self.scratch.symlink_to(original)
        self.invoke("clean", self.folder, ok=False)
        self.scratch.unlink()
        self.scratch.mkdir()
        self.assertIn("changed", self.invoke("clean", self.folder, ok=False))
        self.assertTrue((original / "result").exists())

    def test_record_can_neither_authorize_foreign_work_nor_run_commands(self):
        self.new_run("sh", "-c", "touch unsafe")
        self.invoke("retry", self.folder, ok=False)
        self.assertFalse(Path("unsafe").exists())
        marker = self.folder / "run.json"
        record = json.loads(marker.read_text())
        for key, value in (("user", -1), ("folder", "/"), ("cwd", None), ("args", 1),
                           ("run_id", [3, 4]), ("output", []), ("kind", "other")):
            marker.write_text(json.dumps(dict(record, **{key: value})))
            self.invoke("clean", self.folder, ok=False)
            self.assertTrue(self.scratch.is_dir())

    def test_retry_rechecks_list_and_preserves_logs(self):
        args = ["image", "k3", "--package-list", "my list", "--output", "out/k3/box 1.tar.gz", "--setup"]
        self.new_run(*args)
        Path("my list").write_text("does-not-exist.deb\n")
        self.assertIn("my list:1", self.invoke("retry", self.folder, ok=False))
        self.assertTrue(self.scratch.is_dir())
        self.deb("fixed app.deb", "fixed", "1.2")
        Path("my list").write_text("fixed app.deb\n")
        self.output.touch()
        self.assertIn("Choose another", self.invoke("retry", self.folder, ok=False))
        self.assertTrue(self.scratch.is_dir())
        self.output.unlink()
        setup = Mock()
        launch = self.request("retry", self.folder, setup=setup, fetch=lambda *_: "signed",
                              admin=lambda: [])
        setup.assert_not_called()
        self.assertIn(Path("fixed app.deb"), launch)
        self.assertEqual(json.loads(launch[-1]), args)
        self.assertFalse(self.scratch.exists())
        self.assertEqual(self.log.read_text(), "diagnostic")

    def test_retry_preview_reads_fixed_list_without_cleaning_or_downloading(self):
        self.new_run("image", "k1", "--use-apt", "--package-list", "my list", "--setup")
        Path("my list").write_text("hello=2.10-5\n")
        trace = self.invoke("retry", self.folder, "--dry-run")
        self.assertIn("Retry: ./builder image k1 --use-apt --package-list 'my list'", trace)
        self.assertNotIn("--setup", trace)
        self.assertIn("hello=2.10-5", trace)
        self.assertIn("Would remove only", trace)
        self.assertIn("only when retrying a kernel", self.invoke("retry", self.folder, "--jobs", "1", ok=False))
        self.assertEqual((self.scratch / "half.tar.gz.partial").read_text(), "unfinished")
        self.assertFalse(Path("build/downloads").exists())

    def test_kernel_retry_can_lower_parallelism_without_changing_the_old_record(self):
        self.new_run("k3", "--jobs", "8", "--no-deps", kind="kernel")
        saved = (self.folder / "run.json").read_bytes()
        output = io.StringIO()
        run = Mock()
        with patch.dict(cli["main"].__globals__, run=run, capture=lambda *_: "riscv64"), \
                patch.object(sys, "argv", ["builder", "retry", str(self.folder), "--jobs", "2", "--dry-run"]), \
                contextlib.redirect_stdout(output):
            cli["main"]()
        run.assert_called_once_with(ROOT / "packaging/build-package.sh", "linux", "k3", "--dry-run")
        self.assertIn("./builder kernel k3 --no-deps --jobs 2", output.getvalue())
        self.assertIn("Would remove only", output.getvalue())
        with self.assertRaisesRegex(ValueError, "positive --jobs"):
            self.request("retry", self.folder, "--jobs", 0, capture=lambda *_: "riscv64")
        self.assertTrue(self.scratch.is_dir())
        actual = self.request("retry", self.folder, "--jobs", 2, capture=lambda *_: "riscv64")
        self.assertEqual(actual[1:], ("k3", "--no-deps", "--jobs", "2"))
        self.assertEqual((self.folder / "run.json").read_bytes(), saved)
        self.assertFalse(self.scratch.exists())

    def test_cross_retry_preserves_mode_and_allows_changing_parallelism(self):
        self.new_run("k1", "--cross", "--no-deps", "--jobs", "4", kind="kernel")
        with self.assertRaisesRegex(ValueError, "amd64"):
            self.request("retry", self.folder, capture=lambda *_: "riscv64")
        self.assertTrue(self.scratch.is_dir())
        cmd = self.request("retry", self.folder, "--jobs", "2", capture=lambda *_: "amd64")
        self.assertEqual(cmd[1:], ("k1", "--cross", "--no-deps", "--jobs", "2"))
        self.assertFalse(self.scratch.exists())

    def test_retries_only_the_kernel_command(self):
        self.new_run("k1", "--layer", "a layer", "--output", "out/k3/box 1.tar.gz", kind="kernel")
        self.assertIn("layer.json", self.invoke("retry", self.folder, ok=False))
        self.assertTrue(self.scratch.is_dir())
        shutil.copytree(ROOT / "examples/vcan", "a layer")
        self.output.mkdir()
        (self.output / "old").touch()
        with self.assertRaisesRegex(ValueError, "another --output"):
            self.request("retry", self.folder, capture=lambda *_: "riscv64")
        self.assertTrue(self.scratch.is_dir())
        (self.output / "old").unlink()
        self.assertEqual(self.request("retry", self.folder, capture=lambda *_: "riscv64"),
                         (ROOT / "packaging/build-kernel.sh", "k1", "--layer", Path("a layer"),
                          "--output", self.output))
        self.assertFalse(self.scratch.exists())

    def test_prepare_only_retries_from_a_laptop_and_keeps_the_original_log(self):
        layer = Path("my driver")
        (layer / "linux/k1").mkdir(parents=True)
        (layer / "layer.json").write_text("{}")
        target = self.root / "sources"
        attempt = ("kernel", "k1", "--prepare-only", "--layer", layer, "--output", target)
        first = self.invoke(*attempt, ok=False)
        self.assertIn("./builder retry ", first)
        run, = target.glob("run-*")
        log = run / "prepare.log"
        original = log.read_bytes()
        self.assertIn(b"layer.json", original)
        self.assertTrue((run / "scratch").exists())
        self.assertIn("Would remove only", self.invoke("clean", run, "--dry-run"))
        self.assertIn("--prepare-only", self.invoke("retry", run, "--jobs", "2", ok=False))
        self.assertIn("layer.json", self.invoke("retry", run, "--dry-run", ok=False))
        shutil.copy(ROOT / "examples/vcan/layer.json", layer)
        config = layer / "linux/k1/kernel.config"
        config.write_text("CONFIG_CAN_VCAN=oops\n")
        self.assertIn("kernel.config:1", self.invoke("retry", run, ok=False))
        self.assertTrue((run / "scratch").exists())
        config.write_text("CONFIG_CAN_VCAN=m\n")
        self.assertIn("Would remove only", self.invoke("retry", run, "--dry-run"))
        self.assertTrue((run / "scratch").exists())
        second = self.request("retry", run)
        self.assertEqual(second, (ROOT / "packaging/build-kernel.sh", "k1", "--prepare-only",
                                  "--layer", layer, "--output", target))
        self.assertFalse((run / "scratch").exists())
        self.assertEqual(log.read_bytes(), original)

    def staged_image(self):
        self.new_run()
        self.log.unlink()
        for suffix in (".packages.tsv", ".integration.txt", ".tar.gz.sha256", ".tar.gz"):
            (self.stage / ("box 1" + suffix)).write_text(suffix)

    def test_publish_rollback_preserves_concurrent_output(self):
        self.staged_image()
        real_link = os.link

        def race(source, destination):
            if destination == self.output:
                destination.write_text("from another build")
            real_link(source, destination)

        with patch.object(os, "link", side_effect=race), self.assertRaises(FileExistsError):
            build_run.publish(self.folder, self.output, True)
        self.assertEqual(list(self.output.parent.iterdir()), [self.output])
        self.assertEqual(self.output.read_text(), "from another build")
        self.assertTrue((self.folder / "run.json").exists())

    def test_publish_requires_all_sidecars_before_exposing_an_image(self):
        self.staged_image()
        (self.stage / "box 1.tar.gz.sha256").unlink()
        with self.assertRaisesRegex(ValueError, "Missing output"):
            build_run.publish(self.folder, self.output, True)
        self.assertEqual(list(self.output.parent.iterdir()), [])
        self.assertTrue((self.folder / "run.json").exists())

    def test_interrupt_after_link_removes_just_this_attempt(self):
        self.staged_image()
        real_link = os.link
        other = self.output.parent / "another-image.tar.gz"
        other.write_text("keep")

        def interrupt(source, destination):
            real_link(source, destination)
            if destination == self.output:
                build_run.interrupted(15, None)

        with patch.object(os, "link", side_effect=interrupt), self.assertRaises(InterruptedError):
            build_run.publish(self.folder, self.output, True)
        self.assertEqual(list(self.output.parent.iterdir()), [other])
        self.assertEqual(other.read_text(), "keep")
        self.assertTrue((self.folder / "run.json").is_file())
        self.assertTrue((self.stage / self.output.name).is_file())

    def test_publish_across_devices_and_cleanup_on_success(self):
        self.staged_image()
        real_link = os.link
        order = []

        def other_device(source, destination):
            if Path(source).parent == self.stage:
                raise OSError(errno.EXDEV, "different disks")
            order.append(destination)
            real_link(source, destination)

        with patch.object(os, "link", side_effect=other_device):
            build_run.publish(self.folder, self.output, True)
        self.assertEqual(order[-1], self.output)
        self.assertEqual(self.output.read_text(), ".tar.gz")
        self.invoke("clean", self.folder, ok=False)
        build_run.finish(self.folder, False)
        self.assertFalse(self.folder.exists())
        self.assertEqual(len(list(self.output.parent.iterdir())), 4)

    def test_completed_kernel_keeps_tree_only_if_requested(self):
        self.new_run(kind="kernel")
        self.output.mkdir()
        (self.stage / "image.deb").touch()
        (self.stage / "SHA256SUMS").touch()
        build_run.publish(self.folder, self.output, False)
        build_run.finish(self.folder, True)
        self.assertTrue(self.scratch.exists())
        self.assertFalse(self.stage.exists())
        self.invoke("clean", self.folder, ok=False)
        self.assertTrue((self.output / "image.deb").is_file())

    def test_import_logs_survive_failure_but_not_success(self):
        self.staged_image()
        logs = [self.folder / name for name in ("import.log", "dpkg-audit.log", "rootfs.log")]
        for path in logs:
            path.write_text("diagnostic")
        with patch.object(os, "link", side_effect=OSError(errno.ENOSPC, "disk full")), \
                self.assertRaises(OSError):
            build_run.publish(self.folder, self.output, True)
        for path in logs:
            self.assertEqual(path.read_text(), "diagnostic")
        build_run.publish(self.folder, self.output, True)
        build_run.finish(self.folder, False)
        self.assertFalse(self.folder.exists())
        self.assertTrue(self.output.is_file())


if __name__ == "__main__":
    unittest.main()
