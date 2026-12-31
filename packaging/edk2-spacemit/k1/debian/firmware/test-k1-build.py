#!/usr/bin/env python3
"""Small synthetic format/contract cases; actual firmware is checked separately."""
import importlib.util
import json
import lzma
from pathlib import Path
import ssl
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import uuid

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('k1_build_check', HERE / 'verify-k1-build.py')
check = importlib.util.module_from_spec(spec); spec.loader.exec_module(check)


def section(kind, payload):
    return (len(payload) + 4).to_bytes(3, 'little') + bytes([kind]) + payload


def invalid_section(label, message):
    return f'\n-----BEGIN {label}-----\n{message}\n-----END {label}-----\n'


def image(extra=b''):
    body = bytearray(256)
    body[:2] = b'MZ'; struct.pack_into('<I', body, 60, 128)
    body[128:132] = b'PE\0\0'; struct.pack_into('<H', body, 132, 0x5064)
    struct.pack_into('<H', body, 152, 0x20b)
    return bytes(body) + extra


def ffs(guid, payload, kind=7):
    body = bytearray(uuid.UUID(guid).bytes_le + bytes(8))
    body[18] = kind; body[20:23] = (24 + len(payload)).to_bytes(3, 'little')
    return bytes(body) + payload


def fv(files):
    body = bytearray(72)
    body[40:44] = b'_FVH'; struct.pack_into('<H', body, 48, 72)
    for row in files:
        body.extend(row); body.extend(b'\xff' * (-len(body) % 8))
    struct.pack_into('<Q', body, 32, len(body))
    return bytes(body)


