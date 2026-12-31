"""Prepare firmware sources and build selected components beside a reference bundle."""
from collections import deque
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

import bsp_firmware
from firmware_pack import (BUILDER, COMPONENTS, EDK2_COPYRIGHT, SOURCE_MAP, build_inputs,
                           git, packaging_tree, payload, reference)
from release import KEY, checksums, fetch, read_json, require, sha256, verify

SOURCES = {"edk2": "edk2-spacemit", "opensbi": "opensbi", "u-boot": "u-boot"}


def unpack(archive, dest, board):
    dest.mkdir()
    subprocess.run(["tar", "--no-same-owner", "-xzf", archive, "-C", dest], check=True)
    for cmd, name in (("sha256sum", "SHA256SUMS"), ("md5sum", "md5sums.txt")):
        subprocess.run([cmd, "--quiet", "-c", name], cwd=dest, check=True)
    require(read_json(dest / "firmware-bundle.json").get("scope") ==
            f"{board}_nor_firmware_flash_bundle", f"Wrong firmware scope for {board}")
    require((dest / "partition_nor.json").is_file(), "Missing partition_nor.json")
    locks = read_json(dest / "source-manifest.json")["source_lock"]
    edk = read_json(dest / "build-receipts/edk2_receipt.json")
    # The EDK2 core and platform pins are not commits in the packaging repository.
    pins = {"u-boot": locks["uboot"], "opensbi": locks["opensbi"],
            "edk2-spacemit": edk["package_commit"]}
    for component, rev in pins.items():
        require(re.fullmatch("[0-9a-f]{40}", rev), f"Invalid {component} revision")
        print(f"{component} (original) {rev}", flush=True)
    return pins


def checkout(kit, board, key, pins, dest, component=None):
    selected = pins if component in (None, "all") else {SOURCES[component]: pins[SOURCES[component]]}
    base = Path("sources") / board / "firmware"
    sums = kit / "SHA256SUMS"
    require(sums.is_file(), f"Missing {sums}. Obtain the signed source kit for {board} "
            "or use --reference-only to inspect the firmware without source code.")
    verify(key, sums)
    entries = checksums(sums)

    def checked(name):
        path = base / name
        require(str(path) in entries, f"Missing {path} in {sums}")
        require(sha256(kit / path) == entries[str(path)], f"SHA256 mismatch for {path}")
        return (kit / path).resolve()

    # A republished tree can have a new commit after history is removed.
    # Never assume that the tip of a supplied bundle matches the running firmware.
    mapping = {}
    if str(base / "commits.json") in entries:
        mapping = read_json(checked("commits.json"))
        require(selected.keys() <= mapping.keys() <= pins.keys(), f"Expected {list(selected)} in commits.json")
    split = any("packaging_tree" in mapping.get(name, {}) for name in selected)
    if split:
        builder = git(BUILDER, "rev-parse", "HEAD")
        sources = {}
    for component, original in selected.items():
        rev = original
        if mapping:
            row = mapping[component]
            require(row["original"] == original, f"Wrong firmware revision for {component}")
            rev = row["published"]
            require(re.fullmatch("[0-9a-f]{40}", rev), f"Invalid published commit for {component}")
        if split:
            tree = packaging_tree(component, board, builder)
            require(tree == row.get("packaging_tree"),
                    f"Wrong packaging_tree for {component}. Use the builder matching this source kit.")
            sources[component] = dict(original=original, published=rev, packaging_tree=tree)
            print(f"{component} (packaging) {tree}", flush=True)
        source = checked(component + ".bundle")
        target = dest / component
        subprocess.run(["git", "clone", "-q", "--no-checkout", "--", source, target], check=True)
        subprocess.run(["git", "-C", target, "checkout", "-q", "--detach", rev], check=True)
        actual = subprocess.check_output(["git", "-C", target, "rev-parse", "HEAD"], text=True).strip()
        require(actual == rev, f"Unexpected checkout for {component}")
        if split:
            require(not os.path.lexists(target / "debian"), f"Unexpected debian/ in {component}.bundle")
        rules = (BUILDER / "packaging" / component / board if split else target) / "debian"
        require((rules / "control").is_file() and os.access(rules / "rules", os.X_OK),
                f"Missing Debian packaging for {component}")
        if component == "edk2-spacemit":
            for path in (target / "edk2", target / "edk2-platforms", rules / "vendor"):
                require(path.is_dir() and any(path.iterdir()), f"Missing {path} source files")
            if split:
                shutil.copyfile(checked(EDK2_COPYRIGHT), dest / EDK2_COPYRIGHT)
                sources[component]["copyright_sha256"] = entries[str(base / EDK2_COPYRIGHT)]
        print(f"{component} (checked out) {actual}", flush=True)
    if split:
        info = dict(board=board, builder_commit=builder, sources=sources)
        (dest / SOURCE_MAP).write_text(json.dumps(info, indent=2) + "\n")


