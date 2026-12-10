"""Unit tests: worktree decision, tree tokens, keyboard navigation, git worktree flow."""
import importlib.machinery
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))
import hub_common as hc  # noqa: E402
import hub_worktree as hw  # noqa: E402

_loader = importlib.machinery.SourceFileLoader("hub_cli2", os.path.join(ROOT, "bin", "hub"))
_spec = importlib.util.spec_from_loader("hub_cli2", _loader)
hub = importlib.util.module_from_spec(_spec)
_loader.exec_module(hub)


class TestWorktreeDecision(unittest.TestCase):
    def test_auto_first_editor_shares_checkout(self):
        self.assertFalse(hw.decide("auto", True, False, 0))

    def test_auto_concurrent_editor_gets_worktree(self):
        self.assertTrue(hw.decide("auto", True, False, 1))

    def test_readonly_or_not_git_never(self):
        self.assertFalse(hw.decide("auto", True, True, 3))
        self.assertFalse(hw.decide("always", False, False, 3))
        self.assertFalse(hw.decide("always", True, True, 0))

    def test_explicit_modes(self):
        self.assertTrue(hw.decide("always", True, False, 0))
        self.assertFalse(hw.decide("never", True, False, 5))


class TestTreeTokens(unittest.TestCase):
    def test_tokens(self):
        self.assertEqual(hc.tree_tokens("supervisor", "w1:p1")["tree"], "◆")
        w = hc.tree_tokens("worker", "w1:p1")
        self.assertEqual((w["family"], w["depth"], w["tree"]), ("w1:p1", "1", "└─"))
        self.assertEqual(hc.tree_tokens("solo"), {"family": None, "depth": None, "tree": None})


class TestNav(unittest.TestCase):
    AGENTS = [{"pane_id": p} for p in ("w1:p1", "w1:p2", "w5:p1", "w2:p1", "w3:p1", "w1:p3")]
    PARENTS = {"w1:p2": "w1:p1", "w5:p1": "w1:p1", "w1:p3": "w2:p1"}
    CREATED = {"w1:p2": 1, "w5:p1": 2, "w1:p3": 3}

    def nav(self, cur, mode):
        return hub.nav_target(self.AGENTS, self.PARENTS, self.CREATED, cur, mode)

    def test_top_level_skips_workers(self):
        self.assertEqual(self.nav("w1:p1", "next"), "w2:p1")
        self.assertEqual(self.nav("w2:p1", "next"), "w3:p1")
        self.assertEqual(self.nav("w3:p1", "next"), "w1:p1")
        self.assertEqual(self.nav("w1:p1", "prev"), "w3:p1")

    def test_from_worker_moves_relative_to_its_supervisor(self):
        self.assertEqual(self.nav("w5:p1", "next"), "w2:p1")

    def test_worker_cycle_within_team(self):
        self.assertEqual(self.nav("w1:p1", "next-worker"), "w1:p2")
        self.assertEqual(self.nav("w1:p2", "next-worker"), "w5:p1")
        self.assertEqual(self.nav("w5:p1", "next-worker"), "w1:p2")
        self.assertEqual(self.nav("w1:p1", "prev-worker"), "w5:p1")

    def test_no_workers(self):
        self.assertIsNone(self.nav("w3:p1", "next-worker"))


class TestGitWorktreeFlow(unittest.TestCase):
    """Real git: exclude, plan, has_work, commit+squash, remove."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="hubwt-")
        g = ["git", "-C", self.d, "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q", self.d], check=True)
        with open(os.path.join(self.d, "a.txt"), "w") as f:
            f.write("one\n")
        subprocess.run(g + ["add", "-A"], check=True)
        subprocess.run(g + ["commit", "-qm", "init"], check=True)
        self.top = os.path.realpath(self.d)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_flow(self):
        self.assertEqual(os.path.realpath(hw.repo_top(self.d)), self.top)
        hw.ensure_excluded(self.top)
        hw.ensure_excluded(self.top)  # idempotent
        branch, path = hw.plan(self.top, "w1")
        subprocess.run(["git", "-C", self.top, "worktree", "add", "-q", "-b", branch, path], check=True)
        self.assertEqual(hw.git(self.top, "status", "--porcelain"), "")  # excluded
        self.assertEqual(os.path.realpath(hw.repo_top(path)), self.top)  # main checkout from inside
        self.assertFalse(hw.has_work(path, branch, self.top))
        with open(os.path.join(path, "b.txt"), "w") as f:
            f.write("two\n")
        self.assertTrue(hw.has_work(path, branch, self.top))
        hw.commit_pending(path, "w1")
        stat = hw.squash_into(self.top, branch)
        self.assertIn("b.txt", stat)
        self.assertEqual(hw.git(self.top, "diff", "--cached", "--name-only"), "b.txt")
        hw.remove(self.top, path, branch)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(hw.git(self.top, "branch", "--list", branch), "")
        self.assertNotEqual(hw.plan(self.top, "w1")[0], "")  # name reusable

    def test_not_a_repo(self):
        d = tempfile.mkdtemp()
        try:
            self.assertIsNone(hw.repo_top(d))
        finally:
            shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
