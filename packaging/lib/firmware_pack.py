"""Offline development packages for the reference NOR BootInfo and JSON recipes."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tarfile
import tempfile
import zlib

import bsp_firmware
from build_run import publish_files
from release import checksums, read_json, require, sha256


# Temporary U-Boot and the firmware in the partition named "uboot" are distinct.
COMPONENTS = {
    "edk2": ("edk2-spacemit/edk2.itb", "edk2.itb"),
    "opensbi": ("opensbi/build/platform/generic/firmware/fw_dynamic.itb", "fw_dynamic.itb"),
    "spl": ("u-boot/FSBL.bin", "factory/FSBL.bin"),
    "loader": ("u-boot/u-boot.itb", "u-boot.itb"),
}
SUPPORT = {"k3": {"k3"}, "k1": {"k1x", "k1pro"}}
BUILDER = Path(__file__).resolve().parents[2]
SOURCE_MAP = "firmware-sources.json"
EDK2_COPYRIGHT = "edk2-spacemit.copyright"


def size(value):
    match = re.fullmatch(r"([0-9]+)([KM]?)", str(value))
    require(match, f"Invalid partition size or offset: {value}. Use bytes, K or M.")
    return int(match[1]) * {"": 1, "K": 1024, "M": 1048576}[match[2]]


def payload(root, name):
    require(isinstance(name, str) and name and not Path(name).is_absolute()
            and all(p not in ("", ".", "..") for p in name.split("/"))
            and not any(c in name for c in "\n\r\\\0"), f"Invalid payload path: {name!r}")
    path = root / name
    require(path.is_file() and path.stat().st_size > 0 and path.resolve() == path,
            f"Missing, empty or linked file: {path}")
    return path


def git(root, *args):
    # Even git status may otherwise write the index during a dry run.
    return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=root, text=True).strip()


def packaging_tree(repo, board, commit):
    path = f"packaging/{repo}/{board}/debian"
    require(not git(BUILDER, "status", "--porcelain", "--untracked-files=normal", "--", path),
            f"Commit your packaging changes in {BUILDER / path} first.")
    try:
        return git(BUILDER, "rev-parse", "--verify", f"{commit}:{path}")
    except subprocess.CalledProcessError:
        raise ValueError(f"Missing {path} at {commit}. Use the builder matching this source kit.") from None


def check_base(root, base, commit):
    require(re.fullmatch("[0-9a-f]{40}", base) and (base == commit or
            subprocess.run(["git", "merge-base", "--is-ancestor", base, commit], cwd=root).returncode == 0),
            f"Use {base} or a commit based on it in {root}.")


def build_inputs(workspace, board, repo):
    """Resolve the committed source and packaging shared by build and pack."""
    data = read_json(payload(workspace, SOURCE_MAP))
    require(data["board"] == board and repo in data["sources"],
            f"Prepare {repo} for {board} with ./builder firmware.")
    pins = data["sources"][repo]
    source = workspace / repo
    require(not source.is_symlink() and (source / ".git").exists() and not os.path.lexists(source / "debian"),
            f"Expected a source checkout without debian/ in {source}.")
    require(not git(source, "status", "--porcelain", "--untracked-files=normal"),
            f"Commit your changes in {source} first.")
    rev = git(source, "rev-parse", "HEAD")
    check_base(source, pins["published"], rev)
    builder = git(BUILDER, "rev-parse", "HEAD")
    tree = packaging_tree(repo, board, builder)
    if tree != pins["packaging_tree"]:
        # Local packaging changes are independent of changes to the BSP.
        check_base(BUILDER, data["builder_commit"], builder)
        require(packaging_tree(repo, board, data["builder_commit"]) == pins["packaging_tree"],
                f"Use the matching {board} packaging for {repo}.")
    if repo == "edk2-spacemit":
        require(sha256(payload(workspace, EDK2_COPYRIGHT)) == pins["copyright_sha256"],
                f"Restore {EDK2_COPYRIGHT} from the matching firmware kit.")
    return dict(board=board, source_commit=rev, published=pins["published"],
                builder_commit=builder, packaging_tree=tree)


def built_payload(workspace, board, name):
    repo, relative = name.split("/", 1)
    result = workspace / "build" / repo
    record = result / "BUILD-INPUTS.json"
    built = read_json(payload(result, record.name)) if record.is_file() else None
    if built and built.get("source_kind") == "bsp-tag":
        current = bsp_firmware.inputs(BUILDER, payload(workspace / "reference", "SHA256SUMS"), board, repo)
        current.update(board=board, packaging_tree=packaging_tree(repo, board, git(BUILDER, "rev-parse", "HEAD")))
    elif not os.path.lexists(workspace / SOURCE_MAP):
        # Earlier workspaces built directly in their source checkouts.
        source = workspace / repo
        require(not (result / "BUILD-INPUTS.json").exists() and
                (not (source / ".git").exists() or (source / "debian/rules").is_file()),
                f"Missing {workspace / SOURCE_MAP}.")
        return payload(workspace, name)
    else:
        source = build_inputs(workspace, board, repo)
        current = {k: source[k] for k in ("board", "source_commit", "packaging_tree")}
    retry = f"Run ./builder build-firmware {board} for {repo} before packing."
    require(built is not None, f"No completed build for {repo}. {retry}")
    require(all(built.get(k) == value for k, value in current.items()),
            f"Source or packaging changed for {repo}. {retry}")
    path = payload(result, relative)
    require(sha256(path) == built["outputs"].get(relative), f"Changed output {path}. {retry}")
    return path


def reference(workspace, board):
    root = (workspace / "reference").resolve()
    locked = checksums(payload(root, "SHA256SUMS"))
    meta = payload(root, "firmware-bundle.json")
    require(sha256(meta) == locked.get(meta.name), f"Changed reference metadata: {meta}")
    data = read_json(meta)
    require(data.get("scope") == f"{board}_nor_firmware_flash_bundle",
            f"Expected a {board} workspace in {workspace}.")
    files = {}
    for row in data["files"]:
        name = row["path"]
        path = payload(root, name)
        require(name not in files and row["bytes"] == path.stat().st_size and
                sha256(path) == locked.get(name) == row["sha256"],
                f"Changed reference file: {name}. Restore the original workspace.")
        files[name] = path
    return files, data["minimum_nor_bytes"]


def custom_layout(directory):
    root = directory.resolve(strict=True)
    require(root.is_dir(), f"Expected a flash layout directory: {root}")
    files = {}
    for path in root.rglob("*"):
        name = path.relative_to(root).as_posix()
        require(not path.is_symlink(), f"Remove links from the layout: {name}")
        require(name not in ("SHA256SUMS", "md5sums.txt", "PROVENANCE.json", "source-manifest.json",
                             "firmware-sources.json", "firmware-bundle.json", "build-receipts"),
                f"Use a separate layout directory without old checksums or build records: {name}")
        if not path.is_dir():
            files[name] = payload(root, name)
    return files


def validate(files, board, limit, custom, replacements):
    def get(name):
        require(name in files, f"Missing recipe or payload: {name}")
        return files[name]

    require(isinstance(limit, int) and limit > 0, "Use a positive NOR capacity in bytes.")
    table = read_json(get("partition_nor.json"))
    require(table.get("format") == "mtd" and isinstance(table.get("partitions"), list),
            "Expected an mtd partition table in partition_nor.json.")
    used = {"partition_nor.json", "fastboot.yaml"}
    slots = {}
    end = 0
    for row in sorted(table["partitions"], key=lambda item: size(item["offset"])):
        name, image = row["name"], row["image"]
        start, capacity = size(row["offset"]), size(row["size"])
        require(name and name not in slots, f"Empty or duplicate partition: {name}")
        require(start >= end and start + capacity <= limit, f"Overlap or NOR capacity exceeded: {name}")
        length = get(image).stat().st_size
        require(length <= capacity, f"{image}: {length} bytes exceeds partition {name} ({capacity} bytes).")
        print(f"  {name}: {image}  {length}/{capacity} bytes  offset {start:#x}")
        slots[name] = (start, capacity, image)
        used.add(image)
        end = start + capacity
    require({"bootinfo", "fsbl"} <= slots.keys(), "Missing bootinfo or fsbl partition.")
    start, _, boot = slots["bootinfo"]
    info = get(boot)
    require(start == 0 and info.stat().st_size == 80, "Expected 80-byte NOR BootInfo at offset zero.")
    data = info.read_bytes()
    require(data[8:12] == b"NORF" and struct.unpack_from("<II", data) == (0xb00714f0, 0x00010001)
            and struct.unpack_from("<I", data, 64)[0] == zlib.crc32(data[:64]),
            "Check NOR BootInfo format and checksum.")
    offset, backup, maximum = struct.unpack_from("<III", data, 32)
    start, capacity, image = slots["fsbl"]
    require(offset == start and get(image).stat().st_size <= maximum <= capacity,
            f"SPL offset or size does not match BootInfo (offset {offset:#x}, limit {maximum} bytes).")
    print(f"SPL offset {offset:#x}, backup field {backup:#x}, limit {maximum} bytes")

    recipe = read_json(get("fastboot.yaml"))
    models = recipe.get("support")
    require(isinstance(models, list) and models and all(isinstance(m, str) and m for m in models),
            "Expected a non-empty support list in fastboot.yaml.")
    other = "k3" if board == "k1" else "k1"
    require(not set(models) & SUPPORT[other] and (custom or set(models) == SUPPORT[board]),
            f"Wrong fastboot.yaml for {board}: {models}")
    print(f"Check board and revision before flashing: {', '.join(models)}")
    layouts, stages = [], set()
    require(isinstance(recipe.get("actions"), list) and all(isinstance(a, dict) for a in recipe["actions"]),
            "Expected an actions list in fastboot.yaml.")
    for action in recipe["actions"]:
        if "multi_flash" in action:
            layouts.append(action["multi_flash"]["relate_partition"])
        if "stage" in action:
            name = action["stage"]["file"]
            print(f"  stage: {name}  {get(name).stat().st_size} bytes")
            stages.add(name)
            used.add(name)
        if "oem" in action and action["oem"]["args"] == "ec:flash":
            print("Warning: ec:flash can update the embedded controller. Check the board and power first.")
    require(layouts == [["partition_nor.json"]], "Expected one multi_flash operation for partition_nor.json.")
    # A custom recipe can stage a file under the familiar name while flashing another one.
    for part in replacements:
        target = COMPONENTS[part][1]
        written = {slot for slot, (_, _, image) in slots.items() if image == target}
        if part == "loader":
            valid = target in stages and not written
        else:
            allowed = {"spl": {"fsbl"}, "edk2": {"uboot", "edk2"}, "opensbi": {"opensbi"}}
            valid = len(written) == 1 and written <= allowed[part]
        require(valid, f"{target} is not the expected {part} payload in this recipe. "
                "Update the file named by your layout directly and omit --replace.")
    # Include the extra boot records supplied for other media, never unrelated local files.
    extra = sorted(name for name in files.keys() - used if name != "ec-release.json"
                   and not re.fullmatch(r"factory/bootinfo_[\w.-]+\.bin", name))
    require(not extra, f"Remove unreferenced files from the layout: {', '.join(extra)}")


def assemble(output, files, digests):
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        dest = Path(work).resolve()
        stage = dest / "layout"
        for name, source in files.items():
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            require(sha256(target) == digests[name], f"Input changed during packing: {source}")
        for cmd, listing in (("sha256sum", "SHA256SUMS"), ("md5sum", "md5sums.txt")):
            with (stage / listing).open("xb") as f:
                subprocess.run([cmd, "--", *sorted(files)], cwd=stage, stdout=f, check=True)
            subprocess.run([cmd, "--quiet", "-c", listing], cwd=stage, check=True)
        archive = dest / output.name
        subprocess.run(["tar", "--sort=name", "--owner=0", "--group=0", "--numeric-owner",
                        "--mode=u=rwX,go=rX", "--mtime=@0", "-czf", archive, "."], cwd=stage, check=True)
        with tarfile.open(archive, "r|gz") as packed:
            remaining = digests.copy()
            for member in packed:
                name = member.name.removeprefix("./")
                if not member.isfile() or name in ("SHA256SUMS", "md5sums.txt"):
                    continue
                actual = hashlib.sha256()
                with packed.extractfile(member) as content:
                    for block in iter(lambda: content.read(1024 * 1024), b""):
                        actual.update(block)
                require(actual.hexdigest() == remaining.pop(name, None), f"Archive differs from the input: {name}")
            require(not remaining, f"Missing from archive: {', '.join(remaining)}")
        digest = archive.name + ".sha256"
        with (dest / digest).open("xb") as f:
            subprocess.run(["sha256sum", "--", archive.name], cwd=dest, stdout=f, check=True)
        publish_files(dest, output.parent, [digest, archive.name])


def pack(args):
    output = args.output or Path("out") / args.board / "board-fw.tar.gz"
    require(output.name.endswith(".tar.gz"), "Use --output FILE.tar.gz.")
    require(not os.path.lexists(output) and not os.path.lexists(str(output) + ".sha256"),
            f"Keep existing results next to {output}. Choose another --output.")
    require(args.layout or args.workspace, "Provide --workspace from ./builder firmware or your own --layout.")
    require(not (args.layout and args.workspace and not args.replace),
            "Use --replace to select a rebuilt component or omit --workspace for a complete layout.")
    require(not args.replace or args.workspace, "Use --workspace to select rebuilt components.")
    replacements = [part for item in args.replace
                    for part in (("spl", "loader") if item == "u-boot" else (item,))]
    require(len(replacements) == len(set(replacements)), "Select each --replace component once.")
    if args.workspace:
        files, limit = reference(args.workspace, args.board)
        if not args.replace:
            print("Using reference firmware only. Add --replace for each rebuilt component to include.")
        require(not output.resolve().is_relative_to((args.workspace / "reference").resolve()),
                "Keep --output outside reference/.")
    if args.layout:
        require(args.flash_bytes is not None, "Use --flash-bytes with the actual capacity for your --layout.")
        require(not output.resolve().is_relative_to(args.layout.resolve()), "Keep --output outside --layout.")
        files = custom_layout(args.layout)
    if args.flash_bytes is not None:
        limit = args.flash_bytes
    for component in replacements:
        name, target = COMPONENTS[component]
        require(target in files, f"Missing {target} in the layout. Check the component paths.")
        files[target] = built_payload(args.workspace.resolve(), args.board, name)
        print(f"Replace {target} with {files[target]}")
    digests = {name: sha256(path) for name, path in files.items()}
    print(f"{args.board}  NOR {limit} bytes -> {output}")
    validate(files, args.board, limit, bool(args.layout), replacements)
    if args.dry_run:
        print("Layout checked. No files written.")
        return
    assemble(output, files, digests)
    for part in replacements:
        target = COMPONENTS[part][1]
        print(f"Verified {target}  {digests[target]}")
    print(f"Development firmware: {output.resolve()}\nNo board was flashed.")
