"""lab prune: the age rule, the keep-base rule, active runs, --dry-run. The lab pieces (copies, sudo, rm) are patched; runs in the lab."""
import unittest
from unittest import mock

from common import hb

NOW, DAY = 1_000_000_000, 86400


class Pick(unittest.TestCase):
    def test_age_keep_active(self):
        copies = [("old-stage", 100, NOW - 5 * DAY), ("new-stage", 100, NOW - 1 * DAY), ("jambeam", 100, NOW - 30 * DAY),
                  ("busy", 100, NOW - 30 * DAY), ("edge", 100, NOW - 3 * DAY)]
        got = [c[0] for c in hb.lab_prune_pick(copies, {"jambeam"}, {"busy"}, NOW, 3)]
        self.assertEqual(got, ["old-stage", "edge"])           # oldest first; exactly N days counts; base and active kept; recent kept
        self.assertEqual([c[0] for c in hb.lab_prune_pick(copies, {"jambeam"}, {"busy"}, NOW, 1)], ["old-stage", "edge", "new-stage"])

    def test_last_use_is_the_later_of_log_and_mtime(self):
        self.assertEqual(hb.lab_copy_last_use("a", 10, {"a": 50}), 50)
        self.assertEqual(hb.lab_copy_last_use("a", 60, {"a": 50}), 60)
        self.assertEqual(hb.lab_copy_last_use("b", 10, {}), 10)


class Prune(unittest.TestCase):
    def run_prune(self, dry):
        copies = [("stage-x", 3 * 2**20, NOW - 9 * DAY), ("dashbeam", 2**20, NOW - 40 * DAY), ("stage-y", 1024, NOW - 3600)]
        calls, out = [], []
        with mock.patch.object(hb, "lab_copies", return_value=copies), mock.patch.object(hb, "lab_run_log_last", return_value={}), \
             mock.patch.object(hb, "lab_runs", return_value=[]), mock.patch.object(hb, "lab_prune_keep", return_value={"dashbeam"}), \
             mock.patch.object(hb.time, "time", return_value=NOW), mock.patch.object(hb, "lab_sudo", side_effect=lambda *a: list(a)), \
             mock.patch.object(hb.subprocess, "run", side_effect=lambda cmd, **k: calls.append(cmd)):
            freed = hb.lab_prune(3, dry, say=out.append)
        return freed, calls, out

    def test_removes_only_old_non_base(self):
        freed, calls, out = self.run_prune(False)
        self.assertEqual(freed, 3 * 2**20)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][-1], "/srv/hblab/projects/stage-x")
        self.assertIn("removed stage-x  3.0 GB", out[0])
        self.assertIn("freed 3.0 GB in 1 copies", out[-1])

    def test_dry_run_deletes_nothing(self):
        freed, calls, out = self.run_prune(True)
        self.assertEqual(calls, [])
        self.assertTrue(out[0].startswith("would remove stage-x"))


class CachePrune(unittest.TestCase):
    def test_uv_cache_prune_runs_in_lab_home(self):
        calls = []
        with mock.patch.object(hb, "lab_sudo", side_effect=lambda *a: list(a)), \
             mock.patch.object(hb.subprocess, "run", side_effect=lambda cmd, **k: calls.append(cmd) or mock.Mock(stdout="", stderr="")):
            hb.lab_prune_caches(False, lambda m: None)
        prune_call = next(c for c in calls if "prune" in c)
        self.assertEqual(prune_call[:3], ["sh", "-c", prune_call[2]])
        self.assertIn("cd", prune_call[2])
        self.assertIn(str(hb.LAB_HOME), prune_call)


if __name__ == "__main__":
    unittest.main()
