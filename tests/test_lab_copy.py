"""The lab keeps one copy per checkout: the main checkout keeps the project's name, each worktree gets its own (an rsync --delete from one must not
rewrite the tree under a run from another). Runs in the lab (git is there)."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from common import hb


class LabCopyName(unittest.TestCase):
    def test_main_and_worktrees(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t) / "widget"
            repo.mkdir()
            g = lambda *a, cwd=repo: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)
            g("init", "-q", "-b", "main")
            g("commit", "-q", "--allow-empty", "-m", "x")
            wa, wb = Path(t) / "branch-a", Path(t) / "branch-b"
            g("worktree", "add", "-q", str(wa), "-b", "a")
            g("worktree", "add", "-q", str(wb), "-b", "b")
            self.assertEqual(hb.lab_copy_name(repo.resolve()), "widget")
            na, nb = hb.lab_copy_name(wa.resolve()), hb.lab_copy_name(wb.resolve())
            self.assertEqual(na, "widget--branch-a")
            self.assertNotEqual(na, nb)
            self.assertEqual(hb.lab_project_name(wa.resolve()), "widget")      # the project (runs list, stop) is still the main checkout's name

    def test_not_a_repo(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(hb.lab_copy_name(Path(t).resolve()), Path(t).resolve().name)


if __name__ == "__main__":
    unittest.main()
