"""Keep declared board arguments in stock GRUB's normal and recovery entries.

Only Plymouth's display policy is normal-only.  Existing user arguments are
retained; conflicting values must be resolved before replacing a working menu.
This helper runs during image preparation or migration, never during boot.
"""
from pathlib import Path
import shlex
import subprocess
import tempfile

CONFIG_NAME = 'zzzzzzzz-debian-kernel-arguments.cfg'
MARKER = '# Preserve board boot arguments when stock GRUB discovers new kernels.\n'
BOUND_PATH_KEYS = {'dtb', 'dtbdir', 'devicetree', 'fdt', 'initrd'}
# These flags turn a verified image into an interactive diagnostic environment.
# loglevel, earlycon and console are deliberately retained: they were declared
# by the image profile and can also be needed to diagnose recovery boots.
TRANSIENT_KEYS = {'break', 'rd.break', 'systemd.debug_shell', 'rd.systemd.debug_shell',
                  'single', 'emergency', 'rescue'}
TRANSIENT_INIT = {'init=/bin/sh', 'init=/bin/bash', 'rdinit=/bin/sh', 'rdinit=/bin/bash'}
TRANSIENT_VALUES = TRANSIENT_INIT | {
    'systemd.mask=serial-getty@ttyS0.service', 'rd.systemd.mask=serial-getty@ttyS0.service',
    'systemd.mask=serial-getty@hvc0.service', 'rd.systemd.mask=serial-getty@hvc0.service',
    'systemd.unit=emergency.target', 'systemd.unit=rescue.target',
    'rd.systemd.unit=emergency.target', 'rd.systemd.unit=rescue.target',
    'systemd.wants=debug-shell.service', 'rd.systemd.wants=debug-shell.service'}
PRESENTATION = {'splash', 'plymouth.prefer-fbcon', 'plymouth.ignore-serial-consoles'}


def presentation(value):
    return value in PRESENTATION


def declared_arguments(values, *, legacy=False):
    result = []
    for value in values:
        key = value.split('=', 1)[0]
        if value in {'ro', 'rw'} or key in {'root', 'BOOT_IMAGE'}:
            if legacy:
                continue
            raise ValueError('generator_owned_kernel_argument')
        if key in BOUND_PATH_KEYS:
            raise ValueError('release_bound_kernel_argument_requires_separate_migration')
        if legacy and (key in TRANSIENT_KEYS or value in TRANSIENT_VALUES):
            continue
        if not value or any(c in value for c in '\n\r\x00'):
            raise ValueError('invalid_kernel_argument')
        if value not in result:
            result.append(value)
    return result


def merge_arguments(linux, default, expected):
    common, normal = shlex.split(linux), shlex.split(default)
    expected = declared_arguments(expected)
    all_values = common + normal + expected
    seen = {}
    for value in all_values:
        if not value or any(c in value for c in '\n\r\x00'):
            raise ValueError('invalid_kernel_argument')
        key = value.split('=', 1)[0]
        if key in {'root', 'BOOT_IMAGE'} or value in {'ro', 'rw'}:
            raise ValueError('generator_owned_kernel_argument_in_defaults')
        if key in BOUND_PATH_KEYS:
            raise ValueError('release_bound_kernel_argument_requires_separate_migration')
        # Several console= devices are legal and preserve serial plus display.
        if key != 'console' and key in seen and seen[key] != value:
            raise ValueError('conflicting_kernel_argument: ' + key)
        seen[key] = value
    common_expected = [v for v in expected if not presentation(v)]
    common = [v for v in common if not presentation(v)] + common_expected
    normal = [v for v in normal if v not in common_expected]
    normal += [v for v in all_values if presentation(v)]
    common = list(dict.fromkeys(common))
    normal = [v for v in dict.fromkeys(normal) if v not in common]
    return common, normal


def configuration_paths(root):
    root = Path(root)
    paths = [p for p in [root / 'etc/default/grub',
                        *sorted((root / 'etc/default/grub.d').glob('*.cfg'))] if p.is_file()]
    if any(not path.resolve().is_relative_to(root.resolve()) for path in paths):
        raise ValueError('escaping_grub_configuration')
    return paths


def effective_configuration(root, *, overrides=None):
    paths = configuration_paths(root)
    # GRUB sources these trusted, administrator-owned shell files in this order.
    # Use the same operation instead of interpreting assignment text ourselves.
    names = ('GRUB_CMDLINE_LINUX', 'GRUB_CMDLINE_LINUX_DEFAULT', 'GRUB_USE_STUBBLE', 'GRUB_DEFAULT')
    script = ('set -e\nunset ' + ' '.join(names) + '\n'
              'for cfg do . "$cfg"; done\n'
              + 'printf "\\0' + '%s\\0' * len(names) + '" '
              + ' '.join('"${' + name + '-}"' for name in names) + '\n')
    # Prospective migration files can be evaluated in their final lexical order
    # without changing the working system first. Other shell config is sourced
    # from its original path; only the proposed contents use temporary files.
    overrides = overrides or {}
    with tempfile.TemporaryDirectory(prefix='grub-defaults-') as temporary:
        selected = []
        for index, path in enumerate(sorted(set(paths) | set(overrides),
                key=lambda p: (p != Path(root) / 'etc/default/grub', p.name))):
            if path in overrides:
                replacement = Path(temporary) / str(index)
                replacement.write_text(overrides[path])
                selected.append(replacement)
            else:
                selected.append(path)
        process = subprocess.run(['/bin/sh', '-c', script, 'grub-defaults', *map(str, selected)],
                                 capture_output=True, timeout=20)
    if process.returncode != 0:
        raise ValueError('cannot_evaluate_grub_defaults')
    # Diagnostics from sourced configuration are not part of either variable.
    values = process.stdout.decode().rsplit('\x00', len(names) + 1)
    if len(values) != len(names) + 2 or values[-1]:
        raise ValueError('unexpected_grub_defaults_output')
    return dict(zip(names, values[1:-1]))


def effective_arguments(root):
    values = effective_configuration(root)
    return [values['GRUB_CMDLINE_LINUX'], values['GRUB_CMDLINE_LINUX_DEFAULT']]


def prepare_configuration(root, expected):
    """Validate all existing settings before either caller changes boot files."""
    path = Path(root) / 'etc/default/grub.d' / CONFIG_NAME
    if not path.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError('escaping_grub_configuration')
    if path.exists() and not path.read_text().startswith(MARKER):
        raise ValueError('unknown_existing_kernel_arguments_configuration')
    linux, default = effective_arguments(root)
    common, normal = merge_arguments(linux, default, expected)
    content = (MARKER
               + '# This final configuration retains the administrator values read during installation.\n'
               + '# Edit these assignments for subsequent custom kernel arguments.\n'
               + 'GRUB_CMDLINE_LINUX=' + shlex.quote(shlex.join(common)) + '\n'
               + 'GRUB_CMDLINE_LINUX_DEFAULT=' + shlex.quote(shlex.join(normal)) + '\n')
    prospective = effective_configuration(root, overrides={path: content})
    if (shlex.split(prospective['GRUB_CMDLINE_LINUX']) != common
            or shlex.split(prospective['GRUB_CMDLINE_LINUX_DEFAULT']) != normal):
        raise ValueError('later_grub_argument_override')
    return path, content, common, normal
