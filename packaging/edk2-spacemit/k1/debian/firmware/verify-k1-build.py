#!/usr/bin/env python3
"""Verify delivered K1 FIT/FD bytes and the three compiled FMP instances."""
import argparse
import hashlib
import json
import lzma
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import ssl
import struct
import subprocess
import tempfile
import uuid

RESOURCES = {'edk2': 'e0d887fc-3bdf-5dcd-a1c5-2fcf9045aa10',
             'spl': 'd2ce42f9-7acd-59ec-b592-851cdf66a474',
             'opensbi': 'ca1ae9e7-d441-54c0-9b34-dd99274dc961'}
ESRT = 'ff626da9-17ee-4949-a8b8-b10fa0044e9f'
CAPSULE_RUNTIME = '42857f0a-13f2-4b21-8a23-53d3f714b840'
SUPPORT_MODULES = {'EsrtDxe': '999bd818-7df7-4a9a-a502-9b75033e6a0f',
                   'RngDxe': '82511aa2-5118-403a-be94-f193b67c3120'}
FORBIDDEN = {'6a5a2c92-f158-54cc-8d31-f2d4b3b3fd64',  # old K1 BootInfo proposal
             '3a7b1c4e-9f20-4d58-a3c6-1b8e5d072f94',  # EC transport
             '45c72890-0bdc-4353-966e-03eb985cce5c'}   # EC FMP
LZMA_GUID = 'ee4e5898-3914-4259-9d6e-dc7bd79403cf'
COMPONENT_IDS = {'edk2': 3, 'spl': 1, 'opensbi': 2}
POLICY = 'Silicon/Spacemit/Library/K1FmpDeviceLib/K1PayloadPolicy.c'
POLICY_HEADER = 'Silicon/Spacemit/Library/K1FmpDeviceLib/K1NorUpdate.h'
PROGRESS_FUNCTIONS = ('SpacemitFmpProgress', 'BootLogoUpdateProgress')
PROGRESS_LIBRARIES = {
    'K1FmpDeviceLib': ('edk2-platforms', 'Silicon/Spacemit/Library/K1FmpDeviceLib'),
    'SpacemitFmpProgressLib': ('edk2-platforms', 'Silicon/Spacemit/Library/SpacemitFmpProgressLib'),
    'BootLogoLib': ('edk2', 'MdeModulePkg/Library/BootLogoLib'),
}


def need(value, reason):
    if not value:
        raise ValueError(reason)


def digest(data):
    return {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def file_proof(path, root):
    return {'file': path.resolve().relative_to(root.resolve()).as_posix(), **digest(path.read_bytes())}


def image_format(data):
    if data[:2] == b'VZ':
        need(len(data) >= 40 and struct.unpack_from('<H', data, 2)[0] == 0x5064, 'invalid RISC-V TE image')
        return 'TE'
    need(len(data) >= 64 and data[:2] == b'MZ', 'module lacks a PE/TE header')
    offset = struct.unpack_from('<I', data, 60)[0]
    need(64 <= offset and offset + 26 <= len(data) and data[offset:offset + 4] == b'PE\0\0' and
         struct.unpack_from('<H', data, offset + 4)[0] == 0x5064 and
         struct.unpack_from('<H', data, offset + 24)[0] == 0x20b, 'invalid RISC-V PE32+ image')
    return 'PE32+'


def sections(data, depth):
    need(depth <= 8, 'firmware section recursion limit')
    pos, pe, nested = 0, [], []
    while pos < len(data):
        tail = data[pos:]
        if not tail.strip(b'\0\xff'):
            break
        need(len(tail) >= 4, 'truncated section header')
        size, kind, header = int.from_bytes(tail[:3], 'little'), tail[3], 4
        if size == 0xffffff:
            need(len(tail) >= 8, 'truncated extended section header')
            size, header = struct.unpack_from('<I', tail, 4)[0], 8
        need(header <= size <= len(tail), 'section exceeds its FFS file')
        section = tail[:size]
        if kind in (0x10, 0x12):  # PE32 or TE image
            pe.append(section[header:])
        elif kind == 0x17:
            nested.extend(firmware_volume(section[header:], depth + 1))
        elif kind == 2:
            need(size >= header + 20, 'truncated guided section')
            guid = str(uuid.UUID(bytes_le=section[header:header + 16]))
            offset, attributes = struct.unpack_from('<HH', section, header + 16)
            need(header + 20 <= offset <= size, 'invalid guided data offset')
            if guid == LZMA_GUID:
                decoder = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE, memlimit=128 * 1024**2)
                decoded = decoder.decompress(section[offset:], max_length=64 * 1024**2 + 1)
                need(decoder.eof and not decoder.unused_data and len(decoded) <= 64 * 1024**2,
                     'invalid or excessive LZMA firmware stream')
                _, child = sections(decoded, depth + 1)
                nested.extend(child)
            else:
                need(not attributes & 1, 'unsupported required guided decompression')
        pos = (pos + size + 3) & ~3
    return pe, nested


