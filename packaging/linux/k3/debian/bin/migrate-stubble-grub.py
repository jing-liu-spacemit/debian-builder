#!/usr/bin/python3
"""Retain the old image's recovery entry without pinning the new default.

Only the known image-builder script is translated. Unknown user menu generators
are left alone and reported, rather than executed while installing a kernel.
The shared policy carries literal board arguments into both standard entry
types. Generator-owned root/BOOT_IMAGE/ro/rw and the helper's explicitly listed
interactive debug flags are not promoted; release-bound external DTBs require
separate review. Original administrator configuration files remain unchanged.
"""
import argparse
import ast
import hashlib
import importlib.util
from pathlib import Path
import re
import shlex

_spec = importlib.util.spec_from_file_location('grub_kernel_arguments',
        Path(__file__).with_name('grub_kernel_arguments.py'))
arguments = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(arguments)
LEGACY_BOARD_KEYS = {'console', 'earlycon', 'loglevel', 'swiotlb', 'clk_ignore_unused', 'acpi'}


def recovery_entry(fragment):
    """Keep only the generated entry, never the literal's outer default logic.

    Both old generators used a simple search/linux/initrd entry, but their
    top-level default assignment changed from one line to an if/fi block.
    Copying anything outside the entry would retain that version-pinning policy.
    """
    lines = fragment.splitlines()
    starts = [i for i, line in enumerate(lines) if re.fullmatch(r'\s*menuentry\s+.+\{\s*', line)]
    if len(starts) != 1:
        raise ValueError('legacy literal has no unique generated menuentry')
    start = starts[0]
    end = next((i for i in range(start + 1, len(lines)) if lines[i].strip() == '}'), None)
    if end is None:
        raise ValueError('legacy menuentry is incomplete')
    commands = []
    for line in lines[start + 1:end]:
        if not line.strip():
            continue
        command = re.fullmatch(r'\s+(search|linux|initrd)\s+\S.*', line)
        if command is None:
            raise ValueError('unknown command inside the legacy generated menuentry')
        commands.append(command.group(1))
    if sorted(commands) != ['initrd', 'linux', 'search']:
        raise ValueError('legacy menuentry has no unique kernel/initrd pair')
    return '\n'.join(lines[start:end + 1]) + '\n'


def standard_legacy_entries(menu):
    """Preserve old standard stubble entries before disabling its GRUB extension.

    This older upgrade route had no pinned script. Provide named previous
    stubble images whose initrd pair and boot UUID can be identified. Standard
    GRUB can still list old raw vmlinux files; their bootability is not claimed.
    """
    lines = menu.splitlines()
    entries = {}
    for index, line in enumerate(lines):
        if not re.fullmatch(r'\s*menuentry\s+.+\{\s*', line):
            continue
        end = next((i for i in range(index + 1, len(lines)) if lines[i].strip() == '}'), None)
        if end is None:
            raise ValueError('incomplete_standard_legacy_menu')
        commands = [shlex.split(value) for value in lines[index + 1:end]
                    if value.lstrip().startswith(('linux\t', 'linux ', 'initrd\t', 'initrd ', 'search '))]
        linux = [value for value in commands if value[0] == 'linux' and '/stubble.efi-' in value[1]]
        if not linux:
            continue
        if len(linux) != 1:
            raise ValueError('ambiguous_standard_legacy_kernel')
        if any(re.match(r'\s*(?:devicetree|fdt)\b', value) for value in lines[index + 1:end]):
            raise ValueError('release_bound_kernel_argument_requires_separate_migration')
        kernel = linux[0]
        matched = re.fullmatch(r'(/boot)?/stubble\.efi-([A-Za-z0-9_.+~-]+)', kernel[1])
        initrd = [value for value in commands if value[0] == 'initrd']
        if not matched or len(initrd) != 1 or initrd[0][1:] != [
                (matched[1] or '') + '/initrd.img-' + matched[2]]:
            raise ValueError('ambiguous_standard_legacy_initrd')
        uuids = {value[-1] for value in commands if value[0] == 'search'
                 and '--fs-uuid' in value and '--set=root' in value}
        if len(uuids) != 1 or not re.fullmatch(
                r'[A-Fa-f0-9]{8}(?:-[A-Fa-f0-9]{4}){3}-[A-Fa-f0-9]{12}', next(iter(uuids))):
            raise ValueError('ambiguous_standard_legacy_boot_uuid')
        # A normal entry has the full board parameters. Do not retain a broken
        # historical recovery entry that lacked them merely because it exists.
        if 'single' in kernel[2:]:
            continue
        imported = arguments.declared_arguments(kernel[2:], legacy=True)
        roots = [v for v in kernel[2:] if v.startswith('root=')]
        if len(roots) != 1:
            raise ValueError('ambiguous_standard_legacy_root')
        command = ['linux', kernel[1], roots[0], 'ro', *imported]
        fragment = '\n'.join([
            "menuentry 'Debian " + matched[2] + " - previous stubble image' {",
            '  search --no-floppy --fs-uuid --set=root ' + next(iter(uuids)),
            '  ' + shlex.join(command), '  ' + shlex.join(initrd[0]), '}', ''])
        if matched[2] in entries and entries[matched[2]] != fragment:
            raise ValueError('conflicting_standard_legacy_entries')
        entries[matched[2]] = fragment
    if not entries:
        raise ValueError('no_verified_standard_legacy_pair')
    return ''.join(entries.values())


