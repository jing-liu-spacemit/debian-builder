#!/usr/bin/env python3
"""Customize Debian 13 for K3 and K1.
Choose a kernel, a system image or boot firmware. Each can be built separately.
"""
import argparse
import json
import os
import platform
from pathlib import Path
import re
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
PACKAGING = ROOT / "packaging"
sys.dont_write_bytecode = True
sys.path.insert(0, str(PACKAGING / "lib"))
import board_kernel
import bsp
import build_run
import firmware
import firmware_pack
import package_lists
import rootfs_archive
import source_kit
from release import DownloadError, RELEASE, fetch, read_json, require, sha256

BOARDS = ("k3", "k1")
EXAMPLE = ROOT / "examples/acme-release/build.sh"
PACKAGES = Path("out/acme-packages")
INTEGRATE = PACKAGING / "integrate-image.sh"


def run(*cmd):
    subprocess.run(cmd, check=True)


def capture(*cmd):
    return subprocess.check_output(cmd, text=True).strip()


def admin(*, noninteractive=False):
    if os.geteuid() == 0:
        return []
    require(shutil.which("sudo"), "Install sudo or ask the system administrator to run this step.")
    return ["sudo", "-n", "--"] if noninteractive else ["sudo", "--"]


def setup(task, *, assume_yes=False):
    os_release = platform.freedesktop_os_release()
    require(os_release.get("ID") == "debian" and os_release.get("VERSION_ID") == "13",
            "Use Debian 13 for setup. No packages have been changed.")
    arch = capture("dpkg", "--print-architecture")
    require(arch in ("amd64", "riscv64"), "Use Debian 13 amd64 or riscv64.")
    packages = "ca-certificates curl git gpgv python3 dpkg-dev".split()
    if task == "image":
        packages += "e2fsprogs pigz tar gzip diffutils util-linux grub-common".split()
        if arch == "amd64":
            packages += ["qemu-user", "qemu-user-binfmt"]
    elif task == "kernel-cross":
        require(arch == "amd64", "Use Debian 13 amd64 for --cross. On riscv64 use ./builder setup kernel.")
        packages += (PACKAGING / "lib/kernel-cross.list").read_text().split()
    elif task == "kernel":
        packages += ("build-essential device-tree-compiler rsync python3-jinja2 python3-dacite "
                     "kernel-wedge quilt fakeroot python3-pefile python3-pyelftools "
                     "python3-zstandard devscripts xz-utils zstd").split()
    else:
        packages += ["jq", "openssl", "rsync"]
        if task == "firmware-cross":
            require(arch == "amd64", "Use Debian 13 amd64 for --cross. On riscv64 use ./builder setup firmware.")
            packages += ["libc6-dev-riscv64-cross"]
        if arch == "riscv64" or task == "firmware-cross":
            packages += "build-essential debhelper gcc-riscv64-linux-gnu".split()
    print(f"Debian 13 {arch} / {task}: {' '.join(packages)}", flush=True)
    # Keep the interactive default. A runner must fail if it would need a sudo password.
    prefix = (admin(noninteractive=True) + ["env", "DEBIAN_FRONTEND=noninteractive"]
              if assume_yes else admin())
    run(*prefix, "apt-get", "--error-on=any", "update")
    flags = ["--assume-yes"] if assume_yes else []
    run(*prefix, "apt-get", "install", "--no-remove", "--no-install-recommends", *flags, *packages)
    if task == "image":
        run(INTEGRATE, "--check")
    elif arch == "amd64" and task == "kernel":
        print("Ready to prepare kernel sources. For boot packages, see ./builder kernel --help and use --cross.")
    elif arch == "amd64" and task == "firmware":
        print("Ready to prepare firmware. To build on this computer, use ./builder build-firmware with --cross --setup.")


def inspect_board(directory, board):
    """Read the trees in the boot image, including the order stubble will see."""
    release, version, _, image = check_kernel(directory, board)
    with tempfile.TemporaryDirectory() as temp:
        # Select just the kernel from the package. A loose .dtb in /usr/lib
        # may never have been embedded in the image.
        kernel = Path(temp) / "kernel"
        with subprocess.Popen(["dpkg-deb", "--fsys-tarfile", image], stdout=subprocess.PIPE) as data:
            with kernel.open("wb") as out:
                subprocess.run(["tar", "-xOf", "-", f"./boot/vmlinux-{release}"],
                               stdin=data.stdout, stdout=out, check=True)
            require(data.wait() == 0, f"Cannot read {image}.")
        # Use the parser from this builder, never code supplied by the package.
        parser = PACKAGING / "linux" / board / "debian/bin/stubble-image.py"
        sections = runpy.run_path(str(parser))["sections"](kernel)
        require(sections.get(".linux") and len(sections.get(".uname", [])) == 1
                and sections[".uname"][0].rstrip(b"\0") == release.encode(),
                f"Expected a boot image for {release}.")
        key, other = (".dtb", ".dtbauto") if board == "k1" else (".dtbauto", ".dtb")
        trees = sections.get(key, [])
        require(trees and other not in sections, f"Expected embedded {key} sections for {board}.")
        # The kernel's model string can differ from all names firmware reports.
        # Read the table in this image, which may include customer additions.
        board_tools = runpy.run_path(str(PACKAGING / "new-board-layer.py"))
        models = {}
        if board == "k3" and sections.get(".machdb"):
            _, models = board_tools["read_machdb"](sections[".machdb"][0])
        result = []
        for index, tree in enumerate(trees, 1):
            path = Path(temp) / "tree.dtb"
            path.write_bytes(tree)
            model, compatible = board_tools["read_fdt_root_props"](path)
            require(model and compatible and compatible[0], f"Missing model or compatible in embedded tree {index}.")
            result.append(f"{index}. {model}\n   compatible: {' '.join(compatible)}")
            if board == "k3":
                for name in models.get(compatible[0]) or ["(no entry in .machdb)"]:
                    result.append(f"   Firmware model: {name}")
    print(f"{board}  {version}  /boot/vmlinux-{release}")
    print("Embedded device trees in image order:")
    print("\n".join(result))
    if board == "k3":
        print("Compare the listed firmware models with the firmware source or the log before Linux starts.")
    print("On a board booted with a device tree, check /proc/device-tree/model after startup.")


