#!/usr/bin/python3 -I
"""Also installed as kernel-on-board. Keep this file self-contained."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


FLAVOURS = {"k3": "k3-uefi", "k1": "k1"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def capture(*args):
    # Read-only checks never need terminal input. With fd 0 closed, Debian 13
    # lsinitramfs can report a zstd read error on an intact archive. Leave the
    # interactive apt install and rollback commands on their original stdin.
    return subprocess.check_output(args, text=True, stdin=subprocess.DEVNULL).strip()


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def inputs(folder):
    return dict(line.split("=", 1) for line in (folder / "BUILD-INPUTS.txt").read_text().splitlines()
                if "=" in line and not line.startswith("#"))


def boot_packages(board, release):
    names = ["linux-image-" + release, "linux-image-" + FLAVOURS[board]]
    if board == "k3":
        names += ["linux-base-" + release, "linux-base-" + FLAVOURS[board]]
    return names


def packages(folder, board, records):
    """Check the complete directory. Return only the boot packages, never headers or debug symbols."""
    version = records.get("version", "")
    flavour = FLAVOURS[board]
    require(records.get("component") == "linux" and records.get("board") == board and version,
            f"Expected a {board} kernel build. Check BUILD-INPUTS.txt.")
    files = set()
    for line in (folder / "SHA256SUMS").read_text().splitlines():
        entry = re.fullmatch(r"[0-9a-f]{64} [ *](?:\./)?([A-Za-z0-9][A-Za-z0-9._+~:-]*)", line)
        require(entry and entry[1] not in files, "Bad or duplicate entry in SHA256SUMS.")
        files.add(entry[1])
    debs = {name for name in files if name.endswith(".deb")}
    require({p.name for p in folder.glob("*.deb")} == debs and
            all((folder / f).is_file() and not (folder / f).is_symlink() for f in files),
            "Unverified or missing file. Copy the entire kernel output into an empty directory.")
    if files:
        valid = subprocess.run(["sha256sum", "--quiet", "--strict", "-c", "SHA256SUMS"], cwd=folder,
                               capture_output=True, text=True)
        require(valid.returncode == 0, f"Unverified kernel files in {folder}. {valid.stdout.strip()}")
    selected = {}
    for name in sorted(debs):
        if not name.startswith(("linux-image-", "linux-base-")) or "-dbg_" in name:
            continue
        path = folder / name
        fields = subprocess.run(["dpkg-deb", "-f", path.resolve(), "Package", "Version", "Architecture"],
                                capture_output=True, text=True)
        require(fields.returncode == 0, f"Cannot read kernel package: {name}.")
        data = dict(line.split(": ", 1) for line in fields.stdout.splitlines() if ": " in line)
        package = data.get("Package", "")
        require(data.get("Architecture") == "riscv64" and data.get("Version") == version
                and name == f"{package}_{version.split(':')[-1]}_riscv64.deb",
                f"Unexpected package, version or architecture: {name}. Expected {board} {version} riscv64.")
        selected[package] = path.resolve()
    images = [p for p in selected if re.fullmatch(r"linux-image-[0-9][0-9a-z.+~-]*-" + flavour, p)]
    require(len(images) == 1, f"Expected one {flavour} image package for {version} in {folder}.")
    release = images[0].removeprefix("linux-image-")
    expected = boot_packages(board, release)
    require(set(expected) == set(selected),
            f"Missing or mixed packages. Expected {', '.join(expected)}.")
    return release, {key: selected[key] for key in expected}


def installed_version(package):
    result = subprocess.run(["dpkg-query", "-W", "-f=${db:Status-Status} ${Version}", package],
                            capture_output=True, text=True)
    require(result.returncode in (0, 1), f"Cannot query {package}: {result.stderr.strip()}")
    if result.returncode == 0 and result.stdout.startswith("installed "):
        return result.stdout.split()[1]
    return None


def change(current, target):
    if not current:
        return "new install"
    for op, label in (("eq", "reinstall"), ("gt", "upgrade"), ("lt", "downgrade")):
        result = subprocess.run(["dpkg", "--compare-versions", target, op, current])
        require(result.returncode in (0, 1), f"Cannot compare {current} and {target}.")
        if result.returncode == 0:
            return label
    raise ValueError(f"Cannot compare {current} and {target}.")


def check_installed(selected, version):
    for package in selected:
        actual = installed_version(package)
        require(actual == version, f"Expected {package} {version}, got {actual or 'no installed version'}.")


def running_kernel(board):
    flavour = "-" + FLAVOURS[board]
    uname = os.uname()
    running = uname.release
    require(capture("dpkg", "--print-architecture") == "riscv64" and running.endswith(flavour),
            f"Run on the matching {board} test board. Current kernel: {running}.")
    return uname


def check_build(uname, version):
    print(f"Running {uname.release}. Installed package version: {version}.\n"
          f"Kernel build (uname -v): {uname.version}", flush=True)
    # A new .deb can replace the files of the running release. Both boards'
    # packaging embeds "Debian VERSION (date)" in the 64-byte build string.
    # Only compare a complete version, with the trailing space still present.
    stamp = re.search(r"(?:^| )Debian (\S+) ", uname.version)
    if stamp:
        require(stamp[1] == version,
                f"The running kernel reports Debian {stamp[1]}, but the installed package is {version}. "
                "Check the boot entry and whether you restarted after installation.")
    else:
        print("Cannot confirm the running package version from uname -v. "
              "Check the boot entry and test your change.", flush=True)


def save(board, folder):
    """Download the installed boot packages before trying a different kernel."""
    require(not folder.exists() and not folder.is_symlink(), "Use --directory with a new directory for save.")
    uname = running_kernel(board)
    names = boot_packages(board, uname.release)
    version = installed_version(names[0])
    require(version, f"No installed package for {uname.release}. Keep the original build or recovery drive.")
    check_installed(names, version)
    check_build(uname, version)
    with tempfile.TemporaryDirectory(prefix=".kernel-save-", dir=folder.parent) as tmp:
        work = Path(tmp)
        try:
            run("apt-get", "download", *(f"{name}={version}" for name in names), cwd=work)
        except subprocess.CalledProcessError as exc:
            raise ValueError(f"Cannot download the exact packages for {version}. "
                             "Check your package sources or keep the original build or recovery drive.") from exc
        (work / "BUILD-INPUTS.txt").write_text(f"component=linux\nboard={board}\nversion={version}\n"
                                               f"saved_release={uname.release}\n")
        helper = work / "kernel-on-board"
        shutil.copyfile(__file__, helper)
        helper.chmod(0o755)
        sums = subprocess.check_output(["sha256sum", "--", *sorted(p.name for p in work.iterdir())], cwd=work)
        (work / "SHA256SUMS").write_bytes(sums)
        release, files = packages(work, board, inputs(work))
        require(release == uname.release, f"Expected packages for {uname.release}, got {release}.")
        # Only publish a complete set that has passed the normal installation checks.
        folder.mkdir(mode=0o700)
        for item in list(work.iterdir()):
            item.rename(folder / item.name)
    print(f"Saved {len(files)} kernel packages in {folder.resolve()}. Keep separate bootable recovery media.")


def check_module(image, release, name):
    """Look in the selected image, not the build host's /lib/modules."""
    require(re.fullmatch(r"[A-Za-z0-9_-]+", name), "Use the module name, for example --module vcan.")
    prefix = f"/lib/modules/{release}/"
    for line in capture("dpkg-deb", "-c", image).splitlines():
        if line.startswith("-") and prefix in line and re.search(
                "/" + re.escape(name) + r"\.ko(?:\.xz|\.gz|\.zst)?$", line):
            print(prefix + line.split(prefix, 1)[1])
            return
    raise ValueError(f"No {name}.ko in {image.name}. Check the final configuration and dependencies. "
                     "Built-in drivers (=y) do not create a module file.")