def firmware_volume(data, depth=0):
    need(depth <= 8 and len(data) >= 56 and data[40:44] == b'_FVH', 'invalid firmware volume')
    size = struct.unpack_from('<Q', data, 32)[0]
    header, extension = struct.unpack_from('<H', data, 48)[0], struct.unpack_from('<H', data, 52)[0]
    need(56 <= header <= size <= len(data), 'firmware volume exceeds input')
    if extension:
        need(extension + 20 <= size, 'invalid FV extended header')
        header = max(header, extension + struct.unpack_from('<I', data, extension + 16)[0])
        need(header <= size, 'FV extended header exceeds volume')
    pos, files = (header + 7) & ~7, []
    while pos + 24 <= size:
        raw = data[pos:size]
        if not raw[:24].strip(b'\0\xff'):
            break
        length, header = int.from_bytes(raw[20:23], 'little'), 24
        if raw[19] & 1:
            need(length == 0xffffff and len(raw) >= 32, 'invalid large FFS file')
            length, header = struct.unpack_from('<Q', raw, 24)[0], 32
        need(header <= length <= len(raw), 'FFS file exceeds firmware volume')
        body = raw[:length]
        guid = str(uuid.UUID(bytes_le=body[:16]))
        if body[18] != 0xf0:  # padding has no sections
            pe, child = sections(body[header:], depth + 1)
            files.append({'guid': guid, 'raw': body, 'pe': pe})
            files.extend(child)
        pos = (pos + length + 7) & ~7
    return files


def fit_identity(fit, fd):
    nodes = subprocess.check_output(['fdtget', '-l', str(fit), '/images'], text=True).splitlines()
    matches, compatibles = 0, []
    with tempfile.TemporaryDirectory(prefix='k1-fit-check-') as directory:
        for index, _ in enumerate(nodes):
            image = Path(directory) / str(index)
            subprocess.run(['dumpimage', '-T', 'flat_dt', '-p', str(index), '-o', str(image), str(fit)],
                           check=True, capture_output=True)
            data = image.read_bytes()
            matches += data == fd
            if data[:4] == b'\xd0\x0d\xfe\xed':
                value = subprocess.run(['fdtget', str(image), '/', 'compatible'], text=True, capture_output=True)
                if value.returncode == 0:
                    compatibles.extend(value.stdout.split())
    need(matches == 1 and 'spacemit,k1' in compatibles and not any('k3' in row for row in compatibles),
         'FIT/raw firmware or K1 device-tree identity differs')
    return compatibles


