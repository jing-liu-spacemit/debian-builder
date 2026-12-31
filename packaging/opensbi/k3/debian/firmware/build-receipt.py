#!/usr/bin/python3
"""Record and check the exact unsigned OpenSBI payload before signing."""
import argparse
import hashlib
import json
from pathlib import Path
import re

PAYLOAD = 'build/platform/generic/firmware/fw_dynamic.itb'
RECEIPT = 'build/firmware-receipt.json'
CONFIG = 'build/platform/generic/kconfig/.config'


def snapshot(root, commit):
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('requires exact source commit')
    root = root.resolve()
    path = (root / PAYLOAD).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('built OpenSBI payload is missing')
    data = path.read_bytes()
    if not 0 < len(data) <= 393216:
        raise ValueError('OpenSBI payload exceeds its slot')
    config = (root / CONFIG).read_text()
    versions = re.findall(r'^CONFIG_PLATFORM_SPACEMIT_K3_RELEASE_VERSION=([0-9]+)$', config, re.M)
    if len(versions) != 1 or int(versions[0]) > 2147483647:
        raise ValueError('built OpenSBI version is missing or invalid')
    return {'schema_version': 1, 'source_commit': commit, 'payload': PAYLOAD,
            'release_version': int(versions[0]), 'bytes': len(data),
            'sha256': hashlib.sha256(data).hexdigest()}


def capture(root, commit):
    result = snapshot(root, commit)
    (root / RECEIPT).write_text(json.dumps(result, sort_keys=True, indent=2) + '\n')
    return result


def verify(root, commit, rows, version):
    if len(rows) != 1 or rows[0]['name'] != 'opensbi' or rows[0]['input'] != PAYLOAD:
        raise ValueError('receipt requires exactly the recorded OpenSBI payload')
    current = snapshot(root, commit)
    if not re.fullmatch(r'[1-9][0-9]*', version) or int(version) != current['release_version']:
        raise ValueError('signed version differs from the executing firmware version')
    if json.loads((root / RECEIPT).read_text()) != current:
        raise ValueError('source commit or firmware differs from recorded build')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['capture'])
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--source-commit', required=True)
    args = parser.parse_args()
    print(json.dumps(capture(args.root.resolve(), args.source_commit), sort_keys=True))