def prepare(args):
    prefix = "reference" if args.reference_only else "firmware"
    output = args.output or Path("out") / f"{prefix}-{args.board}"
    require(not output.exists() and not output.is_symlink(),
            f"Keep your edits in {output}. Choose a new --output directory.")
    archive = fetch(args, "Firmware")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        stage = Path(work) / "firmware"
        stage.mkdir()
        pins = unpack(archive, stage / "reference", args.board)
        if not args.reference_only:
            kit = args.kit
            if kit is None:
                # Earlier kits shared a single directory. Prefer an existing board-specific copy.
                base = Path.home() / "debian-dev"
                kit = base / ("firmware-" + args.board)
                if not kit.exists() and (base / "SHA256SUMS").is_file():
                    kit = base
            checkout(kit, args.board, archive.parent / KEY, pins, stage, args.component)
        stage.rename(output)
    print(f"Firmware workspace: {output.resolve()}")


def build_versions(board, part, tree, receipts):
    """Use the selected release's metadata. The archive's display label can be stale."""
    if part == "edk2":
        try:
            package = subprocess.check_output(["dpkg-parsechangelog", "-S", "Version"], cwd=tree, text=True).strip()
        except FileNotFoundError:
            raise ValueError("Install dpkg-dev with ./builder setup firmware to read the EDK2 version.") from None
        match = re.fullmatch(r"0\.0\.([1-9][0-9]*)\+spacemitk1" if board == "k1" else
                             r"0\.0\.([1-9][0-9]*)(?:[+~-].+)?", package)
        require(match, f"Cannot infer the EDK2 version from {package}. Check {tree}/debian/changelog.")
        key = "K1_FMP_EDK2_VERSION" if board == "k1" else "K3_FMP_VERSION"
        require(os.environ.get(key, match[1]) == match[1],
                f"{key} differs from package {package}. Update debian/changelog or unset {key}.")
        return {key: match[1]}
    path = payload(receipts, "opensbi_receipt.json" if part == "opensbi" else "uboot_receipt.json")
    locked = checksums(payload(receipts.parent, "SHA256SUMS"))
    require(sha256(path) == locked.get("build-receipts/" + path.name),
            f"Changed reference receipt: {path}. Restore the original workspace.")
    record = read_json(path)
    if part == "opensbi":
        key = "K1_OPENSBI_VERSION" if board == "k1" else "K3_OPENSBI_RELEASE_VERSION"
        defaults = {key: record["release_version"]}
    else:
        key = "K1_SPL_VERSION" if board == "k1" else "K3_SPL_RELEASE_VERSION"
        defaults = {key: record["spl_release_version"]}
        if board == "k3":
            defaults["K3_BOOTINFO_RELEASE_VERSION"] = record["components"]["bootinfo"]["release_version"]
    versions = {key: os.environ.get(key, str(value)) for key, value in defaults.items()}
    for key, value in versions.items():
        require(re.fullmatch("[1-9][0-9]{0,9}", value) and int(value) <= 2147483647,
                f"Check {key} and the matching reference receipt.")
    return versions


def version_line(versions):
    return " ".join(f"{key}={value}" for key, value in versions.items())


