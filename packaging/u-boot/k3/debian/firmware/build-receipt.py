#!/usr/bin/python3
"""Record U-Boot and SPL build outputs before separate capsule signing."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import zlib

RECEIPT = 'firmware-build-receipt.json'


def release_version(value):
    if (not isinstance(value, str) or not re.fullmatch(r'[1-9][0-9]{0,9}', value)
            or int(value) > 0xffffffff):
        raise ValueError('BootInfo release version must be a positive uint32')
    return int(value)


def bootinfo_header(data):
    if (len(data) != 80 or struct.unpack_from('<II4s', data) !=
            (0xb00714f0, 0x00010001, b'NORF') or
            struct.unpack_from('<I', data, 64)[0] != zlib.crc32(data[:64])):
        raise ValueError('invalid source-generated NOR BootInfo header or CRC')


def bootinfo_release(data):
    bootinfo_header(data)
    version = struct.unpack_from('<I', data, 72)[0]
    if data[68:72] != b'FMPV' or version == 0 or data[76:80] != bytes(4):
        raise ValueError('invalid BootInfo release version extension')
    return version


def prepare_bootinfo(root, version):
    """Extend only Debian's generated K3 NOR record, preserving BootROM bytes."""
    version = release_version(version)
    path = root / 'bootinfo_spinor.bin'
    original = path.read_bytes()
    bootinfo_header(original)
    # Refuse an unknown tail instead of overwriting another format's fields.
    if original[68:] != bytes(12):
        bootinfo_release(original)
    data = original[:68] + struct.pack('<4sI', b'FMPV', version) + original[76:]
    bootinfo_release(data)
    path.write_bytes(data)
    return {'bootinfo_release_version': version,
            'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def os_loader_capabilities(root, config):
    required = ('TARGET_SPACEMIT_K3', 'PARTITION_TYPE_GUID', 'SPACEMIT_FLASH',
                'FASTBOOT_MULTI_FLASH_OPTION', 'USB_FUNCTION_FASTBOOT', 'SPL_FASTBOOT', 'SPL_FASTBOOT_LOAD')
    if any(not re.search(r'^CONFIG_' + name + '=y$', config, re.M) for name in required):
        raise ValueError('K3 OS loader configuration lacks GPT/USB support')
    spec = importlib.util.spec_from_file_location('gpt_parser_check', Path(__file__).with_name('check-gpt-types.py'))
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    tested = checker.check(root)
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    evidence = {'defconfig': 'k3_defconfig', 'defconfig_sha256': digest(root / 'configs/k3_defconfig'),
                'config_sha256': digest(root / '.config'), 'parser_sha256': tested['source_sha256'],
                'parser_test': tested}
    return {'gpt_partition_type': True}, evidence


def file(root, relative, limit):
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError('missing or oversized firmware build output')
    return path.read_bytes()


def embedded_uboot(fit, raw):
    compressed = subprocess.run(['fdtget', '-t', 's', str(fit), '/images/uboot', 'compression'],
                                capture_output=True, text=True, check=True).stdout.strip()
    result = subprocess.run(['fdtget', '-t', 'bx', str(fit), '/images/uboot', 'data'],
                            capture_output=True, check=True)
    try:
        packed = bytes(int(value, 16) for value in result.stdout.split())
    except ValueError as error:
        raise ValueError('invalid U-Boot FIT data') from error
    if not packed or len(packed) > 4194304:
        raise ValueError('invalid U-Boot FIT data size')
    if compressed == 'none':
        unpacked = packed
    elif compressed == 'lzo':
        with tempfile.TemporaryDirectory(prefix='uboot-fit-check-') as tmp:
            path = Path(tmp) / 'uboot.lzo'
            path.write_bytes(packed)
            proc = subprocess.Popen(['lzop', '-d', '-c', str(path)], stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL)
            unpacked = proc.stdout.read(len(raw) + 1)
            if len(unpacked) > len(raw):
                proc.kill()
            if proc.wait():
                raise ValueError('invalid compressed U-Boot payload')
    else:
        raise ValueError('unsupported U-Boot FIT compression')
    if unpacked != raw:
        raise ValueError('FIT does not contain the checked U-Boot binary')


def snapshot(root, commit):
    if not re.fullmatch('[0-9a-f]{40}', commit):
        raise ValueError('requires exact source commit')
    root = root.resolve()
    config = (root / '.config').read_text()
    builds = re.findall(r'^CONFIG_K3_SPL_BUILD_ID="([^"]*)"$', config, re.M)
    versions = re.findall(r'^CONFIG_K3_SPL_RELEASE_VERSION=([0-9]+)$', config, re.M)
    if builds != ['spl:' + commit[:12]] or len(versions) != 1 or int(versions[0]) > 2147483647:
        raise ValueError('SPL build identity or version is invalid')
    fsbl = file(root, 'FSBL.bin', 524288)
    spl = file(root, 'spl/u-boot-spl.bin', 524288)
    if fsbl.count(spl) != 1 or ('spl:' + commit[:12]).encode() not in spl:
        raise ValueError('FSBL does not contain the checked SPL identity')
    fit = file(root, 'u-boot.itb', 4194304)
    raw = file(root, 'u-boot-nodtb.bin', 4194304)
    if ('-g' + commit[:10]).encode() not in raw:
        raise ValueError('U-Boot binary does not identify the source commit')
    embedded_uboot(root / 'u-boot.itb', raw)
    bootinfo = file(root, 'bootinfo_spinor.bin', 80)
    bootinfo_version = bootinfo_release(bootinfo)
    spl_offset, _backup_offset, spl_limit = struct.unpack_from('<III', bootinfo, 32)
    if spl_offset != 0x20000 or not 0 < spl_limit <= 524288 or len(fsbl) > spl_limit:
        raise ValueError('FSBL does not fit the generated BootInfo layout')

    sizes = re.findall(r'^CONFIG_ENV_SIZE=(0x[0-9a-fA-F]+|[0-9]+)$', config, re.M)
    if len(sizes) != 1 or 'CONFIG_SYS_REDUNDAND_ENVIRONMENT=y' in config:
        raise ValueError('environment format or size is not uniquely configured')
    env_size = int(sizes[0], 0)
    if not 4 < env_size <= 65536:
        raise ValueError('environment does not fit the NOR partition')
    env = file(root, 'env.bin', 65536)
    default_env = file(root, 'u-boot-env-default.bin', 65536)
    if (len(env) != env_size or env != default_env or b'\0\0' not in env[4:] or
            struct.unpack_from('<I', env)[0] != zlib.crc32(env[4:])):
        raise ValueError('invalid or mismatched default environment image')
    def identity(data):
        return {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
    capabilities, evidence = os_loader_capabilities(root, config)
    return {'schema_version': 1, 'source_commit': commit, 'spl_release_version': int(versions[0]),
            'flash_capabilities': capabilities, 'flash_evidence': evidence,
            'components': {'fsbl': {'input': 'FSBL.bin', **identity(fsbl)},
                           'uboot': {'input': 'u-boot.itb', **identity(fit)},
                           'bootinfo': {'input': 'bootinfo_spinor.bin',
                                        'release_version': bootinfo_version, **identity(bootinfo)},
                           'env': {'input': 'env.bin', **identity(env)}}}


def capture(root, commit, bootinfo_version=None):
    result = snapshot(root, commit)
    if (bootinfo_version is not None and result['components']['bootinfo']['release_version'] !=
            release_version(bootinfo_version)):
        raise ValueError('BootInfo release version differs from the requested build')
    (root / RECEIPT).write_text(json.dumps(result, sort_keys=True, indent=2) + '\n')
    return result


def verify(root, commit, rows, version):
    current = snapshot(root, commit)
    if json.loads((root / RECEIPT).read_text()) != current:
        raise ValueError('source or firmware differs from the recorded build')
    if not re.fullmatch(r'[1-9][0-9]*', version):
        raise ValueError('requires explicit capsule version')
    for row in rows:
        if row['name'] not in current['components'] or row['input'] != current['components'][row['name']]['input']:
            raise ValueError('capsule payload does not match recorded firmware')
        if row['name'] == 'fsbl' and int(version) != current['spl_release_version']:
            raise ValueError('capsule version differs from the compiled SPL version')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['prepare-bootinfo', 'capture'])
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--source-commit')
    parser.add_argument('--bootinfo-version')
    args = parser.parse_args()
    if args.command == 'prepare-bootinfo':
        result = prepare_bootinfo(args.root.resolve(), args.bootinfo_version)
    else:
        if args.source_commit is None or args.bootinfo_version is None:
            parser.error('capture requires --source-commit and --bootinfo-version')
        result = capture(args.root.resolve(), args.source_commit, args.bootinfo_version)
    print(json.dumps(result, sort_keys=True))
