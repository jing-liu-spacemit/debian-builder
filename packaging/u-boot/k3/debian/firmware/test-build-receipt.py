import importlib.util
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock
import zlib

spec = importlib.util.spec_from_file_location('receipt', Path(__file__).with_name('build-receipt.py'))
receipt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(receipt)
COMMIT = '0123456789abcdef0123456789abcdef01234567'
ROWS = [{'name': 'fsbl', 'input': 'FSBL.bin'}, {'name': 'uboot', 'input': 'u-boot.itb'}]


class BuildReceipt(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / 'spl').mkdir()
        self.spl = b'compiled-spl:spl:' + COMMIT[:12].encode()
        (self.root / 'spl/u-boot-spl.bin').write_bytes(self.spl)
        (self.root / 'FSBL.bin').write_bytes(b'header' + self.spl)
        (self.root / 'u-boot.itb').write_bytes(b'FIT')
        (self.root / 'u-boot-nodtb.bin').write_bytes(b'U-Boot-g' + COMMIT[:10].encode())
        bootinfo = bytearray(80)
        struct.pack_into('<II4s', bootinfo, 0, 0xb00714f0, 0x00010001, b'NORF')
        struct.pack_into('<III', bootinfo, 32, 0x20000, 0xa0000, 0x74000)
        struct.pack_into('<I', bootinfo, 64, zlib.crc32(bootinfo[:64]))
        self.original_bootinfo = bytes(bootinfo)
        (self.root / 'bootinfo_spinor.bin').write_bytes(bootinfo)
        receipt.prepare_bootinfo(self.root, '65540')
        data = b'bootcmd=test\0\0' + bytes([0xff]) * (256 - 4 - 14)
        env = struct.pack('<I', zlib.crc32(data)) + data
        (self.root / 'u-boot-env-default.bin').write_bytes(env)
        (self.root / 'env.bin').write_bytes(env)
        (self.root / '.config').write_text('CONFIG_K3_SPL_BUILD_ID="spl:' + COMMIT[:12] + '"\n'
                                           'CONFIG_K3_SPL_RELEASE_VERSION=3\nCONFIG_ENV_SIZE=0x100\n')
        check = mock.patch.object(receipt, 'embedded_uboot')
        check.start()
        self.addCleanup(check.stop)
        self.real_capabilities = receipt.os_loader_capabilities
        capability = mock.patch.object(receipt, 'os_loader_capabilities', return_value=(
            {'gpt_partition_type': True}, {'defconfig': 'k3_defconfig', 'config_sha256': 'a' * 64}))
        capability.start()
        self.addCleanup(capability.stop)
        receipt.capture(self.root, COMMIT)

    def tearDown(self):
        self.tmp.cleanup()

    def test_valid_spl_and_uboot(self):
        receipt.verify(self.root, COMMIT, ROWS, '3')

    def test_bootinfo_extension_preserves_bootrom_header_and_crc(self):
        data = (self.root / 'bootinfo_spinor.bin').read_bytes()
        self.assertEqual(data[:68], self.original_bootinfo[:68])
        self.assertEqual(data[76:], self.original_bootinfo[76:])
        self.assertEqual(data[68:72], b'FMPV')
        self.assertEqual(receipt.bootinfo_release(data), 65540)
        self.assertEqual(receipt.snapshot(self.root, COMMIT)['components']['bootinfo']['release_version'], 65540)
        receipt.capture(self.root, COMMIT, '65540')
        with self.assertRaisesRegex(ValueError, 'requested build'):
            receipt.capture(self.root, COMMIT, '65539')

    def test_bootinfo_prepare_accepts_rebuild_and_explicit_version(self):
        path = self.root / 'bootinfo_spinor.bin'
        original = path.read_bytes()
        receipt.prepare_bootinfo(self.root, '65540')
        self.assertEqual(path.read_bytes(), original)
        receipt.prepare_bootinfo(self.root, '65541')
        data = path.read_bytes()
        self.assertEqual(data[:72], original[:72])
        self.assertEqual(data[76:], original[76:])
        self.assertEqual(receipt.bootinfo_release(data), 65541)

    def test_bootinfo_rejects_invalid_versions_without_writing(self):
        path = self.root / 'bootinfo_spinor.bin'
        original = path.read_bytes()
        for version in (None, '', '0', '065540', '-1', '4294967296', '1e5'):
            with self.subTest(version=version), self.assertRaises(ValueError):
                receipt.prepare_bootinfo(self.root, version)
            self.assertEqual(path.read_bytes(), original)

    def test_bootinfo_capture_rejects_missing_or_corrupt_extension(self):
        path = self.root / 'bootinfo_spinor.bin'
        original = path.read_bytes()
        for offset, value in ((68, b'FAIL'), (72, bytes(4)), (76, b'\x01\0\0\0')):
            data = bytearray(original)
            data[offset:offset + 4] = value
            path.write_bytes(data)
            with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, 'extension'):
                receipt.snapshot(self.root, COMMIT)
            with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, 'extension'):
                receipt.prepare_bootinfo(self.root, '65540')
            self.assertEqual(path.read_bytes(), data)
        path.write_bytes(self.original_bootinfo)
        with self.assertRaisesRegex(ValueError, 'extension'):
            receipt.snapshot(self.root, COMMIT)

    def test_bootinfo_prepare_rejects_invalid_header_without_writing(self):
        path = self.root / 'bootinfo_spinor.bin'
        original = path.read_bytes()
        for offset in (0, 4, 8, 32, 64):
            data = bytearray(original)
            data[offset] ^= 1
            path.write_bytes(data)
            with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, 'header or CRC'):
                receipt.prepare_bootinfo(self.root, '65540')
            self.assertEqual(path.read_bytes(), data)

    def test_invalid_spl_version(self):
        for version in ('', '0', '4', '03'):
            with self.subTest(version=version), self.assertRaises(ValueError):
                receipt.verify(self.root, COMMIT, ROWS, version)

    def test_payload_and_source_mismatch(self):
        (self.root / 'FSBL.bin').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            receipt.verify(self.root, COMMIT, ROWS, '3')
        (self.root / 'FSBL.bin').write_bytes(b'header' + self.spl)
        with self.assertRaises(ValueError):
            receipt.verify(self.root, 'f' * 40, ROWS, '3')

    def test_uboot_version_is_not_claimed_as_verified(self):
        receipt.verify(self.root, COMMIT, ROWS[1:], '42')

    def test_receipt_binds_generated_bootinfo_and_default_environment(self):
        result = receipt.snapshot(self.root, COMMIT)
        self.assertEqual(result['components']['bootinfo']['input'], 'bootinfo_spinor.bin')
        self.assertEqual(result['components']['env']['input'], 'env.bin')
        for name in ('bootinfo_spinor.bin', 'env.bin', 'u-boot-env-default.bin'):
            path = self.root / name
            original = path.read_bytes()
            path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
            with self.subTest(name=name), self.assertRaises(ValueError):
                receipt.verify(self.root, COMMIT, ROWS, '3')
            path.write_bytes(original)

    def test_bootinfo_rejects_modified_layout_even_with_valid_crc(self):
        path = self.root / 'bootinfo_spinor.bin'
        data = bytearray(path.read_bytes())
        struct.pack_into('<I', data, 32, 0x30000)
        struct.pack_into('<I', data, 64, zlib.crc32(data[:64]))
        path.write_bytes(data)
        with self.assertRaisesRegex(ValueError, 'layout'):
            receipt.snapshot(self.root, COMMIT)

    def test_environment_rejects_wrong_size_and_redundant_layout(self):
        config = self.root / '.config'
        original = config.read_text()
        for suffix in ('CONFIG_ENV_SIZE=0x100\n', 'CONFIG_SYS_REDUNDAND_ENVIRONMENT=y\n'):
            config.write_text(original + suffix)
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                receipt.snapshot(self.root, COMMIT)
        config.write_text(original)

    def parser_fixture(self):
        source = Path(__file__).resolve().parents[2]
        for name in ('drivers/fastboot/fb_spacemit.c', 'lib/uuid.c', 'lib/cJSON.c', 'include/cJSON.h',
                     'configs/k3_defconfig', 'debian/firmware/tests/partition_nor.json'):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((source / name).read_bytes())
        config = self.root / '.config'
        config.write_text(config.read_text() + ''.join('CONFIG_' + name + '=y\n' for name in (
            'TARGET_SPACEMIT_K3', 'PARTITION_TYPE_GUID', 'SPACEMIT_FLASH', 'FASTBOOT_MULTI_FLASH_OPTION',
            'USB_FUNCTION_FASTBOOT', 'SPL_FASTBOOT', 'SPL_FASTBOOT_LOAD')))
        return config.read_text()

    def test_os_capability_requires_actual_build_configuration(self):
        with self.assertRaisesRegex(ValueError, 'configuration'):
            self.real_capabilities(self.root, (self.root / '.config').read_text())

    def test_os_capability_records_compiled_parser_and_nor_vectors(self):
        config = self.parser_fixture()
        capabilities, evidence = self.real_capabilities(self.root, config)
        self.assertEqual(capabilities, {'gpt_partition_type': True})
        self.assertEqual(evidence['defconfig'], 'k3_defconfig')
        self.assertTrue(evidence['parser_test']['passed'])
        self.assertEqual(evidence['parser_test']['cases'], 19)
        self.assertFalse(evidence['parser_test']['hardware_tested'])
        self.assertEqual(evidence['parser_sha256'], evidence['parser_test']['source_sha256'])

    def test_missing_type_propagation_cannot_claim_os_capability(self):
        config = self.parser_fixture()
        parser = self.root / 'drivers/fastboot/fb_spacemit.c'
        parser.write_text(parser.read_text().replace('node_type = cj_type->valuestring;', 'node_type = "";'))
        with self.assertRaisesRegex(ValueError, 'regression'):
            self.real_capabilities(self.root, config)


if __name__ == '__main__':
    unittest.main()
