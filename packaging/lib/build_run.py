"""One isolated work tree per build. Only scratch/ is disposable."""
import contextlib
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import sys
import tempfile


def require(condition, message):
    if not condition:
        raise ValueError(message)


def caller():
    return int(os.environ.get("SUDO_UID", "0")) if os.geteuid() == 0 else os.geteuid()


def identity(path):
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode), f"Not a directory: {path}")
    return [info.st_dev, info.st_ino]


def start(folder, kind, output, args):
    """The calling shell holds an exclusive lock until its EXIT trap finishes."""
    folder = Path(folder).resolve()
    if kind == "image":
        args = json.loads(args[0])
    scratch = folder / "scratch"
    scratch.mkdir(mode=0o700)
    (scratch / "result").mkdir()
    record = dict(format="debian-builder-1", kind=kind, args=args, user=caller(), cwd=os.getcwd(),
                  folder=str(folder), output=os.path.abspath(output), run_id=identity(folder),
                  scratch_id=identity(scratch))
    with (folder / "run.json").open("x") as f:
        json.dump(record, f)
    # The launcher can read diagnostics without gaining write access to the root tree.
    if os.geteuid() == 0 and "SUDO_GID" in os.environ:
        os.chown(folder, 0, int(os.environ["SUDO_GID"]))
        os.chown(folder / "run.json", 0, int(os.environ["SUDO_GID"]))
    (folder / "run.json").chmod(0o640)
    folder.chmod(0o2750)


@contextlib.contextmanager
def _run(folder, *, completed=False):
    """Pin the directory. A running builder holds the lock until after publication."""
    folder = Path(folder)
    require(not folder.is_symlink() and re.fullmatch(r"run-\d{8}T\d{6}Z-[a-zA-Z0-9]{6}", folder.name),
            "Use the exact run-… directory printed by a failed build.")
    folder = folder.resolve(strict=True)
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        require(info.st_uid in (0, os.geteuid()) and not info.st_mode & 0o022,
                f"Not a private builder run: {folder}")
        if not completed:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError(f"Build still running: {folder}") from exc
        here = Path("/proc/self/fd") / str(fd)
        marker = here / ("completed.json" if completed else "run.json")
        require(marker.is_file() and not marker.is_symlink() and marker.stat().st_uid == info.st_uid
                and not marker.stat().st_mode & 0o022, f"Not a failed builder run: {folder}")
        record = json.loads(marker.read_text())
        require(isinstance(record, dict) and record.get("format") == "debian-builder-1"
                and record.get("folder") == str(folder) and record.get("user") == caller()
                and record.get("run_id") == [info.st_dev, info.st_ino]
                and record.get("kind") in ("image", "kernel", "direct")
                and all(isinstance(record.get(k), str) and os.path.isabs(record[k])
                        for k in ("cwd", "output"))
                and isinstance(record.get("args"), list)
                and all(isinstance(arg, str) and "\0" not in arg for arg in record["args"]),
                f"Not your original builder run: {folder}")
        scratch = here / "scratch"
        present = os.path.lexists(scratch)
        if present:
            require(identity(scratch) == record.get("scratch_id") and scratch.stat().st_uid == info.st_uid,
                    f"Work directory changed: {folder}/scratch")
        yield record, present, info.st_uid, here
    finally:
        os.close(fd)


def _check_mounts(scratch):
    # Reject bind mounts as well as filesystems mounted below the work tree.
    path = str(scratch.resolve(strict=True))
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        mount = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[4])
        require(mount != path and not mount.startswith(path + "/"), f"Unmount {mount} first.")


def _remove(scratch, owner):
    require(owner == os.geteuid(), "Use ./builder clean for a privileged image build.")
    _check_mounts(scratch)
    require(shutil.rmtree.avoids_symlink_attacks, "Directory-safe cleanup is unavailable.")
    shutil.rmtree(scratch)


@contextlib.contextmanager
def failed_run(folder, *, preview_clean=False):
    with _run(folder) as (record, present, owner, here):
        if preview_clean and present:
            _check_mounts(here / "scratch")
        yield record, present, owner


def finish(folder, keep):
    """No recursive removal of --work or a path supplied by the caller."""
    with _run(folder, completed=True) as (record, present, owner, here):
        require(present, "Missing completed work tree.")
        if keep:
            _remove(here / "scratch/result", owner)
            return
        _remove(here / "scratch", owner)
        for name in ("prepare", "build", "e2fsck-before", "resize2fs", "export", "import",
                     "apt", "dpkg-audit", "delta", "rootfs", "e2fsck-after"):
            (here / f"{name}.log").unlink(missing_ok=True)
        (here / "completed.json").unlink()
        if identity(Path(folder)) == record["run_id"]:
            Path(folder).rmdir()


def clean(folder):
    with _run(folder) as (_, present, owner, here):
        if present:
            _remove(here / "scratch", owner)
        print(f"Removed {folder}/scratch." if present else "Already clean.")
        print(f"Logs and retry settings kept in {folder}.")


def publish(folder, target, image):
    """Publish complete files only, with the archive or kernel checksums last."""
    stage = Path(folder) / "scratch/result"
    target = Path(target)
    if image:
        base = target.name.removesuffix(".tar.gz")
        names = [base + ".packages.tsv", base + ".integration.txt", target.name + ".sha256", target.name]
        dest = target.parent
    else:
        dest = target
        names = sorted(p.name for p in stage.iterdir() if p.name != "SHA256SUMS") + ["SHA256SUMS"]
        require(not any(dest.iterdir()), f"Output directory is no longer empty: {dest}")
    publish_files(stage, dest, names, folder)


def publish_files(stage, dest, names, folder=None):
    """Never replace an existing result. Roll back only links created by this attempt."""
    for name in names:
        require((stage / name).is_file() and not (stage / name).is_symlink(), f"Missing output: {name}")
        require(not os.path.lexists(dest / name), f"Keep {dest / name}. Choose another --output.")
    created = []
    try:
        for name in names:
            src, dst = stage / name, dest / name
            created.append((dst, src.lstat()))
            try:
                os.link(src, dst)
            except OSError as exc:
                if exc.errno != errno.EXDEV:
                    if not isinstance(exc, InterruptedError):
                        created.pop()
                    raise
                created.pop()
                # --work can be on another disk. Copy before exposing the final name.
                with tempfile.NamedTemporaryFile(dir=dest, prefix=".builder-") as tmp:
                    shutil.copyfile(src, tmp.name)
                    shutil.copymode(src, tmp.name)
                    created.append((dst, os.fstat(tmp.fileno())))
                    try:
                        os.link(tmp.name, dst)
                    except FileExistsError:
                        created.pop()
                        raise
        if folder is not None:
            (Path(folder) / "run.json").rename(Path(folder) / "completed.json")
    except BaseException:
        for dst, saved in reversed(created):
            if os.path.lexists(dst) and os.path.samestat(saved, dst.lstat()):
                dst.unlink()
        raise


def interrupted(number, frame):
    raise InterruptedError(f"Interrupted by signal {number}")


if __name__ == "__main__":
    try:
        action, path, *options = sys.argv[1:]
        if action == "start":
            start(path, options[0], options[1], options[2:])
        elif action == "publish":
            for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
                signal.signal(signum, interrupted)
            publish(path, options[0], options[1] == "image")
        elif action == "finish":
            finish(path, options[0] == "1")
        elif action == "clean":
            clean(path)
        else:
            raise ValueError("Unknown build operation.")
    except (OSError, ValueError, TypeError, IndexError) as exc:
        sys.exit(f"builder: {exc}")