def autogen_versions(build_dir, root, expected):
    found = {name: [] for name in RESOURCES}
    for path in build_dir.rglob('AutoGen.c'):
        text = path.read_text()
        identity = re.search(r'gEfiCallerIdGuid\s*=\s*(\{[^;]+\})\s*;', text)
        if identity is None:
            continue
        numbers = [int(value, 0) for value in re.findall(r'0x[0-9A-Fa-f]+|\b[0-9]+\b', identity[1])]
        if len(numbers) != 11:
            continue
        guid = str(uuid.UUID(bytes_le=struct.pack('<IHH8B', *numbers)))
        names = [name for name, value in RESOURCES.items() if value == guid]
        if not names:
            continue
        name = names[0]
        need(path.parent.name == 'DEBUG', 'FMP AutoGen is outside its module DEBUG directory')
        header = path.with_name('AutoGen.h')
        header_text = header.read_text()
        def pcd(token):
            value = re.search(r'_gPcd_FixedAtBuild_' + token + r'\s*=\s*(0x[0-9A-Fa-f]+|[0-9]+|_PCD_VALUE_' + token + r')[UuLl]*\s*;', text)
            need(value is not None, 'compiled FMP PCD missing: ' + token)
            if value[1].startswith('_PCD_VALUE_'):
                definitions = re.findall(r'^#define\s+_PCD_VALUE_' + token + r'\s+(0x[0-9A-Fa-f]+|[0-9]+)[UuLl]*\s*$',
                                         text + '\n' + header_text, re.M)
                need(definitions and len({int(row, 0) for row in definitions}) == 1,
                     'compiled FMP PCD definition missing/conflicting: ' + token)
                return int(definitions[0], 0)
            return int(value[1], 0)
        current = pcd('PcdK1RunningFirmwareVersion')
        lowest = pcd('PcdK1LowestFirmwareVersion')
        component = pcd('PcdK1FmpComponent')
        need(component == COMPONENT_IDS[name] and current == (expected if name == 'edk2' else 0) and
             0 < lowest <= expected, 'compiled FMP component/version/lowest differs: ' + name)
        found[name].append({'component_id': component, 'compiled_firmware_version': current,
                            'lowest_supported_version': lowest, 'autogen': file_proof(path, root),
                            'autogen_header': file_proof(header, root)})
    need(all(len(rows) == 1 for rows in found.values()), 'FMP AutoGen identity/version not unique')
    return {name: rows[0] for name, rows in found.items()}


def source_binding(root, policy_relative_path, policy_header_relative_path):
    lock_path = root / 'debian/vendor/k1-source-lock.json'
    lock = json.loads(lock_path.read_text())
    before = root / 'debian/.firmware/k1-source-verification.json'
    proof = json.loads(before.read_text())
    need(proof.get('scope') == 'k1_materialized_source_verification' and proof.get('passed') is True and
         proof.get('components') == 2 and proof.get('submodule_paths') == 13 and
         proof.get('source_lock_sha256') == digest(lock_path.read_bytes())['sha256'],
         'prebuild materialized-source verification does not bind this lock')
    platform = root / 'edk2-platforms'
    paths = [Path(policy_relative_path), Path(policy_header_relative_path)]
    need([path.as_posix() for path in paths] == [POLICY, POLICY_HEADER], 'unexpected K1 compiled policy paths')
    core, board = lock['components']['edk2'], lock['components']['edk2-platforms']
    return {'core_commit': core['commit'], 'platform_commit': board['commit'],
            'source_lock_sha256': digest(lock_path.read_bytes())['sha256'],
            'core_materialized_tree_sha256': core['materialized_tree_sha256'],
            'platform_materialized_tree_sha256': board['materialized_tree_sha256'],
            'prebuild_source_verification': file_proof(before, root),
            'policy_relative_path': paths[0].as_posix(), 'policy_header_relative_path': paths[1].as_posix(),
            'policy_sha256': digest((platform / paths[0]).read_bytes())['sha256'],
            'policy_header_sha256': digest((platform / paths[1]).read_bytes())['sha256']}


def capsule_library_binding(build_dir, root):
    module = build_dir / 'RISCV64/MdeModulePkg/Universal/CapsuleRuntimeDxe/CapsuleRuntimeDxe'
    libraries = module / 'OUTPUT/static_library_files.lst'
    content = libraries.read_text()
    need('/MdeModulePkg/Library/DxeCapsuleLibFmp/DxeRuntimeCapsuleLib/OUTPUT/DxeRuntimeCapsuleLib.lib' in content and
         'DxeCapsuleLibNull' not in content, 'actual runtime Capsule library is not the FMP implementation')
    return {'library_list': file_proof(libraries, root), 'autogen': file_proof(module / 'DEBUG/AutoGen.c', root),
            'autogen_header': file_proof(module / 'DEBUG/AutoGen.h', root),
            'implementation': 'MdeModulePkg/Library/DxeCapsuleLibFmp/DxeRuntimeCapsuleLib',
            'null_implementation_linked': False}


