"""Offline tests for importing Debian archives. No root, network or board needed."""
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
cli = runpy.run_path(str(ROOT / "builder"))
import rootfs_archive as archive
import rootfs_boot as boot
import release
from stubble_fixture import boot_payload


def package(name, arch):
    return f"Package: {name}\nStatus: install ok installed\nArchitecture: {arch}\nVersion: 1.0\n\n"


class ImportTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.cwd = Path(work.name)
        self.path = self.cwd / "my rootfs.tar.gz"
        self.root = self.cwd / "root"
        self.root.mkdir()

    def make(self, *, board="k3", version="13.8", arch="riscv64", kernel=True, extra=(),
             prefix="./", skip=None, plain=False, hook_mode=0o755, image=None):
        k = "6.1+deb13+1-" + archive.FLAVOURS[board]
        status = package("dpkg", arch) + package("initramfs-tools", "all")
        files = {}
        if kernel:
            status += package("linux-image-" + k, arch)
            tree = b".dtb" if board == "k1" else b".dtbauto"
            path = "boot/vmlinux-" + k
            files[path] = boot_payload(k, [(tree, b"tree")])[path] if image is None else image
            files[f"usr/lib/modules/{k}/modules.dep"] = "modules"
        files.update({"etc/debian_version": version, "usr/bin/dpkg": "dpkg",
                      "var/lib/dpkg/status": status, "usr/sbin/init": ("symlink", "../lib/systemd/systemd"),
                      "sbin": ("symlink", "usr/sbin"), "etc/resolv.conf": ("symlink", "/run/resolver"),
                      "opt/a": "content", "opt/b": ("hardlink", "./opt/a")})
        if plain:
            self.path = self.cwd / "rootfs.tar"
        with tarfile.open(self.path, "w" if plain else "w:gz") as out:
            for name, body in [*files.items(), *extra]:
                if skip and skip in name:
                    continue
                entry = tarfile.TarInfo(prefix + name if name in files else name)
                entry.uid, entry.gid = os.getuid(), os.getgid()
                if name == boot.HOOK:
                    entry.mode = hook_mode
                data = None
                if isinstance(body, tuple):
                    entry.type = {"symlink": tarfile.SYMTYPE, "hardlink": tarfile.LNKTYPE}[body[0]]
                    entry.linkname = body[1]
                else:
                    payload = body.encode() if isinstance(body, str) else body
                    entry.size = len(payload)
                    data = io.BytesIO(payload)
                out.addfile(entry, data)

    def image(self, *args, board="k3", ok=True):
        result = subprocess.run([ROOT / "builder", "image", board, "--rootfs", self.path, *args],
                                cwd=self.cwd, text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout + result.stderr

    def test_plain_and_gzip_preview_without_side_effects(self):
        for board, plain in (("k3", False), ("k1", True)):
            self.make(board=board, plain=plain)
            before = list(self.cwd.iterdir())
            out = self.image("--offline", "--dry-run", "--release", "v1.0", board=board)
            self.assertIn("Replace the entire root file system", out)
            self.assertIn("6.1+deb13+1-" + archive.FLAVOURS[board], out)
            self.assertEqual(before, list(self.cwd.iterdir()))
            self.assertEqual([], list(self.root.iterdir()))

    def test_mount_conflicts_are_explained_before_setup_or_download(self):
        for body, message in (("LABEL=boot /boot/ ext4 defaults 0 2", "separate /boot"),
                              ("/dev/sda /", "Invalid entry"),
                              (("symlink", "../mounts"), "regular file")):
            self.make(extra=[("etc/fstab", body)])
            self.assertIn(message, self.image("--dry-run", ok=False))
            self.assertIn(message, self.image("--setup", ok=False))
        for text in ("", "# empty\n", "LABEL=app /opt ext4 defaults 0 2\n"):
            self.make(extra=[("etc/fstab", text)])
            self.image("--dry-run")
        self.assertEqual([], list(self.root.iterdir()))

    def test_preview_checks_installed_boot_images_before_any_setup(self):
        for board in ("k1", "k3"):
            k = "6.1+deb13+1-" + archive.FLAVOURS[board]
            correct, other = (b".dtb", b".dtbauto") if board == "k1" else (b".dtbauto", b".dtb")
            def image(*trees, uname=k):
                return boot_payload(k, trees, uname=uname)["boot/vmlinux-" + k]
            for data in (b"plain kernel", image((other, b"other")),
                         image((correct, b"dt"), uname="wrong"),
                         image((correct, b"dt"), (b".initrd", b"bad"))):
                with self.subTest(board=board, length=len(data)):
                    self.make(board=board, image=data)
                    out = self.image("--dry-run", board=board, ok=False)
                    self.assertIn("stubble", out)
                    self.assertIn("--kernel-dir", out)
                    self.assertIn("stubble", self.image("--setup", board=board, ok=False))
                    self.assertFalse((self.cwd / "build").exists())
            self.make(board=board, extra=[("boot/vmlinux-9-" + archive.FLAVOURS[board], b"spare")])
            self.assertEqual([k], archive.inspect_archive(self.path, board))

    def test_no_kernel_requires_a_provider(self):
        self.make(kernel=False)
        self.assertIn("--kernel-dir", self.image("--setup", ok=False))
        self.assertIn("linux-image-k3-uefi", self.image("--dry-run", "--use-apt"))
        self.assertIn("linux-image-k1", self.image("--dry-run", "--use-apt", board="k1"))
        self.assertIn("--offline", self.image("--offline", "--use-apt", ok=False))
        self.assertEqual([], archive.inspect_archive(self.path, "k3", kernel_dir=True))

    def test_preview_reports_digest_and_requires_whole_mib(self):
        self.make()
        for grow in ("1M", "2G", "1024K", "1048576"):
            output = self.image("--grow-rootfs", grow, "--dry-run")
            self.assertIn(release.sha256(self.path), output)
        for grow in ("1K", "256", "2049K"):
            self.assertIn("whole number of MiB", self.image("--grow-rootfs", grow, "--setup", ok=False))

    def test_preview_reminds_users_that_minbase_may_not_have_a_login(self):
        accounts = "root:x:0:0:root:/root:/bin/bash\nnobody:x:65534:65534:nobody:/:/usr/sbin/nologin\n"
        self.make(extra=[("etc/passwd", accounts)])
        self.assertIn("No regular login user", self.image("--dry-run"))
        accounts += "developer:x:1000:1000::/home/developer:/bin/bash\n"
        self.make(extra=[("etc/passwd", accounts)])
        self.assertNotIn("No regular login user", self.image("--dry-run"))

    def test_local_mismatches_stop_before_setup(self):
        for kwargs, message in [
            (dict(board="k1"), "does not match k3"),
            (dict(arch="amd64"), "riscv64"),
            (dict(version="12.9"), "Debian 13"),
            (dict(skip="usr/sbin/init"), "systemd-sysv"),
            (dict(skip="modules.dep"), "Incomplete"),
            (dict(skip="boot/vmlinux"), "Incomplete"),
            (dict(extra=[("boot/efi/EFI/BOOT/old", "old")]), "Unmount"),
            (dict(extra=[("proc/version", "host")]), "Unmount"),
        ]:
            with self.subTest(kwargs=kwargs):
                self.make(**kwargs)
                self.assertIn(message, self.image("--setup", ok=False))
                self.assertFalse((self.cwd / "build").exists())

    def test_k1_firmware_is_a_pair(self):
        self.make(board="k1", extra=[(boot.ESOS, "firmware")])
        self.assertIn("both K1", self.image("--dry-run", board="k1", ok=False))
        self.make(board="k1", extra=[(boot.ESOS, "firmware"), (boot.HOOK, "hook")])
        self.assertIn("ESOS", self.image("--dry-run", board="k1"))
        self.make(board="k1", extra=[(boot.ESOS, "firmware"), (boot.HOOK, "hook")], hook_mode=0o644)
        self.assertIn("executable", self.image("--setup", board="k1", ok=False))
        self.make(board="k1", extra=[(boot.ESOS, ""), (boot.HOOK, "hook")])
        self.assertIn("nonempty", self.image("--setup", board="k1", ok=False))

    def test_bad_paths_rejected_before_extracting(self):
        for extra in [[("../escape", "")], [("/absolute", "")], [("opt/f", ("hardlink", "../file"))],
                      [("opt/link", ("symlink", "/etc")), ("opt/link/config", "")],
                      [("a/b", ""), ("a", ("symlink", "/tmp"))], [("opt/a", "again")],
                      [("boot/grub", ("symlink", "/grub"))]]:
            with self.subTest(extra=extra):
                self.make(extra=extra)
                with self.assertRaises(ValueError):
                    archive.inspect_archive(self.path, "k3")
        self.assertFalse((self.cwd / "escape").exists())

    def test_wrapper_and_bad_gzip(self):
        self.make(prefix="debian/", skip="opt/b")
        self.assertIn("wrapper directory", self.image("--dry-run", ok=False))
        self.make()
        self.path.write_bytes(self.path.read_bytes()[:-5])
        self.assertIn("checksum", self.image("--dry-run", ok=False))
        self.path.write_bytes(b"not a tar")
        self.assertIn("Cannot read", self.image("--dry-run", ok=False))

    def test_real_tar_preserves_links_and_digest(self):
        self.make()
        digest = release.sha256(self.path)
        archive.unpack(self.path, self.root, "k3", "", False, digest)
        self.assertTrue((self.root / "opt/a").samefile(self.root / "opt/b"))
        self.assertEqual(os.readlink(self.root / "etc/resolv.conf"), "/run/resolver")
        self.assertEqual((self.cwd / "rootfs.sha256").read_text().strip(), digest)
        self.assertEqual(release.sha256(self.path), digest)

    def test_incomplete_plain_export_and_concatenated_input(self):
        self.make(plain=True)
        data = self.path.read_bytes()
        with tarfile.open(self.path) as tar:
            tar.getmembers()
            boundary = tar.offset
        for length in (boundary, boundary + 512, boundary + 1023):
            self.path.write_bytes(data[:length])
            self.assertIn("Incomplete rootfs tar", self.image("--dry-run", ok=False))
        self.path.write_bytes(data + data)
        self.assertIn("Unexpected data", self.image("--dry-run", ok=False))
        # An invalid header followed by zero padding can look like a valid end.
        self.path.write_bytes(data[:boundary] + b"!" + data[boundary + 1:])
        self.assertIn("Cannot read", self.image("--dry-run", ok=False))

    def test_changed_archive_fails_before_unpack(self):
        self.make()
        digest = release.sha256(self.path)
        self.make(board="k1")
        with self.assertRaisesRegex(ValueError, "changed"):
            archive.unpack(self.path, self.root, "k3", "", False, digest)
        self.assertEqual([], list(self.root.iterdir()))

    def test_real_request_and_retry_use_the_archive_and_digest(self):
        self.make()
        request = ["image", "k3", "--rootfs", str(self.path), "--work", str(self.cwd),
                   "--output", str(self.cwd / "result.tar.gz"), "--offline"]
        calls = []
        with patch.dict(cli["main"].__globals__, run=lambda *args: calls.append(args),
                        fetch=lambda *args: self.cwd / "signed.tar.gz", admin=lambda: []), \
             patch.object(sys, "argv", ["builder", *request]):
            cli["main"]()
        cmd = calls[-1]
        self.assertEqual(cmd[cmd.index("--rootfs") + 1], self.path)
        self.assertEqual(cmd[cmd.index("--board") + 1], "k3")
        self.assertEqual(cmd[cmd.index("--rootfs-sha256") + 1], release.sha256(self.path))
        self.assertEqual(json.loads(cmd[cmd.index("--builder-request") + 1]), request)
        self.assertIn("--no-network", cmd)

    def test_replace_boot_mounts_and_keep_data(self):
        text = ("# site\n/dev/sda / ext4 defaults 0 1\nUUID=old /boot/efi vfat defaults 0 2\n"
                "LABEL=files /data ext4 nofail 0 2\n")
        template = ("UUID=root / ext4 defaults,x-systemd.growfs 0 1\nUUID=ESP /boot/efi vfat defaults 0 2\n"
                    "LABEL=desktop /other ext4 defaults 0 2\n")
        result = boot.mounts(text, template, "root", "ESP")
        self.assertIn("UUID=root / ext4", result)
        self.assertIn("x-systemd.growfs", result)
        self.assertNotIn("/other", result)
        self.assertIn("UUID=ESP /boot/efi vfat", result)
        self.assertIn("LABEL=files /data ext4 nofail", result)
        self.assertNotIn("old", result)
        self.assertNotIn("/dev/sda", result)
        with self.assertRaisesRegex(ValueError, "separate /boot"):
            boot.mounts("LABEL=boot /boot ext4 defaults 0 2", template, "root", "ESP")
        with self.assertRaisesRegex(ValueError, "reference mount"):
            boot.mounts("", template, "root", "OTHER")

    def template(self, board):
        stage = self.cwd / "system"
        stage.mkdir()
        flavour = archive.FLAVOURS[board]
        k = "6.1+deb13+1-" + flavour
        ref = dict(profile="desktop-preview", initial_account_setup="gnome-initial-setup",
                   precreated_user=None, first_boot_user_creation_verified=False, source_set_id="base",
                   boot_layout="root", kernel_image_format="stubble", kernel_release=k,
                   kernel_metapackage="linux-image-" + flavour, root_uuid="root", boot_uuid="root",
                   os_volumes=[dict(file="esp.vfat"), dict(file="rootfs.ext4", uuid="root", size_mib=10)])
        (stage / boot.REF).write_text(json.dumps(ref))
        menu = f"menuentry 'Linux' {{\n linux /boot/vmlinux-{k} root=UUID=root ro\n initrd /boot/initrd.img-{k}\n}}\n"
        files = {boot.MENU: menu.encode(),
                 "etc/fstab": b"UUID=root / ext4 defaults 0 1\nUUID=ESP /boot/efi vfat defaults 0 2\n",
                 boot.SERIAL_CONSOLE: b"check-console", boot.ESOS: b"firmware", boot.HOOK: b"hook",
                 **dict.fromkeys(boot.DEFAULTS, b"GRUB_TIMEOUT=5\n")}
        for mocked in (patch.object(boot, "volume_id", side_effect=["root", "ESP"]),
                       patch.object(boot, "read_volume", side_effect=lambda _, path: files[path])):
            mocked.start()
            self.addCleanup(mocked.stop)
        return stage, k

    def test_reference_boot_files_without_reference_accounts(self):
        stage, k = self.template("k3")
        boot.put(self.root, "etc/passwd", b"product")
        (self.root / "etc/resolv.conf").symlink_to("../run/my-resolver")
        boot.prepare(self.root, stage, "k3")
        self.assertEqual((self.root / boot.SERIAL_CONSOLE).read_bytes(), b"check-console")
        self.assertEqual((self.root / "etc/passwd").read_bytes(), b"product")
        self.assertEqual(os.readlink(self.cwd / "resolv.conf"), "../run/my-resolver")
        self.assertFalse((self.root / boot.ESOS).exists())
        self.assertEqual((self.root / "tmp").stat().st_mode & 0o7777, 0o1777)
        (self.cwd / "rootfs.sha256").write_text("1" * 64 + "\n")
        (self.cwd / "packages.tsv").write_text("linux-image-" + k + "\t1.0\n")
        with patch.object(boot, "check_kernel") as check:
            boot.reference(self.root, stage, "k3", [k], 12 * 1048576)
            check.assert_called_once_with(self.root, "k3", k)
        ref = json.loads((stage / boot.REF).read_text())
        self.assertEqual(json.loads((self.root / "boot" / boot.REF).read_text()), ref)
        self.assertEqual(ref["profile"], "custom-rootfs")
        self.assertEqual(ref["rootfs_sha256"], "1" * 64)
        self.assertEqual(ref["os_volumes"][1]["size_mib"], 12)
        for key in ("kernel_metapackage", "source_set_id", "initial_account_setup",
                    "precreated_user", "first_boot_user_creation_verified"):
            self.assertNotIn(key, ref)

    def test_k1_inherits_the_pair_when_both_absent(self):
        stage, _ = self.template("k1")
        boot.prepare(self.root, stage, "k1")
        self.assertEqual((self.root / boot.ESOS).read_bytes(), b"firmware")
        self.assertEqual((self.root / boot.HOOK).read_bytes(), b"hook")
        self.assertTrue(os.access(self.root / boot.HOOK, os.X_OK))
        self.assertTrue((self.cwd / "esos-from-template").exists())

    def test_k1_keeps_custom_firmware_and_console_settings(self):
        stage, _ = self.template("k1")
        for name in (boot.ESOS, boot.HOOK, boot.SERIAL_CONSOLE):
            boot.put(self.root, name, b"custom", 0o755 if name == boot.HOOK else 0o644)
        boot.prepare(self.root, stage, "k1")
        for name in (boot.ESOS, boot.HOOK, boot.SERIAL_CONSOLE):
            self.assertEqual((self.root / name).read_bytes(), b"custom")
        self.assertFalse((self.cwd / "esos-from-template").exists())

    def test_reject_wrong_template_before_writing(self):
        stage, _ = self.template("k3")
        with self.assertRaisesRegex(ValueError, "matching k1"):
            boot.prepare(self.root, stage, "k1")
        self.assertEqual([], list(self.root.iterdir()))

    def test_invalid_kernel_name_cannot_create_directories(self):
        with self.assertRaisesRegex(ValueError, "does not match k3"):
            boot.check_kernel(self.root, "k3", "bad/subdir/file")
        self.assertFalse((self.root / "boot").exists())

    def test_kernel_layout_is_board_specific(self):
        for board, expected, wrong in (("k1", ".dtb", ".dtbauto"), ("k3", ".dtbauto", ".dtb")):
            k = "6.1+deb13+1-" + archive.FLAVOURS[board]
            sections = {".linux": [b"kernel"], expected: [b"tree"], ".uname": [k.encode() + b"\0"]}
            with patch.object(archive.runpy, "run_path", return_value={"sections": lambda _: sections}):
                boot.check_kernel(self.root, board, k)
                for key, value in ((".initrd", [b"old"]), (wrong, [b"extra"]), (".uname", [b"wrong"])):
                    with patch.dict(sections, {key: value}), self.assertRaisesRegex(ValueError, "stubble"):
                        boot.check_kernel(self.root, board, k)

    def test_host_writes_never_follow_guest_links(self):
        (self.root / "etc").symlink_to(self.cwd)
        with self.assertRaisesRegex(ValueError, "link"):
            boot.put(self.root, "etc/test", b"new")
        self.assertFalse((self.cwd / "test").exists())
        target = self.cwd / "file"
        target.write_text("old")
        os.link(target, self.root / "x")
        boot.put(self.root, "x", b"new")
        self.assertEqual(target.read_text(), "old")


if __name__ == "__main__":
    unittest.main()
