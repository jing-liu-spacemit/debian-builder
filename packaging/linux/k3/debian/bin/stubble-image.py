#!/usr/bin/python3
"""Seal a Debian kernel package before checksums, using its own DTBs.

The installed image keeps the normal vmlinux name so standard kernel hooks and
GRUB need no knowledge of stubble. The build input is vendored with the source
package; neither the build host's stubble nor the target's packages select it.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile

BOARDS = {
    'k1': ('k1-x_MUSE-Pi-Pro',),
    'k3-uefi': ('k3-pico-itx', 'k3_BS01DCMA', 'k3_com260_ifx'),
}


def digest(body):
    return hashlib.sha256(body).hexdigest()


def sections(image):
    body = Path(image).read_bytes()
    if len(body) < 64 or body[:2] != b'MZ':
        raise ValueError('kernel is not an EFI PE image')
    pe = struct.unpack_from('<I', body, 60)[0]
    if pe > len(body) - 24 or body[pe:pe + 4] != b'PE\0\0':
        raise ValueError('invalid PE header')
    machine, count = struct.unpack_from('<HH', body, pe + 4)
    optional = struct.unpack_from('<H', body, pe + 20)[0]
    start = pe + 24 + optional
    if (machine != 0x5064 or not 1 <= count <= 96 or optional < 112
            or start + count * 40 > len(body)
            or struct.unpack_from('<H', body, pe + 24)[0] != 0x20b
            or struct.unpack_from('<H', body, pe + 24 + 68)[0] != 10):
        raise ValueError('expected a RISC-V 64-bit EFI application')
    result = {}
    for index in range(count):
        offset = start + index * 40
        name = body[offset:offset + 8].rstrip(b'\0').decode('ascii')
        virtual, _, size, pointer = struct.unpack_from('<IIII', body, offset + 8)
        if not virtual or not size:
            continue  # .bss has no payload in the file
        if (pointer < start + count * 40 or pointer + size > len(body)
                or (virtual > size and name in {'.linux', '.dtb', '.dtbauto', '.uname', '.initrd'})):
            raise ValueError('invalid PE section bounds: ' + name)
        if name in result and name != '.dtbauto':
            raise ValueError('duplicate PE section: ' + name)
        result.setdefault(name, []).append(body[pointer:pointer + min(virtual, size)])
    return result


def check(image, release, trees, kernel=None):
    values = sections(image)
    if len(values.get('.linux', [])) != 1 or not values['.linux'][0]:
        raise ValueError('missing embedded kernel')
    if '.initrd' in values:
        raise ValueError('initrd must remain external')
    if (len(values.get('.uname', [])) != 1
            or values['.uname'][0].rstrip(b'\0') != release.encode()):
        raise ValueError('embedded kernel release mismatch')
    if kernel is not None and values['.linux'][0] != kernel:
        raise ValueError('embedded kernel bytes differ from the package input')
    flavour = 'k1' if release.endswith('-k1') else 'k3-uefi'
    tree_section, forbidden = ('.dtb', '.dtbauto') if flavour == 'k1' else ('.dtbauto', '.dtb')
    if forbidden in values or values.get(tree_section, []) != [p.read_bytes() for p in trees]:
        raise ValueError('embedded device trees differ from this release')
    return values


def tree_record(trees, release):
    # Debian may relocate lib/modules to usr/lib/modules after this hook. The
    # public same-release DTB path remains stable across that package step.
    return [{'file': 'usr/lib/linux-image-' + release + '/spacemit/' + tree.name,
             'sha256': digest(tree.read_bytes())} for tree in trees]


def verify(package_root, release):
    root = Path(package_root)
    flavour = 'k1' if release.endswith('-k1') else 'k3-uefi'
    image = root / 'boot' / ('vmlinux-' + release)
    trees = find_trees(root, release, flavour)
    values = check(image, release, trees)
    record = json.loads((root / ('usr/lib/linux-image-' + release) / 'stubble.json').read_text())
    if (record['kernel_release'] != release or record['initrd'] != 'external'
            or record['raw_kernel_sha256'] != digest(values['.linux'][0])
            or record['image_sha256'] != digest(image.read_bytes())
            or record['device_trees'] != tree_record(trees, release)):
        raise ValueError('sealed image does not match its build record')
    return record


def find_trees(package_root, release, flavour):
    root = Path(package_root)
    directories = [root / ('usr/lib/linux-image-' + release),
                   root / 'lib/modules' / release / 'dtb',
                   root / 'usr/lib/modules' / release / 'dtb']
    present = {p.resolve() for p in directories if (p / 'spacemit').is_dir()}
    if len(present) != 1:
        raise ValueError('expected one same-release device-tree directory')
    directory = present.pop()
    if not directory.is_relative_to(root.resolve()):
        raise ValueError('device-tree directory escapes the package')
    trees = [directory / 'spacemit' / (board + '.dtb') for board in BOARDS[flavour]]
    for tree in trees:
        if tree.is_symlink() or not tree.is_file() or tree.read_bytes()[:4] != b'\xd0\x0d\xfe\xed':
            raise ValueError('missing or invalid device tree: ' + str(tree))
    return trees


def seal(package_root, release, source, work, compiler):
    if not re.fullmatch(r'[0-9][A-Za-z0-9.+_-]*-(?:k1|k3-uefi)', release):
        raise ValueError('unsupported kernel release')
    flavour = 'k1' if release.endswith('-k1') else 'k3-uefi'
    root, source, work = Path(package_root).resolve(), Path(source).resolve(), Path(work).resolve()
    image = root / 'boot' / ('vmlinux-' + release)
    if image.is_symlink() or not image.is_file():
        raise ValueError('missing regular package kernel image')
    trees = find_trees(root, release, flavour)
    raw_kernel = image.read_bytes()
    existing = sections(image)
    if '.linux' in existing:
        raise ValueError('refusing to wrap an already sealed kernel')
    source_record = json.loads((source / 'SOURCE.json').read_text())
    for name, expected in source_record['sha256'].items():
        if digest((source / name).read_bytes()) != expected:
            raise ValueError('vendored stubble source changed: ' + name)
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='stubble-', dir=work) as temporary:
        temporary = Path(temporary)
        build = temporary / 'source'
        shutil.copytree(source, build)
        subprocess.run(['make', '-C', str(build), 'ARCH=riscv64', 'CC=' + compiler,
                        'stubble.efi'], check=True)
        os_release = temporary / 'os-release'
        os_release.write_bytes(b'ID=debian\nVERSION_ID="13"\n')
        # Use the package directory for atomic publication; failed generation or
        # verification cannot leave a partial kernel under the final boot name.
        fd, candidate_name = tempfile.mkstemp(prefix='.vmlinux-stubble-', dir=image.parent)
        os.close(fd)
        candidate = Path(candidate_name)
        try:
            command = ['/usr/bin/python3', str(build / 'stubblify'), 'build',
                       '--config=/dev/null', '--linux=' + str(image), '--uname=' + release,
                       '--stub=' + str(build / 'stubble.efi'), '--hwids=',
                       '--machdb=' + str(build / 'machdb.txt'), '--efi-arch=riscv64',
                       '--os-release=@' + str(os_release), '--output=' + str(candidate)]
            option = '--devicetree=' if flavour == 'k1' else '--devicetree-auto='
            command.extend(option + str(tree) for tree in trees)
            subprocess.run(command, check=True)
            check(candidate, release, trees, raw_kernel)
            candidate.chmod(0o644)
            os.replace(candidate, image)
        finally:
            candidate.unlink(missing_ok=True)
    record = {'kernel_release': release, 'stubble_commit': source_record['commit'],
              'raw_kernel_sha256': digest(raw_kernel), 'image_sha256': digest(image.read_bytes()),
              'device_trees': tree_record(trees, release), 'initrd': 'external'}
    # K3 creates usr/lib/linux-image-<release> as a dh_link alias later. Store
    # files beside the actual DTBs instead of preempting that alias with a new
    # directory. dh_movetousr then moves the whole group without breaking it.
    destination = trees[0].parent.parent / 'stubble.json'
    destination.write_text(json.dumps(record, indent=2) + '\n')
    shutil.copyfile(source / 'COPYRIGHT', destination.parent / 'stubble-copyright')
    for name in ('migrate-stubble-grub.py', 'grub_kernel_arguments.py'):
        shutil.copyfile(Path(__file__).with_name(name), destination.parent / name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['seal', 'verify'])
    parser.add_argument('--package-root', type=Path, required=True)
    parser.add_argument('--release', required=True)
    parser.add_argument('--source', type=Path)
    parser.add_argument('--work', type=Path)
    parser.add_argument('--compiler', default='gcc')
    args = parser.parse_args()
    if args.action == 'seal':
        if args.source is None or args.work is None:
            parser.error('seal requires --source and --work')
        seal(args.package_root, args.release, args.source, args.work, args.compiler)
    else:
        verify(args.package_root, args.release)


if __name__ == '__main__':
    main()
