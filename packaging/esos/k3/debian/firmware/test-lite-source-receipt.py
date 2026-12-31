import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('lite', Path(__file__).with_name('lite-source-receipt.py'))
lite = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lite)


class LiteSourceReceipt(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.src = self.root / 'components/esos-lite'
        (self.src / 'rt-thread').mkdir(parents=True)
        (self.src / 'rt-thread/build_top.sh').write_text('source')
        (self.root / 'debian').mkdir()
        (self.root / 'output/esos').mkdir(parents=True)
        self.fit = self.root / 'output/esos/esos.itb'
        self.fit.write_bytes(b'firmware')
        (self.root / 'output/esos/firmware-receipt.json').write_text(json.dumps({
            'source_commit': 'a' * 40, 'bytes': 8,
            'sha256': hashlib.sha256(b'firmware').hexdigest()}))

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.src), *args], check=True,
                              capture_output=True, text=True).stdout.strip()

    def init_git(self):
        self.git('init', '-q')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('config', 'user.name', 'Test')
        self.git('add', '.')
        self.git('commit', '-qm', 'test')

    def test_archive_is_explicitly_unverified(self):
        lite.begin(self.root)
        self.assertEqual(lite.finish(self.root)['esos_lite'], {'verification': 'unavailable'})

    def test_clean_git_commit_is_bound_to_fit(self):
        self.init_git()
        lite.begin(self.root)
        result = lite.finish(self.root)
        self.assertEqual(result['esos_lite']['commit'], self.git('rev-parse', 'HEAD'))
        self.assertEqual(result['esos_lite']['tree'], self.git('rev-parse', 'HEAD^{tree}'))
        self.assertEqual(result['firmware_sha256'], hashlib.sha256(b'firmware').hexdigest())

    def test_dirty_source_is_rejected_before_and_after_build(self):
        self.init_git()
        lite.begin(self.root)
        (self.src / 'new-file').write_text('changed')
        with self.assertRaises(ValueError):
            lite.finish(self.root)
        with self.assertRaises(ValueError):
            lite.begin(self.root)

    def test_commit_change_and_output_change_are_rejected(self):
        self.init_git()
        lite.begin(self.root)
        (self.src / 'rt-thread/build_top.sh').write_text('changed')
        self.git('add', '.')
        self.git('commit', '-qm', 'another input')
        with self.assertRaises(ValueError):
            lite.finish(self.root)
        lite.begin(self.root)
        self.fit.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            lite.finish(self.root)


if __name__ == '__main__':
    unittest.main()