def executable_functions(data, machine=243):
    """Read retained ELF64 little-endian functions, not names in discarded maps."""
    need(len(data) >= 64 and data[:6] == b'\x7fELF\x02\x01', 'expected ELF64 little-endian link output')
    need(struct.unpack_from('<H', data, 16)[0] in (2, 3), 'expected a linked ELF, not a relocatable object')
    need(struct.unpack_from('<H', data, 18)[0] == machine, 'unexpected linked ELF architecture')
    offset = struct.unpack_from('<Q', data, 40)[0]
    entry_size, count, names_index = struct.unpack_from('<HHH', data, 58)
    need(entry_size == 64 and 0 < count <= 65535 and names_index < count and
         offset + entry_size * count <= len(data), 'invalid ELF section table')
    sections = [struct.unpack_from('<IIQQQQIIQQ', data, offset + i * entry_size) for i in range(count)]

    def contents(section):
        start, size = section[4:6]
        need(start + size <= len(data), 'ELF section exceeds input')
        return data[start:start + size]

    def string(table, index):
        end = table.find(b'\0', index)
        need(0 <= index < len(table) and end >= index, 'invalid ELF string')
        return table[index:end].decode('utf-8')

    section_names, found = contents(sections[names_index]), {}
    for table in sections:
        if table[1] != 2:  # SHT_SYMTAB: the preserved pre-strip link output.
            continue
        need(table[9] == 24 and table[5] % 24 == 0 and table[6] < count, 'invalid ELF symbol table')
        symbols, strings = contents(table), contents(sections[table[6]])
        for pos in range(0, len(symbols), 24):
            name, info, _, index, address, size = struct.unpack_from('<IBBHQQ', symbols, pos)
            name = string(strings, name)
            if name not in PROGRESS_FUNCTIONS:
                continue
            need(name not in found and info & 15 == 2 and 0 < index < count,
                 'missing, duplicate or undefined progress function: ' + name)
            section = sections[index]
            need(section[1] == 1 and section[2] & 6 == 6 and size > 0 and
                 section[3] <= address and address + size <= section[3] + section[5],
                 'progress function is not retained executable code: ' + name)
            found[name] = {'name': name, 'address': address, 'bytes': size,
                           'section': string(section_names, section[0])}
    need(set(found) == set(PROGRESS_FUNCTIONS), 'linked ELF lacks progress implementation')
    return [found[name] for name in PROGRESS_FUNCTIONS]


def build_setting(text, name):
    values = {value.strip() for value in re.findall(
        r'^' + name + r'[ \t]*=[ \t]*([^\n]*)$', text, re.M)}
    # GenMake emits MODULE_TYPE both in its header and from INF Defines.
    need(len(values) == 1, 'missing or conflicting build setting: ' + name)
    return values.pop()


def recorded_workspace(module, root, text):
    relative = module.relative_to(root).as_posix()
    native_module = build_setting(text, 'MODULE_BUILD_DIR')
    suffix = '/' + relative
    need(native_module.startswith('/') and native_module.endswith(suffix), 'recorded module path differs')
    old = native_module[:-len(suffix)]
    need(old and old == PurePosixPath(old).as_posix() and '..' not in PurePosixPath(old).parts and
         build_setting(text, 'BUILD_DIR') == old + '/Build/MUSE-Pi-Pro/RELEASE_GCC5' and
         build_setting(text, 'OUTPUT_DIR') == native_module + '/OUTPUT' and
         build_setting(text, 'DEBUG_DIR') == native_module + '/DEBUG', 'recorded build roots differ')
    return old


def response_paths(listing, root, old, extension):
    result = []
    architecture = PurePosixPath('Build/MUSE-Pi-Pro/RELEASE_GCC5/RISCV64')
    for line in listing.read_text().splitlines():
        need(line.startswith(old + '/') and line == PurePosixPath(line).as_posix() and
             '..' not in PurePosixPath(line).parts, 'link response path leaves recorded workspace')
        relative = PurePosixPath(line[len(old) + 1:])
        path = (root / relative).resolve()
        need(relative.is_relative_to(architecture) and relative.suffix == extension and
             path.is_relative_to(root), 'unexpected link response path')
        if extension == '.obj':
            need(path.is_relative_to(listing.parent), 'implementation object leaves library output')
        result.append(path)
    need(result, 'empty link response list')
    return result