def build_package(args, part, tree, rev, versions, env, log_dir=None):
    """Keep each attempt beside the checkout, out of the sources and flash archive."""
    cmd = ["dpkg-buildpackage", "-b", "-us", "-uc"]
    if args.cross:
        cmd.append("-ariscv64")
    cmd.append(f"-j{args.jobs}")
    with tempfile.NamedTemporaryFile(prefix=f"build-{args.board}-{part}-", suffix=".log",
                                     dir=log_dir or tree.parent, delete=False) as log:
        print(f"Building {part} in {tree}", flush=True)
        print(f"查看进度 / Follow in another terminal:\n  tail -f {shlex.quote(log.name)}", flush=True)
        log.write(f"{args.board} {part} {rev}\n{version_line(versions)}\n{shlex.join(cmd)}\n".encode())
        log.flush()
        try:
            subprocess.run(cmd, cwd=tree, env=env, check=True, stdout=log, stderr=subprocess.STDOUT)
        except subprocess.CalledProcessError as exc:
            with open(log.name, encoding="utf-8", errors="replace") as lines:
                sys.stderr.writelines(deque(lines, maxlen=12))
            raise ValueError(f"{part} build failed (exit {exc.returncode}). Check {log.name} for the first error. "
                             f"Fix it and rerun build-firmware with --component {part}.") from None
        finally:
            # K1 EDK2 redirects compiler diagnostics to one file per retry.
            rounds = tree / "debian/k1-edk2-logs"
            if log_dir and log_dir != tree.parent and args.board == "k1" and part == "edk2" and rounds.is_dir():
                saved = Path(log.name).with_suffix(".rounds")
                rounds.rename(saved)
                print(f"EDK2 compiler logs: {saved}", flush=True)


def start_build(output, selected):
    """An interrupted retry must never make pack-firmware pick the preceding result."""
    require(not output.is_symlink(), f"Refusing to follow a link at {output}")
    output.mkdir(exist_ok=True)
    previous = []
    for part in selected:
        path = output / SOURCES[part]
        if os.path.lexists(path):
            require(not path.is_symlink() and (path / "BUILD-INPUTS.json").is_file(),
                    f"Move {path} aside to keep its contents before building.")
            previous.append(path)
    if previous:
        saved = Path(tempfile.mkdtemp(prefix="previous-", dir=output))
        print(f"Saving previous results in {saved}", flush=True)
        for path in previous:
            path.rename(saved / path.name)


def export_tree(repo, tree_id, destination, exclude_debian=False, omit=(), source_patch=None):
    """Check out a Git tree, including export-ignore entries, without changing the source index."""
    destination = Path(destination).absolute()
    require(not destination.is_symlink(), f"Refusing to follow a link at {destination}")
    destination.mkdir(parents=True, exist_ok=True)
    require(not any(destination.iterdir()), f"Use an empty directory for {destination}.")
    # An explicit work tree also supports bare mirrors and a path ending in .git.
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        env = dict(os.environ, GIT_DIR=git(repo, "rev-parse", "--absolute-git-dir"),
                   GIT_WORK_TREE=str(destination), GIT_INDEX_FILE=str(Path(tmp) / "index"))
        if source_patch is not None:
            # Writing the patched blobs to the user's Git object store would
            # change their repository and fail with a read-only mirror.
            objects = Path(tmp) / "objects"
            objects.mkdir()
            env.update(GIT_OBJECT_DIRECTORY=str(objects), GIT_ALTERNATE_OBJECT_DIRECTORIES=
                       git(repo, "rev-parse", "--path-format=absolute", "--git-path", "objects"))

        def run(*args, **kwargs):
            return subprocess.run(["git", "--no-replace-objects", "-c", "core.splitIndex=false",
                                   "-c", "core.sparseCheckout=false", *args],
                                  cwd=destination, env=env, check=True, **kwargs)

        run("read-tree", tree_id)
        skip = ("debian", *omit) if exclude_debian else omit
        if skip:
            paths = run("ls-files", "-z", "--", *skip, stdout=subprocess.PIPE).stdout
            run("update-index", "--force-remove", "-z", "--stdin", input=paths)
        if source_patch is not None:
            run("apply", "--cached", "--whitespace=nowarn", "-", input=source_patch)
            require(not run("ls-files", "-z", "--", *skip, stdout=subprocess.PIPE).stdout,
                    "Keep packaging and signing inputs out of source.patch.")
        run("checkout-index", "--all")


