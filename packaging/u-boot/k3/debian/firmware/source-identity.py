#!/usr/bin/python3
"""Resolve the exact U-Boot source identity without using a parent Git tree."""
import os
from pathlib import Path
import re
import subprocess

root = Path(__file__).resolve().parents[2]
provided = os.environ.get('K3_PACKAGE_SOURCE_COMMIT', '')
if provided and not re.fullmatch(r'[0-9a-f]{40}', provided):
    raise SystemExit('invalid package source commit')
result = subprocess.run(['git', '-C', str(root), 'rev-parse', '--show-toplevel'],
                        capture_output=True, text=True)
if result.returncode == 0 and Path(result.stdout.strip()).resolve() == root:
    current = subprocess.run(['git', '-C', str(root), 'rev-parse', '--verify', 'HEAD'],
                             capture_output=True, text=True, check=True).stdout.strip()
    if provided and provided != current:
        raise SystemExit('source commit does not match checked-out HEAD')
    status = subprocess.run(['git', '-C', str(root), 'status', '--porcelain', '--untracked-files=no'],
                            capture_output=True, text=True, check=True)
    if status.stdout:
        raise SystemExit('tracked source files have uncommitted changes')
    provided = current
if not re.fullmatch(r'[0-9a-f]{40}', provided):
    raise SystemExit('requires exact source commit')
print(provided)
