"""Retrieve exact public Git tags and match kernel builds to their recorded inputs."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile


def linux_profile(board):
    path = Path(__file__).resolve().parents[1] / "patch-layer/bsp/linux" / board / "source.json"
    data = json.loads(path.read_text())
    require(all(re.fullmatch(r"[0-9a-f]{40}", data[k]) for k in ("commit", "tag_object"))
            and re.fullmatch(r"[+~][0-9A-Za-z.+~]+", data["suffix"]), f"Check tag pins and suffix in {path}")
    return data


def require(condition, message):
    if not condition:
        raise ValueError(message)


def git(repo, *args):
    return subprocess.check_output(["git", "--no-replace-objects", "-C", repo, *args],
                                   text=True, stdin=subprocess.DEVNULL).strip()


def verify_tag(repo, profile):
    require(repo.is_dir(), f"Missing repository: {repo}. Use --from-git DIR or fetch online first.")
    # Refuse a subdirectory that would resolve to an unrelated parent repository.
    require(git(repo, "rev-parse", "--show-prefix") == "", f"Use the repository root for --from-git: {repo}")
    tag = "refs/tags/" + profile["tag"]
    require(git(repo, "rev-parse", "--verify", tag) == profile["tag_object"] and
            git(repo, "rev-parse", "--verify", tag + "^{commit}") == profile["commit"],
            f"Tag {tag} does not match the pinned object and commit {profile['commit']}. Check your Git source.")


def fetch_tag(repo, profile):
    """Publish only a complete shallow repository. Re-check an existing cache on every use."""
    if not repo.exists():
        repo.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=repo.parent) as tmp:
            stage = Path(tmp) / "source.git"
            ref = "refs/tags/" + profile["tag"]
            print(f"Fetching {ref} from {profile['repository']} …", file=sys.stderr, flush=True)
            subprocess.run(["git", "init", "--bare", "-q", stage], check=True, stdout=sys.stderr)
            subprocess.run(["git", "-C", stage, "fetch", "--depth=1", "--no-tags", "--no-recurse-submodules",
                            profile["repository"], f"{ref}:{ref}"], check=True,
                           stdin=subprocess.DEVNULL, stdout=sys.stderr)
            verify_tag(stage, profile)
            if not repo.exists():
                stage.rename(repo)
    verify_tag(repo, profile)


def source_cache():
    cache = Path(os.environ.get("PACKAGING_SOURCE_CACHE") or
                 Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "debian-packaging-sources")
    return cache.resolve()


def cached_repo(board, profile, component="linux"):
    return source_cache() / f"{component}-{board}-{profile['commit']}.git"


def resolve(args, version):
    if args.bsp_tag is not None:
        profile = linux_profile(args.board)
        require(args.bsp_tag == profile["tag"],
                f"Use --bsp-tag {profile['tag']} for {args.board}. This builder pins that exact GitHub tag.")
        require(args.commit is None or (args.from_git and re.fullmatch(r"[0-9a-f]{40}", args.commit)),
                "Use --from-git DIR with a full 40-character --commit based on the selected tag.")
        commit = args.commit or profile["commit"]
    else:
        profile = None
        commit = args.commit or ""
        require(args.from_git and re.fullmatch(r"[0-9a-f]{40}", commit),
                "Use --from-git DIR with --bsp-tag TAG or --commit and a full 40-character commit.")
    repo = args.from_git.resolve() if args.from_git else cached_repo(args.board, profile)
    if args.from_git or args.offline or repo.exists() or not args.dry_run:
        if profile:
            if args.from_git or args.offline or args.dry_run:
                verify_tag(repo, profile)
            else:
                fetch_tag(repo, profile)
            if commit != profile["commit"]:
                require(git(repo, "cat-file", "-t", commit) == "commit" and
                        subprocess.run(["git", "--no-replace-objects", "-C", repo, "merge-base", "--is-ancestor",
                                        profile["commit"], commit]).returncode == 0,
                        f"Local commit {commit} must be based on tag {profile['tag']}. Check the repository history.")
        else:
            require(repo.is_dir() and git(repo, "rev-parse", "--show-prefix") == "",
                    f"Use the repository root for --from-git: {repo}")
            require(git(repo, "cat-file", "-t", commit) == "commit", f"Expected a commit: {commit}")
        makefile = git(repo, "show", f"{commit}:Makefile")
        fields = dict(re.findall(r"^(VERSION|PATCHLEVEL|SUBLEVEL)[ \t]*=[ \t]*(\d+)\s*$", makefile, re.M))
        actual = ".".join(fields.get(k, "?") for k in ("VERSION", "PATCHLEVEL", "SUBLEVEL"))
        require(actual == version and git(repo, "cat-file", "-t", f"{commit}:arch/riscv") == "tree",
                f"Expected Linux {version} with arch/riscv at {commit}. Found {actual}.")
    suffix = profile["suffix"] if profile else ""
    if not profile or commit != profile["commit"]:
        suffix += "+git" + commit[:12]
    return dict(source_repository=profile["repository"] if profile else "local",
                source_branch="refs/tags/" + profile["tag"] if profile else "",
                source_commit=commit, source_tag_object=profile["tag_object"] if profile else "",
                source_tag_commit=profile["commit"] if profile else "",
                source_upstream="\n".join(p["patch"] for p in profile["already_upstream"]) if profile else "",
                source_suffix=suffix,
                source_origin="github_tag" if profile else "local_git", main_repo=repo)


def matches(records, pins, board):
    """Check a new build receipt or retain strict commit matching for older outputs."""
    source = records.get("source_origin")
    commit = records.get("source_commit", "")
    base = pins["upstream_version"] + "-" + pins["debian_revision"]
    if source == "github_tag":
        profile = linux_profile(board)
        if (not re.fullmatch(r"[0-9a-f]{40}", commit) or records.get("source_tag") != profile["tag"]
                or records.get("source_tag_commit", commit) != profile["commit"]
                or records.get("source_tag_object") != profile["tag_object"]
                or records.get("source_repository") != profile["repository"]):
            return False
        base += profile["suffix"]
        if commit != profile["commit"]:
            base += "+git" + commit[:12]
    elif source == "local_git":
        if not re.fullmatch(r"[0-9a-f]{40}", commit):
            return False
        base += "+git" + commit[:12]
    elif commit != pins["commit"]:
        return False
    return bool(re.fullmatch(re.escape(base) + r"([+~][0-9A-Za-z.+~]*)?", records.get("version", "")))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("board", choices=("k1", "k3"))
    parser.add_argument("--from-git", type=Path)
    parser.add_argument("--bsp-tag")
    parser.add_argument("--commit")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    pins = Path(__file__).resolve().parents[1] / "linux" / args.board / "sources.json"
    values = resolve(args, json.loads(pins.read_text())["upstream_version"])
    for name, value in values.items():
        print(f"{name}={shlex.quote(str(value))}")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Kernel source: {exc}")
