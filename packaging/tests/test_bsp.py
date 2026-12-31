"""Public-tag workflows using small local Git repositories and the real packaging scripts."""
import contextlib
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
cli = runpy.run_path(str(ROOT / "builder"))
import board_kernel
import bsp
import build_run
import release


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def commit(repo):
    bsp.git(repo, "add", "-A")
    bsp.git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "-qm", "fixture")
    return bsp.git(repo, "rev-parse", "HEAD")


def diff(name, before, after):
    return f"--- a/{name}\n+++ b/{name}\n@@ -1 +1 @@\n-{before}\n+{after}\n"


class PublicTag(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.cache = self.root / "cache"
        env = patch.dict(os.environ, PACKAGING_SOURCE_CACHE=str(self.cache),
                         GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        env.start()
        self.addCleanup(env.stop)

    def invoke(self, *args, ok=True, root=ROOT):
        proc = subprocess.run([root / "builder", *args], cwd=self.root, text=True, capture_output=True)
        text = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode == 0, ok, text)
        self.assertNotIn("Traceback", text)
        return text

    def source(self):
        self.repo = self.root / "public Linux"
        self.repo.mkdir()
        bsp.git(self.repo, "init", "-q")
        write(self.repo / "Makefile", "VERSION = 6\nPATCHLEVEL = 18\nSUBLEVEL = 3\n")
        write(self.repo / "arch/riscv/boot/key/example", "omit\n")
        write(self.repo / "debian/upstream", "omit\n")
        write(self.repo / "driver.c", "before\n")
        self.driver = "drivers/net/ethernet/stmicro/stmmac/stmmac_main.c"
        write(self.repo / self.driver, "second\n")
        self.base = commit(self.repo)
        self.profile = bsp.linux_profile("k3")
        self.tag = self.profile["tag"]
        bsp.git(self.repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                "tag", "-am", "annotated", self.tag)
        self.profile.update(repository=self.repo.as_uri(), commit=self.base,
                            tag_object=bsp.git(self.repo, "rev-parse", "refs/tags/" + self.tag))

    def fixture(self):
        self.source()
        self.builder = self.root / "builder-tree"
        pkg = self.builder / "packaging"
        shutil.copytree(ROOT / "packaging/lib", pkg / "lib")
        shutil.copy2(ROOT / "builder", self.builder)
        for script in ("build-kernel.sh", "build-package.sh"):
            shutil.copy2(ROOT / "packaging" / script, pkg)
        self.config = pkg / "patch-layer/bsp/linux/k3/source.json"
        write(self.config, json.dumps(self.profile))
        debian = pkg / "linux/k3/debian"
        write(debian / "control", "Source: linux-spacemit\nMaintainer: Test <test@example.invalid>\n\n"
              "Package: linux-spacemit\nArchitecture: all\nDescription: test\n")
        write(debian / "source/format", "3.0 (quilt)\n")
        write(debian / "rules", "#!/usr/bin/make -f\n%:\n\t@:\n")
        (debian / "rules").chmod(0o755)
        write(debian / "flag", "old\n")
        for name in ("debian/changelog", "sources.json"):
            shutil.copy2(ROOT / "packaging/linux/k3" / name, debian.parent / name)
        names = [p["patch"] for p in self.profile["already_upstream"]]
        self.series = debian / "patches/series"
        write(self.series, "\n".join(names) + "\n")
        write(debian / "patches" / names[0], diff(self.driver, "original", "first"))
        write(debian / "patches" / names[1], diff(self.driver, "first", "second"))
        bsp.git(self.builder, "init", "-q")
        commit(self.builder)

    def test_offline_cache_does_not_select_git_or_start_a_download(self):
        marker = self.root / "download-attempt"
        curl = self.root / "curl"
        write(curl, '#!/bin/sh\ntouch "$TEST_MARKER"\nexit 1\n')
        curl.chmod(0o755)
        with patch.dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"],
                        TEST_MARKER=str(marker)):
            for board in ("k1", "k3"):
                self.invoke("kernel", board, "--offline", "--dry-run")
                self.invoke("kernel", board, "--source", "tarball", "--offline", "--dry-run")
                self.assertFalse(self.cache.exists())
            for board in ("k1", "k3"):
                pins = json.loads((ROOT / "packaging/linux" / board / "sources.json").read_text())
                cached = self.cache / "orig" / Path(pins["orig_tarball"]["url"]).name
                for command in (("kernel", board, "--source", "tarball", "--prepare-only"),
                                ("board", board)):
                    out = self.invoke(*command, "--offline", "--output", self.root / command[0] / board, ok=False)
                    self.assertIn(f"Missing or invalid offline source: {cached}", out)
                    write(cached, "wrong checksum")
                self.assertEqual(cached.read_text(), "wrong checksum")
            self.assertIn("Missing offline commit", self.invoke(
                "kernel", "k1", "--source", "git", "--offline", "--prepare-only",
                "--output", self.root / "missing", ok=False))
            self.assertFalse(marker.exists())

    def test_offline_prepare_uses_the_matching_source_archive(self):
        self.fixture()
        pins = self.builder / "packaging/linux/k3/sources.json"
        spec = json.loads(pins.read_text())
        archive = self.cache / "orig" / Path(spec["orig_tarball"]["url"]).name
        archive.parent.mkdir(parents=True)
        bsp.git(self.repo, "archive", "--prefix=linux-spacemit-6.18.3/",
                "--format=tar", "--output", archive, self.base, "Makefile", "arch", "drivers")
        spec["orig_tarball"]["sha256"] = release.sha256(archive)
        write(pins, json.dumps(spec))
        commit(self.builder)
        for options in ((), ("--source", "tarball")):
            out = self.root / ("tarball" if options else "auto")
            self.invoke("kernel", "k3", "--offline", *options, "--prepare-only", "--output", out,
                        root=self.builder)
            [record] = out.glob("build-*/BUILD-INPUTS.txt")
            self.assertEqual(board_kernel.inputs(record.parent)["source_origin"], "orig_tarball")

    def test_tag_fetch_checks_the_tag_object_as_well_as_the_peeled_commit(self):
        self.source()
        target = self.cache / "public.git"
        bsp.fetch_tag(target, self.profile)
        self.assertEqual(bsp.git(target, "rev-parse", self.tag + "^{commit}"), self.base)
        # Retagging the same commit as a lightweight tag must not pass.
        bsp.git(target, "tag", "-f", self.tag, self.base)
        with self.assertRaisesRegex(ValueError, "pinned"):
            bsp.fetch_tag(target, self.profile)
        lightweight = dict(self.profile, tag_object=self.base)
        bsp.verify_tag(target, lightweight)
        with self.assertRaisesRegex(ValueError, "pinned"):
            bsp.verify_tag(target, dict(lightweight, commit="1" * 40))

    def test_prepare_from_tag_removes_only_verified_overlaps_and_replays_both_layer_types(self):
        self.fixture()
        original = self.series.read_bytes()
        layer = self.root / "changes"
        shutil.copytree(ROOT / "examples/vcan", layer)
        edits = layer / "linux/k3"
        (edits / "kernel.config").unlink()
        write(edits / "add.patch", diff("driver.c", "before", "after"))
        write(edits / "debian/meta.patch", diff("debian/flag", "old", "new"))
        out = self.root / "prepared"
        self.invoke("kernel", "k3", "--bsp-tag", self.tag, "--layer", layer,
                    "--prepare-only", "--output", out, root=self.builder)
        [record] = out.glob("build-*/BUILD-INPUTS.txt")
        inputs = board_kernel.inputs(record.parent)
        self.assertEqual(inputs["source_commit"], self.base)
        self.assertEqual(inputs["source_tag_object"], self.profile["tag_object"])
        self.assertTrue(inputs["version"].endswith("+bsp1+vcan1"))
        self.assertIn(release.sha256(edits / "add.patch"), inputs["layer_code_patch_1"])
        self.assertIn(release.sha256(edits / "debian/meta.patch"), inputs["layer_packaging_patch_1"])
        [tree] = (record.parent / "src").glob("linux-spacemit-*")
        self.assertEqual((tree / self.driver).read_text(), "second\n")
        self.assertFalse((tree / "debian/upstream").exists())
        self.assertFalse((tree / "arch/riscv/boot/key/example").exists())
        self.assertEqual((tree / "debian/flag").read_text(), "new\n")
        self.assertEqual((tree / "debian/patches/series").read_text(), "add.patch\n")
        self.assertEqual(self.series.read_bytes(), original)
        subprocess.run(["dpkg-source", "--before-build", "."], cwd=tree, check=True)
        self.assertEqual((tree / "driver.c").read_text(), "after\n")
        self.repo.rename(self.root / "moved")
        self.invoke("kernel", "k3", "--bsp-tag", self.tag, "--offline", "--dry-run", root=self.builder)

    def test_local_edits_require_a_commit_descended_from_the_tag(self):
        self.fixture()
        original = self.base
        write(self.repo / "driver.c", "customer\n")
        local = commit(self.repo)
        write(self.repo / "driver.c", "ignored\n")
        args = ["kernel", "k3", "--bsp-tag", self.tag, "--from-git", self.repo, "--commit"]
        self.assertIn("+bsp1+git" + local[:12], self.invoke(*args, local, "--dry-run", root=self.builder))
        bsp.git(self.repo, "checkout", "-q", "--orphan", "other")
        write(self.repo / "Makefile", "VERSION=6\nPATCHLEVEL=18\nSUBLEVEL=7\n")
        other = commit(self.repo)
        self.assertNotEqual(other, original)
        self.assertIn("must be based on tag", self.invoke(*args, other, "--dry-run", root=self.builder, ok=False))
        self.assertIn("Expected Linux", self.invoke("kernel", "k3", "--from-git", self.repo,
                      "--commit", other, "--dry-run", root=self.builder, ok=False))
        self.assertIn("40-character", self.invoke(*args, "HEAD", "--dry-run", root=self.builder, ok=False))
        self.assertFalse(self.cache.exists())

    def test_missing_upstream_fix_is_never_silently_dropped(self):
        self.fixture()
        write(self.repo / self.driver, "original\n")
        changed = commit(self.repo)
        message = self.invoke("kernel", "k3", "--bsp-tag", self.tag, "--from-git", self.repo, "--commit",
                              changed, "--prepare-only", "--output", self.root / "tmp", root=self.builder, ok=False)
        self.assertIn("Cannot confirm the upstream fix", message)

    def test_preview_requires_the_right_tag_and_creates_nothing(self):
        for board in ("k1", "k3"):
            profile = bsp.linux_profile(board)
            plan = self.invoke("image", board, "--bsp-tag", profile["tag"], "--cross", "--dry-run")
            self.assertIn(profile["commit"], plan)
            self.assertIn(f"{board} v1.0 -> out/{board}/custom.tar.gz", plan)
            self.assertIn(f"out/{board}/custom.kernel", plan)
            self.assertIn(profile["tag"], self.invoke("kernel", board, "--bsp-tag", "main",
                                                      "--dry-run", ok=False))
            self.assertIn("Missing repository", self.invoke("image", board, "--bsp-tag", profile["tag"],
                                                           "--offline", "--dry-run", ok=False))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_image_builds_then_checks_kernel_before_integration(self):
        board = "k3"
        tag = bsp.linux_profile(board)["tag"]
        out = self.root / "board.tar.gz"
        kernel_dir = self.root / "board.kernel"
        events = []

        def compile_kernel(args, *, preview=False):
            self.assertEqual((args.bsp_tag, args.cross, args.jobs, args.output), (tag, True, 2, kernel_dir))
            events.append("preview" if preview else "compile")

        def fetch(args, role):
            self.assertEqual((args.release, role), ("v1.0", "GNOME"))
            events.append("verify")
            return self.root / "template"

        def invoke(*cmd):
            if "--system" in cmd:
                events.append("integrate")
                self.assertEqual(cmd[cmd.index("--kernel-dir") + 1], kernel_dir)
                self.assertIn("--keep-old-kernel", cmd)

        args = ["builder", "image", board, "--bsp-tag", tag, "--cross", "--jobs", "2", "--output", str(out),
                "--work", str(self.root / "work"), "--keep-old-kernel"]
        with patch.dict(cli["main"].__globals__, kernel=compile_kernel, run=invoke, admin=lambda: [],
                        check_kernel=lambda *a: events.append("check"), capture=lambda *a: "amd64", fetch=fetch), \
                patch.object(sys, "argv", args), contextlib.redirect_stdout(io.StringIO()):
            cli["main"]()
        self.assertEqual(events, ["preview", "verify", "compile", "check", "integrate"])

    def test_approved_key_can_be_installed_offline_and_cannot_overwrite_another_key(self):
        dest = self.root / release.KEY
        with patch.object(release.subprocess, "run", Mock(side_effect=AssertionError("unexpected download"))):
            release.install_key(dest)
            self.assertEqual(release.sha256(dest), release.KEY_SHA256)
            dest.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "SHA256 mismatch"):
                release.install_key(dest)
            self.assertEqual(dest.read_bytes(), b"changed")

    def test_reuse_complete_boot_packages_in_an_image_or_a_failed_image_retry(self):
        board = "k1"
        profile = bsp.linux_profile(board)
        pins = release.read_json(ROOT / "packaging/linux/k1/sources.json")
        version = pins["upstream_version"] + "-" + pins["debian_revision"] + profile["suffix"]
        kernel = self.root / "board.kernel"
        kernel.mkdir()
        record = kernel / "BUILD-INPUTS.txt"
        write(record, f"component=linux\nboard=k1\nversion={version}\nsource_origin=github_tag\n"
              f"source_repository={profile['repository']}\nsource_tag={profile['tag']}\n"
              f"source_tag_object={profile['tag_object']}\nsource_tag_commit={profile['commit']}\n"
              f"source_commit={profile['commit']}\n")
        pkg = self.root / "pkg"
        for name in ("linux-image-k1", "linux-image-6.6.63+deb13+17-k1"):
            write(pkg / "DEBIAN/control", f"Package: {name}\nVersion: {version}\nArchitecture: riscv64\n"
                  "Maintainer: Test <test@example.invalid>\nDescription: test\n")
            subprocess.run(["dpkg-deb", "--build", "--root-owner-group", pkg,
                            kernel / f"{name}_{version}_riscv64.deb"], check=True, stdout=subprocess.DEVNULL)
        sums = kernel / "SHA256SUMS"
        write(sums, "".join(f"{release.sha256(p)}  {p.name}\n" for p in kernel.iterdir()))
        preview = self.invoke("image", board, "--kernel-dir", kernel, "--dry-run")
        self.assertIn(f"{board} v1.0 ->", preview)
        self.assertIn(version, preview)
        folder = self.root / "run-20260101T000000Z-abcdef"
        folder.mkdir()
        args = ["image", board, "--bsp-tag", profile["tag"], "--setup", "--output", "board.tar.gz"]
        with patch.object(os, "getcwd", return_value=str(self.root)):
            build_run.start(folder, "image", self.root / "board.tar.gz", [json.dumps(args)])
        trace = self.invoke("retry", folder, "--dry-run")
        self.assertIn(version, trace)
        self.assertNotIn("Build the kernel from", trace)
        write(record, record.read_text() + "layer_name=stale\n")
        self.assertIn("Unverified", self.invoke("retry", folder, "--dry-run", ok=False))
        self.assertTrue((folder / "scratch").is_dir())
        write(sums, "".join(line for line in sums.read_text().splitlines(True) if "BUILD-INPUTS" not in line))
        self.assertIn("Missing BUILD-INPUTS", self.invoke("image", board, "--kernel-dir", kernel,
                                                         "--dry-run", ok=False))