def board_example(args):
    board = args.board
    if args.inspect:
        return inspect_board(args.inspect, board)
    inputs = PACKAGING / f"patch-layer/example-{board}-board/input"
    output = args.output or Path("out") / f"layer-{board}"
    cmd = [PACKAGING / "new-board-layer.py", "--soc", board, "--output", output,
           "--maintainer", "Acme <dev@example.invalid>", "--suffix", "+acme1"]
    if board == "k3":
        cmd += ["--dts", inputs / "k3-acme-box.dts", "--config", inputs / "kernel.config",
                "--firmware-model", "Acme K3 Box", "--firmware-model", "acme k3 box board"]
    else:
        cmd += ["--dts", inputs / "k1-acme-muse.dts"]
    cmd += kernel_selection(args)
    run(*cmd)
    print(f"Example only. Inspect {output} and adapt it to your hardware before deploying.")


def kernel_selection(args):
    options = []
    for name in ("source", "bsp_tag", "from_git", "commit"):
        value = getattr(args, name, None)
        if value is not None:
            options += ["--" + name.replace("_", "-"), value]
    if args.offline:
        options += ["--offline"]
    return options


def kernel(args, retry_folder=None, *, preview=False):
    """Offer a smaller, explicit cross build for testing a driver on a board."""
    require(not (args.dry_run and args.setup), "Omit --setup for a read-only --dry-run.")
    preview = preview or args.dry_run
    if args.cross:
        require(not (args.prepare_only or args.full),
                "Use --cross alone for boot packages. Omit --cross for --prepare-only or --full.")
    if args.layer:
        require((args.layer / "layer.json").is_file() and (args.layer / "linux" / args.board).is_dir(),
                f"Expected layer.json and linux/{args.board}/ in {args.layer}.")
    if args.prepare_only:
        require(not (args.jobs is not None or args.work or args.keep_tree or args.full or args.no_deps),
                "For --prepare-only, use --output to select a source directory. Omit compilation options.")
        cmd = [PACKAGING / "build-kernel.sh", args.board, "--prepare-only"]
    else:
        # Both kernel Makefiles reject these in the physical source path.
        work = (args.work or ROOT / "build/packaging").resolve()
        require(not re.search(r"[\s:]", str(work)),
                f"The kernel cannot build in {work}. Use --work with a path without spaces or colons, "
                'for example --work "$HOME/kernel-work".')
        if not preview:
            arch = capture("dpkg", "--print-architecture")
            if args.cross:
                require(arch == "amd64", "Use --cross on Debian 13 amd64. On riscv64 omit --cross.")
            else:
                require(arch == "riscv64", "On Debian 13 amd64 add --cross to build boot packages, "
                        "or --prepare-only to inspect the sources. Use riscv64 for native builds.")
        require(not (args.no_deps and args.setup), "Choose --setup or --no-deps.")
        require(args.jobs is None or args.jobs > 0, "Use a positive --jobs value.")
        output = args.output or Path("out") / f"kernel-{args.board}"
        if os.path.lexists(output):
            require(output.is_dir() and not any(output.iterdir()),
                    f"Keep {output}. Choose another --output.")
        cmd = [PACKAGING / "build-kernel.sh", args.board]
        for flag in ("cross", "full", "keep_tree", "no_deps"):
            if getattr(args, flag):
                cmd.append("--" + flag.replace("_", "-"))
        if args.jobs:
            cmd += ["--jobs", str(args.jobs)]
        if args.work:
            cmd += ["--work", args.work]
    if args.layer:
        cmd += ["--layer", args.layer]
    if args.output:
        cmd += ["--output", args.output]
    selection = kernel_selection(args)
    cmd += selection
    if preview or retry_folder or (args.setup and args.layer) or (selection and not args.source):
        # Ask the real parser to check the layer before cleanup or installation.
        check = [PACKAGING / "build-package.sh", "linux", args.board, "--dry-run"]
        if args.layer:
            check += ["--layer", args.layer]
        check += selection
        if preview:
            run(*check)
            if args.cross:
                print("Cross build on Debian 13 amd64: riscv64 boot packages only (no headers or tools).")
                print("Allow at least 35 GiB of free disk space. Use --work DIR to build on another disk.",
                      flush=True)
        else:
            capture(*check)
    if args.cross and args.board == "k3":
        print("K3 链接阶段建议预留 12 GiB 内存。即使只用一个编译任务，也请检查容器的内存上限。"
              "\nFor K3 linking, allow about 12 GiB of memory. Check the container limit even with --jobs 1.",
              flush=True)
    if retry_folder:
        print(f"Retry: ./builder kernel {shlex.join(map(str, cmd[1:]))}", flush=True)
        clean_run(retry_folder, preview=preview)
    if preview:
        return
    if args.setup:
        setup("kernel-cross" if args.cross else "kernel")
    run(*cmd)


