#!/usr/bin/python3
"""Record K1 U-Boot/SPL output identity; do not sign or flash firmware."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import zlib

RECEIPT = 'firmware-build-receipt.json'


def file(root, name, limit):
    path = (root / name).resolve()
    if not path.is_relative_to(root) or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError('missing or oversized K1 firmware output: ' + name)
    return path.read_bytes()


def snapshot(root, commit):
    if not re.fullmatch(r'[a-f0-9]{40}', commit):
        raise ValueError('requires exact source commit')
    root = Path(root).resolve()
    config_bytes = file(root, '.config', 1024 * 1024)
    config = config_bytes.decode()
    builds = re.findall(r'^CONFIG_K1_SPL_BUILD_ID="([^"]*)"$', config, re.M)
    versions = re.findall(r'^CONFIG_K1_SPL_RELEASE_VERSION=([0-9]+)$', config, re.M)
    if (not re.search(r'^CONFIG_TARGET_SPACEMIT_K1X=y$', config, re.M)
            or re.search(r'^CONFIG_TARGET_SPACEMIT_K3=y$', config, re.M)
            or builds != ['spl:' + commit[:12]] or len(versions) != 1
            or not 0 < int(versions[0]) <= 2147483647):
        raise ValueError('K1 SPL board, build identity or version is invalid')
    fsbl = file(root, 'FSBL.bin', 256 * 1024)
    spl = file(root, 'spl/u-boot-spl.bin', 256 * 1024)
    if fsbl.count(spl) != 1 or ('spl:' + commit[:12]).encode() not in spl:
        raise ValueError('FSBL does not contain the checked K1 SPL identity')
    fit = file(root, 'u-boot.itb', 4 * 1024 * 1024)
    raw = file(root, 'u-boot-nodtb.bin', 4 * 1024 * 1024)
    if ('-g' + commit[:10]).encode() not in raw:
        raise ValueError('U-Boot binary does not identify the source commit')
    compression = subprocess.check_output(['fdtget', '-t', 's', str(root / 'u-boot.itb'),
                                           '/images/uboot', 'compression'], text=True).strip()
    embedded = subprocess.check_output(['fdtget', '-t', 'bx', str(root / 'u-boot.itb'), '/images/uboot', 'data'])
    if compression != 'none' or bytes(int(v, 16) for v in embedded.split()) != raw:
        raise ValueError('K1 FIT must contain the checked uncompressed U-Boot binary')
    bootinfo = file(root, 'bootinfo_spinor.bin', 80)
    if (len(bootinfo) != 80 or struct.unpack_from('<II', bootinfo) != (0xb00714f0, 0x00010001)
            or bootinfo[8:12] != b'NORF' or bootinfo[68:] != bytes(12)
            or struct.unpack_from('<I', bootinfo, 64)[0] != zlib.crc32(bootinfo[:64])):
        raise ValueError('invalid K1 NOR BootInfo or CRC')
    offset, _backup, limit = struct.unpack_from('<III', bootinfo, 32)
    if offset != 0x20000 or not 0 < limit <= 256 * 1024 or len(fsbl) > limit:
        raise ValueError('K1 FSBL does not fit the BootInfo/NOR layout')
    sizes = re.findall(r'^CONFIG_ENV_SIZE=(0x[0-9a-fA-F]+|[0-9]+)$', config, re.M)
    if len(sizes) != 1 or 'CONFIG_SYS_REDUNDAND_ENVIRONMENT=y' in config:
        raise ValueError('K1 environment format or size is not uniquely configured')
    env_size = int(sizes[0], 0)
    env = file(root, 'env.bin', 64 * 1024)
    default = file(root, 'u-boot-env-default.bin', 64 * 1024)
    if (not 4 < env_size <= 64 * 1024 or len(env) != env_size or env != default
            or b'\0\0' not in env[4:] or struct.unpack_from('<I', env)[0] != zlib.crc32(env[4:])):
        raise ValueError('invalid or mismatched K1 default environment CRC')
    return {'schema_version': 1, 'board': 'k1', 'defconfig': 'k1_defconfig',
            'config_sha256': hashlib.sha256(config_bytes).hexdigest(), 'source_commit': commit,
            'spl_release_version': int(versions[0]),
            'components': {key: {'input': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
                           for key, name, data in [('fsbl', 'FSBL.bin', fsbl), ('uboot', 'u-boot.itb', fit),
                                                   ('bootinfo', 'bootinfo_spinor.bin', bootinfo), ('env', 'env.bin', env)]}}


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