def codeview_path(data, expected):
    """Parse the exact single NB10 record produced by this GenFw configuration."""
    need(len(data) >= 64 and data[:2] == b'MZ', 'invalid progress PE DOS header')
    pe = struct.unpack_from('<I', data, 60)[0]
    need(pe + 24 <= len(data) and data[pe:pe + 4] == b'PE\0\0', 'invalid progress PE signature')
    machine, count = struct.unpack_from('<HH', data, pe + 4)
    optional_size = struct.unpack_from('<H', data, pe + 20)[0]
    optional = pe + 24
    table = optional + optional_size
    need(machine == 0x5064 and 0 < count <= 96 and optional_size >= 112 + 7 * 8 and
         table + count * 40 <= len(data) and struct.unpack_from('<H', data, optional)[0] == 0x20b and
         struct.unpack_from('<I', data, optional + 108)[0] >= 7, 'unsupported progress PE layout')
    directory_count = struct.unpack_from('<I', data, optional + 108)[0]
    need(directory_count <= (optional_size - 112) // 8, 'progress PE directories exceed optional header')
    headers_size = struct.unpack_from('<I', data, optional + 60)[0]
    need(table + count * 40 <= headers_size <= len(data), 'invalid progress PE header extent')
    sections, virtual_ranges = [], []
    for index in range(count):
        header = table + index * 40
        virtual_size, rva, size, offset = struct.unpack_from('<IIII', data, header + 8)
        flags = struct.unpack_from('<I', data, header + 36)[0]
        need(offset + size <= len(data) and (size == 0 or offset >= headers_size),
             'progress PE section exceeds input or overlaps headers')
        extent = max(virtual_size, size)
        need(extent == 0 or (rva >= headers_size and rva + extent <= 2**32),
             'progress PE virtual section overlaps headers or exceeds address space')
        if extent:
            virtual_ranges.append((rva, rva + extent))
        sections.append((rva, size, offset, flags, data[header:header + 8].rstrip(b'\0')))
    ranges = sorted((offset, offset + size) for _, size, offset, _, _ in sections if size)
    need(all(end <= following for (_, end), (following, _) in zip(ranges, ranges[1:])),
         'progress PE raw sections overlap')
    virtual_ranges.sort()
    need(all(end <= following for (_, end), (following, _) in zip(virtual_ranges, virtual_ranges[1:])),
         'progress PE virtual sections overlap')

    def locate(rva, size):
        matches = [(offset + rva - start, offset + length, flags, name)
                   for start, length, offset, flags, name in sections if start <= rva and rva + size <= start + length]
        need(len(matches) == 1, 'progress CodeView record has ambiguous section')
        return matches[0]

    debug_rva, debug_size = struct.unpack_from('<II', data, optional + 112 + 6 * 8)
    need(debug_size == 28, 'unexpected progress PE debug directory set')
    directory, section_end, flags, section_name = locate(debug_rva, debug_size)
    # Elf64Convert.c:262-267,983-1008 reserves a
    # four-byte-aligned debug tail inside .data, not a discardable .debug
    # section. CreateSectionHeader (1213-1216) uses initialized READ|WRITE data.
    need(section_name == b'.data' and flags == 0xc0000040 and directory % 4 == 0,
         'progress CodeView directory is not in the GenFw data tail')
    _, _, _, _, kind, length, payload_rva, payload = struct.unpack_from('<IIHHIIII', data, directory)
    wanted = expected.encode('utf-8') + b'\0'
    need(kind == 2 and length == 16 + len(wanted) and payload == directory + 28 and
         payload_rva == debug_rva + 28, 'unexpected progress CodeView directory')
    mapped, payload_end, payload_flags, payload_name = locate(payload_rva, length)
    need(mapped == payload and payload_end == section_end and payload_flags == flags and payload_name == section_name and
         data[payload:payload + 16] == b'NB10' + bytes(12) and
         data[payload + 16:payload + length] == wanted, 'progress CodeView input path differs')
    need(not data[payload + length:section_end].strip(b'\0'), 'progress CodeView tail contains nonzero runtime data')
    debug_end_rva = debug_rva + section_end - directory
    for index in range(directory_count):
        if index == 6:
            continue
        address, size = struct.unpack_from('<II', data, optional + 112 + index * 8)
        if address or size:
            need(address > 0 and size > 0 and address + size <= (len(data) if index == 4 else 2**32),
                 'invalid progress PE data directory')
            # IMAGE_DIRECTORY_ENTRY_SECURITY records a file offset, not an RVA.
            start, end = (directory, section_end) if index == 4 else (debug_rva, debug_end_rva)
            need(address + size <= start or end <= address, 'progress CodeView tail overlaps another data directory')
    return directory, payload + 16, payload + length, section_end


def compare_progress_pe(original, rebuilt, original_input, rebuilt_input):
    """Permit only the validated input filename and its NB10 length to differ."""
    old = codeview_path(original, original_input)
    new = codeview_path(rebuilt, rebuilt_input)
    need(len(original) == len(rebuilt) and old[:2] == new[:2] and old[3] == new[3],
         'progress PE layout changed during replay')
    end = max(old[2], new[2])
    need(end <= old[3] and not original[old[2]:end].strip(b'\0') and
         not rebuilt[new[2]:end].strip(b'\0'), 'CodeView path extension overlaps nonzero data')
    restored = bytearray(rebuilt)
    restored[old[1]:end] = original[old[1]:old[2]] + bytes(end - old[2])
    restored[old[0] + 16:old[0] + 20] = original[old[0] + 16:old[0] + 20]
    need(bytes(restored) == original, 'progress ELF does not reproduce the compiled PE')


def progress_link_evidence(module, root):
    """Bind real library inputs and retained code through the generated PE."""
    makefile, listing = module / 'GNUmakefile', module / 'OUTPUT/static_library_files.lst'
    text = makefile.read_text()

    def setting(name):
        return build_setting(text, name)

    # This check describes the current RELEASE_GCC5 pipeline. Do not silently
    # omit future conversion flags or assume symbols survive a future LTO build.
    need(setting('ARCH') == 'RISCV64' and setting('TOOLCHAIN') == 'GCC5' and
         setting('TARGET') == 'RELEASE' and setting('MODULE_NAME') == 'FmpDxe' and
         setting('MODULE_TYPE') == 'DXE_DRIVER' and setting('GENFW_FLAGS') == '' and
         setting('OBJCOPY_STRIPFLAG') == '--strip-unneeded -R .eh_frame' and
         setting('OBJCOPY_ADDDEBUGFLAG') == '' and '-flto' not in text,
         'unsupported progress-link build flags; review the verification chain')
    objcopy = shlex.split(setting('OBJCOPY'))
    need(len(objcopy) == 1 and Path(objcopy[0]).name.endswith('objcopy'), 'invalid build objcopy')
    old = recorded_workspace(module, root, text)
    inputs = response_paths(listing, root, old, '.lib')
    architecture_dirs = [path for path in module.parents if path.name == 'RISCV64']
    need(len(architecture_dirs) == 1, 'ambiguous progress library build root')
    build_root = architecture_dirs[0]
    libraries, evidence = [], [makefile, listing]
    for name, (package, directory) in PROGRESS_LIBRARIES.items():
        expected = build_root / directory / name / 'OUTPUT' / (name + '.lib')
        matches = [path for path in inputs if path == expected]
        need(len(matches) == 1 and matches[0].is_relative_to(root), 'missing or ambiguous progress link input: ' + name)
        archive = matches[0]
        need(archive.read_bytes().startswith(b'!<arch>\n'), 'progress link input is not an archive: ' + name)
        source_dir = root / package / directory
        sources = [source_dir / (name + suffix) for suffix in ('.inf', '.c')]
        library_makefile = archive.parent.parent / 'GNUmakefile'
        need(recorded_workspace(archive.parent.parent, root, library_makefile.read_text()) == old,
             'progress libraries have different recorded workspaces')
        object_list = archive.parent / 'object_files.lst'
        objects = response_paths(object_list, root, old, '.obj')
        compiled = [path for path in objects if path.name == name + '.obj' and path.is_relative_to(root)]
        need(len(compiled) == 1, 'missing or duplicate progress implementation object: ' + name)
        members = subprocess.check_output(['ar', 't', str(archive)], text=True).splitlines()
        need(members.count(compiled[0].name) == 1 and
             subprocess.check_output(['ar', 'p', str(archive), compiled[0].name]) == compiled[0].read_bytes(),
             'progress archive differs from its compiled implementation object: ' + name)
        libraries.append({'name': name, 'archive': file_proof(archive, root),
                          'sources': [file_proof(path, root) for path in sources],
                          'module_makefile': file_proof(library_makefile, root),
                          'object_list': file_proof(object_list, root), 'compiled_object': file_proof(compiled[0], root)})
        evidence.extend([archive, *sources, library_makefile, object_list, compiled[0]])
    header = root / 'edk2-platforms/Silicon/Spacemit/Include/Library/SpacemitFmpProgressLib.h'
    debug, stripped, binary = (module / path for path in
                               ('DEBUG/FmpDxe.debug', 'DEBUG/FmpDxe.dll', 'OUTPUT/FmpDxe.efi'))
    symbols = executable_functions(debug.read_bytes())
    genfw = root / 'edk2/BaseTools/Source/C/bin/GenFw'
    with tempfile.TemporaryDirectory(prefix='k1-progress-link-') as tmp:
        copied, pe = Path(tmp) / 'FmpDxe.dll', Path(tmp) / 'FmpDxe.efi'
        shutil.copyfile(debug, copied)
        subprocess.run([objcopy[0], '--strip-unneeded', '-R', '.eh_frame', str(copied)],
                       check=True, capture_output=True)
        need(copied.read_bytes() == stripped.read_bytes(), 'progress ELF differs from the stripped link output')
        subprocess.run([str(genfw), '-e', 'DXE_DRIVER', '-o', str(pe), str(stripped)],
                       check=True, capture_output=True)
        relative_input = stripped.relative_to(root).as_posix()
        compare_progress_pe(binary.read_bytes(), pe.read_bytes(), old + '/' + relative_input, str(stripped))
    evidence.extend((header, debug, stripped, genfw))
    return {'method': 'gcc5-linked-elf-and-pe-reproduction',
            'static_library_list': file_proof(listing, root), 'module_makefile': file_proof(makefile, root),
            'libraries': libraries, 'public_header': file_proof(header, root),
            'linked_elf': file_proof(debug, root), 'stripped_elf': file_proof(stripped, root),
            'defined_functions': symbols, 'genfw': file_proof(genfw, root),
            'pe_comparison': {'policy': 'exact-except-validated-nb10-input-path-v1',
                              'recorded_workspace': old, 'input_relative_path': relative_input},
            'stripped_elf_reproduced': True, 'pe_reproduced': True}, evidence


def verify(fit, fd_path, xref, certificate, build_dir, package_version, version, root,
           policy_relative_path, policy_header_relative_path):
    root, build_dir = root.resolve(), build_dir.resolve()
    need(re.fullmatch(r'0\.0\.' + str(version) + r'\+spacemitk1', package_version) is not None and 0 < version < 2**32,
         'package and numeric firmware versions differ')
    fd = fd_path.read_bytes()
    compatibles = fit_identity(fit, fd)
    files = firmware_volume(fd)
    need(not FORBIDDEN & {row['guid'] for row in files}, 'disabled firmware driver is linked')
    names = {}
    for line in xref.read_text().splitlines():
        fields = line.split()
        if len(fields) >= 2:
            try:
                guid = str(uuid.UUID(fields[0]))
            except ValueError:
                continue
            if fields[1] in ('FmpDxe', 'EsrtFmpDxe', 'CapsuleRuntimeDxe', *SUPPORT_MODULES):
                need(guid not in names, 'duplicate FMP/ESRT module GUID in Guid.xref')
                names[guid] = fields[1]
    fmp_metadata = {guid for guid, name in names.items() if name == 'FmpDxe'}
    actual_files = {row['guid'] for row in files}
    need(fmp_metadata & actual_files == set(RESOURCES.values()),
         'delivered firmware does not link exactly the three K1 FMP instances')
    # GenFds also lists the base INF's default GUID even when every delivered
    # instance overrides it. Metadata alone is not a linked firmware resource.
    unlinked = [{'module_file_guid': guid, 'module_name': 'FmpDxe', 'linked_in_delivered_firmware': False}
                for guid in sorted(fmp_metadata - actual_files)]
    pem = certificate.read_text()
    need(re.fullmatch(r'\s*-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE-----\s*', pem) is not None,
         'trust input must contain only one public certificate')
    der = ssl.PEM_cert_to_DER_cert(pem.strip())
    xdr = struct.pack('>I', len(der)) + der + bytes(-len(der) % 4)

    def linked(guid, name):
        matches = [row for row in files if row['guid'] == guid]
        need(names.get(guid) == name and len(matches) == 1 and len(matches[0]['pe']) == 1,
             'module is not uniquely linked as PE/TE: ' + guid)
        row = matches[0]
        return row, {'module_file_guid': guid, 'module_name': name,
                     'ffs_bytes': len(row['raw']), 'ffs_sha256': digest(row['raw'])['sha256'],
                     'pe_bytes': len(row['pe'][0]), 'pe_sha256': digest(row['pe'][0])['sha256'],
                     'image_format': image_format(row['pe'][0])}

    generated = autogen_versions(build_dir, root, version)
    binding = source_binding(root, policy_relative_path, policy_header_relative_path)
    modules = []
    for component, guid in RESOURCES.items():
        row, proof = linked(guid, 'FmpDxe')
        need(row['pe'][0].count(xdr) == 1, 'actual FMP module trust bytes differ: ' + component)
        module = (root / generated[component]['autogen']['file']).parent.parent
        binary = module / 'OUTPUT/FmpDxe.efi'
        need(binary.read_bytes() == row['pe'][0], 'linked FMP differs from its compiled binary: ' + component)
        progress, _ = progress_link_evidence(module, root)
        # The file GUID identifies the linked module. The device library
        # supplies the update resource GUID separately at run time.
        modules.append({'component': component, **proof, **generated[component],
                        'compiled_binary': file_proof(binary, root), 'progress_link_evidence': progress})
    _, esrt = linked(ESRT, 'EsrtFmpDxe')
    _, runtime = linked(CAPSULE_RUNTIME, 'CapsuleRuntimeDxe')
    runtime['library_binding'] = capsule_library_binding(build_dir, root)
    support = [linked(guid, name)[1] for name, guid in SUPPORT_MODULES.items()]
    numeric = {'pcd': 'PcdK1RunningFirmwareVersion', 'value': version, **generated['edk2']['autogen']}
    return {'schema_version': 1, 'scope': 'k1_fmp_build_verification', 'passed': True,
            'package_version': package_version, 'firmware_inputs': {'fit': file_proof(fit, root), 'fd': file_proof(fd_path, root),
            'guid_xref': file_proof(xref, root)}, 'fit_matches_raw_firmware': True, 'dt_compatible': compatibles,
            'linked_fmp_resources': modules, 'linked_esrt': esrt, 'linked_support_modules': support,
            'linked_capsule_runtime': runtime,
            'unlinked_fmp_metadata': unlinked,
            'edk2_numeric_version': version,
            'edk2_version_evidence': numeric,
            'version_sources': {'edk2': 'compiled K1_FMP_EDK2_VERSION', 'spl': 'runtime revision-2 HOB slot0',
                                'opensbi': 'runtime revision-2 HOB slot1'},
            'trust': {'certificate_pem_sha256': digest(certificate.read_bytes())['sha256'],
                      'certificate_der_sha256': digest(der)['sha256'], 'xdr_sha256': digest(xdr)['sha256'],
                      'embedded_in_each_fmp': True, 'production_release_trust': False},
            'source_binding': binding, 'disabled_resources': ['bootinfo', 'esos', 'ec'], 'hardware_tested': False,
            'production_release_trust': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('fit', 'fd', 'guid-xref', 'certificate', 'build-dir', 'output'):
        parser.add_argument('--' + name, required=True, type=Path)
    parser.add_argument('--package-version', required=True)
    parser.add_argument('--version', required=True, type=int)
    parser.add_argument('--artifact-root', type=Path, required=True)
    parser.add_argument('--policy-relative-path', default=POLICY)
    parser.add_argument('--policy-header-relative-path', default=POLICY_HEADER)
    args = parser.parse_args()
    result = verify(args.fit, args.fd, args.guid_xref, args.certificate, args.build_dir, args.package_version, args.version,
                    args.artifact_root, args.policy_relative_path, args.policy_header_relative_path)
    with args.output.open('x') as stream:
        json.dump(result, stream, indent=2); stream.write('\n')
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