def local_inputs(repo, rev, board, part):
    """Use only a committed local source tree. It has no signed kit identity."""
    require(part in ("u-boot", "opensbi"), "Choose --component u-boot or opensbi with --from-git.")
    require(re.fullmatch("[0-9a-f]{40}", rev or ""), "Use --from-git REPO --commit FULL_COMMIT.")
    try:
        location = Path(git(repo, "rev-parse", "--absolute-git-dir"))
        if repo != location:
            require(Path(git(repo, "rev-parse", "--show-toplevel")) == repo,
                    f"Use the repository root or a bare repository for --from-git: {repo}")
        require(git(repo, "cat-file", "-t", rev) == "commit", "Use a commit, not a tag or tree.")
        prefix = "platform/generic/" if part == "opensbi" else ""
        config = f"{prefix}configs/{board}_defconfig"
        require(git(repo, "ls-tree", rev, "--", config).startswith(("100644 blob ", "100755 blob ")),
                f"Missing {config}. Check the component, board and source commit.")
        epoch = git(repo, "show", "-s", "--format=%ct", rev) if board == "k1" else None
    except subprocess.CalledProcessError:
        raise ValueError(f"Cannot read commit {rev} in {repo}. Check --from-git and --commit.") from None
    builder = git(BUILDER, "rev-parse", "HEAD")
    return dict(board=board, source_commit=rev, source_date_epoch=epoch, builder_commit=builder,
                packaging_tree=packaging_tree(part, board, builder), source_kind="local-git")


@contextmanager
def build_tree(source, inputs, output, part):
    if not inputs:
        yield source
        return
    # No shared index, hardlinks, ignored build files or synthetic source commit.
    with tempfile.TemporaryDirectory(dir=output, prefix=f".{part}-") as tmp:
        tree = Path(tmp) / SOURCES[part]
        if inputs.get("source_kind") in ("local-git", "bsp-tag"):
            # Keep vendor packaging and signing inputs out of unsigned development builds.
            omit = ("board/broadcom/bcmns3/fit/keys/", "board/spacemit/k1-x/configs/key/",
                    "board/spacemit/k3/configs/key/", "platform/generic/spacemit/key/",
                    "tools/binman/test/230_dev.key")
            patch = (bsp_firmware.patch(BUILDER, inputs["patch_tree"])
                     if inputs["source_kind"] == "bsp-tag" else None)
            export_tree(source, inputs["source_commit"], tree, exclude_debian=True, omit=omit, source_patch=patch)
        else:
            subprocess.run(["git", "clone", "-q", "--no-local", "--no-checkout", "--", source, tree], check=True)
            subprocess.run(["git", "checkout", "-q", "--detach", inputs["source_commit"]], cwd=tree, check=True)
        export_tree(BUILDER, inputs["packaging_tree"], tree / "debian")
        if part == "edk2":
            with (tree / "debian/copyright").open("xb") as license_file:
                license_file.write((source.parent / EDK2_COPYRIGHT).read_bytes())
            if inputs["board"] == "k1" and inputs["source_commit"] != inputs["published"]:
                subprocess.run(["python3", "-B", "debian/record-k1-edits.py", "--source-commit",
                                inputs["source_commit"]], cwd=tree, check=True)
        yield tree


