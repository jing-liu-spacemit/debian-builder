"""Small, non-executable boot image for offline builder tests."""
import struct


def boot_payload(release_name, trees, *, uname=None):
    # Minimal non-executable image for the packaging parser. Include a loose
    # device tree that must never be listed as part of the boot image.
    sections = [(b".linux", b"test"), (b".uname", (uname or release_name).encode() + b"\0")]
    sections.extend(trees)
    table = 64 + 24 + 112
    image = bytearray(table + 40 * len(sections))
    image[:2] = b"MZ"
    struct.pack_into("<I4sHH", image, 60, 64, b"PE\0\0", 0x5064, len(sections))
    struct.pack_into("<H", image, 64 + 20, 112)
    struct.pack_into("<H", image, 64 + 24, 0x20b)
    struct.pack_into("<H", image, 64 + 24 + 68, 10)
    for i, (name, blob) in enumerate(sections):
        struct.pack_into("<8sIIII", image, table + i * 40, name, len(blob), 0, len(blob), len(image))
        image.extend(blob)
    return {f"boot/vmlinux-{release_name}": image, "usr/lib/extra.dtb": b"unused"}
