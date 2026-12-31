#!/usr/bin/python3
"""Record the separate ESOS-lite Git input before and after the firmware build."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

STATE = 'debian/.esos-lite-build-input.json'
RECEIPT = 'output/esos/source-inputs.json'


def identity(root):
    lite = root / 'components/esos-lite'
    if not (lite / 'rt-thread/build_top.sh').is_file():
        raise ValueError('ESOS-lite source is missing')
    if not (lite / '.git').exists():
        # An assembled source archive has no .git.  Do not invent a commit.
        return {'verification': 'unavailable'}
    def git(*args):
        return subprocess.run(['git', '-C', str(lite), *args], check=True,
                              capture_output=True, text=True).stdout.strip()
    if Path(git('rev-parse', '--show-toplevel')).resolve() != lite.resolve():
        raise ValueError('ESOS-lite is not a separate Git checkout')
    commit = git('rev-parse', '--verify', 'HEAD^{commit}')
    tree = git('rev-parse', '--verify', 'HEAD^{tree}')
    if not re.fullmatch(r'[0-9a-f]{40}', commit) or not re.fullmatch(r'[0-9a-f]{40}', tree):
        raise ValueError('invalid ESOS-lite identity')
    if git('status', '--porcelain', '--untracked-files=all'):
        raise ValueError('ESOS-lite checkout has tracked or untracked changes')
    return {'verification': 'git-clean', 'commit': commit, 'tree': tree}


def begin(root):
    (root / STATE).write_text(json.dumps(identity(root), sort_keys=True) + '\n')


def finish(root):
    before = json.loads((root / STATE).read_text())
    after = identity(root)
    if before != after:
        raise ValueError('ESOS-lite source changed during firmware build')
    build = json.loads((root / 'output/esos/firmware-receipt.json').read_text())
    fit = (root / 'output/esos/esos.itb').read_bytes()
    digest = hashlib.sha256(fit).hexdigest()
    if digest != build['sha256'] or len(fit) != build['bytes']:
        raise ValueError('ESOS output differs from firmware build receipt')
    result = {'schema_version': 1, 'esos_source_commit': build['source_commit'],
              'esos_lite': after, 'firmware_sha256': digest}
    (root / RECEIPT).write_text(json.dumps(result, sort_keys=True, indent=2) + '\n')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('begin', 'finish'))
    parser.add_argument('--root', type=Path, default=Path.cwd())
    args = parser.parse_args()
    root = args.root.resolve()
    if args.command == 'begin':
        begin(root)
    else:
        print(json.dumps(finish(root), sort_keys=True))
