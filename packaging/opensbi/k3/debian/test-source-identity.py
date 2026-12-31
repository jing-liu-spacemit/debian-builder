import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
COMMIT = '0123456789abcdef0123456789abcdef01234567'


class Identity(unittest.TestCase):
    def test_archive_values(self):
        with tempfile.TemporaryDirectory(dir=ROOT, prefix='identity-test-') as d:
            for value, valid in ((COMMIT, True), ('bad', False), ('', False)):
                with self.subTest(valid=valid, empty=not value):
                    p = subprocess.run(['python3', str(ROOT / 'debian/source-identity.py'), '--root', d],
                                       env=dict(os.environ, K3_PACKAGE_SOURCE_COMMIT=value),
                                       capture_output=True, text=True)
                    self.assertEqual(p.returncode == 0, valid)
                    if valid: self.assertEqual(p.stdout.strip(), COMMIT)


if __name__ == '__main__': unittest.main()
