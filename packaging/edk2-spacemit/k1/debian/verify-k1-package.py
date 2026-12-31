#!/usr/bin/env python3
"""Check the original K1 binary package without installing or flashing it."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile

PREFIX = 'usr/lib/uefi/spacemit/k1/'


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def verify(package):
    identity = run('dpkg-deb', '--show', '--showformat=${Package}\t${Version}\t${Architecture}', str(package)).split('\t')
    if len(identity) != 3 or identity[0] != 'edk2-spacemit-k1' or identity[2] != 'riscv64':
        raise ValueError('not an original K1 firmware binary package')
    controls = subprocess.check_output(['dpkg-deb', '--ctrl-tarfile', str(package)])
    with tarfile.open(fileobj=io.BytesIO(controls)) as archive:
        if any(Path(member.name).name in {'preinst', 'postinst', 'prerm', 'postrm', 'triggers'} for member in archive):
            raise ValueError('K1 firmware package has installation actions')
    payload = subprocess.check_output(['dpkg-deb', '--fsys-tarfile', str(package)])
    files = {}
    with tarfile.open(fileobj=io.BytesIO(payload)) as archive:
        for member in archive:
            name = member.name.removeprefix('./')
            if member.isdir():
                continue
            if not member.isfile() or not (name.startswith(PREFIX) or name.startswith('usr/share/doc/edk2-spacemit-k1/')):
                raise ValueError('unexpected K1 package payload: ' + name)
            if name.startswith(PREFIX):
                if name in files:
                    raise ValueError('duplicate K1 package payload')
                files[name] = archive.extractfile(member).read()
    if set(files) != {PREFIX + 'MUSE-Pi-Pro.itb', PREFIX + 'MUSE-PI-PRO.fd'}:
        raise ValueError('K1 FIT/raw firmware package paths differ')
    with tempfile.TemporaryDirectory(prefix='k1-package-check-') as directory:
        root = Path(directory)
        fit = root / 'MUSE-Pi-Pro.itb'
        fit.write_bytes(files[PREFIX + fit.name])
        nodes = run('fdtget', '-l', str(fit), '/images').splitlines()
        firmware_matches = 0
        compatibles = []
        for index, node in enumerate(nodes):
            image = root / ('image-' + str(index))
            subprocess.run(['dumpimage', '-T', 'flat_dt', '-p', str(index), '-o', str(image), str(fit)],
                           stdout=subprocess.DEVNULL, check=True)
            if image.read_bytes() == files[PREFIX + 'MUSE-PI-PRO.fd']:
                firmware_matches += 1
            if image.read_bytes()[:4] == b'\xd0\x0d\xfe\xed':
                result = subprocess.run(['fdtget', str(image), '/', 'compatible'], capture_output=True, text=True)
                if result.returncode == 0:
                    compatibles.extend(result.stdout.split())
        if firmware_matches != 1 or 'spacemit,k1' not in compatibles or any('k3' in value for value in compatibles):
            raise ValueError('FIT firmware or K1 device-tree identity differs')
    return {'scope': 'k1_original_binary_package_check', 'package': identity[0], 'version': identity[1],
            'architecture': identity[2], 'archive_sha256': hashlib.sha256(package.read_bytes()).hexdigest(),
            'files': {name: {'bytes': len(body), 'sha256': hashlib.sha256(body).hexdigest()} for name, body in files.items()},
            'fit_matches_raw_firmware': True, 'dt_compatible': compatibles,
            'installation_actions': False, 'hardware_tested': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.package), sort_keys=True))
