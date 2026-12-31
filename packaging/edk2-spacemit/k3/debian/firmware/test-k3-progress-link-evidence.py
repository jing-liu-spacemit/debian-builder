#!/usr/bin/env python3
"""Host ELF/archive regression tests; mocked GenFw is not firmware acceptance."""
import importlib.util
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest import mock

SPEC = importlib.util.spec_from_file_location('verify_k3_build', Path(__file__).with_name('verify-k3-build.py'))
VERIFY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VERIFY)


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


class ProgressLinkEvidence(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='k3-progress-host-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()

    def compile(self, source, name, *flags):
        path = self.root / (name + '.c')
        path.write_text(source)
        output = self.root / name
        subprocess.run(['gcc', '-O0', '-no-pie', *flags, str(path), '-o', str(output)], check=True, capture_output=True)
        return output.read_bytes()

    def functions(self, data):
        return VERIFY.executable_functions(data, machine=struct.unpack_from('<H', data, 18)[0])

    def test_component_title_must_be_present_in_linked_binary(self):
        for component, title in VERIFY.PROGRESS_TITLES.items():
            with self.subTest(component=component):
                data = b'PE' + (title + '\0').encode('utf-16le')
                self.assertEqual(VERIFY.verify_progress_title(data, component), title)
                with self.assertRaisesRegex(ValueError, 'component progress title'):
                    VERIFY.verify_progress_title(b'PE', component)
        with self.assertRaisesRegex(ValueError, 'component progress title'):
            VERIFY.verify_progress_title(b'PE', 'unknown')

    def test_fmp_autogen_selector_must_match_the_resource(self):
        source = ('const unsigned char _gPcd_FixedAtBuild_PcdK3FmpComponent = '
                  '_PCD_VALUE_PcdK3FmpComponent;\n')
        for component, value in VERIFY.FMP_COMPONENT_IDS.items():
            with self.subTest(component=component):
                header = '#define _PCD_VALUE_PcdK3FmpComponent %dU\n' % value
                self.assertEqual(VERIFY.verify_component_selector(source, header, component), value)
                wrong_header = '#define _PCD_VALUE_PcdK3FmpComponent %dU\n' % ((value + 1) % 6)
                with self.assertRaisesRegex(ValueError, 'component selector differs'):
                    VERIFY.verify_component_selector(source, wrong_header, component)
                with self.assertRaisesRegex(ValueError, 'missing or duplicate PCD'):
                    VERIFY.verify_component_selector(source, '', component)
        self.assertIsNone(VERIFY.verify_component_selector('', '', 'ec'))
        with self.assertRaisesRegex(ValueError, 'unknown FMP component selector'):
            VERIFY.verify_component_selector('', '', 'unknown')

    def test_real_linked_host_elf_contains_executable_progress_functions(self):
        data = self.compile('int BootLogoUpdateProgress(int n) { return n + 1; }\n'
                            'int SpacemitFmpProgressWithTitle(int n) { return BootLogoUpdateProgress(n); }\n'
                            'int main(void) { return SpacemitFmpProgressWithTitle(1); }\n', 'linked')
        rows = self.functions(data)
        self.assertEqual([row['name'] for row in rows], list(VERIFY.PROGRESS_FUNCTIONS))
        self.assertTrue(all(row['bytes'] > 0 and row['section'].startswith('.text') for row in rows))
        with self.assertRaisesRegex(ValueError, 'architecture'):
            VERIFY.executable_functions(data, machine=0xffff)

    def test_discarded_or_data_symbols_cannot_claim_executable_implementation(self):
        data = self.compile('int BootLogoUpdateProgress(int n) { return n; }\n'
                            'int SpacemitFmpProgressWithTitle(int n) { return BootLogoUpdateProgress(n); }\n'
                            'int main(void) { return 0; }\n', 'discarded', '-ffunction-sections', '-Wl,--gc-sections')
        with self.assertRaisesRegex(ValueError, 'lacks progress'):
            self.functions(data)
        data = self.compile('int BootLogoUpdateProgress;\n'
                            'int SpacemitFmpProgressWithTitle(int n) { return BootLogoUpdateProgress + n; }\n'
                            'int main(void) { return SpacemitFmpProgressWithTitle(1); }\n', 'data-symbol')
        with self.assertRaisesRegex(ValueError, 'progress function'):
            self.functions(data)

    def fixture(self):
        architecture = self.root / 'Build/MUSE-Pico/RELEASE_GCC5/RISCV64'
        module = architecture / 'FmpDevicePkg/FmpDxe/test-guid'
        (module / 'DEBUG').mkdir(parents=True)
        (module / 'OUTPUT').mkdir()
        (module / 'GNUmakefile').write_text('ARCH = RISCV64\nTOOLCHAIN = GCC5\nTARGET = RELEASE\n'
                                          'MODULE_NAME = FmpDxe\nMODULE_TYPE = DXE_DRIVER\n'
                                          '# BaseTools module_extra_defines repeats the INF MODULE_TYPE.\n'
                                          'INF_VERSION = 0x00010005\nBASE_NAME = FmpDxe\n'
                                          'MODULE_TYPE = DXE_DRIVER\nVERSION_STRING = 1.0\n'
                                          'GENFW_FLAGS =\nOBJCOPY_STRIPFLAG = --strip-unneeded -R .eh_frame\n'
                                          'OBJCOPY_ADDDEBUGFLAG =\nOBJCOPY = ' + shutil.which('objcopy') + '\n' +
                                          self.paths(module))
        archives = []
        for name, (package, directory) in VERIFY.PROGRESS_LIBRARIES.items():
            source = self.root / package / directory
            source.mkdir(parents=True)
            body = ('int SpacemitFmpProgressWithTitle(int n) { return n; }\n' if name == 'SpacemitFmpProgressLib'
                    else 'int BootLogoUpdateProgress(int n) { return n; }\n')
            (source / (name + '.c')).write_text(body)
            (source / (name + '.inf')).write_text('[Sources]\n' + name + '.c\n')
            build = architecture / directory / name
            (build / 'OUTPUT').mkdir(parents=True)
            obj = build / 'OUTPUT' / (name + '.obj')
            subprocess.run(['gcc', '-O0', '-c', str(source / (name + '.c')), '-o', str(obj)], check=True, capture_output=True)
            archive = obj.with_suffix('.lib')
            subprocess.run(['ar', 'cr', str(archive), str(obj)], check=True, capture_output=True)
            (build / 'GNUmakefile').write_text('implementation_source = ' + str(source / (name + '.c')) + '\n' + self.paths(build))
            (build / 'OUTPUT/object_files.lst').write_text(str(obj) + '\n')
            archives.append(archive)
        (module / 'OUTPUT/static_library_files.lst').write_text(''.join(str(p) + '\n' for p in archives))
        header = self.root / 'edk2-platforms/Silicon/Spacemit/Include/Library/SpacemitFmpProgressLib.h'
        header.parent.mkdir(parents=True)
        header.write_text('int SpacemitFmpProgressWithTitle(int);\n')
        main = self.root / 'main.c'
        main.write_text('int BootLogoUpdateProgress(int); int SpacemitFmpProgressWithTitle(int);\n'
                        'int main(void) { return BootLogoUpdateProgress(1) + SpacemitFmpProgressWithTitle(2); }\n')
        debug = module / 'DEBUG/FmpDxe.debug'
        subprocess.run(['gcc', '-O0', '-no-pie', str(main), *(str(p) for p in archives), '-o', str(debug)],
                       check=True, capture_output=True)
        stripped = module / 'DEBUG/FmpDxe.dll'
        shutil.copyfile(debug, stripped)
        subprocess.run(['objcopy', '--strip-unneeded', '-R', '.eh_frame', str(stripped)], check=True, capture_output=True)
        (module / 'OUTPUT/FmpDxe.efi').write_bytes(pe_image(str(stripped)))
        genfw = self.root / 'edk2/BaseTools/Source/C/bin/GenFw'
        genfw.parent.mkdir(parents=True)
        genfw.write_bytes(b'host-test-mocked-GenFw')
        return module, archives

    def paths(self, module):
        return ('MODULE_BUILD_DIR = ' + str(module) + '\n' +
                'BUILD_DIR = ' + str(self.root / 'Build/MUSE-Pico/RELEASE_GCC5') + '\n' +
                'OUTPUT_DIR = ' + str(module / 'OUTPUT') + '\nDEBUG_DIR = ' + str(module / 'DEBUG') + '\n')

    def verify_fixture(self, module, root=None):
        real_run = subprocess.run
        real_functions = VERIFY.executable_functions

        def convert(command, **kwargs):
            if Path(command[0]).name != 'GenFw':
                return real_run(command, **kwargs)
            self.assertEqual(command[1:4], ['-e', 'DXE_DRIVER', '-o'])
            Path(command[4]).write_bytes(pe_image(command[5]))
            return subprocess.CompletedProcess(command, 0)

        with mock.patch.object(VERIFY.subprocess, 'run', side_effect=convert), \
                mock.patch.object(VERIFY, 'executable_functions', side_effect=lambda data: real_functions(
                    data, machine=struct.unpack_from('<H', data, 18)[0])):
            return VERIFY.progress_link_evidence(module, root or self.root)

    def test_real_archives_and_objects_are_bound_to_the_link_receipt(self):
        module, _ = self.fixture()
        report, evidence = self.verify_fixture(module)
        self.assertTrue(report['stripped_elf_reproduced'] and report['pe_reproduced'])
        self.assertEqual([row['name'] for row in report['libraries']], list(VERIFY.PROGRESS_LIBRARIES))
        self.assertTrue(all(row['compiled_object']['sha256'] for row in report['libraries']))
        self.assertIn(module / 'OUTPUT/static_library_files.lst', evidence)

    def test_missing_library_and_stale_archive_object_are_rejected(self):
        module, archives = self.fixture()
        listing = module / 'OUTPUT/static_library_files.lst'
        listing.write_text(str(archives[0]) + '\n')
        with self.assertRaisesRegex(ValueError, 'progress link input'):
            self.verify_fixture(module)
        listing.write_text(''.join(str(p) + '\n' for p in archives))
        archives[0].with_suffix('.obj').write_bytes(b'stale object outside the archive')
        with self.assertRaisesRegex(ValueError, 'archive differs'):
            self.verify_fixture(module)

    def test_stale_stripped_elf_or_different_pe_are_rejected(self):
        module, _ = self.fixture()
        stripped = module / 'DEBUG/FmpDxe.dll'
        original = stripped.read_bytes()
        stripped.write_bytes(original + b'changed')
        with self.assertRaisesRegex(ValueError, 'stripped link output'):
            self.verify_fixture(module)
        stripped.write_bytes(original)
        path = module / 'OUTPUT/FmpDxe.efi'
        changed = bytearray(path.read_bytes()); changed[0x200] ^= 1
        path.write_bytes(changed)
        with self.assertRaisesRegex(ValueError, 'compiled PE'):
            self.verify_fixture(module)

    def test_unknown_conversion_flags_are_rejected(self):
        module, _ = self.fixture()
        makefile = module / 'GNUmakefile'
        makefile.write_text(makefile.read_text().replace('GENFW_FLAGS =\n', 'GENFW_FLAGS = --unknown\n'))
        with self.assertRaisesRegex(ValueError, 'unsupported progress-link build flags'):
            self.verify_fixture(module)

    def test_archive_replay_maps_lists_without_changing_any_evidence_byte(self):
        module, _ = self.fixture()
        original, _ = self.verify_fixture(module)
        copied = self.root / 'relocated'
        for directory in ('Build', 'edk2', 'edk2-platforms'):
            shutil.copytree(self.root / directory, copied / directory)
        replay, _ = self.verify_fixture(copied / module.relative_to(self.root), copied)
        self.assertEqual(replay, original)
        for relative in (original['static_library_list']['file'], original['module_makefile']['file']):
            self.assertEqual((self.root / relative).read_bytes(), (copied / relative).read_bytes())

    def test_mismatched_library_root_and_external_list_are_rejected(self):
        module, archives = self.fixture()
        makefile = archives[0].parent.parent / 'GNUmakefile'
        text = makefile.read_text()
        makefile.write_text(text.replace(str(self.root), '/different/workspace'))
        with self.assertRaisesRegex(ValueError, 'different recorded workspaces'):
            self.verify_fixture(module)
        makefile.write_text(text)
        (module / 'OUTPUT/static_library_files.lst').write_text('/external/BootLogoLib.lib\n')
        with self.assertRaisesRegex(ValueError, 'leaves recorded workspace'):
            self.verify_fixture(module)

    def test_codeview_normalization_allows_only_exact_expected_paths_and_length(self):
        old = '/old/Build/FmpDxe/DEBUG/FmpDxe.dll'
        new = '/longer/replay/root/Build/FmpDxe/DEBUG/FmpDxe.dll'
        original, replay = pe_image(old), pe_image(new)
        VERIFY.compare_progress_pe(original, replay, old, new)
        with self.assertRaisesRegex(ValueError, 'input path differs'):
            VERIFY.compare_progress_pe(original, replay, old, new.replace('FmpDxe/DEBUG', 'OtherX/DEBUG'))
        for offset in (0x200, 432, 0x800):
            changed = bytearray(replay); changed[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                VERIFY.compare_progress_pe(original, bytes(changed), old, new)
        changed = bytearray(original); changed[0x44c + len(old) + 1] = 1
        with self.assertRaisesRegex(ValueError, 'nonzero runtime data'):
            VERIFY.compare_progress_pe(bytes(changed), replay, old, new)
        changed = bytearray(replay); changed[0x43c] = ord('X')
        with self.assertRaisesRegex(ValueError, 'input path differs'):
            VERIFY.compare_progress_pe(original, bytes(changed), old, new)
        changed = bytearray(replay); struct.pack_into('<I', changed, 0x420 + 16, 1)
        with self.assertRaisesRegex(ValueError, 'CodeView directory'):
            VERIFY.compare_progress_pe(original, bytes(changed), old, new)

    def test_codeview_cannot_alias_executable_raw_bytes_or_pe_headers(self):
        path = '/recorded/Build/FmpDxe/DEBUG/FmpDxe.dll'
        for offset, error in ((0x200, 'raw sections overlap'), (0x80, 'overlaps headers')):
            changed = bytearray(pe_image(path))
            # A distinct non-executable RVA must not hide an alias of .text
            # file bytes behind its RawDataOffset.
            struct.pack_into('<I', changed, 432 + 20, offset)
            with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, error):
                VERIFY.compare_progress_pe(bytes(changed), bytes(changed), path, path)

    def test_codeview_cannot_alias_executable_virtual_ranges_or_virtual_headers(self):
        path = '/recorded/Build/FmpDxe/DEBUG/FmpDxe.dll'
        for offset, value, error in ((392 + 8, 0x400, 'virtual sections overlap'),
                                     (432 + 12, 0x300, 'virtual sections overlap'),
                                     (392 + 12, 0x80, 'virtual section overlaps headers'),
                                     (392 + 12, 0xffffff00, 'exceeds address space')):
            changed = bytearray(pe_image(path))
            struct.pack_into('<I', changed, offset, value)
            with self.subTest(offset=offset, value=value), self.assertRaisesRegex(ValueError, error):
                VERIFY.compare_progress_pe(bytes(changed), bytes(changed), path, path)

    def test_only_the_genfw_debug_data_tail_can_hold_the_codeview_path(self):
        path = '/recorded/Build/FmpDxe/DEBUG/FmpDxe.dll'
        for action, error in ((lambda d: d.__setitem__(slice(432, 440), b'.other\0\0'), 'GenFw data tail'),
                              (lambda d: struct.pack_into('<I', d, 432 + 36, 0xc2000040), 'GenFw data tail'),
                              (lambda d: d.__setitem__(0x900, 1), 'nonzero runtime data'),
                              (lambda d: struct.pack_into('<II', d, 152 + 112 + 8, 0x43c, 16), 'another data directory'),
                              (lambda d: struct.pack_into('<II', d, 152 + 112 + 4 * 8, 0x43c, 16), 'another data directory')):
            changed = bytearray(pe_image(path)); action(changed)
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                VERIFY.compare_progress_pe(bytes(changed), bytes(changed), path, path)
        # Distinct raw/RVA addresses: SECURITY at file offset 0x700 overlaps
        # the debug tail even though RVA 0x700 would be below that data section.
        changed = bytearray(pe_image(path))
        struct.pack_into('<I', changed, 432 + 12, 0x800)
        struct.pack_into('<I', changed, 152 + 112 + 6 * 8, 0x820)
        struct.pack_into('<I', changed, 0x420 + 20, 0x83c)
        struct.pack_into('<II', changed, 152 + 112 + 4 * 8, 0x700, 16)
        with self.assertRaisesRegex(ValueError, 'another data directory'):
            VERIFY.compare_progress_pe(bytes(changed), bytes(changed), path, path)

    def test_generated_same_value_assignments_are_valid_but_conflicts_are_rejected(self):
        module, _ = self.fixture()
        makefile = module / 'GNUmakefile'
        original = makefile.read_text()
        self.assertEqual(original.count('MODULE_TYPE = DXE_DRIVER\n'), 2)
        self.verify_fixture(module)
        for name, value in (('MODULE_TYPE', 'UEFI_APPLICATION'), ('ARCH', 'X64'),
                            ('TOOLCHAIN', 'GCC'), ('TARGET', 'DEBUG'),
                            ('MODULE_NAME', 'OtherDxe'), ('GENFW_FLAGS', '--unknown'),
                            ('OBJCOPY_STRIPFLAG', '--strip-all'),
                            ('OBJCOPY_ADDDEBUGFLAG', '--add-gnu-debuglink=other.debug'),
                            ('OBJCOPY', 'other-objcopy')):
            with self.subTest(setting=name):
                makefile.write_text(original + name + ' = ' + value + '\n')
                with self.assertRaisesRegex(ValueError, 'missing or conflicting build setting: ' + name):
                    self.verify_fixture(module)
        makefile.write_text(original.replace('MODULE_TYPE = DXE_DRIVER\n', ''))
        with self.assertRaisesRegex(ValueError, 'missing or conflicting build setting: MODULE_TYPE'):
            self.verify_fixture(module)
        makefile.write_text(original.replace('MODULE_TYPE = DXE_DRIVER\n', 'MODULE_TYPE = UEFI_APPLICATION\n'))
        with self.assertRaisesRegex(ValueError, 'unsupported progress-link build flags'):
            self.verify_fixture(module)


if __name__ == '__main__':
    unittest.main()
