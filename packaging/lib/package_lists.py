"""Read explicit package lists. Entries are data, never shell commands."""
from dataclasses import dataclass
from pathlib import Path
import re
import subprocess

from release import require


@dataclass(frozen=True)
class Package:
    name: str
    version: str
    source: str
    path: Path = None

    @property
    def request(self):
        return self.name + ("=" + self.version if self.version else "")


def local_package(path, source):
    require(path.is_file() and path.suffix == ".deb", f"{source}: Missing .deb file: {path}")
    # dpkg-deb reads metadata only. Don't run package scripts during the preview.
    result = subprocess.run(["dpkg-deb", "-f", str(path.absolute()), "Package", "Version", "Architecture"],
                            capture_output=True, text=True)
    fields = dict(line.split(": ", 1) for line in result.stdout.splitlines() if ": " in line)
    require(not result.returncode and all(fields.get(k) for k in ("Package", "Version", "Architecture")),
            f"{source}: Cannot read package metadata in {path}. Check with dpkg-deb -I.")
    arch = fields["Architecture"]
    require(arch in ("riscv64", "all"), f"{source}: {path} is {arch}. Use a riscv64 or all package.")
    return Package(fields["Package"], fields["Version"], source, path)


def read_list(path):
    require(path.is_file(), f"Missing package list: {path}")
    found = False
    with path.open("rb") as stream:
        for number, raw in enumerate(stream, 1):
            source = f"{path}:{number}"
            try:
                line = raw.decode("utf-8-sig" if number == 1 else "utf-8").strip()
            except UnicodeDecodeError as exc:
                raise ValueError(f"{source}: Save the package list as UTF-8.") from exc
            if not line or line.startswith("#"):
                continue
            found = True
            if line.endswith(".deb"):
                require("\0" not in line, f"{source}: Invalid file name.")
                yield local_package(path.parent / line, source)
                continue
            name, _, version = line.partition("=")
            # Don't pass apt options, patterns, removal requests or a release selector.
            require(re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", name) and not name.endswith("-")
                    and (not name.endswith("+") or name.endswith("++"))
                    and ("=" not in line or re.fullmatch(r"(?:[0-9]+:)?[0-9][a-zA-Z0-9.+:~-]*", version)),
                    f"{source}: Expected one .deb path, package name or name=version per line.")
            yield Package(name, version, source)
    require(found, f"{path}: Empty package list. Add an entry or omit this --package-list.")


def collect(debs, lists, *, demo=False, use_apt=False):
    """Report both occurrences of a collision before touching the host or the network."""
    packages, names, filenames = [], {}, {}
    if demo:
        names["acme-release"] = "--demo"
        filenames["acme-release_1.1_all.deb"] = "--demo"

    def add(pkg):
        require(not pkg.name.startswith(("linux-image-", "linux-base-")),
                f"{pkg.source}: Supply kernels via --kernel-dir with the matching BUILD-INPUTS.txt.")
        if pkg.name in names:
            raise ValueError(f"{pkg.source}: More than one {pkg.name} package. "
                             f"Already selected by {names[pkg.name]}. Choose a single version.")
        if pkg.path:
            if pkg.path.name in filenames:
                raise ValueError(f"{pkg.source}: File name {pkg.path.name} is also used by "
                                 f"{filenames[pkg.path.name]}. Give the files different names.")
            filenames[pkg.path.name] = pkg.source
        else:
            require(use_apt, f"{pkg.source}: {pkg.request} needs --use-apt to download from the image's "
                    "repositories. For offline builds, list a local .deb path instead.")
        names[pkg.name] = pkg.source
        packages.append(pkg)

    for path in debs:
        add(local_package(path, f"--deb {path}"))
    for path in lists:
        for pkg in read_list(path):
            add(pkg)
    return packages
