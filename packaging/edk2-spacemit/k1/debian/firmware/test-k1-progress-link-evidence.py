#!/usr/bin/env python3
"""Exercise retained-code checks with real host-linked ELF files, not firmware."""
import importlib.util
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('k1_progress_check', HERE / 'verify-k1-build.py')
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

FUNCTIONS = ('SpacemitFmpProgress', 'BootLogoUpdateProgress')
SOURCE = '''
int SpacemitFmpProgress(unsigned int value) { return value + 1; }
int BootLogoUpdateProgress(unsigned int value) { return value + 2; }
void _start(void) {
    volatile int result = SpacemitFmpProgress(1) + BootLogoUpdateProgress(2);
    (void)result;
}
'''


def host_machine(data):
    if len(data) < 20 or data[:6] != b'\x7fELF\x02\x01':
        raise AssertionError('the host compiler must produce ELF64 little-endian fixtures')
    return struct.unpack_from('<H', data, 18)[0]


def elf_sections(data):
    """Locate real ELF structures for targeted corruption of compiled fixtures."""
    offset = struct.unpack_from('<Q', data, 40)[0]
    stride, count = struct.unpack_from('<HH', data, 58)
    return [(offset + index * stride,
             struct.unpack_from('<IIQQQQIIQQ', data, offset + index * stride))
            for index in range(count)]


def elf_symbol(data, wanted):
    sections = elf_sections(data)
    for _, table in sections:
        if table[1] != 2:  # SHT_SYMTAB
            continue
        strings = sections[table[6]][1]
        names = data[strings[4]:strings[4] + strings[5]]
        for offset in range(table[4], table[4] + table[5], table[9]):
            name, info, _, index, address, size = struct.unpack_from('<IBBHQQ', data, offset)
            end = names.index(b'\0', name)
            if names[name:end].decode() == wanted:
                return {'offset': offset, 'name_offset': name, 'info': info,
                        'index': index, 'address': address, 'size': size}
    raise AssertionError('compiled fixture lacks symbol: ' + wanted)


def pe_image(path):
    """Small PE32+ fixture with executable text and one GenFw-style NB10 record."""
    data = bytearray(4096)
    data[:2] = b'MZ'
    struct.pack_into('<I', data, 60, 128)
    data[128:132] = b'PE\0\0'
    struct.pack_into('<HH', data, 132, 0x5064, 2)
    struct.pack_into('<H', data, 148, 240)
    optional = 152
    struct.pack_into('<H', data, optional, 0x20b)
    struct.pack_into('<I', data, optional + 60, 512)
    struct.pack_into('<I', data, optional + 108, 16)
    struct.pack_into('<II', data, optional + 112 + 6 * 8, 0x420, 28)
    for header, name, offset, size, flags in ((392, b'.text', 0x200, 0x200, 0x60000020),
                                              (432, b'.data', 0x400, 0xc00, 0xc0000040)):
        struct.pack_into('<8sIIIIIIHHI', data, header, name, size, offset, size, offset, 0, 0, 0, 0, flags)
    data[0x200:0x204] = b'code'
    value = path.encode() + b'\0'
    struct.pack_into('<IIHHIIII', data, 0x420, 0, 0, 0, 0, 2, 16 + len(value), 0x43c, 0x43c)
    data[0x43c:0x44c] = b'NB10' + bytes(12)
    data[0x44c:0x44c + len(value)] = value
    return bytes(data)