def save_result(tree, inputs, versions):
    """Publish only the component's artifacts after a successful package build."""
    staged = tree.parent / "result"
    staged.mkdir()
    output = tree.parent.parent / tree.name
    files = [name.split("/", 1)[1] for name, _ in COMPONENTS.values() if name.startswith(tree.name + "/")]
    extras = {
        "u-boot": ["firmware-build-receipt.json", "env.bin", "bootinfo_spinor.bin"],
        "opensbi": ["build/firmware-receipt.json"],
        "edk2-spacemit": ["MUSE-PI-PRO.fd"],
    }
    files.extend(name for name in extras.get(tree.name, ()) if (tree / name).is_file())
    if tree.name == "edk2-spacemit":
        name = f"{inputs['board']}-build-verification.json"
        payload(tree, "debian/.firmware/" + name).rename(staged / name)
    for name in files:
        (staged / name).parent.mkdir(parents=True, exist_ok=True)
        payload(tree, name).rename(staged / name)
    for package in tree.parent.iterdir():
        if package.suffix in (".deb", ".udeb", ".ddeb", ".changes", ".buildinfo"):
            payload(tree.parent, package.name).rename(staged / package.name)
    outputs = {str(path.relative_to(staged)): sha256(path) for path in staged.rglob("*") if path.is_file()}
    record = dict(inputs, versions=versions, outputs=outputs)
    (staged / "BUILD-INPUTS.json").write_text(json.dumps(record, indent=2) + "\n")
    require(not os.path.lexists(output), f"Keep the existing results in {output} and retry.")
    staged.rename(output)


