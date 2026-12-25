"""Stale worktree reasons in `status`, `tidy --old`, orphan worker state folders, the reports cache. Fake repos in temp folders; runs in the lab."""
import io
import json
import os
import subprocess
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from common import Repo, hb


class Stale(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.work = Path(tempfile.mkdtemp()) / "work"
        self.work.mkdir()
        self.data = Path(tempfile.mkdtemp())
        for k, v in (("WORK_ROOT", self.work), ("DATA_DIR", self.data), ("known_path", lambda n: self.repo.r)):
            self.addCleanup(setattr, hb, k, getattr(hb, k))
            setattr(hb, k, v)
        self.row = dict(name="r", path=str(self.repo.r), git=True, remote="x")

    def wt(self, name, branch="b"):
        d = self.work / name
        self.repo.git("worktree", "add", "-q", "-b", f"{branch}-{name}", str(d), "main")
        return d

    def commit_in(self, d, msg="x"):
        (d / f"{msg}.txt").write_text(msg)
        for c in (["add", "-A"], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", msg]):
            subprocess.run(["git", *c], cwd=d, check=True, capture_output=True)

    def status(self, running=frozenset()):
        out = io.StringIO()
        with mock.patch.object(hb, "scan", lambda: [self.row]), mock.patch.object(hb, "running_sessions", lambda: set(running)), redirect_stdout(out):
            hb.cmd_status(None)
        return out.getvalue()

    def tidy(self, **kw):
        out = io.StringIO()
        ns = dict(name=None, yes=False, remote=False, verbose=False, no_fetch=True, old=None)
        ns.update(kw)
        with mock.patch.object(hb, "scan", lambda: [self.row]), mock.patch.object(hb, "running_sessions", lambda: set()), redirect_stdout(out):
            hb.cmd_tidy(types.SimpleNamespace(**ns))
        return out.getvalue()

    def test_status_gives_the_reason_and_the_size_in_one_line(self):
        dirty = self.wt("dirty")
        (dirty / "u.txt").write_text("u")
        unpushed = self.wt("unpushed")
        self.commit_in(unpushed)
        pushed = self.wt("pushed")
        self.commit_in(pushed, "other")
        subprocess.run(["git", "push", "-q", "origin", "b-pushed"], cwd=pushed, check=True)
        self.repo.git("fetch", "-q")
        merged = self.wt("merged")
        det = self.work / "det"
        self.repo.git("worktree", "add", "-q", "--detach", str(det), "main")
        lines = {Path(l.split()[2]).name: l for l in self.status().splitlines() if l.startswith("stale worktree")}
        self.assertIn("dirty: 1 files", lines["dirty"])
        self.assertIn("not pushed: 1 commits", lines["unpushed"])
        self.assertIn("branch b-pushed not merged", lines["pushed"])
        self.assertIn("branch b-merged merged, clean", lines["merged"])
        self.assertIn("no branch", lines["det"])
        for l in lines.values():
            self.assertRegex(l, r"; [\d.]+ (B|KB|MB|GB)\)$")

    def test_old_lists_everything_but_removes_only_clean_ones_with_yes(self):
        dirty = self.wt("dirty")
        (dirty / "u.txt").write_text("u")
        unpushed = self.wt("unpushed")
        self.commit_in(unpushed)
        clean = self.wt("clean")
        out = self.tidy(old=-1, yes=True)                  # -1 days: everything counts as old
        self.assertTrue(dirty.exists() and unpushed.exists())
        self.assertFalse(clean.exists())
        self.assertIn(f"kept {dirty}", out)
        self.assertIn(f"look: git -C {dirty} status", out)
        self.assertIn(f"kept {unpushed}", out)
        self.assertIn("removed", out)
        self.assertIn("b-unpushed", self.repo.git("branch"))        # the branch stays

    def test_old_without_yes_deletes_nothing_and_recent_ones_are_not_listed(self):
        clean = self.wt("clean")
        out = self.tidy(old=-1)
        self.assertTrue(clean.exists())
        self.assertIn(f"removable {clean}", out)
        out = self.tidy(old=1)                              # just made: not older than a day
        self.assertIn("0 worktrees", out)
        self.assertNotIn(str(clean), out)

    def test_old_skips_a_project_with_a_worker(self):
        self.wt("clean")
        rows = [self.row]
        with mock.patch.object(hb, "running_sessions", lambda: {"claude-r"}):
            self.assertEqual(hb.old_worktrees(rows, -1, {"claude-r"}), [])

    def test_loose_files_are_listed_and_deleted_only_with_yes_and_old(self):
        (self.work / "body.md").write_text("x" * 2000)
        (self.work / "pic.png").write_bytes(b"png")
        out = self.tidy()                                   # no --old: not mentioned
        self.assertNotIn("body.md", out)
        out = self.tidy(old=-1)
        self.assertIn("body.md (2.0 KB", out)
        self.assertTrue((self.work / "body.md").exists())
        out = self.tidy(old=1, yes=True)                    # newer than a day: kept
        self.assertTrue((self.work / "body.md").exists())
        self.tidy(old=-1, yes=True)
        self.assertFalse((self.work / "body.md").exists() or (self.work / "pic.png").exists())

    def test_tidy_no_fetch_does_not_fetch(self):
        calls = []
        real = hb._g
        with mock.patch.object(hb, "_g", lambda p, *a: (calls.append(a), real(p, *a))[1]):
            self.tidy(no_fetch=True)
            self.assertFalse([c for c in calls if c[:1] == ("fetch",)])
            self.tidy(no_fetch=False)
            self.assertTrue([c for c in calls if c[:1] == ("fetch",)])

    def test_one_status_per_worktree_in_tidy_plan(self):
        d = self.wt("dirty")
        (d / "u.txt").write_text("u")
        calls = []
        real = hb._g
        with mock.patch.object(hb, "_g", lambda p, *a: (calls.append((str(p), a)), real(p, *a))[1]):
            plan = hb.tidy_plan(self.repo.r, fetch=False)
        self.assertEqual(len([c for c in calls if c[0] == str(d) and c[1][0] == "status"]), 1)
        self.assertIn("dirty, 1 files changed", plan["skipped"][0][1])

    def test_orphan_worker_state_is_removed_with_a_report_and_kept_without(self):
        pd = hb.project_dir("r")
        for label in ("done", "lost", "alive"):
            (pd / f"worker-{label}").mkdir()
            (pd / f"worker-{label}" / "started.json").write_text("{}")
        (pd / "worker").mkdir()
        (pd / "reports").mkdir()
        (pd / "reports" / "2026-12-25-100000-task@done.md").write_text("# t\n")
        out = self.status(running={"claude-r-alive"})
        self.assertFalse((pd / "worker-done").exists())
        self.assertTrue((pd / "worker-lost").exists())
        self.assertTrue((pd / "worker-alive").exists())
        self.assertTrue((pd / "worker").exists())
        self.assertIn("removed worker state", out)
        self.assertIn(f"orphan worker state {pd / 'worker-lost'}", out)


class ReportsCache(unittest.TestCase):
    def test_cache_gives_the_same_stats_and_parses_a_file_once(self):
        data = Path(tempfile.mkdtemp())
        t = data / "t.jsonl"
        recs = [{"type": "assistant", "timestamp": "2026-11-16T10:01:00+00:00", "message": {"id": "a", "usage": {"input_tokens": 1, "output_tokens": 2}}}]
        t.write_text("\n".join(json.dumps(r) for r in recs))
        with mock.patch.object(hb, "DATA_DIR", data):
            first = hb.cached_transcript_stats([str(t), str(data / "missing")])
            with mock.patch.object(hb, "transcript_stats", side_effect=AssertionError("parsed again")):
                again = hb.cached_transcript_stats([str(t), str(data / "missing")])
            self.assertEqual(first, again)
            self.assertEqual(first[str(t)], hb.transcript_stats(str(t)))
            self.assertIsNone(first[str(data / "missing")])
            t.write_text(t.read_text() + "\n" + json.dumps({"type": "assistant", "message": {"id": "b", "usage": {"output_tokens": 5}}}))
            self.assertEqual(hb.cached_transcript_stats([str(t)])[str(t)][3], 2)      # the file changed: parsed again


if __name__ == "__main__":
    unittest.main()