def boot_entry(config, release):
    """The kernel and initrd must belong to the same boot entry."""
    for block in re.split(r"(?m)^\s*menuentry\s+", config)[1:]:
        block = re.split(r"(?m)^[ \t]*\}", block, maxsplit=1)[0]
        kernel = re.search(r"(?m)^[ \t]*linux[ \t]+(\S+)(.*)", block)
        initrd = re.search(r"(?m)^[ \t]*initrd[ \t]+(.+)", block)
        if (kernel and initrd and kernel[1] == "/boot/vmlinux-" + release
                and re.search(r"\sroot=\S+", kernel[2])
                and "/boot/initrd.img-" + release in initrd[1].split()):
            return kernel[0].strip() + "\n" + initrd[0].strip()
    raise ValueError(f"No GRUB entry with /boot/vmlinux-{release}, root= and /boot/initrd.img-{release}. "
                     "Inspect /boot/grub/grub.cfg and the boot drive.")


def check_boot(board, release, admin):
    require(Path("/lib/modules", release).is_dir(), f"Missing /lib/modules/{release}.")
    run(*admin, "test", "-s", "/boot/vmlinux-" + release)
    config = "/boot/grub/grub.cfg"
    run(*admin, "grub-script-check", config)
    print(boot_entry(capture(*admin, "cat", config), release))
    contents = capture(*admin, "lsinitramfs", "/boot/initrd.img-" + release)
    if board == "k1":
        require(re.search(r"(?m)^(?:usr/)?lib/firmware/esos\.elf$", contents),
                "Missing esos.elf in the K1 initramfs. Check your firmware package.")
    print(f"Checked {release}. Confirm the root device above before rebooting.")


