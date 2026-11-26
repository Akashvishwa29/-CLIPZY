#!/usr/bin/env python3
"""Test, scan, commit and synchronize this checkout with Clipzy's GitHub main."""

import argparse
import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parent.parent
REMOTE = "https://github.com/Akashvishwa29/-CLIPZY.git"
BRANCH = "refs/heads/main"
ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0")
ENV["PATH"] = os.pathsep.join((ENV.get("PATH", os.defpath), "/opt/homebrew/bin"))


class SyncError(Exception):
    pass


def run(*args, capture=False, data=None, ok=(0,)):
    result = subprocess.run(
        args, cwd=ROOT, env=ENV, input=data,
        stdout=subprocess.PIPE if capture else None,
    )
    if result.returncode not in ok:
        raise SyncError(f"{args[0]} {args[1]} failed (exit {result.returncode}).")
    return result


def git(*args):
    return run("git", *args, capture=True).stdout


def head(ref="HEAD"):
    return git("rev-parse", "--verify", ref).strip().decode()


def worktree_changes():
    return (
        git("diff", "--name-only", "-z", "--"),
        git("ls-files", "--others", "--exclude-standard", "-z"),
    )


def is_ancestor(older, newer):
    return run("git", "merge-base", "--is-ancestor", older, newer, ok=(0, 1)).returncode == 0


def preflight():
    if Path(os.fsdecode(git("rev-parse", "--show-toplevel").rstrip(b"\n"))).resolve() != ROOT:
        raise SyncError("Run from the Clipzy checkout with its own Git metadata.")
    if git("symbolic-ref", "HEAD").strip() != BRANCH.encode():
        raise SyncError("Sync runs on main. Integrate your completed branch before syncing.")
    for args in [("--all", "origin"), ("--push", "--all", "origin")]:
        if git("remote", "get-url", *args).decode().splitlines() != [REMOTE]:
            raise SyncError("origin's fetch and push URLs must both match the Clipzy GitHub repository.")
    for state in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "sequencer"):
        path = Path(os.fsdecode(git("rev-parse", "--path-format=absolute", "--git-path", state).rstrip(b"\n")))
        if path.exists():
            raise SyncError("Finish the Git operation already in progress, then rerun sync.")
    if git("ls-files", "--unmerged", "-z"):
        raise SyncError("Resolve the index conflicts before syncing.")
    if any(entry[:1].lower() == b"s" or entry[:1].islower()
           for entry in git("ls-files", "-v", "-z").split(b"\0") if entry):
        raise SyncError("The index hides working-tree changes. Clear skip-worktree or assume-unchanged flags before syncing.")


def enforce_ignored_paths(remote):
    if git("ls-files", "--cached", "--ignored", "--exclude-standard", "-z"):
        raise SyncError("The index contains ignored files. Inspect with git ls-files -ci --exclude-standard.")
    for commit in git("rev-list", f"{remote}..HEAD").decode().splitlines():
        paths = git("diff-tree", "-m", "-r", "--no-commit-id", "--name-only", "--no-renames",
                    "--diff-filter=ACMRT", "-z", commit)
        ignored = run("git", "check-ignore", "--no-index", "--stdin", "-z",
                      capture=True, data=paths, ok=(0, 1)).stdout
        if ignored:
            raise SyncError(f"Outgoing commit {commit[:12]} contains an ignored file. Review the local history before pushing.")


def verify_snapshot(base, tree):
    if (git("symbolic-ref", "HEAD").strip() != BRANCH.encode() or head() != base
            or git("write-tree").strip().decode() != tree or any(worktree_changes())):
        raise SyncError("The checkout changed during sync. Review the current state and rerun.")


def sync(message):
    preflight()
    original = head()
    run("git", "fetch", "--no-tags", "--no-prune", "--no-recurse-submodules", "origin", BRANCH)
    remote = head("FETCH_HEAD")
    changes = any(worktree_changes())
    staged = bool(git("diff", "--cached", "--name-only", "-z", "--"))

    if remote != original and not is_ancestor(remote, original):
        if changes or staged or not is_ancestor(original, remote):
            raise SyncError("GitHub main advanced or diverged. Local files and staging were preserved. Compare HEAD with FETCH_HEAD and integrate explicitly before retrying.")
        run("git", "merge", "--ff-only", "--no-overwrite-ignore", remote)
        print(f"Fast-forwarded local main to GitHub commit {remote[:12]}.", flush=True)
        return
    if not changes and not staged and remote == original:
        print(f"Local main already matches GitHub at {remote[:12]}.", flush=True)
        return
    if staged and changes:
        raise SyncError("Both staged and unstaged changes exist. Bring the intended update into one reviewable snapshot before syncing.")
    if (changes or staged) and not message:
        raise SyncError("Supply -m with a meaningful commit message for these changes.")

    python = ROOT / ".venv" / "bin" / "python"
    scanner = shutil.which("gitleaks", path=ENV["PATH"])
    if not python.is_file() or not scanner:
        raise SyncError("Install the project with ./install_mac.sh and install Gitleaks with brew install gitleaks.")
    if changes:
        run("git", "add", "-A", "--", ".")
    tree = git("write-tree").strip().decode()
    verify_snapshot(original, tree)
    enforce_ignored_paths(remote)
    run("git", "diff", "--cached", "--check")
    run("git", "log", "--oneline", f"{remote}..HEAD")
    run("git", "diff", "--cached", "--stat")

    flags = ("--redact=100", "--no-banner", "--ignore-gitleaks-allow")
    run(scanner, "git", *flags, "--staged", ".")
    run(scanner, "git", *flags, "--log-opts=HEAD", ".")
    messages = git("log", "--format=%B", f"{remote}..HEAD") + (message or "").encode()
    run(scanner, "stdin", *flags, data=messages)
    run(str(python), "-m", "pytest", "tests")
    verify_snapshot(original, tree)

    target = original
    if staged or changes:
        run("git", "commit", "-m", message)
        target = head()
        if git("rev-list", "--parents", "-n", "1", target).split() != [target.encode(), original.encode()]:
            raise SyncError("The commit history changed unexpectedly. Review it before pushing.")
    verify_snapshot(target, tree)
    if head(f"{target}^{{tree}}") != tree:
        raise SyncError("The commit differs from the tested snapshot. Review it before pushing.")
    preflight()
    run("git", "-c", "remote.origin.mirror=false", "push", "--no-follow-tags",
        "--recurse-submodules=no", "origin", f"{target}:{BRANCH}")
    remote_ref = git("ls-remote", "--exit-code", "--refs", "origin", BRANCH).split()
    if remote_ref != [target.encode(), BRANCH.encode()]:
        raise SyncError("Push returned success but GitHub's current main could not be confirmed at the tested commit.")
    print(f"Verified GitHub main at {target[:12]}.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-m", "--message", help="Commit message for the reviewed update")
    args = parser.parse_args()
    message = args.message.strip() if args.message is not None else None
    if args.message is not None and not message:
        parser.error("the commit message cannot be empty")
    try:
        work = ROOT / ".work"
        work.mkdir(exist_ok=True)
        with (work / "github-sync.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SyncError("Another Clipzy sync is already in progress.") from None
            sync(message)
    except (OSError, SyncError, KeyboardInterrupt) as exc:
        print(f"GitHub sync stopped. {exc or 'Interrupted.'} Inspect git status before retrying.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
