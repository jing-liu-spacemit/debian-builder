#!/usr/bin/python3
"""Exercise real FIT parsing, K1 slot/CRC checks and source/changelog identity."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zlib

HERE = Path(__file__).resolve().parent


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


M = module('receipt', 'build-receipt.py')
S = module('identity', 'source-identity.py')
COMMIT = '1234567890abcdef1234567890abcdef12345678'
MKIMAGE = shutil.which('mkimage') or str(HERE.parents[1] / 'tools/mkimage')


def fit(root, data, name, node, compression='none'):
    (root / 'fit-payload.bin').write_bytes(data)
    (root / 'test.its').write_text('/dts-v1/; / { description="K1 test"; #address-cells=<1>; images { '
        + node + ' { data=/incbin/("fit-payload.bin"); type="firmware"; arch="riscv"; os="u-boot"; '
        + 'compression="' + compression + '"; hash { algo="crc32"; }; }; }; };')
    subprocess.run([MKIMAGE, '-f', 'test.its', name], cwd=root, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


class BuildReceipt(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='k1-uboot-receipt-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'spl').mkdir()
        self.config = ('CONFIG_TARGET_SPACEMIT_K1X=y\nCONFIG_K1_SPL_BUILD_ID="spl:' + COMMIT[:12]
                       + '"\nCONFIG_K1_SPL_RELEASE_VERSION=1\nCONFIG_ENV_SIZE=0x4000\n')
        (self.root / '.config').write_text(self.config)
        spl = b'SPL identity spl:' + COMMIT[:12].encode()
        (self.root / 'spl/u-boot-spl.bin').write_bytes(spl)
        (self.root / 'FSBL.bin').write_bytes(bytes(4096) + spl)
        self.raw = b'U-Boot source -g' + COMMIT[:10].encode()
        (self.root / 'u-boot-nodtb.bin').write_bytes(self.raw)
        fit(self.root, self.raw, 'u-boot.itb', 'uboot')
        bootinfo = bytearray(80)
        struct.pack_into('<II4s', bootinfo, 0, 0xb00714f0, 0x10001, b'NORF')
        struct.pack_into('<III', bootinfo, 32, 0x20000, 0x70000, 0x36000)
        struct.pack_into('<I', bootinfo, 64, zlib.crc32(bootinfo[:64]))
        (self.root / 'bootinfo_spinor.bin').write_bytes(bootinfo)
        data = b'bootcmd=test\0\0'.ljust(16380, b'\xff')
        env = struct.pack('<I', zlib.crc32(data)) + data
        for name in ['env.bin', 'u-boot-env-default.bin']:
            (self.root / name).write_bytes(env)

    def test_capture_binds_k1_config_source_and_all_actual_components(self):
        row = M.capture(self.root, COMMIT)
        self.assertEqual(row, json.loads((self.root / M.RECEIPT).read_text()))
        self.assertEqual((row['board'], row['defconfig'], row['spl_release_version']), ('k1', 'k1_defconfig', 1))
        self.assertEqual(row['config_sha256'], hashlib.sha256(self.config.encode()).hexdigest())
        self.assertNotIn('flash_capabilities', row)
        for entry in row['components'].values():
            data = (self.root / entry['input']).read_bytes()
            self.assertEqual((entry['bytes'], entry['sha256']), (len(data), hashlib.sha256(data).hexdigest()))

    def test_slot_overflow_and_stale_embedded_binaries_are_rejected(self):
        for name, changed in [('FSBL.bin', bytes(256 * 1024 + 1)), ('FSBL.bin', b'wrong SPL'),
                              ('u-boot-nodtb.bin', b'wrong source')]:
            with self.subTest(name=name):
                path = self.root / name; original = path.read_bytes(); path.write_bytes(changed)
                with self.assertRaises(ValueError):
                    M.snapshot(self.root, COMMIT)
                path.write_bytes(original)
        fit(self.root, self.raw + b'other build', 'u-boot.itb', 'uboot')
        with self.assertRaisesRegex(ValueError, 'checked uncompressed'):
            M.snapshot(self.root, COMMIT)

    def test_compressed_k1_fit_is_rejected(self):
        fit(self.root, self.raw, 'u-boot.itb', 'uboot', 'lzo')
        with self.assertRaisesRegex(ValueError, 'uncompressed'):
            M.snapshot(self.root, COMMIT)

    def test_bootinfo_crc_and_layout_are_checked(self):
        path = self.root / 'bootinfo_spinor.bin'; original = path.read_bytes()
        broken = bytearray(original); broken[20] ^= 1; path.write_bytes(broken)
        with self.assertRaisesRegex(ValueError, 'BootInfo or CRC'):
            M.snapshot(self.root, COMMIT)
        for offset, limit in [(0x40000, 0x36000), (0x20000, 100)]:
            changed = bytearray(original); struct.pack_into('<I', changed, 32, offset)
            struct.pack_into('<I', changed, 40, limit); struct.pack_into('<I', changed, 64, zlib.crc32(changed[:64]))
            path.write_bytes(changed)
            with self.assertRaisesRegex(ValueError, 'BootInfo/NOR layout'):
                M.snapshot(self.root, COMMIT)

    def test_environment_crc_and_exact_default_image_are_checked(self):
        path = self.root / 'env.bin'; data = bytearray(path.read_bytes()); data[5] ^= 1; path.write_bytes(data)
        with self.assertRaisesRegex(ValueError, 'environment CRC'):
            M.snapshot(self.root, COMMIT)
        struct.pack_into('<I', data, 0, zlib.crc32(data[4:])); path.write_bytes(data)
        with self.assertRaisesRegex(ValueError, 'environment CRC'):
            M.snapshot(self.root, COMMIT)

    def test_wrong_board_identity_and_numeric_versions_are_rejected(self):
        for config in [self.config.replace('K1X=y', 'K3=y'), self.config.replace(COMMIT[:12], 'f' * 12),
                       self.config.replace('RELEASE_VERSION=1', 'RELEASE_VERSION=0'),
                       self.config.replace('RELEASE_VERSION=1', 'RELEASE_VERSION=2147483648')]:
            (self.root / '.config').write_text(config)
            with self.assertRaises(ValueError):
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
