"""Check argv before letting the customer repository tool talk to aptly."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "customer-archive/customer-archive.sh"


class ArchiveCommandLine(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.calls = self.root / "calls"
        self.env = dict(PATH=f"{self.root}:/usr/bin:/bin", HOME=str(self.root),
                        CUSTOMER_DATE="20261220", CUSTOMER_GPG_KEY="test-only")
        stub = self.root / "aptly"
        stub.write_text("""#!/bin/sh
printf '%s\\n' "$*" >> calls
case "$1 $2 $3" in
    'snapshot show merged-'*|'snapshot show own-'*|'publish show '*) exit 1 ;;
esac
""")
        stub.chmod(0o755)

    def command(self, *args):
        self.calls.unlink(missing_ok=True)
        return subprocess.run([SCRIPT, *args], cwd=self.root, env=self.env,
                              timeout=10, text=True, capture_output=True)

    def test_help_never_runs_aptly(self):
        for action in ("mirror", "add", "publish", "rollback"):
            with self.subTest(action=action):
                result = self.command(action, "--help")
                self.assertFalse(self.calls.exists(), self.calls.read_text() if self.calls.exists() else "")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("CUSTOMER_DATE", result.stdout)
                self.assertIn("README_EN.md", result.stdout)

    def test_bad_arguments_never_run_aptly(self):
        for args in (("publish", "--dry-run"), ("publish", "20261219"),
                     ("mirror", "wrong"), ("rollback", "20261220", "extra"),
                     ("rollback",), ("add", "missing.deb")):
            with self.subTest(args=args):
                result = self.command(*args)
                self.assertFalse(self.calls.exists(), self.calls.read_text() if self.calls.exists() else "")
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(result.stderr)

    def test_publish_uses_the_selected_upstream_date(self):
        result = self.command("publish")
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = self.calls.read_text().splitlines()
        published, = [line for line in lines if line.startswith("publish snapshot ")]
        self.assertIn("merged-20261220 upstream-non-free-firmware-20261220", published)
        self.assertIn("-distribution=acme-trixie", published)
        self.assertIn("-gpg-key=test-only", published)

    def test_add_is_separate_from_publishing(self):
        package = self.root / "release 1.deb"
        package.touch()
        result = self.command("add", str(package))
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = self.calls.read_text().splitlines()
        self.assertIn(f"repo add own {package}", lines)
        self.assertFalse(any(line.startswith("publish ") for line in lines))


if __name__ == "__main__":
    unittest.main()