def build_firmware(args):
    firmware.build(args, setup, admin)


def check_kernel(directory, board):
    pins = read_json(PACKAGING / f"linux/{board}/sources.json")
    base = pins["upstream_version"] + "-" + pins["debian_revision"]
    records = board_kernel.inputs(directory)
    version = records.get("version", "")
    require(records.get("component") == "linux" and records.get("board") == board and
            bsp.matches(records, pins, board),
            f"Expected {board} kernel {base} from this builder. Check {directory}/BUILD-INPUTS.txt.")
    if records.get("source_origin") in ("github_tag", "local_git"):
        require(re.search(r"^[0-9a-f]{64} [ *](?:\./)?BUILD-INPUTS\.txt$",
                          (directory / "SHA256SUMS").read_text(), re.M),
                f"Missing BUILD-INPUTS.txt checksum in {directory}. Copy the complete kernel output.")
    release, selected = board_kernel.packages(directory, board, records)
    return release, version, records.get("layer_name"), selected["linux-image-" + release]


def clean_run(folder, preview=False):
    with build_run.failed_run(folder, preview_clean=preview) as (_, present, owner):
        if not present:
            print(f"Already clean. Logs and retry settings kept in {folder}.")
            return
        if preview:
            print(f"Would remove only {folder}/scratch. Logs and retry settings stay in {folder}.")
            return
    if owner == os.geteuid():
        build_run.clean(folder)
    else:
        run(*admin(), "python3", "-I", build_run.__file__, "clean", folder)


def clean(args):
    if args.directory:
        clean_run(args.directory, args.dry_run)
        return
    print("No files removed. Failed builds in the default work directories:")
    for work in (Path("build/integrate"), Path("build/packaging")):
        for folder in sorted(work.glob("run-*")):
            try:
                with build_run.failed_run(folder) as (record, present, _):
                    state = "" if present else " (already clean)"
                    print(f"  {folder}  ->  {record['output']}{state}")
            except (OSError, ValueError, KeyError):
                continue
    print("Use ./builder clean RUN or ./builder retry RUN. For --work use the path from the error.")


def retry(options, parser):
    folder = options.directory
    with build_run.failed_run(folder) as (record, _, _):
        require(record["cwd"] == os.getcwd(), f"Run retry from {record['cwd']}.")
        kind, argv = record["kind"], record["args"]
    # Only dispatch known entry points, never replay shell text or an arbitrary executable.
    if kind == "kernel":
        args = parser.parse_args(["kernel", *argv])
        require(not (args.setup or args.dry_run), "Invalid kernel request.")
        if options.jobs is not None:
            args.jobs = options.jobs
        kernel(args, retry_folder=folder, preview=options.dry_run)
        return
    require(kind == "image" and argv[:1] == ["image"], "Clean this run and repeat the original packaging command.")
    require(options.jobs is None, "Use --jobs only when retrying a kernel compilation.")
    args = parser.parse_args(argv)
    require(args.func is image and not args.dry_run, "Invalid image request.")
    args.request = argv
    args.setup = False
    args.dry_run = options.dry_run
    print(f"Retry: ./builder {shlex.join([v for v in argv if v != '--setup'])}", flush=True)
    image(args, retry_folder=folder)
    if options.dry_run:
        clean_run(folder, preview=True)


