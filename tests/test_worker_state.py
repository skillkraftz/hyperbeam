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
        names = ("DATA_DIR", "session_exists", "pane_dead", "pane_tail", "pane_idle")
        old = {k: getattr(hb, k) for k in names}
        self.real_idle = hb.pane_idle
        self.addCleanup(lambda: [setattr(hb, k, v) for k, v in old.items()])
        hb.DATA_DIR = self.tmp
        hb.session_exists = lambda s: True
        hb.pane_dead = lambda s: False
        hb.pane_idle = lambda s: 0
        self.pane = "$ \n"
        hb.pane_tail = lambda target, n=50: self.pane
        self.screen = ""
        self.addCleanup(setattr, hb, "tmux", hb.tmux)
        hb.tmux = lambda *a, **k: types.SimpleNamespace(stdout=self.screen, returncode=0)
        hb._FOOTER_SEEN.clear()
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

    def test_background_task_or_monitor_means_working(self):
        # footers as captured from real Claude Code panes
        for line in ("  ⏵⏵ bypass permissions on · 1 shell · ↓ to manage", "  ⏵⏵ auto mode on · 3 shells · esc to interrupt · ↓ to manage",
                     "  ⏵⏵ bypass permissions on · 1 monitor · ↓ to manage", "  ⏵⏵ bypass permissions on · 2 shells, 1 monitor"):
            self.pane = "answer\n" + line + "\n"
            self.assertEqual(self.state(), "working", line)
            self.assertIn("background", hb.worker_state("proj")[1])
        self.pane = "all done, 3 files changed\n"
        self.assertEqual(self.state(), "finished")

    def test_esc_to_interrupt_on_screen_means_working_although_stop_fired(self):
        self.screen = "● thinking\n  ⏵⏵ bypass permissions on · esc to interrupt\n"
        self.assertEqual(self.state(), "working")
        self.screen = "all done\n  ⏵⏵ bypass permissions on\n"
        self.assertEqual(self.state(), "finished")

    def test_background_shell_idle_limit_needs_an_unchanged_footer(self):
        self.pane = "answer\n  ⏵⏵ bypass permissions on · 1 shell · ↓ to manage\n"
        hb.pane_idle = lambda s: 99999                       # silence alone is not enough: the shell may be building quietly
        now = [1000.0]
        with mock.patch.object(hb.time, "time", lambda: now[0]):
            self.assertEqual(self.state(), "working")        # first look at this footer
            now[0] += hb.BACKGROUND_IDLE - 1
            self.assertEqual(self.state(), "working")
            self.pane = "answer\n  ⏵⏵ bypass permissions on · 2 shells · ↓ to manage\n"     # the footer changed: counting restarts
            now[0] += 5
            self.assertEqual(self.state(), "working")
            now[0] += hb.BACKGROUND_IDLE - 1
            self.assertEqual(self.state(), "working")
            now[0] += 2
            self.assertEqual(self.state(), "finished")       # unchanged for 10 minutes: stray

    def test_pane_idle_reads_tmux_window_activity(self):
        class R: stdout = "1000\n"
        old, idle = hb.tmux, self.real_idle
        self.addCleanup(setattr, hb, "tmux", old)
        hb.tmux = lambda *a, **k: R()
        with mock.patch.object(hb.time, "time", lambda: 1700.0):
            self.assertEqual(idle("claude-proj"), 700)
        R.stdout = "\n"
        self.assertEqual(idle("claude-proj"), 0)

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