class BuildCheck(unittest.TestCase):
    def setUp(self):
        # These cases exercise the synthetic FD/FIT container and contracts.
        # Real retained ELF code is covered by test-k1-progress-link-evidence.py.
        progress = mock.patch.object(check, 'progress_link_evidence',
                                     return_value=({'method': 'synthetic-format-fixture'}, []))
        self.progress = progress.start(); self.addCleanup(progress.stop)
        self.temporary = tempfile.TemporaryDirectory(prefix='k1-build-fixture-')
        self.root = Path(self.temporary.name)
        self.cert = self.root / 'public.pem'; self.cert.write_bytes((HERE / 'review-root.pem').read_bytes())
        der = ssl.PEM_cert_to_DER_cert(self.cert.read_text())
        self.xdr = struct.pack('>I', len(der)) + der + bytes(-len(der) % 4)
        self.files = [ffs(guid, section(0x10, image(self.xdr))) for guid in check.RESOURCES.values()]
        self.files += [ffs(check.ESRT, section(0x10, image()))]
        self.files += [ffs(guid, section(0x10, image())) for guid in check.SUPPORT_MODULES.values()]
        self.files += [ffs(check.CAPSULE_RUNTIME, section(0x10, image()))]
        self.fd = self.root / 'MUSE-PI-PRO.fd'; self.fit = self.root / 'edk2.itb'
        self.xref = self.root / 'Guid.xref'
        self.xref.write_text(''.join(guid + ' FmpDxe\n' for guid in check.RESOURCES.values()) +
                             check.ESRT + ' EsrtFmpDxe\n' +
                             ''.join(guid + ' ' + name + '\n' for name, guid in check.SUPPORT_MODULES.items()) +
                             check.CAPSULE_RUNTIME + ' CapsuleRuntimeDxe\n')
        self.build = self.root / 'Build'; self.build.mkdir()
        self.runtime = self.build / 'RISCV64/MdeModulePkg/Universal/CapsuleRuntimeDxe/CapsuleRuntimeDxe'
        (self.runtime / 'OUTPUT').mkdir(parents=True); (self.runtime / 'DEBUG').mkdir()
        (self.runtime / 'OUTPUT/static_library_files.lst').write_text(
            '/build/source/Build/MdeModulePkg/Library/DxeCapsuleLibFmp/DxeRuntimeCapsuleLib/OUTPUT/DxeRuntimeCapsuleLib.lib\n')
        (self.runtime / 'DEBUG/AutoGen.c').write_text('/* synthetic CapsuleRuntimeDxe build metadata */\n')
        (self.runtime / 'DEBUG/AutoGen.h').write_text('/* synthetic header */\n')
        for name, guid in check.RESOURCES.items():
            directory = self.build / name / 'DEBUG'; directory.mkdir(parents=True)
            binary = directory.parent / 'OUTPUT/FmpDxe.efi'; binary.parent.mkdir()
            binary.write_bytes(image(self.xdr))
            numbers = struct.unpack('<IHH8B', uuid.UUID(guid).bytes_le)
            fields = ','.join(hex(n) for n in numbers)
            (directory / 'AutoGen.c').write_text('EFI_GUID gEfiCallerIdGuid = {' + fields + '};\n' +
                ''.join('const UINT32 _gPcd_FixedAtBuild_' + token + ' = _PCD_VALUE_' + token + ';\n'
                        for token in ('PcdK1RunningFirmwareVersion', 'PcdK1LowestFirmwareVersion', 'PcdK1FmpComponent')))
            (directory / 'AutoGen.h').write_text('#define _PCD_VALUE_PcdK1RunningFirmwareVersion ' + ('12' if name == 'edk2' else '0') + 'U\n' +
                '#define _PCD_VALUE_PcdK1LowestFirmwareVersion 1U\n' +
                '#define _PCD_VALUE_PcdK1FmpComponent ' + str(check.COMPONENT_IDS[name]) + 'U\n')
        lock = {'components': {name: {'commit': char * 40, 'materialized_tree_sha256': char * 64}
                              for name, char in (('edk2', 'a'), ('edk2-platforms', 'b'))}}
        lock_path = self.root / 'debian/vendor/k1-source-lock.json'; lock_path.parent.mkdir(parents=True)
        lock_path.write_text(json.dumps(lock))
        before = self.root / 'debian/.firmware/k1-source-verification.json'; before.parent.mkdir()
        before.write_text(json.dumps({'scope': 'k1_materialized_source_verification', 'passed': True,
            'components': 2, 'submodule_paths': 13, 'source_lock_sha256': check.digest(lock_path.read_bytes())['sha256']}))
        for name in (check.POLICY, check.POLICY_HEADER):
            path = self.root / 'edk2-platforms' / name; path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('/* synthetic contract fixture, not compiled firmware */\n')
        (self.root / 'board.dts').write_text('/dts-v1/; / { compatible = "spacemit,k1"; };\n')
        subprocess.run(['dtc', '-I', 'dts', '-O', 'dtb', '-o', str(self.root / 'board.dtb'),
                        str(self.root / 'board.dts')], check=True, capture_output=True)
        (self.root / 'image.its').write_text('''/dts-v1/;
/ { description = "synthetic validation fixture"; #address-cells = <1>;
images { uefi { description = "fixture"; data = /incbin/("MUSE-PI-PRO.fd");
type = "firmware"; arch = "riscv"; os = "u-boot"; compression = "none"; load = <0x200000>; };
fdt { description = "fixture"; data = /incbin/("board.dtb"); type = "flat_dt";
arch = "riscv"; compression = "none"; }; };
configurations { default = "conf"; conf { firmware = "uefi"; fdt = "fdt"; }; }; };\n''')
        self.rebuild()

    def tearDown(self):
        self.temporary.cleanup()

    def rebuild(self):
        plain = section(0x17, fv(self.files))
        guided = (uuid.UUID(check.LZMA_GUID).bytes_le + struct.pack('<HH', 24, 1) +
                  lzma.compress(plain, format=lzma.FORMAT_ALONE))
        self.fd.write_bytes(fv([ffs('91da8a5d-2469-49c0-8e37-ca55b92f03e6', section(2, guided), 0x0b)]))
        subprocess.run(['mkimage', '-f', 'image.its', 'edk2.itb'], cwd=self.root,
                       check=True, capture_output=True)

    def verify(self, package_version='0.0.12+spacemitk1'):
        return check.verify(self.fit, self.fd, self.xref, self.cert, self.build, package_version,
                            12, self.root, check.POLICY, check.POLICY_HEADER)

    def test_three_modules_real_container_tools_and_portable_paths(self):
        report = self.verify()
        self.assertEqual({r['component_id'] for r in report['linked_fmp_resources']}, {1, 2, 3})
        self.assertEqual(report['firmware_inputs']['fit']['file'], 'edk2.itb')
        self.assertEqual(report['edk2_numeric_version'], 12)
        self.assertEqual(len(report['linked_support_modules']), 2)
        self.assertFalse(report['hardware_tested']); self.assertFalse(report['production_release_trust'])
        self.assertNotIn('four_fmp_drivers', report)

    def test_missing_module_and_missing_support_are_rejected(self):
        for index in (0, 3, 4):
            original = self.files; self.files = original[:index] + original[index + 1:]
            self.rebuild()
            with self.assertRaises(ValueError): self.verify()
            self.files = original

    def test_old_bootinfo_and_fourth_instance_are_rejected(self):
        guid = '6a5a2c92-f158-54cc-8d31-f2d4b3b3fd64'
        self.files.append(ffs(guid, section(0x10, image(self.xdr)))); self.rebuild()
        with self.assertRaises(ValueError): self.verify()

    def test_unlinked_base_inf_metadata_is_not_a_firmware_resource(self):
        guid = '78ef0a56-1cf0-4535-b5da-f6fd2f405a11'
        self.xref.write_text(self.xref.read_text() + guid + ' FmpDxe\n')
        report = self.verify()
        self.assertEqual(len(report['linked_fmp_resources']), 3)
        self.assertEqual(report['unlinked_fmp_metadata'][0]['module_file_guid'], guid)

    def test_fourth_actually_linked_fmp_is_rejected(self):
        guid = '78ef0a56-1cf0-4535-b5da-f6fd2f405a11'
        self.xref.write_text(self.xref.read_text() + guid + ' FmpDxe\n')
        self.files.append(ffs(guid, section(0x10, image(self.xdr)))); self.rebuild()
        with self.assertRaises(ValueError): self.verify()

    def test_wrong_trust_bytes_and_mixed_private_pem_are_rejected(self):
        pem = self.cert.read_text(); der = ssl.PEM_cert_to_DER_cert(pem)
        self.cert.write_text(ssl.DER_cert_to_PEM_cert(der[:-1] + bytes([der[-1] ^ 1])))
        with self.assertRaises(ValueError): self.verify()
        self.cert.write_text(pem + invalid_section('PRIVATE KEY', 'not-a-key'))
        with self.assertRaises(ValueError): self.verify()

    def test_fit_raw_mismatch_is_rejected(self):
        self.fd.write_bytes(self.fd.read_bytes() + b'changed')
        with self.assertRaises(ValueError): self.verify()

    def test_numeric_component_and_dynamic_version_guards(self):
        for component, old, new in (('edk2', 'Version 12U', 'Version 13U'), ('spl', 'Version 0U', 'Version 1U'),
                                   ('opensbi', 'Version 1U', 'Version 0U'), ('spl', 'Component 1U', 'Component 2U')):
            path = self.build / component / 'DEBUG/AutoGen.h'; original = path.read_text()
            path.write_text(original.replace(old, new))
            with self.assertRaises(ValueError): self.verify()
            path.write_text(original)

    def test_stale_source_lock_is_rejected(self):
        path = self.root / 'debian/vendor/k1-source-lock.json'; path.write_text(path.read_text() + '\n')
        with self.assertRaises(ValueError): self.verify()

    def test_truncated_fv_or_non_riscv_image_is_rejected(self):
        with self.assertRaises(ValueError): check.firmware_volume(self.fd.read_bytes()[:80])
        data = bytearray(image()); struct.pack_into('<H', data, 132, 0x8664)
        with self.assertRaises(ValueError): check.image_format(bytes(data))

    def test_package_numeric_version_mismatch_is_rejected(self):
        with self.assertRaises(ValueError): self.verify('0.0.13+spacemitk1')

    def test_actual_capsule_library_list_rejects_null_or_missing_fmp(self):
        path = self.runtime / 'OUTPUT/static_library_files.lst'; good = path.read_text()
        for bad in ('DxeCapsuleLibNull.lib\n', good + 'DxeCapsuleLibNull.lib\n'):
            path.write_text(bad)
            with self.assertRaises(ValueError): self.verify()

    def test_library_consumed_pcd_definitions_in_actual_autogen_c_form(self):
        for component in check.RESOURCES:
            source = self.build / component / 'DEBUG/AutoGen.c'; header = source.with_name('AutoGen.h')
            source.write_text(source.read_text() + header.read_text()); header.write_text('/* no module-owned PCDs */\n')
        self.assertEqual(self.verify()['edk2_numeric_version'], 12)

    def test_export_retains_source_lock_and_portable_proofs(self):
        report = self.root / 'debian/.firmware/k1-build-verification.json'
        result = self.verify()
        object_file = self.root / 'Build/synthetic-progress.obj'
        object_file.write_bytes(b'synthetic object retention fixture, not compiled firmware')
        for item in result['linked_fmp_resources']:
            item['progress_link_evidence']['libraries'] = [{'compiled_object': check.file_proof(object_file, self.root)}]
        report.write_text(json.dumps(result))
        destination = self.root / 'retained'
        subprocess.run([sys.executable, str(HERE / 'export-build-evidence.py'), '--root', str(self.root),
                        '--report', str(report), '--destination', str(destination)], check=True)
        for relative in ('debian/vendor/k1-source-lock.json', 'Guid.xref',
                         'Build/edk2/OUTPUT/FmpDxe.efi', 'Build/synthetic-progress.obj',
                         'debian/.firmware/k1-build-verification.json'):
            self.assertEqual((destination / relative).read_bytes(), (self.root / relative).read_bytes())

    def test_compiled_module_must_match_delivered_fmp_bytes(self):
        (self.build / 'spl/OUTPUT/FmpDxe.efi').write_bytes(image(b'different compiled module'))
        with self.assertRaisesRegex(ValueError, 'compiled binary: spl'):
            self.verify()

    def test_missing_progress_link_evidence_rejects_otherwise_valid_firmware(self):
        self.progress.side_effect = ValueError('linked ELF lacks progress implementation')
        with self.assertRaisesRegex(ValueError, 'lacks progress implementation'):
            self.verify()

    def test_public_trust_preparation_encodes_exact_xdr(self):
        output = self.root / 'trust.inc'
        subprocess.run([sys.executable, str(HERE / 'prepare-trust.py'), str(self.cert), str(output)], check=True)
        encoded = bytes(int(value, 16) for value in output.read_text().split('{', 1)[1].split('}', 1)[0].split(','))
        self.assertEqual(encoded, self.xdr)
        self.cert.write_text(self.cert.read_text() + invalid_section('PRIVATE KEY', 'invalid'))
        result = subprocess.run([sys.executable, str(HERE / 'prepare-trust.py'), str(self.cert), str(output)], capture_output=True)
        self.assertNotEqual(result.returncode, 0)


if __name__ == '__main__':
    unittest.main()
