"""Execute the actual build entry-point identity generators without building."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
COMMIT = '0123456789abcdef0123456789abcdef01234567'


class BuildIdentity(unittest.TestCase):
    def run_case(self, script, expected, package='', legacy=''):
        text = (ROOT / script).read_text()
        start = text.index('function create_version_id()')
        function = text[start:text.index('\nfunction ', start + 1)]
        with tempfile.TemporaryDirectory(prefix='identity-test-', dir=ROOT) as directory:
            root = Path(directory)
            (root / 'bsp/spacemit/platform').mkdir(parents=True)
            env = dict(os.environ, TOP_DIR=str(root), TARGET_BOARD='os0_rcpu',
                       TOP_TARGET_BOARD='os0_rcpu', K3_PACKAGE_SOURCE_COMMIT=package,
                       GIT_COMMIT_ID=legacy)
            result = subprocess.run(['bash', '-c', 'mk_info(){ :; }; mk_error(){ :; };\n' +
                                     function + '\ncreate_version_id'], env=env,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode == 0, expected, result.stderr)
            target = root / 'bsp/spacemit/platform/version_id_gen.cc'
            if expected:
                self.assertIn('os0_rcpu:' + COMMIT[-12:], target.read_text())
            else:
                self.assertFalse(target.exists())

    def test_both_entrypoints(self):
        for script in ('build.sh', 'build_top.sh'):
            for value, expected in ((COMMIT, True), ('bad', False), ('', False)):
                with self.subTest(script=script, value=value):
                    self.run_case(script, expected, package=value)

    def test_existing_release_interface(self):
        self.run_case('build_top.sh', True, legacy=COMMIT)
        self.run_case('build_top.sh', True, package=COMMIT, legacy=COMMIT)
        self.run_case('build_top.sh', False, legacy='short')
        self.run_case('build_top.sh', False, package=COMMIT, legacy='f' * 40)


if __name__ == '__main__':
    unittest.main()