def main():
    parser = argparse.ArgumentParser(description="Check or install a trusted local kernel on a test board. "
                                     "The default is a simulation. No reboot or firmware flashing.")
    parser.add_argument("board", choices=("k3", "k1"))
    parser.add_argument("action", nargs="?", default="plan",
                        choices=("verify", "save", "plan", "install", "check", "running", "rollback"),
                        help="verify files, simulate, install, check before reboot, check after reboot "
                             "or restore the older build in this directory. Before installing, use save "
                             "to download the installed kernel packages into a new --directory.")
    parser.add_argument("--directory", type=Path, default=Path(__file__).resolve().parent,
                        help="kernel output (default: directory containing this helper)")
    parser.add_argument("--module", metavar="NAME", help="also check for a module file in the image package")
    args = parser.parse_args()
    if args.action == "save":
        if args.module:
            parser.error("Use --module with verify after saving.")
        save(args.board, args.directory)
        return
    records = inputs(args.directory)
    release, selected = packages(args.directory, args.board, records)
    version = records["version"]
    print(f"Directory: {args.directory.resolve()}")
    print(f"Target: {args.board}  {release}  {version}  {records.get('source_commit', '')}")
    for path in selected.values():
        print(" ", path.name, flush=True)
    if args.module:
        check_module(selected["linux-image-" + release], release, args.module)
    action = args.action
    if action == "verify":
        return
    uname = running_kernel(args.board)
    running = uname.release
    admin = [] if os.geteuid() == 0 else ["sudo", "--"]
    # Two development builds can share a version. Ask apt to use the supplied
    # files even then, and show the same operation in the simulation.
    install = ["--no-remove", "--reinstall", "install", *selected.values()]
    if action in ("plan", "install", "rollback"):
        package = "linux-image-" + FLAVOURS[args.board]
        current = installed_version(package)
        if not current:
            package = "linux-image-" + running
            current = installed_version(package)
        direction = change(current, version)
        print(f"Running kernel: {running}\n{package}: {current or 'not installed'} -> {version} ({direction})",
              flush=True)
        if action == "install":
            require(direction != "downgrade", "Older kernel. Increase the version suffix for an upgrade "
                    "or check the plan and use rollback to downgrade.")
        if action == "rollback":
            require(direction == "downgrade", "Rollback needs an older build. Check the previous directory "
                    "with plan. Use install for a new install, upgrade or same-version reinstall.")
        # Simulate the same operation as rollback. Even a simulation can reject
        # downgrades if APT::Get::Assume-Yes is set in the system configuration.
        flags = ["--allow-downgrades"] if direction == "downgrade" else []
        if action == "plan":
            run("apt-get", "-s", *flags, *install)
            return
        run(*admin, "apt-get", *flags, *install)
    check_installed(selected, version)
    if action == "running":
        require(running == release, f"Running {running}. Expected {release}. Check the boot menu.")
        check_build(uname, version)
        run("findmnt", "/")
    else:
        check_boot(args.board, release, admin)
        print(f"Select {release} at boot. The default entry may still point to another kernel.\n"
              f"After reboot, run this helper with '{args.board} running' from {args.directory.resolve()}.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"kernel-on-board: {exc}\nIf installation failed, resolve the error before rebooting.")
