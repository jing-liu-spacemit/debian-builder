#!/usr/bin/env python3
"""Exercise the real producer with libfdt and a read-only metadata fixture."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

root = Path(__file__).resolve().parents[2]
with tempfile.TemporaryDirectory(prefix='k3-identity-test-') as directory:
    binary = Path(directory) / 'identity-test'
    command = shlex.split(os.environ.get('BUILD_CC', 'cc')) + [
        '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
        '-D__riscv_xlen=64', '-DCONFIG_FDT_MAILBOX_RPMI_SHMEM=1',
        '-DCONFIG_PLATFORM_SPACEMIT_K3_RELEASE_VERSION=10',
        '-DOPENSBI_VERSION_GIT="0123456789abcdef0123456789abcdef01234567"',
        '-I' + str(root / 'include'), str(root / 'debian/firmware/test-boot-identity.c'),
        '-lfdt', '-o', str(binary),
    ]
    subprocess.run(command, check=True, timeout=30)
    subprocess.run([str(binary)], check=True, timeout=5)
