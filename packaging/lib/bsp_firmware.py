"""Resolve a public firmware release and the builder's matching source changes."""
import json
import re
import subprocess

import bsp
from release import require, sha256


def inputs(builder, reference_sums, board, part):
    """These values can be checked again when packing, without a source checkout."""
    require(part in ("u-boot", "opensbi"), "Use --component u-boot or opensbi with --bsp-tag.")
    layer = f"packaging/patch-layer/bsp/{part}/{board}"
    require(not bsp.git(builder, "--no-optional-locks", "status", "--porcelain", "--", layer),
            f"Commit your changes in {layer} before building.")
    tree = bsp.git(builder, "rev-parse", "--verify", f"HEAD:{layer}")
    profile = json.loads(bsp.git(builder, "cat-file", "blob", tree + ":source.json"))
    project = "uboot-2022.10" if part == "u-boot" else "opensbi"
    require(profile["repository"] == f"https://github.com/spacemit-com/{project}"
            and re.fullmatch(board + r"-[a-z0-9.-]+", profile["tag"])
            and all(re.fullmatch("[0-9a-f]{40}", profile[k]) for k in ("tag_object", "commit")),
            f"Check the public source in {layer}/source.json.")
    return dict(source_kind="bsp-tag", source_repository=profile["repository"], source_tag=profile["tag"],
                tag_object=profile["tag_object"], source_commit=profile["commit"], patch_tree=tree,
                reference_sha256=sha256(reference_sums))


def resolve(args, source, workspace):
    """A supplied repository always stays local, even if its tag is missing."""
    tag = source["source_tag"]
    require(args.bsp_tag == tag, f"Use --bsp-tag {tag} for {args.board} {args.component}.")
    profile = dict(repository=source["source_repository"], tag=tag, tag_object=source["tag_object"],
                   commit=source["source_commit"])
    repo = args.from_git.resolve() if args.from_git else bsp.cached_repo(args.board, profile, args.component)
    require(not workspace.is_relative_to(repo), "Keep --workspace outside the source repository.")
    print(f"{profile['repository']}  {tag}  {profile['commit']}\n"
          f"Source changes: packaging/patch-layer/bsp/{args.component}/{args.board}/source.patch", flush=True)
    if args.from_git or args.offline or repo.exists():
        bsp.verify_tag(repo, profile)
    elif args.dry_run:
        print(f"Would fetch {tag} into {repo}. No source was downloaded.")
        return None
    else:
        bsp.fetch_tag(repo, profile)
    return repo


def patch(builder, tree):
    # Read the committed bytes. An editor changing the file during a build must
    # not make the recorded patch tree disagree with the actual changes.
    return subprocess.check_output(["git", "--no-replace-objects", "-C", builder,
                                    "cat-file", "blob", tree + ":source.patch"])