class ProgressLinkedCode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for tool in ('cc', 'ld', 'objcopy'):
            if shutil.which(tool) is None:
                raise unittest.SkipTest('real ELF fixture tool is unavailable: ' + tool)
        temporary = tempfile.TemporaryDirectory(prefix='k1-progress-elf-test-')
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        cls.linked = cls.build('valid', SOURCE).read_bytes()

    @classmethod
    def run_tool(cls, arguments):
        subprocess.run(arguments, cwd=cls.root, check=True, capture_output=True)

    @classmethod
    def build(cls, name, source, *, shared=False):
        cfile, obj = cls.root / (name + '.c'), cls.root / (name + '.o')
        output = cls.root / (name + ('.so' if shared else '.elf'))
        cfile.write_text(source)
        cls.run_tool(['cc', '-O0', '-fno-lto', '-fno-stack-protector',
                      '-fno-asynchronous-unwind-tables', '-fPIC' if shared else '-fno-pie',
                      '-c', str(cfile), '-o', str(obj)])
        cls.run_tool(['ld', *(['-shared'] if shared else ['--entry=_start']),
                      '-o', str(output), str(obj)])
        return output

    def functions(self, data):
        return check.executable_functions(data, machine=host_machine(data))

    def test_real_linked_definitions_have_retained_executable_ranges(self):
        self.assertEqual(tuple(check.PROGRESS_FUNCTIONS), FUNCTIONS)
        result = self.functions(self.linked)
        self.assertEqual([row['name'] for row in result], list(FUNCTIONS))
        for row in result:
            symbol = elf_symbol(self.linked, row['name'])
            self.assertEqual(row['address'], symbol['address'])
            self.assertEqual(row['bytes'], symbol['size'])
            self.assertGreater(row['bytes'], 0)
            self.assertGreater(row['address'], 0)
            self.assertEqual(row['section'], '.text')

    def test_real_shared_library_definitions_are_also_linked_code(self):
        data = self.build('shared-defined', SOURCE, shared=True).read_bytes()
        self.assertEqual([row['name'] for row in self.functions(data)], list(FUNCTIONS))

    def test_each_missing_function_is_rejected(self):
        for missing in FUNCTIONS:
            with self.subTest(missing=missing):
                present = next(name for name in FUNCTIONS if name != missing)
                source = 'int ' + present + '(void) { return 1; }\nvoid _start(void) {}\n'
                data = self.build('missing-' + missing, source).read_bytes()
                with self.assertRaisesRegex(ValueError, 'lacks progress implementation'):
                    self.functions(data)

    def test_real_undefined_shared_library_functions_are_rejected(self):
        source = '''
extern int SpacemitFmpProgress(unsigned int);
extern int BootLogoUpdateProgress(unsigned int);
int fixture_entry(unsigned int n) {
    return SpacemitFmpProgress(n) + BootLogoUpdateProgress(n);
}
'''
        data = self.build('undefined', source, shared=True).read_bytes()
        self.assertTrue(all(elf_symbol(data, name)['index'] == 0 for name in FUNCTIONS))
        with self.assertRaisesRegex(ValueError, 'undefined progress function'):
            self.functions(data)

    def test_data_symbols_with_the_right_names_are_rejected(self):
        source = '''
int SpacemitFmpProgress = 1;
int BootLogoUpdateProgress = 2;
void _start(void) {
    volatile int n = SpacemitFmpProgress + BootLogoUpdateProgress;
    (void)n;
}
'''
        data = self.build('only-data', source).read_bytes()
        self.assertTrue(all(elf_symbol(data, name)['info'] & 15 == 1 for name in FUNCTIONS))
        with self.assertRaises(ValueError):
            self.functions(data)

    def test_names_only_in_compiled_strings_are_not_function_evidence(self):
        source = '''
const char *names[] = { "SpacemitFmpProgress", "BootLogoUpdateProgress" };
void _start(void) { volatile const char *name = names[0]; (void)name; }
'''
        data = self.build('only-strings', source).read_bytes()
        self.assertTrue(all(name.encode() in data for name in FUNCTIONS))
        with self.assertRaisesRegex(ValueError, 'lacks progress implementation'):
            self.functions(data)

    def test_zero_length_function_definitions_are_rejected(self):
        for name in FUNCTIONS:
            with self.subTest(name=name):
                data = bytearray(self.linked)
                struct.pack_into('<Q', data, elf_symbol(data, name)['offset'] + 16, 0)
                with self.assertRaisesRegex(ValueError, 'not retained executable code'):
                    self.functions(data)

    def test_undefined_absolute_and_invalid_function_sections_are_rejected(self):
        for index in (0, 0xfff1, len(elf_sections(self.linked))):
            with self.subTest(section_index=index):
                data = bytearray(self.linked)
                struct.pack_into('<H', data, elf_symbol(data, FUNCTIONS[0])['offset'] + 6, index)
                with self.assertRaises(ValueError):
                    self.functions(data)

    def test_allocated_executable_progbits_section_is_required(self):
        symbol = elf_symbol(self.linked, FUNCTIONS[0])
        offset, original = elf_sections(self.linked)[symbol['index']]
        for kind, flags in ((8, original[2]), (1, original[2] & ~2), (1, original[2] & ~4)):
            with self.subTest(section_type=kind, section_flags=flags):
                data = bytearray(self.linked)
                struct.pack_into('<I', data, offset + 4, kind)
                struct.pack_into('<Q', data, offset + 8, flags)
                with self.assertRaisesRegex(ValueError, 'not retained executable code'):
                    self.functions(data)

    def test_functions_cannot_extend_outside_their_executable_section(self):
        symbol = elf_symbol(self.linked, FUNCTIONS[0])
        section = elf_sections(self.linked)[symbol['index']][1]
        for address, size in ((section[3] - 1, symbol['size']),
                              (section[3] + section[5], symbol['size']),
                              (symbol['address'], section[5] + 1)):
            with self.subTest(address=address, size=size):
                data = bytearray(self.linked)
                struct.pack_into('<QQ', data, symbol['offset'] + 8, address, size)
                with self.assertRaisesRegex(ValueError, 'not retained executable code'):
                    self.functions(data)

    def test_duplicate_progress_definitions_are_rejected(self):
        data = bytearray(self.linked)
        duplicate, original = elf_symbol(data, '_start'), elf_symbol(data, FUNCTIONS[0])
        struct.pack_into('<I', data, duplicate['offset'], original['name_offset'])
        with self.assertRaisesRegex(ValueError, 'duplicate or undefined progress function'):
            self.functions(data)

    def test_relocatable_object_is_not_a_linked_implementation(self):
        data = (self.root / 'valid.o').read_bytes()
        self.assertEqual(struct.unpack_from('<H', data, 16)[0], 1)
        with self.assertRaisesRegex(ValueError, 'not a relocatable object'):
            self.functions(data)

    def test_production_architecture_guard_stays_enabled_by_default(self):
        data = self.linked
        if host_machine(data) == 243:  # Real RISC-V host output has the production architecture.
            self.assertEqual(check.executable_functions(data), self.functions(data))
            data = bytearray(data)
            struct.pack_into('<H', data, 18, 0xffff)
        with self.assertRaisesRegex(ValueError, 'unexpected linked ELF architecture'):
            check.executable_functions(data)

    def test_stripped_link_output_without_preserved_symtab_is_rejected(self):
        output = self.root / 'stripped.elf'
        self.run_tool(['objcopy', '--strip-all', str(self.root / 'valid.elf'), str(output)])
        data = output.read_bytes()
        self.assertFalse(any(section[1] == 2 for _, section in elf_sections(data)))
        with self.assertRaisesRegex(ValueError, 'lacks progress implementation'):
            self.functions(data)

    def test_truncated_real_section_table_is_rejected(self):
        offset = struct.unpack_from('<Q', self.linked, 40)[0]
        with self.assertRaisesRegex(ValueError, 'invalid ELF section table'):
            self.functions(self.linked[:offset + 63])


