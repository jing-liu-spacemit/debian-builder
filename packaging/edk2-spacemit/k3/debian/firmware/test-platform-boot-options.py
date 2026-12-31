#!/usr/bin/env python3
"""Run the real platform refresh against isolated firmware-service fixtures."""
import argparse
from pathlib import Path
import re
import subprocess
import tempfile


def extract_function(source: str, name: str) -> str:
    """Keep the producer's implementation, including its signature, verbatim."""
    match = re.search(r"(?m)^(?:STATIC\s*\n)?(?:VOID|BOOLEAN|INTN)\s*\n"
                      r"(?:EFIAPI\s*\n)?" + re.escape(name) + r"\s*\(", source)
    if not match:
        raise ValueError(f"Function not found: {name}")
    start = source.index("{", match.end())
    level = 0
    for end in range(start, len(source)):
        if source[end] == "{":
            level += 1
        elif source[end] == "}":
            level -= 1
            if not level:
                return source[match.start():end + 1] + "\n"
    raise ValueError(f"Unclosed function: {name}")


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--edk2", type=Path, required=True)
parser.add_argument("--platforms", type=Path, required=True)
parser.add_argument("--driver", type=Path, help="Override the refresh implementation for negative controls")
args = parser.parse_args()
edk2, platforms = args.edk2.resolve(), args.platforms.resolve()
driver_dir = platforms / "Silicon/Spacemit/Drivers/PlatformBootManagerDxe"
driver = args.driver or driver_dir / "PlatformBootManagerDxe.c"
core = edk2 / "MdeModulePkg/Library/UefiBootManagerLib"
target = subprocess.check_output(["cc", "-dumpmachine"], text=True).strip()
arch = {"x86_64": "X64", "riscv64": "RiscV64"}.get(target.split("-", 1)[0])
if arch is None:
    raise SystemExit(f"Unsupported host compiler target: {target}")
actual_functions = [extract_function(driver.read_text(), "RefreshNvBootOptions"),
                    extract_function((core / "BmBoot.c").read_text(), "BmIsAutoCreateBootOption"),
                    extract_function((core / "BmLoadOption.c").read_text(), "EfiBootManagerFindLoadOption")]
print(f"Platform boot-option host compiler={target}; refresh source={driver}", flush=True)
with tempfile.TemporaryDirectory(prefix="platform-boot-options-") as temporary:
    root = Path(temporary)
    (root / "actual-functions.inc").write_text("\n".join(actual_functions))
    command = ["cc", "-std=c11", "-fshort-wchar", "-fno-builtin",
               "-DMDEPKG_NDEBUG", "-DNO_MSABI_VA_FUNCS", "-Wall", "-Wextra",
               "-Werror", "-Wno-unused-parameter"]
    for include in [edk2 / "MdePkg/Include", edk2 / f"MdePkg/Include/{arch}",
                    edk2 / "MdeModulePkg/Include", platforms / "Silicon/Spacemit/Include",
                    driver_dir, root]:
        command += ["-I", str(include)]
    binary = root / "test-platform-boot-options"
    command += [str(Path(__file__).with_name("platform-boot-options-test.c")), "-o", str(binary)]
    subprocess.run(command, check=True)
    subprocess.run([str(binary)], check=True)
