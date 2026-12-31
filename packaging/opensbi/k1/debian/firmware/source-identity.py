#!/usr/bin/python3
"""Resolve an exact K1 source commit, refusing a parent tree or dirty checkout."""
import argparse
from datetime import datetime, timezone
from email.utils import format_datetime
import json
import os
from pathlib import Path
import re
import subprocess

PACKAGE = 'opensbi-spacemit'
DEFCONFIG = 'platform/generic/configs/k1_defconfig'
BOARD_SYMBOL = 'CONFIG_PLATFORM_SPACEMIT_K1X=y'


def identity(root):
    root = Path(root).resolve()
    provided = os.environ.get('K1_PACKAGE_SOURCE_COMMIT', '')
    if provided and not re.fullmatch(r'[a-f0-9]{40}', provided):
        raise ValueError('invalid K1 package source commit')
    top = subprocess.run(['git', '-C', str(root), 'rev-parse', '--show-toplevel'],
                         capture_output=True, text=True)
    if top.returncode == 0 and Path(top.stdout.strip()).resolve() == root:
        current = subprocess.check_output(['git', '-C', str(root), 'rev-parse', '--verify', 'HEAD'],
                                          text=True).strip()
        if provided and provided != current:
            raise ValueError('source commit differs from checked-out HEAD')
        status = subprocess.check_output(['git', '-C', str(root), 'status', '--porcelain', '--untracked-files=no'],
                                         text=True)
        if status:
            raise ValueError('tracked source files have uncommitted changes')
        provided = current
    if not re.fullmatch(r'[a-f0-9]{40}', provided):
        raise ValueError('source archive requires an explicit exact K1 commit')
    return provided


def prepare_changelog(root, expected):
    root = Path(root).resolve()
    commit = identity(root)
    if commit != expected:
        raise ValueError('prepared package differs from resolved component commit')
    if (re.findall(r'^Source: (\S+)$', (root / 'debian/control').read_text(), re.M) != [PACKAGE]
            or BOARD_SYMBOL not in (root / DEFCONFIG).read_text().splitlines()):
        raise ValueError('package source or K1 board configuration differs')
    path = root / 'debian/changelog'
    if path.is_symlink():
        raise ValueError('changelog must not be a symlink')
    created = not path.exists()
    if created:
        top = subprocess.run(['git', '-C', str(root), 'rev-parse', '--show-toplevel'], capture_output=True, text=True)
        if top.returncode == 0 and Path(top.stdout.strip()).resolve() == root:
            epoch = subprocess.check_output(['git', '-C', str(root), 'show', '-s', '--format=%ct', commit], text=True).strip()
        else:
            epoch = os.environ.get('SOURCE_DATE_EPOCH', '')
        if not re.fullmatch(r'[0-9]{1,12}', epoch):
            raise ValueError('source archive needs SOURCE_DATE_EPOCH for changelog preparation')
        version = '0~git' + commit[:12] + '-1'
        date = format_datetime(datetime.fromtimestamp(int(epoch), timezone.utc))
        with path.open('x') as stream:
            stream.write(f'{PACKAGE} ({version}) unstable; urgency=medium\n\n'
                         f'  * Native K1 firmware build from exact source {commit}.\n\n'
                         f' -- SpacemiT firmware CI <noreply@spacemit.com>  {date}\n')
    source = subprocess.check_output(['dpkg-parsechangelog', '-l' + str(path), '-S', 'Source'], text=True).strip()
    version = subprocess.check_output(['dpkg-parsechangelog', '-l' + str(path), '-S', 'Version'], text=True).strip()
    if source != PACKAGE:
        raise ValueError('existing changelog belongs to another source package')
    return {'board': 'k1', 'package': PACKAGE, 'source_commit': commit,
            'version': version, 'changelog_prepared': created}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument('--prepare-changelog', action='store_true')
    parser.add_argument('--source-commit')
    args = parser.parse_args()
    if args.prepare_changelog:
        print(json.dumps(prepare_changelog(args.root, args.source_commit), sort_keys=True))
    else:
        if args.source_commit is not None:
            parser.error('--source-commit requires --prepare-changelog')
        print(identity(args.root))
