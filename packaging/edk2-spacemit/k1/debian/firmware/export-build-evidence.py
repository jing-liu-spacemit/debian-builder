#!/usr/bin/env python3
"""Retain small verification inputs in the existing binary-package artifact."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--root', required=True, type=Path)
parser.add_argument('--report', required=True, type=Path)
parser.add_argument('--destination', required=True, type=Path)
args = parser.parse_args()
root = args.root.resolve()
report = json.loads(args.report.read_text())
if report.get('scope') != 'k1_fmp_build_verification' or report.get('passed') is not True:
    raise SystemExit('verified K1 build report required')
rows = [report['firmware_inputs']['guid_xref'], report['source_binding']['prebuild_source_verification']]
rows.append({'file': 'debian/vendor/k1-source-lock.json',
             'sha256': report['source_binding']['source_lock_sha256']})


def proofs(value):
    if isinstance(value, dict):
        if 'file' in value and 'sha256' in value:
            yield value
        else:
            for child in value.values():
                yield from proofs(child)
    elif isinstance(value, list):
        for child in value:
            yield from proofs(child)


for item in report['linked_fmp_resources']:
    rows.extend([item['autogen'], item['autogen_header'], item['compiled_binary']])
    rows.extend(proofs(item['progress_link_evidence']))
runtime = report['linked_capsule_runtime']['library_binding']
rows.extend(runtime[name] for name in ('library_list', 'autogen', 'autogen_header'))
rows.append({'file': args.report.resolve().relative_to(root).as_posix(),
             'sha256': hashlib.sha256(args.report.read_bytes()).hexdigest()})
for item in rows:
    relative = Path(item['file'])
    if relative.is_absolute() or '..' in relative.parts:
        raise SystemExit('evidence path escapes package root')
    source = root / relative
    if source.is_symlink() or hashlib.sha256(source.read_bytes()).hexdigest() != item['sha256']:
        raise SystemExit('build evidence changed: ' + str(relative))
    destination = args.destination / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
    destination.chmod(0o644)
