#!/usr/bin/env python3
"""Bind K3 FIT, linked FMP drivers, compiled settings and public trust."""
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

FMP = {
    'edk2': '6bef1c3d-132b-45f0-84f8-5db2330a46f5',
    'spl': '6331a8df-c6c8-5ddd-9182-559f63cf68e7',
    'esos': '84985aa7-d3a1-5148-b404-5dc308b1b52e',
    'opensbi': '59ede4d5-f316-57bf-a64b-9545e9803719',
    'bootinfo': '56561821-0429-5145-acfd-2befeb1417f4',
    'ec': '45c72890-0bdc-4353-966e-03eb985cce5c',
}
LZMA_GUID = 'ee4e5898-3914-4259-9d6e-dc7bd79403cf'
ESRT = 'ff626da9-17ee-4949-a8b8-b10fa0044e9f'
PROGRESS_FUNCTIONS = ('SpacemitFmpProgressWithTitle', 'BootLogoUpdateProgress')
PROGRESS_TITLES = {
    'edk2': 'EDK2 progress', 'spl': 'SPL/FSBL progress',
    'esos': 'ESOS progress', 'opensbi': 'OpenSBI progress',
    'bootinfo': 'BootInfo progress', 'ec': 'EC progress',
}
FMP_COMPONENT_IDS = {'edk2': 0, 'spl': 1, 'esos': 2, 'opensbi': 3, 'bootinfo': 5}
PROGRESS_LIBRARIES = {
    'SpacemitFmpProgressLib': ('edk2-platforms', 'Silicon/Spacemit/Library/SpacemitFmpProgressLib'),
    'BootLogoLib': ('edk2', 'MdeModulePkg/Library/BootLogoLib'),
}


def need(value, message):
    if not value:
        raise ValueError(message)


def verify_progress_title(pe, component):
    title = PROGRESS_TITLES.get(component)
    need(title is not None and (title + '\0').encode('utf-16le') in pe,
         'linked FMP lacks its component progress title: ' + component)
    return title


def digest(data):
    return {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def proof(path, root):
    return {'file': path.resolve().relative_to(root.resolve()).as_posix(), **digest(path.read_bytes())}


def sections(data, depth):
    need(depth <= 8, 'firmware section nesting too deep')
    pos, pe, children = 0, [], []
    while pos < len(data):
        tail = data[pos:]
        if not tail.strip(b'\0\xff'):
            break
        need(len(tail) >= 4, 'truncated section')
        size, kind, header = int.from_bytes(tail[:3], 'little'), tail[3], 4
        if size == 0xffffff:
            need(len(tail) >= 8, 'truncated extended section')
            size, header = struct.unpack_from('<I', tail, 4)[0], 8
        need(header <= size <= len(tail), 'section exceeds file')
        section = tail[:size]
        if kind in (0x10, 0x12):
            pe.append(section[header:])
        elif kind == 0x17:
            children.extend(firmware_volume(section[header:], depth + 1))
        elif kind == 2:
            need(size >= header + 20, 'truncated guided section')
            guid = str(uuid.UUID(bytes_le=section[header:header + 16]))
            offset, attributes = struct.unpack_from('<HH', section, header + 16)
            need(header + 20 <= offset <= size, 'invalid guided offset')
            if guid == LZMA_GUID:
                decoder = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE, memlimit=128 * 1024**2)
                decoded = decoder.decompress(section[offset:], max_length=64 * 1024**2 + 1)
                need(decoder.eof and not decoder.unused_data and len(decoded) <= 64 * 1024**2,
                     'invalid or oversized compressed firmware')
                _, nested = sections(decoded, depth + 1)
                children.extend(nested)
            else:
                need(not attributes & 1, 'unsupported required guided section')
        pos = (pos + size + 3) & ~3
    return pe, children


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
            need(length == 0xffffff and len(raw) >= 32, 'invalid large FFS')
            length, header = struct.unpack_from('<Q', raw, 24)[0], 32
        need(header <= length <= len(raw), 'FFS exceeds volume')
        body = raw[:length]
        if body[18] != 0xf0:
            pe, children = sections(body[header:], depth + 1)
            files.append({'guid': str(uuid.UUID(bytes_le=body[:16])), 'raw': body, 'pe': pe})
            files.extend(children)
        pos = (pos + length + 7) & ~7
    return files


