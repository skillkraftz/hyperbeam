"""Lab runs must not leave things behind: close stops a worker's lab runs, old runs are reaped, a run's temp files go with it, a full /tmp is reported.
Runs in the lab: hyperbeam lab run --why "tests" -- uv run --quiet --with textual python3 -m unittest discover -s tests"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from common import hb

NOW = time.time()


class CloseStopsLabRuns(unittest.TestCase):
    RUNS = [{"id": "a1", "project": "dash", "start": NOW - 3600}, {"id": "b2", "project": "dash--feat", "start": NOW - 60},
            {"id": "c3", "project": "dashboard", "start": NOW}, {"id": "d4", "project": "other", "start": NOW}]

    def test_matches_the_project_and_its_worktree_copies_only(self):
        self.assertEqual([r["id"] for r in hb.lab_runs_of(self.RUNS, "dash")], ["a1", "b2"])

    def test_dry_run_lists_and_stops_nothing(self):
        out = []
        with mock.patch.object(hb, "lab_ready", return_value=None), mock.patch.object(hb, "lab_runs", return_value=self.RUNS), mock.patch.object(hb, "lab_py") as py:
            n = hb.stop_worker_lab_runs("dash", out.append, dry_run=True)
        self.assertEqual(n, 2)
        py.assert_not_called()
        self.assertTrue(any("dash--feat" in l for l in out))

    def test_stops_and_reports(self):
        out = []
        with mock.patch.object(hb, "lab_ready", return_value=None), mock.patch.object(hb, "lab_runs", return_value=self.RUNS), \
                mock.patch.object(hb, "lab_py", return_value={"stopped": ["a1", "b2"], "killed": 5}) as py:
            n = hb.stop_worker_lab_runs("dash", out.append)
        self.assertEqual(n, 2)
        self.assertEqual(py.call_args.args[0], "stopids")
        self.assertEqual(sorted(py.call_args.args[1:]), ["a1", "b2"])
        self.assertTrue(any("2 lab run" in l for l in out))

    def test_nothing_when_the_lab_is_not_usable(self):
        with mock.patch.object(hb, "lab_ready", return_value="no lab"), mock.patch.object(hb, "lab_py") as py:
            self.assertEqual(hb.stop_worker_lab_runs("dash", lambda m: None), 0)
        py.assert_not_called()

    def test_close_calls_it(self):
        self.assertIn("stop_worker_lab_runs(", hb_source("cmd_close"))


def hb_source(fn):
    import inspect
    return inspect.getsource(getattr(hb, fn))


class LabPy(unittest.TestCase):
    """The hblab-side script, run as this user against a throwaway home."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        for d in ("runs", "rt", "tmux", "tmp"):
            (self.home / d).mkdir()
        self.kids = []
        self.addCleanup(lambda: [(k.kill(), k.wait()) for k in self.kids])

    def py(self, *args):
        code = hb.LAB_PY.replace('"/srv/hblab"', repr(str(self.home)))
        r = subprocess.run([sys.executable, "-c", code, *args], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout) if r.stdout.strip() else None

    def run_record(self, rid, age_h, keep=False):
        k = subprocess.Popen(["sleep", "60"], env={**os.environ, "HB_RUN_ID": rid})
        self.kids.append(k)
        (self.home / "tmp" / rid).mkdir()
        (self.home / "tmp" / rid / "f").write_text("x")
        rec = dict(id=rid, project="p", why="w", command="c", cwd="/", pgid=k.pid, start=time.time() - age_h * 3600)
        if keep:
            rec["keep"] = True
        (self.home / "runs" / f"{rid}.json").write_text(json.dumps(rec))
        return k

    def test_reap_stops_old_runs_not_young_or_kept(self):
        old, young, kept = self.run_record("aaaaaaa1", 7), self.run_record("aaaaaaa2", 1), self.run_record("aaaaaaa3", 9, keep=True)
        res = self.py("reap", str(6 * 3600))
        self.assertEqual([r["id"] for r in res["reaped"]], ["aaaaaaa1"])
        old.wait(timeout=10)
        self.assertIsNone(young.poll())
        self.assertIsNone(kept.poll())
        self.assertFalse((self.home / "tmp" / "aaaaaaa1").exists())
        self.assertTrue((self.home / "tmp" / "aaaaaaa2").exists())

    def test_done_removes_the_runs_tmp(self):
        self.run_record("bbbbbbb1", 0)
        self.py("done", "bbbbbbb1")
        self.assertFalse((self.home / "tmp" / "bbbbbbb1").exists())

    def test_clean_removes_tmp_of_dead_runs_only(self):
        self.run_record("ccccccc1", 0)
        (self.home / "tmp" / "ccccccc2").mkdir()
        self.py("clean")
        self.assertTrue((self.home / "tmp" / "ccccccc1").exists())
        self.assertFalse((self.home / "tmp" / "ccccccc2").exists())


