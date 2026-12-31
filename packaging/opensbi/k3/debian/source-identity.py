"""Return the exact source commit for archive and Git builds; never invent one."""
import argparse
import os
from pathlib import Path
import re
import subprocess


def identity(root):
    value = os.environ.get('K3_PACKAGE_SOURCE_COMMIT', '')
    if not value:
        top = subprocess.check_output(['git', '-C', str(root), 'rev-parse', '--show-toplevel'],
                                      stderr=subprocess.DEVNULL, text=True).strip()
        if Path(top).resolve() != root.resolve():
            raise ValueError('source archive needs an explicit exact commit')
        value = subprocess.check_output(['git', '-C', str(root), 'rev-parse', '--verify', 'HEAD'], text=True).strip()
    if not re.fullmatch('[0-9a-f]{40}', value):
        raise ValueError('source identity must be a complete hexadecimal commit')
    return value


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    print(identity(p.parse_args().root))
