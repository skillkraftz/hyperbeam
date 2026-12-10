"""worker_state: a finished worker is not "finished" right after `send` until Claude took the prompt, nor while a background task or monitor still runs.
Runs in the lab: `hyperbeam hyperbeam test`."""
import json
import os
import shutil
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from common import hb


class WorkerState(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        names = ("DATA_DIR", "session_exists", "pane_dead", "pane_tail", "bg_procs")
        old = {k: getattr(hb, k) for k in names}
        self.addCleanup(lambda: [setattr(hb, k, v) for k, v in old.items()])
        hb.DATA_DIR = self.tmp
        hb.session_exists = lambda s: True
        hb.pane_dead = lambda s: False
        self.pane = "$ \n"
        hb.pane_tail = lambda target, n=50: self.pane
        self.screen = ""
        self.procs = []                                    # fake /proc data: (pid, starttime, cpu ticks, is_listener)
        hb.bg_procs = lambda name: self.procs
        self.addCleanup(setattr, hb, "tmux", hb.tmux)
        hb.tmux = lambda *a, **k: types.SimpleNamespace(stdout=self.screen, returncode=0)
        self.wd = hb.worker_dir("proj")
        self.rec = {"time": time.time() - 100, "reported": time.time() - 50}
        self.set("waiting finished responding\n")

    def set(self, txt, **rec):
        self.rec.update(rec)
        (self.wd / "started.json").write_text(json.dumps(self.rec))
        (self.wd / "claude").write_text(txt)

    def state(self):
        return hb.worker_state("proj")[0]

    def test_plain_finished(self):
        self.assertEqual(self.state(), "finished")

    def test_old_stop_after_send_is_not_the_answer(self):
        self.set("waiting finished responding\n", sent=time.time())      # a stale Stop overwrote send's "working" before Claude took the prompt
        self.assertEqual(self.state(), "working")
        self.set("waiting finished responding\n", prompted=time.time() + 1)
        self.assertEqual(self.state(), "finished")

    def test_background_shells_do_not_keep_a_finished_worker_working(self):
        # footers as captured from real Claude Code panes: no process busy and the pane quiet, so the worker is done; the detail says what still runs
        for line, n in (("  ⏵⏵ bypass permissions on · 1 shell · ↓ to manage", 1), ("  ⏵⏵ auto mode on · 3 shells · esc to interrupt · ↓ to manage", 3),
                        ("  ⏵⏵ bypass permissions on · 1 monitor · ↓ to manage", 1), ("  ⏵⏵ bypass permissions on · 2 shells, 1 monitor", 3)):
            self.pane = "answer\n" + line + "\n"
            hb.worker_state("proj")
            self.age(hb.BG_IDLE + hb.BG_PANE_BUSY)
            st, detail, _ = hb.worker_state("proj")
            self.assertEqual(st, "finished", line)
            self.assertEqual(hb.background_count("proj"), n, line)
            self.assertIn(f"{n} background", detail)
        self.pane = "all done, 3 files changed\n"
        self.assertEqual(hb.worker_state("proj"), ("finished", "", self.rec))

    def age(self, secs):
        """Move the idle clocks back (the processes' last CPU, the pane's last change) as if `secs` had passed."""
        f = self.wd / "bgstate.json"
        d = json.loads(f.read_text())
        d["pane"]["since"] -= secs
        for v in d["procs"].values():
            v["active"] -= secs
        f.write_text(json.dumps(d))

    FOOT = "  ⏵⏵ bypass permissions on · 1 shell · ↓ to manage\n"

    def test_busy_test_run_with_a_silent_pane_is_not_done(self):
        # a lab run writes to a file: the pane stays the same for many minutes, the process is what shows work
        self.pane = "I'm waiting on the lab run\n" + self.FOOT
        self.procs = [(10, "5", 100, False)]
        self.assertEqual(self.state(), "working")
        self.age(hb.BG_IDLE + 100)                                      # silent pane for ages, but the ticks grow
        self.procs = [(10, "5", 400, False)]
        self.assertEqual(self.state(), "working")
        self.age(hb.BG_IDLE - 20)
        self.assertEqual(self.state(), "working")                       # no CPU for less than 3 min
        self.age(30)
        self.assertEqual(hb.worker_state("proj")[:2], ("finished", "done (1 background shell(s) still running)"))   # stuck without CPU for 3 min

    def test_idle_server_is_done(self):
        self.pane = "PR opened\n" + self.FOOT
        self.procs = [(20, "7", 50, True)]
        self.assertEqual(self.state(), "working")                       # the pane was only just first seen
        self.age(hb.BG_PANE_BUSY + 1)
        self.assertEqual(hb.worker_state("proj")[:2], ("finished", "done (1 background shell(s) still running)"))
        self.procs = [(20, "7", 9999, True), (21, "8", 1, False)]       # a listener burning CPU does not count, a new busy process does
        self.assertEqual(self.state(), "working")

    def test_changing_pane_is_an_extra_working_signal(self):
        self.procs = [(20, "7", 50, True)]
        self.pane = "a\n" + self.FOOT
        self.state()
        self.age(hb.BG_PANE_BUSY + 1)
        self.assertEqual(self.state(), "finished")
        self.pane = "b\n" + self.FOOT
        self.assertEqual(self.state(), "working")

    def test_busy_run_finishes_and_the_worker_resumes(self):
        self.pane = "waiting\n" + self.FOOT
        self.procs = [(10, "5", 100, False)]
        self.assertEqual(self.state(), "working")
        self.set("working\n")                                          # run ended, Claude resumed
        self.procs = []
        self.pane = "  ⏵⏵ bypass permissions on · esc to interrupt\n"
        self.assertEqual(self.state(), "working")
        self.set("waiting finished responding\n")                      # its next turn ends, no shells
        self.pane = "PR opened\n  ⏵⏵ bypass permissions on\n"
        self.assertEqual(hb.worker_state("proj")[:2], ("finished", ""))
        self.assertFalse((self.wd / "bgstate.json").exists())

    def test_esc_to_interrupt_on_screen_means_working_although_stop_fired(self):
        self.screen = "● thinking\n  ⏵⏵ bypass permissions on · esc to interrupt\n"
        self.assertEqual(self.state(), "working")
        self.screen = "all done\n  ⏵⏵ bypass permissions on\n"
        self.assertEqual(self.state(), "finished")

    def test_summaries_and_stale_done_lines_are_not_background_tasks(self):
        for line in ("  Ran 5 shell commands", "● Running 1 shell command…", "✻ Cogitated for 46s · done 3:38 AM · 1 shell still running",
                     "  ⏵⏵ bypass permissions on (shift+tab to cycle) · esc to interrupt · ← for agents"):
            self.pane = line + "\n" if "⏵" in line else line + "\n  ⏵⏵ bypass permissions on (shift+tab to cycle)\n"
            self.assertEqual(self.state(), "finished", line)

    def test_prompt_hook_records_prompted_only_for_the_workers_session(self):
        import io, sys
        os.environ["HB_STATE"] = str(self.wd)
        self.addCleanup(os.environ.pop, "HB_STATE", None)
        old = sys.stdin
        self.addCleanup(setattr, sys, "stdin", old)
        for sid, expect in (("A", True), ("nested", False)):
            self.rec.pop("prompted", None)
            self.set("working\n")
            sys.stdin = io.StringIO(json.dumps({"session_id": sid}))
            hb.cmd_worker_prompt(None)
            self.assertEqual("prompted" in json.loads((self.wd / "started.json").read_text()), expect, sid)


if __name__ == "__main__":
    unittest.main()


class LabStopNote(unittest.TestCase):
    def test_timeout_and_kill_get_the_note(self):
        for rc in (124, 137):
            self.assertIn("stopped after 60 s", hb.lab_stop_note(rc, 60))
        for rc in (0, 1, 2, 143):
            self.assertEqual(hb.lab_stop_note(rc, 60), "")
