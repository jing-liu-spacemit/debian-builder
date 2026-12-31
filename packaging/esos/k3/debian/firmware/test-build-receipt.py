import importlib.util
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock

spec = importlib.util.spec_from_file_location('receipt', Path(__file__).with_name('build-receipt.py'))
receipt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(receipt)
COMMIT = '0123456789abcdef0123456789abcdef01234567'
ROWS = [{'name': 'esos', 'input': receipt.PAYLOAD}]


def elf(core, version):
    names = b'\0.version_id_table\0.shstrtab\0'
    identity = (f'os{core}_rcpu:{COMMIT[-12:]}'.encode() + b'\0').ljust(64, b'\0')
    identity += struct.pack('<I', version)
    identity = identity.ljust(256, b'\0')
    data = bytearray(64 + len(identity) + len(names) + 3 * 64)
    data[:6] = b'\x7fELF\x02\x01'
    struct.pack_into('<H', data, 18, 243)
    shoff = 64 + len(identity) + len(names)
    struct.pack_into('<Q', data, 40, shoff)
    struct.pack_into('<HHH', data, 58, 64, 3, 2)
    data[64:64 + len(identity)] = identity
    data[64 + len(identity):shoff] = names
    struct.pack_into('<IIQQQQIIQQ', data, shoff + 64, 1, 1, 0, 0, 64, len(identity), 0, 0, 1, 0)
    struct.pack_into('<IIQQQQIIQQ', data, shoff + 128, 19, 3, 0, 0, 64 + len(identity), len(names), 0, 0, 1, 0)
    return data


class BuildReceipt(unittest.TestCase):
    def setUp(self):
        self.fit_check = mock.patch.object(receipt, 'verify_fit_core')
        self.fit_check.start()
        self.addCleanup(self.fit_check.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / 'output/esos').mkdir(parents=True)
        (self.root / receipt.PAYLOAD).write_bytes(b'example FIT')
        for i, path in enumerate(receipt.CORES):
            (self.root / path).write_bytes(elf(i, 5))
        receipt.capture(self.root, COMMIT)

    def tearDown(self):
        self.tmp.cleanup()

    def test_correct_version_and_payload(self):
        receipt.verify(self.root, COMMIT, ROWS, '5')

    def test_mismatched_or_missing_version_rejected(self):
        for version in ('0', '6', '', '05'):
            with self.subTest(version=version), self.assertRaises(ValueError):
                receipt.verify(self.root, COMMIT, ROWS, version)

    def test_tampered_payload_and_different_core_rejected(self):
        (self.root / receipt.PAYLOAD).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            receipt.verify(self.root, COMMIT, ROWS, '5')
        (self.root / receipt.PAYLOAD).write_bytes(b'example FIT')
        (self.root / receipt.CORES[1]).write_bytes(elf(1, 6))
        with self.assertRaises(ValueError):
            receipt.verify(self.root, COMMIT, ROWS, '5')

    def test_source_identity_and_corrupt_elf_rejected(self):
        with self.assertRaises(ValueError):
            receipt.verify(self.root, 'f' * 40, ROWS, '5')
        (self.root / receipt.CORES[0]).write_bytes(b'not ELF')
        with self.assertRaises(ValueError):
            receipt.verify(self.root, COMMIT, ROWS, '5')


if __name__ == '__main__':
    unittest.main()
