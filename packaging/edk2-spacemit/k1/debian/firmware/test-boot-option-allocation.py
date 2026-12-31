#!/usr/bin/env python3
"""Compile the real boot-option allocator and test isolated variable storage."""
import argparse
from pathlib import Path
import subprocess
import tempfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--edk2', type=Path, required=True)
args = parser.parse_args()
edk2 = args.edk2.resolve()
target = subprocess.check_output(['cc', '-dumpmachine'], text=True).strip()
headers = {'x86_64': 'X64', 'riscv64': 'RiscV64'}.get(target.split('-', 1)[0])
if headers is None:
    raise SystemExit(f'Unsupported host C compiler target for boot-option test: {target}')
print(f'Boot-option host compiler target={target} headers={headers}', flush=True)
with tempfile.TemporaryDirectory(prefix='boot-option-') as directory:
    binary = Path(directory) / 'test'
    command = ['cc', '-std=c11', '-fshort-wchar', '-fno-builtin',
               '-ffunction-sections', '-fdata-sections', '-DMDEPKG_NDEBUG',
               '-DNO_MSABI_VA_FUNCS', '-Wl,--gc-sections']
    for include in ('MdePkg/Include', f'MdePkg/Include/{headers}',
                    'MdeModulePkg/Include', 'MdeModulePkg/Library/UefiBootManagerLib'):
        command += ['-I', str(edk2 / include)]
    command += [str(edk2 / 'MdeModulePkg/Library/UefiBootManagerLib/BmLoadOption.c'),
                str(edk2 / 'MdePkg/Library/UefiLib/UefiLib.c'),
                str(Path(__file__).with_name('boot-option-test.c')), '-o', str(binary)]
    subprocess.run(command, check=True)
    subprocess.run([str(binary)], check=True)
