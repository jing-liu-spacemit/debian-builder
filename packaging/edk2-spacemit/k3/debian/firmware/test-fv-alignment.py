#!/usr/bin/env python3
"""Test actual PrePiLib extraction and the build's GenSec alignment padding."""
import argparse
import lzma
from pathlib import Path
import struct
import subprocess
import tempfile

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--edk2', type=Path, required=True)
p.add_argument('--ffs', type=Path, required=True)
p.add_argument('--expect-oom', action='store_true')
a = p.parse_args()
edk2 = a.edk2.resolve()
host_target = subprocess.check_output(['cc', '-dumpmachine'], text=True).strip()
host_arch = {'x86_64': 'X64', 'riscv64': 'RiscV64'}.get(host_target.split('-', 1)[0])
if host_arch is None:
    raise SystemExit(f'Unsupported host C compiler target for FV alignment test: {host_target}')
print(f'FV alignment host compiler target={host_target} headers={host_arch}', flush=True)
ffs = a.ffs.read_bytes()
section = ffs[24:]
assert section[3] == 2  # GUID-defined LZMA section, ordinary outer header
length = int.from_bytes(section[:3], 'little')
data_offset = struct.unpack_from('<H', section, 20)[0]
decoded = lzma.decompress(section[data_offset:length], format=lzma.FORMAT_ALONE)
offset = 0
while decoded[offset + 3] != 0x17:
    size = int.from_bytes(decoded[offset:offset + 3], 'little')
    assert size >= 4
    offset = (offset + size + 3) & ~3
size = int.from_bytes(decoded[offset:offset + 3], 'little')
header = 8 if size == 0xffffff else 4
fv_offset = offset + header
assert fv_offset % 16 == 0
assert decoded[fv_offset + 40:fv_offset + 44] == b'_FVH'
with tempfile.TemporaryDirectory(prefix='fv-alignment-') as directory:
    work = Path(directory)
    stream = work / 'stream.bin'
    stream.write_bytes(decoded)
    binary = work / 'test'
    harness = Path(__file__).with_name('fv-alignment-test.c')
    source = edk2 / 'EmbeddedPkg/Library/PrePiLib/FwVol.c'
    command = ['cc', '-std=c11', '-D_POSIX_C_SOURCE=200112L', '-DMDEPKG_NDEBUG',
               '-fshort-wchar', '-ffunction-sections', '-fdata-sections',
               '-Wl,--gc-sections', '-Wno-pointer-sign',
               '-I' + str(source.parent), '-I' + str(edk2 / 'MdePkg/Include'),
               '-I' + str(edk2 / 'MdePkg/Include' / host_arch),
               '-I' + str(edk2 / 'EmbeddedPkg/Include'),
               '-I' + str(edk2 / 'MdeModulePkg/Include'),
               str(harness), str(source), '-o', str(binary)]
    subprocess.run(command, check=True)
    subprocess.run([str(binary), str(a.ffs.resolve()), str(stream), str(fv_offset),
                    'oom' if a.expect_oom else 'ok'], check=True)
    if not a.expect_oom:
        # Ordinary small FV sections retain both paths: GenSec padding avoids
        # a copy, while a stream without padding still uses the alignment copy.
        fv = bytearray(8192)
        struct.pack_into('<Q', fv, 32, len(fv))
        fv[40:44] = b'_FVH'
        struct.pack_into('<I', fv, 44, 0x00040000)  # alignment 16 (2**4)
        header = (len(fv) + 4).to_bytes(3, 'little') + b'\x17'
        for name, padding in (('padded-small', b'\x0c\x00\x00\x19' + bytes(8)),
                              ('unaligned-small', b'')):
            stream.write_bytes(padding + header + fv)
            print(name, flush=True)
            subprocess.run([str(binary), str(a.ffs.resolve()), str(stream),
                            str(len(padding) + 4), 'ok'], check=True)
print('Actual GenSec stream and PrePiLib extraction: PASS')