class ProgressArchiveEvidence(unittest.TestCase):
    """Real host archives and objcopy; mocked GenFw is not firmware acceptance."""

    def setUp(self):
        for tool in ('cc', 'ld', 'ar', 'objcopy'):
            if shutil.which(tool) is None:
                self.skipTest('real ELF fixture tool is unavailable: ' + tool)
        temporary = tempfile.TemporaryDirectory(prefix='k1-progress-archive-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.architecture = self.root / 'Build/MUSE-Pi-Pro/RELEASE_GCC5/RISCV64'
        self.module = self.architecture / 'FmpDevicePkg/FmpDxe/test-guid'
        (self.module / 'DEBUG').mkdir(parents=True)
        (self.module / 'OUTPUT').mkdir()
        self.makefile = self.module / 'GNUmakefile'
        self.makefile.write_text(
            'ARCH = RISCV64\nTOOLCHAIN = GCC5\nTARGET = RELEASE\n'
            'MODULE_NAME = FmpDxe\nMODULE_TYPE = DXE_DRIVER\nGENFW_FLAGS =\n'
            'OBJCOPY_STRIPFLAG = --strip-unneeded -R .eh_frame\nOBJCOPY_ADDDEBUGFLAG =\n'
            'OBJCOPY = ' + shutil.which('objcopy') + '\n'
            '# BaseTools emits MODULE_TYPE again from the INF Defines.\n'
            'MODULE_TYPE = DXE_DRIVER\n' + self.paths(self.module))
        bodies = {
            'K1FmpDeviceLib': 'extern int SpacemitFmpProgress(int);\n'
                              'int K1NorUpdateProgress(int n) { return SpacemitFmpProgress(n); }\n',
            'SpacemitFmpProgressLib': 'extern int BootLogoUpdateProgress(int);\n'
                                     'int SpacemitFmpProgress(int n) { return BootLogoUpdateProgress(n); }\n',
            'BootLogoLib': 'int BootLogoUpdateProgress(int n) { return n + 1; }\n',
        }
        self.archives = []
        self.objects = []
        self.object_lists = []
        for name, (package, directory) in check.PROGRESS_LIBRARIES.items():
            source = self.root / package / directory
            source.mkdir(parents=True)
            cfile = source / (name + '.c')
            cfile.write_text(bodies[name])
            (source / (name + '.inf')).write_text('[Sources]\n' + name + '.c\n')
            build = self.architecture / directory / name
            (build / 'OUTPUT').mkdir(parents=True)
            obj = build / 'OUTPUT' / (name + '.obj')
            self.run_tool(['cc', '-O0', '-fno-pie', '-fno-lto', '-c', str(cfile), '-o', str(obj)])
            archive = obj.with_suffix('.lib')
            self.run_tool(['ar', 'cr', str(archive), str(obj)])
            (build / 'GNUmakefile').write_text('implementation_source = ' + str(cfile) + '\n' + self.paths(build))
            object_list = build / 'OUTPUT/object_files.lst'
            object_list.write_text(str(obj) + '\n')
            self.archives.append(archive)
            self.objects.append(obj)
            self.object_lists.append(object_list)
        self.listing = self.module / 'OUTPUT/static_library_files.lst'
        self.listing.write_text(''.join(str(path) + '\n' for path in self.archives))
        header = self.root / 'edk2-platforms/Silicon/Spacemit/Include/Library/SpacemitFmpProgressLib.h'
        header.parent.mkdir(parents=True)
        header.write_text('int SpacemitFmpProgress(int);\n')
        entry = self.root / 'entry.c'
        entry.write_text('extern int K1NorUpdateProgress(int);\n'
                         'void _start(void) { volatile int n = K1NorUpdateProgress(1); (void)n; }\n')
        obj = self.root / 'entry.o'
        self.run_tool(['cc', '-O0', '-fno-pie', '-c', str(entry), '-o', str(obj)])
        self.debug = self.module / 'DEBUG/FmpDxe.debug'
        self.run_tool(['ld', '--entry=_start', '-o', str(self.debug), str(obj),
                       *(str(path) for path in self.archives)])
        self.stripped = self.module / 'DEBUG/FmpDxe.dll'
        shutil.copyfile(self.debug, self.stripped)
        self.run_tool(['objcopy', '--strip-unneeded', '-R', '.eh_frame', str(self.stripped)])
        self.mock_pe = pe_image(str(self.stripped))
        self.binary = self.module / 'OUTPUT/FmpDxe.efi'
        self.binary.write_bytes(self.mock_pe)
        self.genfw = self.root / 'edk2/BaseTools/Source/C/bin/GenFw'
        self.genfw.parent.mkdir(parents=True)
        self.genfw.write_bytes(b'host-test-placeholder-GenFw-only')

    def run_tool(self, arguments):
        subprocess.run(arguments, cwd=self.root, check=True, capture_output=True)

    def paths(self, module):
        return ('MODULE_BUILD_DIR = ' + str(module) + '\n' +
                'BUILD_DIR = ' + str(self.root / 'Build/MUSE-Pi-Pro/RELEASE_GCC5') + '\n' +
                'OUTPUT_DIR = ' + str(module / 'OUTPUT') + '\nDEBUG_DIR = ' + str(module / 'DEBUG') + '\n')

    def verify_fixture(self, module=None, root=None):
        module, root = module or self.module, root or self.root
        real_run = subprocess.run
        real_functions = check.executable_functions

        def run(command, **kwargs):
            if Path(command[0]).name != 'GenFw':
                return real_run(command, **kwargs)
            self.assertEqual(command[1:4], ['-e', 'DXE_DRIVER', '-o'])
            self.assertEqual(Path(command[5]), module / 'DEBUG/FmpDxe.dll')
            Path(command[4]).write_bytes(pe_image(command[5]))
            return subprocess.CompletedProcess(command, 0)

        with mock.patch.object(check.subprocess, 'run', side_effect=run), \
                mock.patch.object(check, 'executable_functions', side_effect=lambda data: real_functions(
                    data, machine=host_machine(data))):
            return check.progress_link_evidence(module, root)

    def test_real_objects_archives_and_stripped_link_output_are_bound(self):
        report, evidence = self.verify_fixture()
        self.assertEqual(report['method'], 'gcc5-linked-elf-and-pe-reproduction')
        self.assertTrue(report['stripped_elf_reproduced'])
        # This field describes mocked conversion in this host-only fixture.
        self.assertTrue(report['pe_reproduced'])
        self.assertEqual(report['pe_comparison'], {
            'policy': 'exact-except-validated-nb10-input-path-v1',
            'recorded_workspace': str(self.root),
            'input_relative_path': self.stripped.relative_to(self.root).as_posix(),
        })
        self.assertEqual([row['name'] for row in report['libraries']], list(check.PROGRESS_LIBRARIES))
        self.assertEqual([row['name'] for row in report['defined_functions']], list(FUNCTIONS))
        for row, archive, obj in zip(report['libraries'], self.archives, self.objects):
            self.assertEqual(row['archive']['sha256'], check.digest(archive.read_bytes())['sha256'])
            self.assertEqual(row['compiled_object']['sha256'], check.digest(obj.read_bytes())['sha256'])
            self.assertTrue(all(not Path(source['file']).is_absolute() for source in row['sources']))
            self.assertIn(archive, evidence)
            self.assertIn(obj, evidence)
        self.assertIn(self.listing, evidence)
        self.assertIn(self.debug, evidence)
        self.assertIn(self.stripped, evidence)

    def test_every_required_archive_must_be_an_actual_link_input(self):
        original = self.listing.read_text()
        for archive in self.archives:
            with self.subTest(archive=archive.name):
                self.listing.write_text(original.replace(str(archive) + '\n', ''))
                with self.assertRaisesRegex(ValueError, 'progress link input'):
                    self.verify_fixture()
        self.listing.write_text(original)

    def test_missing_archive_file_cannot_produce_evidence(self):
        self.archives[0].unlink()
        with self.assertRaises(FileNotFoundError):
            self.verify_fixture()

    def test_every_archive_requires_the_unique_compiled_object_list_entry(self):
        for listing in self.object_lists:
            with self.subTest(listing=listing.parent.parent.name):
                original = listing.read_text()
                for content in ('', original + original):
                    listing.write_text(content)
                    reason = 'empty link response list' if not content else 'progress implementation object'
                    with self.assertRaisesRegex(ValueError, reason):
                        self.verify_fixture()
                listing.write_text(original)

    def test_missing_compiled_object_file_cannot_produce_evidence(self):
        self.objects[0].unlink()
        with self.assertRaises(FileNotFoundError):
            self.verify_fixture()

    def test_changed_compiled_object_does_not_match_its_real_archive_member(self):
        self.objects[0].write_bytes(self.objects[0].read_bytes() + b'changed-after-archiving')
        with self.assertRaisesRegex(ValueError, 'archive differs'):
            self.verify_fixture()

    def test_duplicate_archive_input_is_rejected(self):
        self.listing.write_text(self.listing.read_text() + str(self.archives[0]) + '\n')
        with self.assertRaisesRegex(ValueError, 'progress link input'):
            self.verify_fixture()

    def test_identical_duplicate_settings_including_empty_values_are_accepted(self):
        original = self.makefile.read_text()
        self.assertEqual(original.count('MODULE_TYPE = DXE_DRIVER\n'), 2)
        self.assertIn('GENFW_FLAGS =\n', original)
        self.assertIn('OBJCOPY_ADDDEBUGFLAG =\n', original)
        repeated = []
        for line in original.splitlines():
            if '=' in line:
                name, value = line.split('=', 1)
                repeated.append(name.strip() + ' \t= \t' + value.strip() + '\t\n')
        self.makefile.write_text(original + ''.join(repeated))
        report, _ = self.verify_fixture()
        self.assertTrue(report['stripped_elf_reproduced'])
        self.assertTrue(report['pe_reproduced'])

    def test_each_missing_build_setting_is_rejected_including_empty_assignments(self):
        original = self.makefile.read_text()
        names = {line.split('=', 1)[0].strip() for line in original.splitlines() if '=' in line}
        for name in sorted(names):
            with self.subTest(setting=name):
                self.makefile.write_text(''.join(
                    line for line in original.splitlines(keepends=True)
                    if line.split('=', 1)[0].strip() != name))
                with self.assertRaisesRegex(ValueError, 'missing or conflicting build setting: ' + name):
                    self.verify_fixture()

    def test_each_conflicting_build_setting_is_rejected(self):
        original = self.makefile.read_text()
        names = {line.split('=', 1)[0].strip() for line in original.splitlines() if '=' in line}
        for name in sorted(names):
            with self.subTest(setting=name):
                self.makefile.write_text(original + name + ' = conflicting-value\n')
                with self.assertRaisesRegex(ValueError, 'missing or conflicting build setting: ' + name):
                    self.verify_fixture()

    def test_unreviewed_module_or_conversion_flags_are_rejected(self):
        original = self.makefile.read_text()
        changes = (('ARCH = RISCV64', 'ARCH = X64'),
                   ('TOOLCHAIN = GCC5', 'TOOLCHAIN = CLANG'),
                   ('TARGET = RELEASE', 'TARGET = DEBUG'),
                   ('MODULE_NAME = FmpDxe', 'MODULE_NAME = OtherDxe'),
                   ('MODULE_TYPE = DXE_DRIVER', 'MODULE_TYPE = UEFI_DRIVER'),
                   ('GENFW_FLAGS =\n', 'GENFW_FLAGS = --unknown\n'),
                   ('OBJCOPY_STRIPFLAG = --strip-unneeded -R .eh_frame', 'OBJCOPY_STRIPFLAG = --strip-all'),
                   ('OBJCOPY_ADDDEBUGFLAG =\n', 'OBJCOPY_ADDDEBUGFLAG = --unknown\n'))
        for old, new in changes:
            with self.subTest(setting=old):
                self.makefile.write_text(original.replace(old, new))
                with self.assertRaisesRegex(ValueError, 'unsupported progress-link build flags'):
                    self.verify_fixture()
        self.makefile.write_text(original + 'CC_FLAGS = -flto\n')
        with self.assertRaisesRegex(ValueError, 'unsupported progress-link build flags'):
            self.verify_fixture()

    def test_modified_stripped_link_output_is_rejected(self):
        self.stripped.write_bytes(self.stripped.read_bytes() + b'changed-after-objcopy')
        with self.assertRaisesRegex(ValueError, 'stripped link output'):
            self.verify_fixture()

    def test_different_delivered_conversion_output_is_rejected(self):
        changed = bytearray(self.binary.read_bytes())
        changed[0x200] ^= 1
        self.binary.write_bytes(changed)
        with self.assertRaisesRegex(ValueError, 'compiled PE'):
            self.verify_fixture()

    def test_archive_replay_maps_original_lists_without_changing_evidence(self):
        original, _ = self.verify_fixture()
        recorded = [self.makefile, self.listing, *self.object_lists,
                    *(archive.parent.parent / 'GNUmakefile' for archive in self.archives)]
        before = {path.relative_to(self.root): path.read_bytes() for path in recorded}
        copied = self.root / 'relocated-evidence'
        for directory in ('Build', 'edk2', 'edk2-platforms'):
            shutil.copytree(self.root / directory, copied / directory)
        replay, _ = self.verify_fixture(copied / self.module.relative_to(self.root), copied)
        self.assertEqual(replay, original)
        for relative, content in before.items():
            with self.subTest(file=relative.as_posix()):
                self.assertEqual((self.root / relative).read_bytes(), content)
                self.assertEqual((copied / relative).read_bytes(), content)
                self.assertIn(str(self.root).encode(), content)
                self.assertNotIn(str(copied).encode(), content)

    def test_mismatched_library_root_and_external_response_list_are_rejected(self):
        makefile = self.archives[0].parent.parent / 'GNUmakefile'
        original = makefile.read_text()
        makefile.write_text(original.replace(str(self.root), '/different/workspace'))
        with self.assertRaisesRegex(ValueError, 'different recorded workspaces'):
            self.verify_fixture()
        makefile.write_text(original)
        self.listing.write_text('/external/BootLogoLib.lib\n')
        with self.assertRaisesRegex(ValueError, 'leaves recorded workspace'):
            self.verify_fixture()

    def test_codeview_normalization_allows_only_exact_expected_paths_and_length(self):
        old = '/old/Build/FmpDxe/DEBUG/FmpDxe.dll'
        new = '/longer/replay/root/Build/FmpDxe/DEBUG/FmpDxe.dll'
        original, replay = pe_image(old), pe_image(new)
        check.compare_progress_pe(original, replay, old, new)
        with self.assertRaisesRegex(ValueError, 'input path differs'):
            check.compare_progress_pe(original, replay, old, new.replace('FmpDxe/DEBUG', 'OtherX/DEBUG'))
        for offset in (0x200, 432, 0x800):
            changed = bytearray(replay)
            changed[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                check.compare_progress_pe(original, bytes(changed), old, new)
        changed = bytearray(original)
        changed[0x44c + len(old) + 1] = 1
        with self.assertRaisesRegex(ValueError, 'nonzero runtime data'):
            check.compare_progress_pe(bytes(changed), replay, old, new)
        changed = bytearray(replay)
        changed[0x43c] = ord('X')
        with self.assertRaisesRegex(ValueError, 'input path differs'):
            check.compare_progress_pe(original, bytes(changed), old, new)
        changed = bytearray(replay)
        struct.pack_into('<I', changed, 0x420 + 16, 1)
        with self.assertRaisesRegex(ValueError, 'CodeView directory'):
            check.compare_progress_pe(original, bytes(changed), old, new)

    def test_codeview_cannot_alias_executable_raw_bytes_or_pe_headers(self):
        path = '/recorded/Build/FmpDxe/DEBUG/FmpDxe.dll'
        for offset, error in ((0x200, 'raw sections overlap'), (0x80, 'overlaps headers')):
            changed = bytearray(pe_image(path))
            # A distinct non-executable RVA must not hide an alias of .text
            # file bytes behind its RawDataOffset.
            struct.pack_into('<I', changed, 432 + 20, offset)
            with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, error):
                check.compare_progress_pe(bytes(changed), bytes(changed), path, path)

    def test_codeview_cannot_alias_executable_virtual_ranges_or_virtual_headers(self):
        path = '/recorded/Build/FmpDxe/DEBUG/FmpDxe.dll'
        for offset, value, error in ((392 + 8, 0x400, 'virtual sections overlap'),
                                     (432 + 12, 0x300, 'virtual sections overlap'),
                                     (392 + 12, 0x80, 'virtual section overlaps headers'),
                                     (392 + 12, 0xffffff00, 'exceeds address space')):
            changed = bytearray(pe_image(path))
            struct.pack_into('<I', changed, offset, value)
            with self.subTest(offset=offset, value=value), self.assertRaisesRegex(ValueError, error):
                check.compare_progress_pe(bytes(changed), bytes(changed), path, path)

    def test_only_the_genfw_debug_data_tail_can_hold_the_codeview_path(self):
        path = '/recorded/Build/FmpDxe/DEBUG/FmpDxe.dll'
        for action, error in ((lambda d: d.__setitem__(slice(432, 440), b'.other\0\0'), 'GenFw data tail'),
                              (lambda d: struct.pack_into('<I', d, 432 + 36, 0xc2000040), 'GenFw data tail'),
                              (lambda d: d.__setitem__(0x900, 1), 'nonzero runtime data'),
                              (lambda d: struct.pack_into('<II', d, 152 + 112 + 8, 0x43c, 16), 'another data directory'),
                              (lambda d: struct.pack_into('<II', d, 152 + 112 + 4 * 8, 0x43c, 16), 'another data directory')):
            changed = bytearray(pe_image(path))
            action(changed)
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                check.compare_progress_pe(bytes(changed), bytes(changed), path, path)
        # SECURITY records a file offset rather than an RVA. Its file range
        # must not overlap the debug tail when raw and virtual addresses differ.
        changed = bytearray(pe_image(path))
        struct.pack_into('<I', changed, 432 + 12, 0x800)
        struct.pack_into('<I', changed, 152 + 112 + 6 * 8, 0x820)
        struct.pack_into('<I', changed, 0x420 + 20, 0x83c)
        struct.pack_into('<II', changed, 152 + 112 + 4 * 8, 0x700, 16)
        with self.assertRaisesRegex(ValueError, 'another data directory'):
            check.compare_progress_pe(bytes(changed), bytes(changed), path, path)


if __name__ == '__main__':
    unittest.main()