def image(args, retry_folder=None):
    tag = getattr(args, "bsp_tag", None)
    if args.release is None:
        public = tag is not None or (args.kernel_dir and (args.kernel_dir / "BUILD-INPUTS.txt").is_file()
                                       and board_kernel.inputs(args.kernel_dir).get("source_origin") == "github_tag")
        args.release = "v1.0" if public else RELEASE
    require(not args.keep_old_kernel or args.kernel_dir or tag is not None,
            "Use --keep-old-kernel with --kernel-dir or --bsp-tag.")
    require(not (args.use_apt and args.offline), "--use-apt needs network access. Remove it for --offline.")
    require(not (args.dry_run and args.setup), "Omit --setup for a read-only --dry-run.")
    name = "acme-app.tar.gz" if args.demo else "custom.tar.gz"
    output = args.output or Path("out") / args.board / name
    require(str(output).endswith(".tar.gz"), "Use --output FILE.tar.gz.")
    base = str(output)[:-7]
    for suffix in (".tar.gz", ".tar.gz.sha256", ".tar.gz.partial", ".packages.tsv", ".integration.txt"):
        require(not os.path.lexists(base + suffix), f"Keep {base + suffix}. Choose another --output.")
    build = None
    if tag is not None:
        args.kernel_dir = Path(base + ".kernel")
        if not retry_folder:
            build = argparse.Namespace(board=args.board, bsp_tag=tag, source=None, from_git=args.from_git,
                                       commit=args.commit, layer=args.layer, cross=args.cross, jobs=args.jobs,
                                       work=args.work, output=args.kernel_dir, setup=args.setup, offline=args.offline,
                                       prepare_only=False, full=False, keep_tree=False, no_deps=False,
                                       dry_run=args.dry_run)
            # Validate the tag, layer and output before setup or a large system download.
            if not args.dry_run:
                arch = capture("dpkg", "--print-architecture")
                require(arch == ("amd64" if args.cross else "riscv64"),
                        "Use --cross on Debian 13 amd64. On riscv64 omit --cross.")
            kernel(build, preview=True)
    elif any(getattr(args, name, None) for name in ("layer", "cross", "from_git", "commit")) or \
            getattr(args, "jobs", None) is not None:
        raise ValueError("Use --bsp-tag to compile a kernel during image creation.")
    if args.grow_rootfs:
        require(re.fullmatch(r"[1-9][0-9]*[KMG]?", args.grow_rootfs), "Use a size such as 2G.")
        if args.rootfs and args.grow_rootfs[-1] not in "MG":
            require(int(args.grow_rootfs.rstrip("K")) % (1024 if args.grow_rootfs.endswith("K") else 1048576) == 0,
                    "Use a whole number of MiB for --grow-rootfs with --rootfs, for example 512M or 2G.")
    cmd = [INTEGRATE, "--output", output, "--work", args.work]
    cmd.append("--use-apt" if args.use_apt else "--no-network")
    if args.rootfs or args.kernel_dir:
        cmd += ["--board", args.board]
    if args.kernel_dir:
        if not build and args.release != RELEASE:
            record = args.kernel_dir / "BUILD-INPUTS.txt"
            require(record.is_file() and board_kernel.inputs(args.kernel_dir).get("source_origin")
                    in ("github_tag", "local_git"),
                    f"Use {RELEASE} for this kernel. For v1.0, build with --bsp-tag {bsp.linux_profile(args.board)['tag']}.")
        if not build:
            release, version, layer, _ = check_kernel(args.kernel_dir, args.board)
            if tag is not None:
                # An image retry reuses the completed kernel, never another build in its place.
                saved = board_kernel.inputs(args.kernel_dir)
                require(saved.get("source_tag") == tag and
                        saved.get("source_commit") == (args.commit or bsp.linux_profile(args.board)["commit"]),
                        f"Restore the matching kernel for {tag} in {args.kernel_dir}.")
        cmd += ["--kernel-dir", args.kernel_dir]
    if args.keep_old_kernel:
        cmd.append("--keep-old-kernel")
    if args.grow_rootfs:
        cmd += ["--grow-rootfs", args.grow_rootfs]
    packages = package_lists.collect(args.deb, args.package_list, demo=args.demo, use_apt=args.use_apt)
    for pkg in packages:
        cmd += ["--deb", pkg.path] if pkg.path else ["--package", pkg.request]
    if args.rootfs:
        kernels = rootfs_archive.inspect_archive(args.rootfs, args.board, kernel_dir=args.kernel_dir,
                                                use_apt=args.use_apt)
        digest = sha256(args.rootfs)
        cmd += ["--rootfs", args.rootfs, "--rootfs-sha256", digest]
    if args.dry_run:
        print(f"{args.board} {args.release} -> {output}")
        if args.rootfs:
            print(f"  Replace the entire root file system with {args.rootfs} (Debian 13 riscv64).")
            print(f"  SHA256: {digest}")
            print("  Keep the signed template's EFI partition and flash layout. Use accounts from the archive.")
            if kernels:
                print(f"  Imported kernels: {', '.join(kernels)}")
            elif not args.kernel_dir:
                print(f"  Install linux-image-{board_kernel.FLAVOURS[args.board]} from the archive's repositories.")
            if args.board == "k1":
                print("  Keep the K1 ESOS firmware and hook if present, otherwise use the template pair.")
            print("  Only import trusted archives. Programs inside run as root during the build.")
        if args.demo:
            print("  acme-release=1.1  (--demo)")
        for pkg in packages:
            print(f"  {pkg.request}  {pkg.path or '[image repositories]'}  ({pkg.source})")
        if args.use_apt:
            print("  During the build: refresh the image's repositories and download missing dependencies.")
        if args.kernel_dir:
            if build:
                print(f"  Build the kernel from {tag} in {args.kernel_dir}, then install it in the system archive.")
            else:
                print(f"  Kernel: {release}  {version}  {args.kernel_dir}")
                if layer:
                    print(f"  Layer: {layer}")
            if args.keep_old_kernel:
                print("  Keep the old kernel if package names differ.")
        print("Local inputs checked. No downloads or changes. The build checks the signed system archive, "
              "dependencies and repository versions.")
        return
    # Reject invalid local inputs before asking apt to change the host.
    if retry_folder:
        clean_run(retry_folder)
    if args.setup:
        setup("image")
    else:
        run(INTEGRATE, "--check", *(["--rootfs", args.rootfs] if args.rootfs else []))
    output.parent.mkdir(parents=True, exist_ok=True)
    args.work.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(args.work).free < 30 * 1024**3:
        print(f"Warning: {args.work} has less than 30 GiB free. Consider --work on a larger disk.",
              file=sys.stderr)
    if args.demo:
        run(EXAMPLE, PACKAGES)
        cmd += ["--deb", PACKAGES / "acme-release_1.1_all.deb"]
    try:
        archive = fetch(args, "GNOME")
    except DownloadError as exc:
        if args.release == RELEASE and args.rootfs and not args.kernel_dir:
            raise ValueError(f"{exc} If {RELEASE} is not listed yet, an archive with a matching v1.0 "
                             "kernel can use --release v1.0.") from exc
        if args.release == RELEASE and not args.kernel_dir:
            raise ValueError(f"{exc} If {RELEASE} is not listed yet, use --release v1.0 "
                             "for the application exercise.") from exc
        raise
    if build:
        kernel(build)
        check_kernel(args.kernel_dir, args.board)
    run(*admin(), *cmd, "--system", archive, "--builder-request", json.dumps(args.request))
    print(f"System image: {output.resolve()}\nNo board was flashed.")
    if args.demo:
        print("After flashing the system image, run acme-info on the board. Expected: Acme Box 1.1")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog="Start on a laptop without downloading anything:\n"
                                     "  ./builder image k3 --bsp-tag k3-br-v1.0.11 --cross --dry-run\n"
                                     "  ./builder image k1 --bsp-tag k1-bl-v2.2.11-release --cross --dry-run\n"
                                     "  ./builder kernel k3 --bsp-tag k3-br-v1.0.11 --layer examples/vcan --dry-run\n"
                                     "  ./builder image k3 --release v1.0 --demo --dry-run\n\n"
                                     "For an existing v1.0.1 kit:\n"
                                     "  ./builder kernel k3 --layer examples/vcan --dry-run\n"
                                     "  ./builder image k3 --demo --dry-run\n\n"
                                     "Get a signed source kit (or add --offline to check your copy):\n"
                                     "  ./builder sources kernel-k3\n  ./builder sources firmware-k3\n"
                                     "  ./builder sources firmware-k1\n"
                                     "K1 kernel builds fetch their own sources automatically.\n\n"
                                     "Developing a new board?\n"
                                     "  ./builder board k3 --help      # device tree and drivers\n"
                                     "  ./builder firmware k3 --help   # boot firmware and sources\n\n"
                                     "Use k1 or k3 for board commands. See README.md or README_CN.md for builds,\n"
                                     "custom boards and recovery. This tool does not flash a board.")
    parser.add_argument("--version", action="version", version=f"Debian {RELEASE}")
    commands = parser.add_subparsers(required=True)
    setup_cmd = commands.add_parser("setup", help="install Debian 13 dependencies with apt")
    setup_cmd.add_argument("task", choices=("image", "kernel", "kernel-cross", "firmware", "firmware-cross"))
    setup_cmd.add_argument("--yes", action="store_true",
                           help="install dependencies without prompts on a dedicated build host. "
                                "Requires root or non-interactive sudo. Package removal stays disabled.")
    setup_cmd.set_defaults(func=lambda a: setup(a.task, assume_yes=a.yes))
    obtain = commands.add_parser("sources", help="get or verify one signed kernel or firmware source kit",
                                 description="Download just one source kit. Reuse verified files on retry. "
                                             "For K3 kernel builds, also fill the local source cache.")
    obtain.add_argument("kit", choices=source_kit.KITS)
    obtain.add_argument("--offline", action="store_true", help="verify an existing copy without network access")
    obtain.add_argument("--output", type=Path, metavar="DIR", help="kit directory (default: ~/debian-dev/<kit>)")
    obtain.add_argument("--keyring", type=Path, metavar="FILE",
                        help=f"existing archive key (default: ~/debian-tools-{RELEASE}/spacemit-rva22.gpg)")
    obtain.set_defaults(func=source_kit.obtain)
    example = commands.add_parser("example", help="build only the sample application packages",
                                  description="Build versions 1.1 and 1.2 of the sample app for Acme, "
                                              "a fictional manufacturer. No system image is needed.")
    example.add_argument("--output", type=Path, default=PACKAGES, metavar="DIR",
                         help="output directory (default: %(default)s)")
    example.set_defaults(func=lambda a: run(EXAMPLE, a.output))
    once = argparse.ArgumentParser(add_help=False)
    once.add_argument("--setup", action="store_true",
                       help="install dependencies with apt (needs network and administrator access)")
    board = commands.add_parser("board", parents=[once], help="prepare a board example or inspect embedded device trees",
                                description="Prepare a sample device tree and patches for Acme, a fictional "
                                            "manufacturer. Use --inspect after building to check the boot image.",
                                formatter_class=argparse.RawDescriptionHelpFormatter,
                                epilog="Use the same GitHub tag for the device tree and kernel:\n"
                                       "  ./builder board k3 --bsp-tag k3-br-v1.0.11 --setup\n"
                                       "  ./builder kernel k3 --bsp-tag k3-br-v1.0.11 --layer out/layer-k3 --dry-run\n"
                                       "  ./builder board k1 --bsp-tag k1-bl-v2.2.11-release --setup\n"
                                       "  ./builder kernel k1 --bsp-tag k1-bl-v2.2.11-release --layer out/layer-k1 --dry-run")
    board.add_argument("board", choices=BOARDS)
    board.add_argument("--bsp-tag", metavar="TAG", help="read the device trees from a public GitHub Linux tag")
    board.add_argument("--from-git", type=Path, metavar="DIR", help="use a local Linux repository for --bsp-tag")
    board.add_argument("--commit", metavar="SHA", help="full local commit based on --bsp-tag with --from-git")
    board.add_argument("--offline", action="store_true", help="use a cached source archive, local repository or cached tag")
    board_mode = board.add_mutually_exclusive_group()
    board_mode.add_argument("--output", type=Path, metavar="DIR",
                            help="new or empty patch directory (default: out/layer-<board>)")
    board_mode.add_argument("--inspect", type=Path, metavar="KERNEL_DIR",
                            help="list embedded device trees and K3 firmware names, e.g. out/kernel-k3-acme1")
    board.set_defaults(func=board_example, task="kernel")

    linux = commands.add_parser("kernel", parents=[once], help="configure or build a Debian kernel",
                                description="Build kernel packages on Debian 13 riscv64 or cross-compile boot "
                                            "packages on Debian 13 amd64. A system image "
                                            "and boot firmware are optional, separate steps.",
                                formatter_class=argparse.RawDescriptionHelpFormatter,
                                epilog="Preview or prepare sources on either architecture:\n"
                                       "  ./builder kernel k3 --bsp-tag k3-br-v1.0.11 --layer examples/vcan --dry-run\n"
                                       "  ./builder kernel k3 --bsp-tag k3-br-v1.0.11 --layer examples/vcan --prepare-only --setup\n"
                                       "On amd64 (allow about 12 GiB of memory for K3 linking):\n"
                                       "  ./builder kernel k3 --bsp-tag k3-br-v1.0.11 --layer examples/vcan --cross --setup --jobs 2\n"
                                       "On riscv64:\n"
                                       "  ./builder kernel k1 --bsp-tag k1-bl-v2.2.11-release --layer examples/vcan --setup --jobs 2\n"
                                       "For the v1.0.1 kit, omit --bsp-tag and its value.")
    linux.add_argument("board", choices=BOARDS)
    linux.add_argument("--layer", type=Path, metavar="DIR", help="kernel.config or patches, e.g. examples/vcan")
    linux.add_argument("--dry-run", action="store_true",
                       help="show the package version, configuration and patches without downloading or compiling")
    linux.add_argument("--prepare-only", action="store_true", help="prepare sources, also on amd64, without compiling")
    linux.add_argument("--cross", action="store_true",
                       help="build riscv64 boot packages on Debian 13 amd64 (no headers or tools)")
    linux.add_argument("--output", type=Path, metavar="DIR", help="empty output for packages (default: out/kernel-<board>) "
                       "or parent for prepared trees (default with --prepare-only: build/packaging)")
    source = linux.add_mutually_exclusive_group()
    source.add_argument("--source", choices=("auto", "tarball", "git"), help="source download method (default: auto)")
    source.add_argument("--bsp-tag", metavar="TAG", help="fetch the pinned public Linux tag from GitHub")
    linux.add_argument("--from-git", type=Path, metavar="DIR", help="use a local repository with --bsp-tag or --commit")
    linux.add_argument("--commit", metavar="SHA", help="full local commit for --from-git, ignoring uncommitted changes")
    linux.add_argument("--offline", action="store_true", help="use a cached source archive, local repository or cached tag. Install build dependencies first.")
    linux.add_argument("--work", type=Path, metavar="DIR", help="build files and logs (default: build/packaging). "
                       "Avoid spaces and colons. "
                       "Allow at least 35 GiB of free space, 80 GiB for --full")
    linux.add_argument("--jobs", type=int, metavar="N", help="limit parallel compilation")
    linux.add_argument("--full", action="store_true", help="include documentation, tools and debug packages")
    linux.add_argument("--no-deps", action="store_true",
                       help="stop if build dependencies are missing (the default is to try to install them)")
    linux.add_argument("--keep-tree", action="store_true", help="keep the working tree on success")
    linux.set_defaults(func=kernel, task="kernel")

    inputs = argparse.ArgumentParser(parents=[once], add_help=False)
    inputs.add_argument("board", choices=BOARDS)
    inputs.add_argument("--downloads", type=Path, metavar="DIR",
                        help="signed release files and key (default: build/downloads/<release>/<board>)")
    inputs.add_argument("--offline", action="store_true",
                        help="use local release files only. Install dependencies first.")
    inputs.set_defaults(release=RELEASE)
    img = commands.add_parser("image", parents=[inputs], help="build a system archive with apps, a kernel or your rootfs",
                              description="Build a system archive without flashing a board.\n"
                                          "Choose --bsp-tag, --demo, --deb, --package-list, --kernel-dir or --rootfs.\n"
                                          "Acme is a fictional manufacturer.\n"
                                          "Package scripts can access the network even with --offline.",
                              formatter_class=argparse.RawDescriptionHelpFormatter,
                              epilog="Examples:\n"
                                     "  ./builder image k3 --bsp-tag k3-br-v1.0.11 --release v1.0 --cross --dry-run\n"
                                     "  ./builder image k1 --bsp-tag k1-bl-v2.2.11-release --release v1.0 --cross --dry-run\n"
                                     "  ./builder image k3 --demo --release v1.0 --setup\n"
                                     "  ./builder image k3 --rootfs ./rootfs.tar.gz --dry-run\n"
                                     "  ./builder image k1 --rootfs ./rootfs.tar --output out/k1/minimal.tar.gz\n"
                                     "  ./builder image k1 --deb ./my-app.deb --release v1.0 --output out/k1/my-system.tar.gz\n"
                                     "  ./builder image k3 --package-list common.list --package-list k3.list --dry-run")
    img.add_argument("--release", choices=(RELEASE, "v1.0"), default=None,
                     help=f"signed system template (default v1.0 for GitHub tag kernels, otherwise {RELEASE})")
    img.add_argument("--rootfs", type=Path, metavar="FILE",
                     help="replace the entire root volume with a trusted Debian 13 riscv64 .tar or .tar.gz. "
                          "Use its board kernel, --kernel-dir, or --use-apt if it has no kernel. "
                          "Programs in the archive will run as root.")
    img.add_argument("--demo", action="store_true", help="install acme-release 1.1 to try acme-info on the board")
    img.add_argument("--deb", action="append", default=[], type=Path, metavar="FILE",
                     help="trusted local riscv64 or all package. Repeat for dependencies. Scripts run as root.")
    img.add_argument("--package-list", action="append", default=[], type=Path, metavar="FILE",
                     help="repeatable. One .deb path relative to the list per line. Blank lines and # comments "
                          "are ignored. With --use-apt, names and name=version are also accepted. "
                          "Install only. Omitting a package never uninstalls it.")
    img.add_argument("--use-apt", action="store_true",
                     help="refresh image repositories for named packages or missing dependencies of local .deb files")
    img.add_argument("--dry-run", action="store_true",
                     help="check local inputs without downloads or changes. Does not verify the system archive.")
    kernel_input = img.add_mutually_exclusive_group()
    kernel_input.add_argument("--kernel-dir", type=Path, metavar="DIR", help="complete kernel output for this board")
    kernel_input.add_argument("--bsp-tag", metavar="TAG", help="build a public GitHub kernel and install it in the image. "
                               "Use k3-br-v1.0.11 for K3 or k1-bl-v2.2.11-release for K1")
    img.add_argument("--from-git", type=Path, metavar="DIR", help="local Linux repository containing --bsp-tag")
    img.add_argument("--commit", metavar="SHA", help="optional full local commit based on --bsp-tag with --from-git")
    img.add_argument("--layer", type=Path, metavar="DIR", help="kernel changes for --bsp-tag, e.g. examples/vcan")
    img.add_argument("--cross", action="store_true", help="use --bsp-tag on Debian 13 amd64")
    img.add_argument("--jobs", type=int, metavar="N", help="limit parallel kernel compilation with --bsp-tag")
    img.add_argument("--keep-old-kernel", action="store_true",
                     help="with --kernel-dir or --bsp-tag, keep the old kernel if the package names differ")
    img.add_argument("--grow-rootfs", metavar="SIZE", help="add space to the system volume, e.g. 2G")
    img.add_argument("--work", type=Path, default=Path("build/integrate"), metavar="DIR",
                     help="temporary files and logs (default: %(default)s). Failed runs keep their files.")
    img.add_argument("--output", type=Path, metavar="FILE.tar.gz",
                     help="new file (default: out/<board>/custom.tar.gz or out/<board>/acme-app.tar.gz with --demo)")
    img.set_defaults(func=image, task="image")
    cleanup = commands.add_parser("clean", help="list failed builds or clean one run, keeping its logs",
                                  description="With no RUN, list failed builds without deleting anything. "
                                              "Use the exact run-… path from a failed image or kernel build.")
    cleanup.add_argument("directory", nargs="?", type=Path, metavar="RUN")
    cleanup.add_argument("--dry-run", action="store_true", help="show what would be removed")
    cleanup.set_defaults(func=clean)
    again = commands.add_parser("retry", help="clean and rebuild a failed image or kernel",
                                description="Use a failed run-… path from this directory. Re-read inputs and "
                                            "start from scratch. Does not repeat --setup or rebuild local apps.")
    again.add_argument("directory", type=Path, metavar="RUN")
    again.add_argument("--dry-run", action="store_true",
                       help="show the rebuild command and cleanup scope without changing anything")
    again.add_argument("--jobs", type=int, metavar="N", help="change parallelism for a kernel compilation")
    again.set_defaults(func=lambda a: retry(a, parser))
    fw = commands.add_parser("firmware", parents=[inputs], help="prepare reference firmware and matching sources")
    fw.add_argument("--release", choices=(RELEASE, "v1.0"), default=RELEASE,
                    help="use v1.0 with --reference-only for the public firmware archive")
    fw.add_argument("--kit", type=Path, metavar="DIR",
                    help="signed kit (default: ~/debian-dev/firmware-<board>)")
    sources = fw.add_mutually_exclusive_group()
    sources.add_argument("--reference-only", action="store_true", help="unpack and check the reference without sources")
    sources.add_argument("--component", choices=(*firmware.SOURCES, "all"),
                         help="check out one source repository or all three (default: all). For SPL choose u-boot.")
    fw.add_argument("--output", type=Path, metavar="DIR",
                    help="new directory (default: out/firmware-<board> or out/reference-<board> with --reference-only)")
    fw.set_defaults(func=firmware.prepare, task="firmware")
    compile_fw = commands.add_parser("build-firmware", parents=[once], help="build selected firmware sources",
                                     description="Check and build trusted sources from ./builder firmware. "
                                                 "Build on Debian 13 riscv64, or add --cross on Debian 13 amd64. "
                                                 "Use --setup to install dependencies for the selected components.")
    compile_fw.add_argument("board", choices=BOARDS)
    compile_fw.add_argument("--component", choices=(*firmware.SOURCES, "all"), required=True,
                            help="select u-boot for SPL and the temporary loader")
    compile_fw.add_argument("--workspace", type=Path, required=True, metavar="DIR",
                            help="directory from ./builder firmware, containing reference/ and the selected sources")
    compile_fw.add_argument("--from-git", type=Path, metavar="REPO",
                            help="local repository for --bsp-tag, or a separate trial build with --commit")
    compile_fw.add_argument("--bsp-tag", metavar="TAG", help="use a pinned GitHub U-Boot or OpenSBI tag")
    compile_fw.add_argument("--offline", action="store_true", help="use a local Git repository or existing tag cache")
    compile_fw.add_argument("--commit", metavar="SHA",
                            help="full 40-character source commit for --from-git (ignores working tree changes)")
    compile_fw.add_argument("--jobs", type=int, default=4, metavar="N", help="parallel jobs (default: 4)")
    compile_fw.add_argument("--cross", action="store_true",
                            help="build on amd64 for riscv64 (K1 U-Boot needs riscv64 multiarch)")
    compile_fw.add_argument("--dry-run", action="store_true", help="inspect source and version on any build host")
    compile_fw.set_defaults(func=build_firmware)
    pack = commands.add_parser("pack-firmware", help="check and assemble a development firmware archive offline",
                               description="Check the flash layout and package firmware. Never writes a board.",
                               formatter_class=argparse.RawDescriptionHelpFormatter,
                               epilog="Examples:\n  ./builder pack-firmware k3 --workspace out/reference-k3 --dry-run\n"
                                      "  ./builder pack-firmware k1 --workspace out/firmware-k1 --replace edk2\n"
                                      "  ./builder pack-firmware k3 --layout my-board --flash-bytes 8388608")
    pack.add_argument("board", choices=BOARDS)
    pack.add_argument("--workspace", type=Path, metavar="DIR",
                      help="output from ./builder firmware, containing reference/ and any rebuilt components")
    pack.add_argument("--replace", action="append", choices=(*firmware_pack.COMPONENTS, "u-boot"), default=[],
                      help="use this rebuilt component from the workspace. Repeat for more than one.")
    pack.add_argument("--layout", type=Path, metavar="DIR",
                      help="use your board's own flash files and recipe instead of the reference layout")
    pack.add_argument("--flash-bytes", type=int, metavar="N", help="actual NOR capacity in bytes, required with --layout")
    pack.add_argument("--output", type=Path, metavar="FILE.tar.gz", help="new archive (default: out/<board>/board-fw.tar.gz)")
    pack.add_argument("--dry-run", action="store_true", help="check and list the inputs without creating an archive")
    pack.set_defaults(func=firmware_pack.pack)
    if len(sys.argv) == 1:
        parser.print_help()
        return
    args = parser.parse_args()
    args.request = sys.argv[1:]
    if args.func is board_example and kernel_selection(args):
        if args.inspect:
            parser.error("Omit source options for a read-only --inspect.")
        if (args.from_git is not None or args.commit is not None) and not args.bsp_tag:
            parser.error("To generate the example from Git, use --bsp-tag without --inspect.")
        if args.setup:
            capture(PACKAGING / "build-package.sh", "linux", args.board, "--dry-run", *kernel_selection(args))
    if args.func is firmware.prepare and args.release == "v1.0" and not args.reference_only:
        parser.error("Use --release v1.0 with --reference-only. Use --bsp-tag when building public firmware sources.")
    if args.func is image and not (args.demo or args.deb or args.package_list or args.kernel_dir or args.rootfs
                                   or args.bsp_tag is not None):
        parser.error("Choose --demo, --deb FILE, --package-list FILE, --kernel-dir DIR, --bsp-tag TAG or --rootfs FILE.")
    if getattr(args, "setup", False):
        if getattr(args, "inspect", None):
            parser.error("Omit --setup for a read-only --inspect.")
        if getattr(args, "offline", False):
            parser.error("Run setup before going offline.")
        if args.func not in (image, kernel, build_firmware):
            setup(args.task)
    args.func(args)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nbuilder: Interrupted.", file=sys.stderr)
        sys.exit(130)
    except subprocess.CalledProcessError as exc:
        sys.exit(f"builder: {Path(exc.cmd[0]).name} exited with status {exc.returncode}. See the message above.")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(f"builder: {exc}")