def compiled_number(source, header, token):
    text = source + '\n' + header
    assignments = re.findall(r'\b_gPcd_FixedAtBuild_' + token + r'\s*=\s*([^;]+);', source)
    definitions = re.findall(r'^\s*#define\s+_PCD_VALUE_' + token + r'\s+(\d+)[UuLl]*\s*$', text, re.M)
    need(len(assignments) == 1 and len(definitions) == 1, 'missing or duplicate PCD: ' + token)
    need(assignments[0].strip() == '_PCD_VALUE_' + token, 'unexpected PCD assignment: ' + token)
    return int(definitions[0])


def verify_component_selector(source, header, component):
    # EC has a separate FMP library; the NOR selector is not used there.
    if component == 'ec':
        return None
    expected = FMP_COMPONENT_IDS.get(component)
    need(expected is not None, 'unknown FMP component selector: ' + component)
    value = compiled_number(source, header, 'PcdK3FmpComponent')
    need(value == expected, 'compiled FMP component selector differs: ' + component)
    return value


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
         build_setting(text, 'BUILD_DIR') == old + '/Build/MUSE-Pico/RELEASE_GCC5' and
         build_setting(text, 'OUTPUT_DIR') == native_module + '/OUTPUT' and
         build_setting(text, 'DEBUG_DIR') == native_module + '/DEBUG', 'recorded build roots differ')
    return old


def response_paths(listing, root, old, extension):
    result = []
    architecture = PurePosixPath('Build/MUSE-Pico/RELEASE_GCC5/RISCV64')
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
        libraries.append({'name': name, 'archive': proof(archive, root),
                          'sources': [proof(path, root) for path in sources],
                          'module_makefile': proof(library_makefile, root),
                          'object_list': proof(object_list, root), 'compiled_object': proof(compiled[0], root)})
        evidence.extend([archive, *sources, library_makefile, object_list, compiled[0]])
    header = root / 'edk2-platforms/Silicon/Spacemit/Include/Library/SpacemitFmpProgressLib.h'
    debug, stripped, binary = (module / path for path in
                               ('DEBUG/FmpDxe.debug', 'DEBUG/FmpDxe.dll', 'OUTPUT/FmpDxe.efi'))
    symbols = executable_functions(debug.read_bytes())
    genfw = root / 'edk2/BaseTools/Source/C/bin/GenFw'
    with tempfile.TemporaryDirectory(prefix='k3-progress-link-') as tmp:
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
            'static_library_list': proof(listing, root), 'module_makefile': proof(makefile, root),
            'libraries': libraries, 'public_header': proof(header, root),
            'linked_elf': proof(debug, root), 'stripped_elf': proof(stripped, root),
            'defined_functions': symbols, 'genfw': proof(genfw, root),
            'pe_comparison': {'policy': 'exact-except-validated-nb10-input-path-v1',
                              'recorded_workspace': old, 'input_relative_path': relative_input},
            'stripped_elf_reproduced': True, 'pe_reproduced': True}, evidence


