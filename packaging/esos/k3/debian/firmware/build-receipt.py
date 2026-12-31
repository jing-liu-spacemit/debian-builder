#!/usr/bin/python3
"""Record exact ESOS output and validate both embedded runtime versions."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import tempfile

PAYLOAD = 'output/esos/esos.itb'
CORES = ('output/esos/rt24_os0_rcpu.elf', 'output/esos/rt24_os1_rcpu.elf')
RECEIPT = 'output/esos/firmware-receipt.json'


def verify_fit_core(fit, core, expected):
    # Bind identity to ELF bytes actually embedded in the compressed FIT.
    result = subprocess.run(['fdtget', '-t', 'bx', str(fit), f'/images/rcpu{core}-fw', 'data'],
                            capture_output=True, check=True)
    try:
        packed = bytes(int(value, 16) for value in result.stdout.split())
    except ValueError as error:
        raise ValueError('invalid ESOS FIT core data') from error
    if not packed or len(packed) > 1048576:
        raise ValueError('invalid ESOS compressed core size')
    with tempfile.TemporaryDirectory(prefix='esos-core-check-') as tmp:
        path = Path(tmp) / 'core.lzo'
        path.write_bytes(packed)
        process = subprocess.Popen(['lzop', '-d', '-c', str(path)], stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL)
        decoded = process.stdout.read(len(expected) + 1)
        if len(decoded) > len(expected):
            process.kill()
        status = process.wait()
    if status or decoded != expected:
        raise ValueError('ESOS FIT core differs from the checked running ELF')


def section(data, name):
    # Both firmware cores are ELF64 little-endian RISC-V; reject other layouts.
    if len(data) < 64 or data[:6] != b'\x7fELF\x02\x01' or struct.unpack_from('<H', data, 18)[0] != 243:
        raise ValueError('invalid ESOS ELF identity')
    offset = struct.unpack_from('<Q', data, 40)[0]
    size, count, names_index = struct.unpack_from('<HHH', data, 58)
    if size != 64 or not count or names_index >= count or offset + size * count > len(data):
        raise ValueError('invalid ESOS ELF section table')
    headers = [struct.unpack_from('<IIQQQQIIQQ', data, offset + size * i) for i in range(count)]
    def contents(header):
        start, length = header[4:6]
        if start > len(data) or length > len(data) - start:
            raise ValueError('invalid ESOS ELF section bounds')
        return data[start:start + length]
    names = contents(headers[names_index])
    matches = []
    for header in headers:
        start = header[0]
        if start >= len(names):
            raise ValueError('invalid ESOS ELF section name')
        end = names.find(b'\0', start)
        if end < 0:
            raise ValueError('invalid ESOS ELF section name')
        if names[start:end] == name:
            matches.append(contents(header))
    if len(matches) != 1:
        raise ValueError('missing or duplicate ESOS version section')
    return matches[0]


def snapshot(root, commit):
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('requires exact source commit')
    root = root.resolve()
    def read(relative, maximum):
        path = (root / relative).resolve()
        if not path.is_relative_to(root) or not path.is_file() or not 0 < path.stat().st_size <= maximum:
            raise ValueError('missing or oversized ESOS build output')
        return path.read_bytes()
    payload = read(PAYLOAD, 1048576)
    cores, versions = [], []
    for i, relative in enumerate(CORES):
        data = read(relative, 64 * 1024 * 1024)
        verify_fit_core(root / PAYLOAD, i, data)
        identity = section(data, b'.version_id_table')
        expected = f'os{i}_rcpu:{commit[-12:]}'.encode()
        if len(identity) < 68 or identity[:64].split(b'\0', 1)[0] != expected:
            raise ValueError('ESOS running core identity differs from source')
        versions.append(struct.unpack_from('<I', identity, 64)[0])
        cores.append({'path': relative, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    if versions[0] != versions[1]:
        raise ValueError('ESOS core release versions differ')
    return {'schema_version': 1, 'source_commit': commit, 'payload': PAYLOAD,
            'release_version': versions[0], 'bytes': len(payload),
            'sha256': hashlib.sha256(payload).hexdigest(), 'cores': cores}


def capture(root, commit):
    result = snapshot(root, commit)
    (root / RECEIPT).write_text(json.dumps(result, sort_keys=True, indent=2) + '\n')
    return result


def verify(root, commit, rows, version):
    if len(rows) != 1 or rows[0]['name'] != 'esos' or rows[0]['input'] != PAYLOAD:
        raise ValueError('receipt requires exactly the recorded ESOS payload')
    current = snapshot(root, commit)
    if not re.fullmatch(r'[1-9][0-9]*', version) or int(version) != current['release_version']:
        raise ValueError('signed version differs from both executing firmware cores')
    if json.loads((root / RECEIPT).read_text()) != current:
        raise ValueError('source commit or firmware differs from recorded build')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['capture'])
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--source-commit', required=True)
    args = parser.parse_args()
    print(json.dumps(capture(args.root.resolve(), args.source_commit), sort_keys=True))