class RunEnv(unittest.TestCase):
    def run_lab(self, **kw):
        envs = []

        class P:
            stdout = []
            def wait(self):
                return 0

        def popen(cmd, *a, **k):
            envs.append(list(cmd))
            return P()
        ns = types.SimpleNamespace(action="run", dir=tempfile.mkdtemp(), name=None, why="t", fresh=False, timeout=5, cmd=["--", "true"], quiet=True, **kw)
        ok = subprocess.CompletedProcess([], 0, "", "")
        with mock.patch.object(hb.subprocess, "run", return_value=ok), mock.patch.object(hb.subprocess, "Popen", popen), mock.patch.object(hb, "lab_xvfb", return_value=True), \
                mock.patch.object(hb, "lab_ready", return_value=None), mock.patch.object(hb, "lab_ensure_shims"), mock.patch.object(hb, "lab_py") as py, \
                mock.patch.object(hb, "lab_log_run"), mock.patch.object(hb, "lab_path_deps", return_value=[]):
            self.assertEqual(hb.cmd_lab(ns), 0)
        return envs[0], py

    def test_tmpdir_is_per_run_under_the_lab_and_reaped_first(self):
        cmd, py = self.run_lab()
        t = next(c for c in cmd if c.startswith("TMPDIR="))
        rid = next(c for c in cmd if c.startswith("HB_RUN_ID=")).split("=")[1]
        self.assertEqual(t, f"TMPDIR={hb.LAB_HOME}/tmp/{rid}")
        self.assertEqual(py.call_args_list[0].args[0], "reap")      # before the run
        self.assertEqual(py.call_args_list[-1].args, ("done", rid))

    def test_keep_is_recorded(self):
        cmd, _ = self.run_lab(keep=True)
        self.assertIn("HB_RUN_KEEP=1", cmd)
        cmd, _ = self.run_lab(keep=False)
        self.assertNotIn("HB_RUN_KEEP=1", cmd)


class TmpHealth(unittest.TestCase):
    def sv(self, files, ffree, blocks=1000, bavail=900):
        return types.SimpleNamespace(f_files=files, f_ffree=ffree, f_blocks=blocks, f_bavail=bavail, f_frsize=4096)

    def test_quiet_when_there_is_room(self):
        self.assertIsNone(hb.tmp_warning(statvfs=lambda p: self.sv(1000, 500)))

    def test_low_inodes_name_the_top_owners(self):
        w = hb.tmp_warning(statvfs=lambda p: self.sv(1000000, 0), owners=lambda p: {"hblab": (900000, 10**6), "andy": (90000, 10**9)})
        self.assertIn("inodes", w)
        self.assertIn("0%", w)
        self.assertIn("hblab 900000", w)
        self.assertLess(w.index("hblab"), w.index("andy"))

    def test_low_space(self):
        w = hb.tmp_warning(statvfs=lambda p: self.sv(1000, 500, 1000, 50), owners=lambda p: {"andy": (10, 5 * 2**30), "hblab": (900, 2**20)})
        self.assertIn("space", w)
        self.assertLess(w.index("andy"), w.index("hblab"))

    def test_pace_reports_and_pastes_it_once_a_day(self):
        pasted, out = [], []
        with mock.patch.object(hb, "listen_log", lambda m: None), mock.patch.object(hb, "tmp_warning", return_value="/tmp has 0% inodes free (hblab 9)"):
            st = {}
            msgs = hb.pace_run(now=NOW, rl={"at": NOW - 60}, state=st, paste=lambda t: pasted.append(t) or True, say=lambda t: None, out=out.append)
            hb.pace_run(now=NOW, rl={"at": NOW - 60}, state=st, paste=lambda t: pasted.append(t) or True, say=lambda t: None, out=out.append)
        self.assertEqual(len([p for p in pasted if "/tmp has" in p]), 1)
        self.assertIn("tmp", [m[0] for m in msgs])

    def test_shift_message_carries_it(self):
        with mock.patch.object(hb, "tmp_warning", return_value="/tmp has 3% space free (andy 2 GB)"), mock.patch.object(hb, "night_tickets", return_value=[]), \
                mock.patch.object(hb, "night_file", return_value=Path("/nonexistent")):
            self.assertIn("/tmp has 3% space free", hb.shift_message("night", "start"))
        with mock.patch.object(hb, "tmp_warning", return_value=None), mock.patch.object(hb, "night_tickets", return_value=[]), mock.patch.object(hb, "night_file", return_value=Path("/nonexistent")):
            self.assertNotIn("/tmp has", hb.shift_message("night", "start"))


if __name__ == "__main__":
    unittest.main()
