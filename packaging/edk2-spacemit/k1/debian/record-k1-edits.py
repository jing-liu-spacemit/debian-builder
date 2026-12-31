#!/usr/bin/env python3
"""Bind the temporary K1 EDK2 build copy to the developer's committed changes."""
import argparse
import json
from pathlib import Path
import runpy
import subprocess
import sys


def record(root, commit):
    def git(*args):
        return subprocess.check_output(["git", "-C", root, *args], text=True).strip()

    path = root / "debian/vendor/k1-source-lock.json"
    if (not path.is_file() or path.resolve() != path or not (root / ".git").is_dir()
            or git("rev-parse", "--show-toplevel") != str(root)
            or git("rev-parse", "HEAD") != commit or git("ls-files", "--", "debian")
            or git("status", "--porcelain", "--untracked-files=no")
            or git("ls-files", "--others", "--", "edk2", "edk2-platforms")):
        sys.exit("Expected a clean, separate build copy of the selected K1 EDK2 commit.")

    verifier = runpy.run_path(str(root / "debian/verify-k1-source.py"))
    lock = verifier["read_lock"](root)
    if set(lock["components"]) != {"edk2", "edk2-platforms"} or "local_source_commit" in lock:
        sys.exit("Unexpected source lock. Start from the matching K1 builder.")

    # Only refresh directory digests. Archive and upstream Git IDs describe
    # the vendor imports and must not be replaced by the local revision.
    nested = [(r["component"] + "/" + r["path"], r) for r in lock["submodules"]]
    for name, row in [*lock["components"].items(), *nested]:
        tree = root / name
        if not tree.is_dir() or tree.resolve() != tree or not tree.is_relative_to(root):
            sys.exit("Missing or redirected EDK2 source directory: " + name)
        digest = verifier["tree_sha256"](tree)
        if digest != row["materialized_tree_sha256"]:
            print("Local changes:", name)
            row["materialized_tree_sha256"] = digest
    lock["local_source_commit"] = commit
    path.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n")
    print(json.dumps(verifier["verify"](root), sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-commit", required=True)
    record(Path(__file__).resolve().parents[1], parser.parse_args().source_commit)
