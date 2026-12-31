#!/usr/bin/python3
"""Record the unsigned K1 OpenSBI FIT and the configuration which built it."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

PAYLOAD = 'build/platform/generic/firmware/fw_dynamic.itb'
RAW = 'build/platform/generic/firmware/fw_dynamic.bin'
CONFIG = 'build/platform/generic/kconfig/.config'
RECEIPT = 'build/firmware-receipt.json'


def file(root, name, limit):
    path = (root / name).resolve()
    if not path.is_relative_to(root) or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError('missing or oversized K1 OpenSBI output: ' + name)
    return path.read_bytes()


def snapshot(root, commit):
    if not re.fullmatch(r'[a-f0-9]{40}', commit):
        raise ValueError('requires exact source commit')
    root = Path(root).resolve()
    config_bytes = file(root, CONFIG, 1024 * 1024)
    config = config_bytes.decode()
    versions = re.findall(r'^CONFIG_PLATFORM_SPACEMIT_K1X_RELEASE_VERSION=([0-9]+)$', config, re.M)
    if (not re.search(r'^CONFIG_PLATFORM_SPACEMIT_K1X=y$', config, re.M)
            or re.search(r'^CONFIG_PLATFORM_SPACEMIT_K3=y$', config, re.M)
            or len(versions) != 1 or not 0 < int(versions[0]) <= 2147483647):
        raise ValueError('built K1 OpenSBI board or release version is invalid')
    data = file(root, PAYLOAD, 192 * 1024)
    raw = file(root, RAW, 192 * 1024)
    if commit.encode() not in raw:
        raise ValueError('OpenSBI binary does not identify the exact source commit')
    compression = subprocess.check_output(['fdtget', '-t', 's', str(root / PAYLOAD), '/images/opensbi', 'compression'], text=True).strip()
    embedded = subprocess.check_output(['fdtget', '-t', 'bx', str(root / PAYLOAD), '/images/opensbi', 'data'])
    if compression != 'none' or bytes(int(v, 16) for v in embedded.split()) != raw:
        raise ValueError('K1 FIT must contain the checked uncompressed OpenSBI binary')
    return {'schema_version': 1, 'board': 'k1', 'source_commit': commit, 'platform': 'generic',
            'defconfig': 'k1_defconfig', 'config_sha256': hashlib.sha256(config_bytes).hexdigest(),
            'payload': PAYLOAD, 'release_version': int(versions[0]),
            'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def capture(root, commit):
    result = snapshot(root, commit)
    (Path(root) / RECEIPT).write_text(json.dumps(result, sort_keys=True, indent=2) + '\n')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['capture'])
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--source-commit', required=True)
    args = parser.parse_args()
    print(json.dumps(capture(args.root, args.source_commit), sort_keys=True))