def verify(args):
    root = args.root.resolve()
    build = root / 'Build/MUSE-Pico/RELEASE_GCC5'
    fit = root / 'edk2.itb'
    fd = build / 'FV/MUSE-PICO.fd'
    xref = build / 'FV/Guid.xref'
    fit_bytes, fd_bytes = fit.read_bytes(), fd.read_bytes()
    nodes = subprocess.check_output(['fdtget', '-l', str(fit), '/images'], text=True).splitlines()
    matches = 0
    with tempfile.TemporaryDirectory(prefix='k3-fit-check-') as tmp:
        for index, _ in enumerate(nodes):
            image = Path(tmp) / str(index)
            subprocess.run(['dumpimage', '-T', 'flat_dt', '-p', str(index), '-o', str(image), str(fit)],
                           check=True, capture_output=True)
            matches += image.read_bytes() == fd_bytes
    need(matches == 1, 'FIT must contain exactly the built FD')

    der = ssl.PEM_cert_to_DER_cert(args.certificate.read_text())
    trust = struct.pack('>I', len(der)) + der + bytes(-len(der) % 4)
    files = firmware_volume(fd_bytes)
    names = {}
    for line in xref.read_text().splitlines():
        words = line.split()
        if len(words) >= 2 and words[1] in ('FmpDxe', 'EsrtFmpDxe'):
            try:
                names[str(uuid.UUID(words[0]))] = words[1]
            except ValueError:
                pass
    linked_fmp = {row['guid'] for row in files if names.get(row['guid']) == 'FmpDxe'}
    need(linked_fmp == set(FMP.values()), 'unexpected FMP modules linked in FD')
    esrt = [row for row in files if row['guid'] == ESRT]
    need(len(esrt) == 1 and names.get(ESRT) == 'EsrtFmpDxe', 'ESRT module not linked')

    public_certificate = root / 'debian/.firmware/k3-certificate.pem'
    report = {'schema_version': 1, 'scope': 'k3_fmp_build_verification', 'passed': True,
              'hardware_tested': False, 'production_release_trust': False,
              'fit_matches_raw_firmware': True, 'edk2_numeric_version': args.version,
              'ec_maintenance_enabled': args.maintenance == 'TRUE',
              'ec_power_approved': args.power == 'TRUE',
              'trust': {'der_sha256': digest(der)['sha256'], 'xdr_sha256': digest(trust)['sha256'],
                        'embedded_in_each_fmp': True},
              'firmware_inputs': {'fit': proof(fit, root), 'fd': proof(fd, root),
                                  'guid_xref': proof(xref, root)},
              'linked_fmp_resources': [], 'linked_esrt': digest(esrt[0]['raw'])}
    evidence = [fit, fd, xref, root / 'debian/vendor/edk2',
                root / 'debian/vendor/edk2-platforms']
    for name, guid in FMP.items():
        rows = [row for row in files if row['guid'] == guid]
        need(len(rows) == 1 and len(rows[0]['pe']) == 1, 'FMP not uniquely linked: ' + name)
        pe = rows[0]['pe'][0]
        need(pe.count(trust) == 1, 'linked FMP does not contain the expected public trust: ' + name)
        modules = list((build / 'RISCV64/FmpDevicePkg/FmpDxe').iterdir())
        directories = [path for path in modules if path.name.lower() == guid]
        need(len(directories) == 1, 'missing or duplicate FMP build directory: ' + name)
        binary = directories[0] / 'OUTPUT/FmpDxe.efi'
        need(binary.read_bytes() == pe, 'linked FMP differs from its compiled binary: ' + name)
        progress_title = verify_progress_title(pe, name)
        progress, progress_evidence = progress_link_evidence(directories[0], root)
        autogen = directories[0] / 'DEBUG/AutoGen.c'
        header = directories[0] / 'DEBUG/AutoGen.h'
        source, header_text = autogen.read_text(), header.read_text()
        component_selector = verify_component_selector(source, header_text, name)
        encoded = re.findall(r'_gPcd_FixedAtBuild_PcdFmpDevicePkcs7CertBufferXdr\[\d+\]\s*=\s*\{([^}]*)\}', source)
        need(len(encoded) == 1 and bytes(int(x, 16) for x in re.findall(r'0x([0-9a-fA-F]{2})', encoded[0])) == trust,
             'generated FMP public trust differs: ' + name)
        if name == 'edk2':
            need(compiled_number(source, header_text, 'PcdK3RunningFirmwareVersion') == args.version,
                 'compiled EDK2 version differs')
        if name == 'ec':
            for token, expected in (('PcdEcFmpMaintenanceEnable', args.maintenance),
                                    ('PcdEcFmpMaintenancePowerApproved', args.power)):
                need(compiled_number(source, header_text, token) == (expected == 'TRUE'),
                     'compiled EC policy differs: ' + token)
        report['linked_fmp_resources'].append({'component': name, 'module_file_guid': guid,
                                                'ffs': digest(rows[0]['raw']), 'pe': digest(pe),
                                                'compiled_binary': proof(binary, root),
                                                'progress_title': progress_title,
                                                'component_selector': component_selector,
                                                'progress_link_evidence': progress,
                                                'autogen': proof(autogen, root),
                                                'autogen_header': proof(header, root)})
        evidence.extend((autogen, header, binary, *progress_evidence))
    report['source_manifests'] = [
        proof(root / 'debian/vendor/edk2', root), proof(root / 'debian/vendor/edk2-platforms', root)]
    public_certificate.parent.mkdir(parents=True, exist_ok=True)
    if args.certificate.resolve() != public_certificate.resolve():
        shutil.copyfile(args.certificate, public_certificate)
    report['certificate'] = proof(public_certificate, root)
    evidence.append(public_certificate)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    args.export.mkdir(parents=True, exist_ok=True)
    evidence.append(args.output)
    for path in evidence:
        relative = path.resolve().relative_to(root)
        target = args.export / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--certificate', type=Path, required=True)
    parser.add_argument('--version', type=int, required=True)
    parser.add_argument('--maintenance', choices=['TRUE', 'FALSE'], required=True)
    parser.add_argument('--power', choices=['TRUE', 'FALSE'], required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--export', type=Path, required=True)
    options = parser.parse_args()
    need(0 < options.version < 2**32, 'invalid firmware version')
    verify(options)
