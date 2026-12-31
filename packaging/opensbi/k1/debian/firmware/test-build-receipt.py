#!/usr/bin/python3
"""Exercise K1 OpenSBI FIT/slot/configuration and package source identity."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent

def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value

M = module('receipt', 'build-receipt.py')
S = module('identity', 'source-identity.py')
COMMIT = '1234567890abcdef1234567890abcdef12345678'
MKIMAGE = shutil.which('mkimage')

def fit(root, data, compression='none'):
    (root / 'fit-payload.bin').write_bytes(data)
    (root / 'test.its').write_text('/dts-v1/; / { description="K1 test"; #address-cells=<1>; images { '
        + 'opensbi { data=/incbin/("fit-payload.bin"); type="firmware"; arch="riscv"; os="opensbi"; '
        + 'compression="' + compression + '"; hash { algo="crc32"; }; }; }; };')
    subprocess.run([MKIMAGE, '-f', 'test.its', str(root / M.PAYLOAD)], cwd=root, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

class BuildReceipt(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='k1-opensbi-receipt-')
        self.addCleanup(self.tmp.cleanup); self.root = Path(self.tmp.name)
        for name in [M.PAYLOAD, M.RAW, M.CONFIG]:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
        self.config = 'CONFIG_PLATFORM_SPACEMIT_K1X=y\nCONFIG_PLATFORM_SPACEMIT_K1X_RELEASE_VERSION=1\n'
        (self.root / M.CONFIG).write_text(self.config)
        self.raw = b'OpenSBI source ' + COMMIT.encode()
        (self.root / M.RAW).write_bytes(self.raw)
        fit(self.root, self.raw)

    def test_capture_binds_k1_config_source_and_actual_fit(self):
        row = M.capture(self.root, COMMIT)
        self.assertEqual(row, json.loads((self.root / M.RECEIPT).read_text()))
        self.assertEqual((row['board'], row['platform'], row['defconfig'], row['release_version']),
                         ('k1', 'generic', 'k1_defconfig', 1))
        self.assertEqual(row['config_sha256'], hashlib.sha256(self.config.encode()).hexdigest())
        self.assertEqual(row['sha256'], hashlib.sha256((self.root / M.PAYLOAD).read_bytes()).hexdigest())

    def test_wrong_board_or_numeric_version_is_rejected(self):
        for config in [self.config.replace('K1X=y', 'K3=y'),
                       self.config.replace('VERSION=1', 'VERSION=0'),
                       self.config.replace('VERSION=1', 'VERSION=2147483648'),
                       self.config + 'CONFIG_PLATFORM_SPACEMIT_K1X_RELEASE_VERSION=2\n']:
            (self.root / M.CONFIG).write_text(config)
            with self.assertRaises(ValueError): M.snapshot(self.root, COMMIT)

    def test_old_source_or_other_binary_in_fit_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'exact source commit'):
            M.snapshot(self.root, 'f' * 40)
        (self.root / M.RAW).write_bytes(self.raw + b'other build')
        with self.assertRaisesRegex(ValueError, 'checked uncompressed'):
            M.snapshot(self.root, COMMIT)

    def test_compressed_fit_is_rejected(self):
        fit(self.root, self.raw, 'lzo')
        with self.assertRaisesRegex(ValueError, 'uncompressed'):
            M.snapshot(self.root, COMMIT)

    def test_fit_slot_overflow_is_rejected(self):
        (self.root / M.PAYLOAD).write_bytes(bytes(192 * 1024 + 1))
        with self.assertRaisesRegex(ValueError, 'oversized'):
            M.snapshot(self.root, COMMIT)

    def test_binary_path_must_remain_inside_build_tree(self):
        with tempfile.NamedTemporaryFile() as outside:
            outside.write(self.raw); outside.flush()
            path = self.root / M.RAW; path.unlink(); path.symlink_to(outside.name)
            with self.assertRaisesRegex(ValueError, 'missing or oversized'):
                M.snapshot(self.root, COMMIT)

class SourceIdentity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='k1-source-identity-')
        self.addCleanup(self.tmp.cleanup); self.root = Path(self.tmp.name)
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {'K1_PACKAGE_SOURCE_COMMIT': ''}).start()
        (self.root / 'debian').mkdir(); (self.root / 'debian/control').write_text('Source: ' + S.PACKAGE + '\n')
        path = self.root / S.DEFCONFIG; path.parent.mkdir(parents=True, exist_ok=True); path.write_text(S.BOARD_SYMBOL + '\n')
        (self.root / '.gitignore').write_text('debian/changelog\n')
        self.git('init', '-q'); self.git('config', 'user.email', 'fixture@example.invalid')
        self.git('config', 'user.name', 'Test'); self.git('config', 'commit.gpgsign', 'false')
        self.git('add', '.'); self.git('commit', '-qm', 'fixture')
        self.commit = self.git('rev-parse', 'HEAD').strip()

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.root), *args], text=True, stderr=subprocess.PIPE)

    def test_only_clean_exact_checkout_or_explicit_archive_identity_is_accepted(self):
        self.assertEqual(S.identity(self.root), self.commit)
        with patch.dict(os.environ, {'K1_PACKAGE_SOURCE_COMMIT': 'f' * 40}):
            with self.assertRaises(ValueError): S.identity(self.root)
        child = self.root / 'child'; child.mkdir()
        with self.assertRaises(ValueError): S.identity(child)
        with patch.dict(os.environ, {'K1_PACKAGE_SOURCE_COMMIT': self.commit}):
            self.assertEqual(S.identity(child), self.commit)
        (self.root / 'debian/control').write_text('changed')
        with self.assertRaises(ValueError): S.identity(self.root)

    def test_temporary_changelog_is_valid_deterministic_and_never_replaces_an_existing_one(self):
        first = S.prepare_changelog(self.root, self.commit); path = self.root / 'debian/changelog'; raw = path.read_bytes()
        self.assertTrue(first['changelog_prepared']); self.assertEqual(first['package'], S.PACKAGE)
        self.assertEqual(first['version'], '0~git' + self.commit[:12] + '-1')
        self.assertFalse(S.prepare_changelog(self.root, self.commit)['changelog_prepared'])
        self.assertEqual(raw, path.read_bytes()); self.assertEqual(S.identity(self.root), self.commit)
        with self.assertRaises(ValueError): S.prepare_changelog(self.root, 'f' * 40)
        path.write_bytes(raw.replace(S.PACKAGE.encode(), b'another-package', 1)); wrong = path.read_bytes()
        with self.assertRaises(ValueError): S.prepare_changelog(self.root, self.commit)
        self.assertEqual(wrong, path.read_bytes())

    def test_changelog_preparation_refuses_a_wrong_board(self):
        (self.root / S.DEFCONFIG).write_text('CONFIG_TARGET_SPACEMIT_K3=y\n')
        self.git('add', '.'); self.git('commit', '-qm', 'wrong board')
        with self.assertRaises(ValueError): S.prepare_changelog(self.root, self.git('rev-parse', 'HEAD').strip())
        self.assertFalse((self.root / 'debian/changelog').exists())


if __name__ == '__main__':
    unittest.main()