def build(args, setup, admin):
    require(not (args.dry_run and args.setup), "Omit --setup for a read-only --dry-run.")
    require(args.jobs > 0, "Use a positive --jobs value.")
    root = args.workspace.resolve()
    repo = getattr(args, "from_git", None)
    revision = getattr(args, "commit", None)
    tagged = getattr(args, "bsp_tag", None) is not None
    if tagged:
        require(revision is None, "Choose --bsp-tag or --commit.")
    else:
        require((repo is None) == (revision is None), "Pass --from-git REPO and --commit FULL_COMMIT together.")
    if repo is not None and not tagged:
        repo = repo.resolve()
        require(repo.is_dir() and not root.is_relative_to(repo),
                "Select an existing --from-git repository and a separate --workspace.")
        print("Local Git trial. Only the specified commit is used. Results stay outside pack-firmware.", flush=True)
    # Upstream make rules expand absolute source paths, including during clean.
    require(not re.search(r"[\s:]", str(root)),
            "Firmware makefiles need a --workspace path without spaces or colons. "
            f"Keep {root} and use a path such as $HOME/firmware-{args.board}.")
    reference(root, args.board)
    if tagged:
        public = bsp_firmware.inputs(BUILDER, root / "reference/SHA256SUMS", args.board, args.component)
        repo = bsp_firmware.resolve(args, public, root)
        revision = public["source_commit"]
        if repo is None:  # dry run without a cached repository
            versions = build_versions(args.board, args.component, None, root / "reference/build-receipts")
            packaging_tree(args.component, args.board, git(BUILDER, "rev-parse", "HEAD"))
            print(f"  {version_line(versions)}", flush=True)
            return
    selected = ("u-boot", "opensbi", "edk2") if args.component == "all" else (args.component,)
    split = repo is not None or os.path.lexists(root / SOURCE_MAP)
    output = root / ("local-build" if repo and not tagged else "build") if split else root
    work = []
    for part in selected:
        tree = repo or root / SOURCES[part]
        package = BUILDER / "packaging" / SOURCES[part] / args.board if split else tree
        require(repo or ((tree / ".git").exists() and not tree.is_symlink()),
                f"Missing source in {tree}. Prepare it with ./builder firmware --component {part}.")
        require(os.access(package / "debian/rules", os.X_OK),
                f"Missing executable {package}/debian/rules. Use the matching firmware kit and builder.")
        # U-Boot leaves this untracked marker behind after an abrupt power loss.
        # It can also belong to a live build. Leave the working tree untouched.
        if not split and part == "u-boot":
            marker = tree / ".scmversion"
            require(not os.path.lexists(marker),
                    f"Found {marker}. Check for a running U-Boot build. If a previous build was interrupted, "
                    "save its .scmversion outside the source tree and retry. No file was removed.")
        if repo:
            inputs = local_inputs(repo, revision, args.board, args.component)
            if tagged:
                inputs.update(public)
        else:
            inputs = build_inputs(root, args.board, tree.name) if split else None
        if inputs:
            rev = inputs["source_commit"]
            print(f"{package}/debian  {inputs['packaging_tree']}  builder {inputs['builder_commit']}", flush=True)
        else:
            rev = git(tree, "rev-parse", "HEAD")
            print(f"Legacy workspace: building in {tree} using {package}/debian. Logs stay in {root}. "
                  "Run ./builder firmware in a new directory to use separate packaging.", flush=True)
            require(not git(tree, "status", "--porcelain", "--untracked-files=no"),
                    f"Commit your changes in {tree} before building.")
        versions = build_versions(args.board, part, package, root / "reference/build-receipts")
        print(f"{args.board} {tree}  {rev}\n  {version_line(versions)}", flush=True)
        work.append((part, tree, rev, versions, inputs))
    if args.cross:
        print("Cross-build: Debian 13 amd64 → riscv64.", flush=True)
    needs_multiarch = args.cross and args.board == "k1" and "u-boot" in selected
    if needs_multiarch:
        print("K1 U-Boot needs riscv64 multiarch. Use a dedicated build environment.", flush=True)
    if args.dry_run:
        print("Sources and versions checked. No packages installed or built.")
        return
    arch = subprocess.check_output(["dpkg", "--print-architecture"], text=True).strip()
    if args.cross:
        require(arch == "amd64", "Use Debian 13 amd64 for --cross. Omit --cross on riscv64.")
    else:
        require(arch == "riscv64", "Use --cross on Debian 13 amd64 or build on Debian 13 riscv64.")
    if needs_multiarch:
        foreign = subprocess.check_output(["dpkg", "--print-foreign-architectures"], text=True).split()
        require("riscv64" in foreign, "K1 U-Boot requires riscv64 libraries. In a dedicated Debian 13 amd64 "
                "container or VM, run sudo dpkg --add-architecture riscv64, then retry with --cross --setup. "
                "No package settings have been changed.")
    if split:
        start_build(output, selected)
    if args.setup:
        setup("firmware-cross" if args.cross else "firmware")
    # Select the target for this APT invocation only. Only the K1 U-Boot
    # package currently depends on libraries from the target archive.
    apt_arch = ["--host-architecture=riscv64", "-o", "APT::Architectures::=riscv64"] if args.cross else []
    for part, source, rev, versions, inputs in work:
        env = {**os.environ, **versions}
        # U-Boot embeds the job's BUILD_TAG in its banner when set.
        if inputs and part == "u-boot" and env.get("BUILD_TAG"):
            inputs["build_tag"] = env["BUILD_TAG"]
        for key in ("K1_PACKAGE_SOURCE_COMMIT", "K3_PACKAGE_SOURCE_COMMIT", "KEY_DIR"):
            env.pop(key, None)
        if repo:
            env[f"{args.board.upper()}_PACKAGE_SOURCE_COMMIT"] = rev
        with build_tree(source, inputs, output, part) as tree:
            if repo:
                # K1 generates its changelog from the source commit. The K3
                # release images use the timestamp of the packaged changelog.
                if not inputs["source_date_epoch"]:
                    inputs["source_date_epoch"] = subprocess.check_output(
                        ["dpkg-parsechangelog", "-S", "Timestamp"], cwd=tree, text=True).strip()
                env["SOURCE_DATE_EPOCH"] = inputs["source_date_epoch"]
            if args.board == "k1" and part != "edk2":
                subprocess.run(["python3", "debian/firmware/source-identity.py", "--prepare-changelog",
                                "--source-commit", rev], cwd=tree, env=env, check=True)
            if args.setup:
                subprocess.run([*admin(), "apt-get", "--no-remove", *apt_arch, "build-dep", "./"],
                               cwd=tree, check=True)
            build_package(args, part, tree, rev, versions, env, output)
            if split:
                save_result(tree, inputs, versions)
        for key in (("spl", "loader") if part == "u-boot" else (part,)):
            result = payload(output, COMPONENTS[key][0])
            print(f"Built {key}  {sha256(result)}  {result}", flush=True)
