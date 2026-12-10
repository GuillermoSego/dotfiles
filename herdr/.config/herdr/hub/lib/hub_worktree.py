"""herdr-hub: automatic git worktrees for parallel editing workers.

Decision (auto): a worker gets its own worktree only when it may edit files in
a git repo where another editing worker of the same supervisor is already
live. The common single-worker case keeps sharing the checkout (no merge
step); concurrent editors are isolated so they never touch the same files.

Worktrees live inside the repo (<top>/.claude/worktrees/hub-<name>) so Claude
Code trusts them like the repo itself (no folder-trust dialog), and the path is
added to .git/info/exclude so `git status` stays clean. herdr shows each one as
a child workspace of the repo's workspace in the sidebar.
"""
import os
import subprocess
import time

WT_DIR = os.path.join(".claude", "worktrees")
BOT = ["-c", "user.name=herdr-hub", "-c", "user.email=hub@localhost"]


class GitError(Exception):
    pass


def git(cwd, *args, check=True):
    r = subprocess.run(["git", "-C", cwd] + list(args), capture_output=True, text=True)
    if check and r.returncode != 0:
        raise GitError((r.stderr or r.stdout).strip() or "git %s failed" % args[0])
    return r.stdout.strip()


def repo_top(cwd):
    """Top of the main checkout for cwd, or None (not git / bare / no commits)."""
    try:
        top = git(cwd, "rev-parse", "--show-toplevel")
        git(top, "rev-parse", "--verify", "HEAD")
        common = git(top, "rev-parse", "--path-format=absolute", "--git-common-dir")
    except (GitError, OSError):
        return None
    # inside a linked worktree: report the main checkout
    main = os.path.dirname(common) if os.path.basename(common) == ".git" else top
    return main


def decide(mode, in_repo, readonly, concurrent_editors):
    """Pure decision. mode: auto|always|never. Returns True to use a worktree."""
    if not in_repo or readonly or mode == "never":
        return False
    if mode == "always":
        return True
    return concurrent_editors > 0


def ensure_excluded(top):
    probe = os.path.join(WT_DIR, "probe")
    if subprocess.run(["git", "-C", top, "check-ignore", "-q", probe]).returncode == 0:
        return
    common = git(top, "rev-parse", "--path-format=absolute", "--git-common-dir")
    excl = os.path.join(common, "info", "exclude")
    os.makedirs(os.path.dirname(excl), exist_ok=True)
    with open(excl, "a") as f:
        f.write("\n# herdr-hub worker worktrees\n/%s/\n" % WT_DIR)


def plan(top, name):
    """Free (branch, path) for a new worker worktree."""
    branch, path = "hub/%s" % name, os.path.join(top, WT_DIR, "hub-%s" % name)
    taken = git(top, "branch", "--list", branch) or os.path.exists(path)
    if taken:
        suffix = time.strftime("%m%d-%H%M%S")
        branch, path = "%s-%s" % (branch, suffix), "%s-%s" % (path, suffix)
    return branch, path


def has_work(path, branch, base_top):
    """True if the worktree has uncommitted changes or commits not in the main HEAD."""
    if not os.path.isdir(path):
        return False
    if git(path, "status", "--porcelain", check=False):
        return True
    ahead = git(base_top, "rev-list", "--count", "HEAD..%s" % branch, check=False)
    return ahead not in ("", "0")


def commit_pending(path, name):
    if git(path, "status", "--porcelain", check=False):
        git(path, "add", "-A")
        git(path, *(BOT + ["commit", "-q", "-m", "hub: work of %s" % name]))


def squash_into(top, branch):
    """Apply the branch as staged (uncommitted) changes in the main checkout."""
    r = subprocess.run(["git", "-C", top, "merge", "--squash", branch], capture_output=True, text=True)
    if r.returncode != 0:
        subprocess.run(["git", "-C", top, "reset", "--merge"], capture_output=True)
        raise GitError((r.stdout + r.stderr).strip())
    return git(top, "diff", "--cached", "--stat")


def remove(top, path, branch):
    if os.path.isdir(path):
        git(top, "worktree", "remove", "--force", path, check=False)
    git(top, "worktree", "prune", check=False)
    git(top, "branch", "-D", branch, check=False)
