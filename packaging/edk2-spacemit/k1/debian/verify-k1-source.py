#!/usr/bin/env python3
"""Verify the committed, fully materialized K1 source before compilation."""
import hashlib
import json
from pathlib import Path
import stat

ROOT = Path(__file__).resolve().parents[1]


def tree_sha256(root):
    records = []
    for path in sorted(root.rglob('*')):
        name = path.relative_to(root).as_posix()
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            target = path.readlink()
            if target.is_absolute() or not path.resolve().is_relative_to(root):
                raise ValueError('source symlink leaves the measured directory: ' + name)
            records.append([name, 'symlink', str(target)])
        elif stat.S_ISREG(mode):
            records.append([name, '100755' if mode & 0o111 else '100644',
                            hashlib.sha256(path.read_bytes()).hexdigest()])
        elif not stat.S_ISDIR(mode):
            raise ValueError('unsupported source file: ' + name)
    return hashlib.sha256(json.dumps(records, separators=(',', ':'), ensure_ascii=True).encode()).hexdigest()


def read_lock(root):
    lock = json.loads((root / 'debian/vendor/k1-source-lock.json').read_text())
    if lock['schema_version'] != 1 or lock['scope'] != 'k1_committed_vendor_source':
        raise ValueError('unsupported K1 source lock')
    if len(lock['submodules']) != 13:
        raise ValueError('the K1 source lock must bind all 13 gitlink paths')
    for component in ('edk2', 'edk2-platforms'):
        record = lock['components'][component]
        fields = dict(line.split(': ', 1) for line in
                      (root / 'debian/vendor' / component).read_text().splitlines())
        if fields != {'Repository': record['repository'], 'Commit': record['commit']}:
            raise ValueError('vendor identity differs from K1 source lock: ' + component)
    return lock


def verify(root=ROOT):
    lock = read_lock(root)
    for component in ('edk2', 'edk2-platforms'):
        record = lock['components'][component]
        if tree_sha256(root / component) != record['materialized_tree_sha256']:
            raise ValueError('materialized K1 source changed: ' + component)
    for record in lock['submodules']:
        if tree_sha256(root / record['component'] / record['path']) != record['materialized_tree_sha256']:
            raise ValueError('materialized K1 gitlink changed: ' + record['path'])
    return {'scope': 'k1_materialized_source_verification', 'passed': True,
            'components': 2, 'submodule_paths': 13,
            'source_lock_sha256': hashlib.sha256((root / 'debian/vendor/k1-source-lock.json').read_bytes()).hexdigest()}


if __name__ == '__main__':
    print(json.dumps(verify(), sort_keys=True))