def migrate(root):
    root = Path(root)
    pinned = root / 'etc/grub.d/09_stubble_pinned'
    writes = []
    settings = arguments.effective_configuration(root)
    retired = settings['GRUB_USE_STUBBLE'] == 'true'
    if pinned.exists():
        text = pinned.read_text()
        marker = '# Keep the image-verified kernel, not an untested later kernel.'
        if marker not in text:
            raise ValueError('unknown 09_stubble_pinned; preserve it and review the boot menu')
        parsed = ast.parse(text)
        prints = [node for node in parsed.body if isinstance(node, ast.Expr)
                  and isinstance(node.value, ast.Call)
                  and isinstance(node.value.func, ast.Name) and node.value.func.id == 'print'
                  and len(node.value.args) == 1 and isinstance(node.value.args[0], ast.Constant)
                  and isinstance(node.value.args[0].value, str)]
        fragments = [node.value.args[0].value for node in prints
                     if '\nmenuentry ' in node.value.args[0].value]
        if len(fragments) != 1:
            raise ValueError('known pinned script has no unique literal recovery menu')
        menu = recovery_entry(fragments[0])
        linux = next(line for line in menu.splitlines() if line.lstrip().startswith('linux '))
        declared = arguments.declared_arguments(shlex.split(linux)[2:], legacy=True)
        config, content, _, _ = arguments.prepare_configuration(root, declared)
        writes.append((config, content.encode(), 0o644))
        # The original UUID and stubble/initrd names keep the previously verified
        # pair available. A normal 10_linux menu will own selection of new images.
        archive = root / 'var/lib/linux-stubble-migration'
        backup = archive / ('09_stubble_pinned.' + hashlib.sha256(pinned.read_bytes()).hexdigest())
        if backup.exists() and backup.read_bytes() != pinned.read_bytes():
            raise ValueError('legacy menu backup collision')
        writes.append((backup, pinned.read_bytes(), 0o600))
        recovery = root / 'etc/grub.d/41_stubble_legacy'
        replacement = '#!/bin/sh\nexec tail -n +3 "$0"\n' + menu
        if recovery.exists() and recovery.read_text() != replacement:
            raise ValueError('existing legacy recovery menu differs; preserve both')
        writes.append((recovery, replacement.encode(), 0o755))
    elif retired:
        # k3-upgrade.py originally placed these board parameters in DEFAULT.
        # Promote only that known schema; other user normal-only choices keep
        # their original scope, including any administrator diagnostic flags.
        declared = [value for value in shlex.split(settings['GRUB_CMDLINE_LINUX_DEFAULT'])
                    if value.split('=', 1)[0] in LEGACY_BOARD_KEYS]
        if declared:
            config, content, _, _ = arguments.prepare_configuration(root, declared)
            writes.append((config, content.encode(), 0o644))
        menu = root / 'boot/grub/grub.cfg'
        recovery = root / 'etc/grub.d/41_stubble_legacy'
        if menu.is_file():
            preserved = standard_legacy_entries(menu.read_text())
            replacement = '#!/bin/sh\nexec tail -n +3 "$0"\n' + preserved
            if recovery.exists() and recovery.read_text() != replacement:
                raise ValueError('existing legacy recovery menu differs; preserve both')
            writes.append((recovery, replacement.encode(), 0o755))
    defaults = root / 'etc/default/grub.d'
    # This setting affects only our retired GRUB patch. An unmodified GRUB ignores
    # it. Avoid rewriting the old file, which can also contain user kernel args.
    values = []
    if retired:
        values.append('GRUB_USE_STUBBLE=false')
    if settings['GRUB_DEFAULT'].startswith('stubble-'):
        values.append('GRUB_DEFAULT=0')
    if values:
        override = defaults / 'zzzzzz-stubble-in-kernel.cfg'
        expected = '# The kernel package now owns its sealed vmlinux image.\n' + '\n'.join(values) + '\n'
        if override.exists() and override.read_text() != expected:
            raise ValueError('existing stubble migration override differs')
        writes.append((override, expected.encode(), 0o644))
        prospective = arguments.effective_configuration(root, overrides={
            path: content.decode() for path, content, _ in writes if path.parent == defaults})
        for value in values:
            key, expected_value = value.split('=', 1)
            if prospective[key] != expected_value:
                raise ValueError('later_grub_migration_override: ' + key)
    # A conflict must leave the previously verified menu and all defaults intact.
    # In particular, validate user settings before retiring the version pin.
    for path, content, mode in writes:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name('.' + path.name + '.new')
        with temporary.open('xb') as output:
            output.write(content)
        temporary.chmod(mode)
        temporary.replace(path)
    if pinned.exists():
        pinned.unlink()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path('/'))
    migrate(parser.parse_args().root)
