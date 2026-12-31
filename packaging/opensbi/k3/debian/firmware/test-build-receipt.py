import importlib.util
import tempfile
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('build_receipt', Path(__file__).with_name('build-receipt.py'))
receipt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(receipt)
COMMIT = 'a' * 40
ROWS = [{'name': 'opensbi', 'input': receipt.PAYLOAD}]


class BuildReceipt(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.payload = self.root / receipt.PAYLOAD
        self.payload.parent.mkdir(parents=True)
        self.payload.write_bytes(b'built payload')
        self.config = self.root / receipt.CONFIG
        self.config.parent.mkdir(parents=True)
        self.config.write_text('CONFIG_PLATFORM_SPACEMIT_K3_RELEASE_VERSION=9\n')

    def test_exact_payload_and_commit(self):
        receipt.capture(self.root, COMMIT)
        receipt.verify(self.root, COMMIT, ROWS, '9')

    def test_changed_payload_is_rejected(self):
        receipt.capture(self.root, COMMIT)
        self.payload.write_bytes(b'different')
        with self.assertRaises(ValueError):
            receipt.verify(self.root, COMMIT, ROWS, '9')

    def test_changed_commit_or_component_is_rejected(self):
        receipt.capture(self.root, COMMIT)
        with self.assertRaises(ValueError):
            receipt.verify(self.root, 'b' * 40, ROWS, '9')
        with self.assertRaises(ValueError):
            receipt.verify(self.root, COMMIT, [{'name': 'other', 'input': receipt.PAYLOAD}], '9')

    def test_wrong_or_unknown_release_version_is_rejected(self):
        receipt.capture(self.root, COMMIT)
        with self.assertRaises(ValueError):
            receipt.verify(self.root, COMMIT, ROWS, '10')
        with self.assertRaises(ValueError):
            receipt.verify(self.root, COMMIT, ROWS, '')
        self.config.write_text('CONFIG_PLATFORM_SPACEMIT_K3_RELEASE_VERSION=0\n')
        receipt.capture(self.root, COMMIT)
        with self.assertRaises(ValueError):
            receipt.verify(self.root, COMMIT, ROWS, '0')

    def test_missing_or_oversized_payload_is_rejected(self):
        self.payload.unlink()
        with self.assertRaises(ValueError):
            receipt.capture(self.root, COMMIT)
        self.payload.write_bytes(b'x' * 393217)
        with self.assertRaises(ValueError):
            receipt.capture(self.root, COMMIT)


if __name__ == '__main__':
    unittest.main()
