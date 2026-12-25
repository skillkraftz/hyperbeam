"""worker_state: a finished worker is not "finished" right after `send` until Claude took the prompt, nor while a background task or monitor still runs.
Runs in the lab: `hyperbeam hyperbeam test`."""
import contextlib
import io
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
        self.rec = {"time": time.time() - 100, "prompted": time.time() - 99, "reported": time.time() - 50}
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

    def test_busy_process_with_a_pane_silent_for_10_minutes_is_done(self):
        self.pane = "final message\n" + self.FOOT
        self.procs = [(10, "5", 100, False)]
        self.assertEqual(self.state(), "working")
        self.age(hb.BG_DONE_AFTER - 30)
        self.procs = [(10, "5", 900, False)]                            # ticks keep moving
        self.assertEqual(self.state(), "working")                       # silent for less than 10 minutes
        self.age(60)
        self.procs = [(10, "5", 1900, False)]
        self.assertEqual(hb.worker_state("proj")[:2], ("finished", "done (1 background shell(s) still running, still using CPU)"))
        self.pane = "something new\n" + self.FOOT                      # the pane moved again: working
        self.assertEqual(self.state(), "working")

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

    RULE = "\u2500" * 60
    IDLE_BOX = RULE + "\n\u276f \n" + RULE + "\n  andy@xps:/home/andy/projects/hyperbeam\n  \u23f5\u23f5 bypass permissions on (shift+tab to cycle)\n"

    def test_quoted_hint_in_the_last_message_is_not_working(self):
        """The real cause of a 90-minute busy worker: the final message quoted the hint as prose and the whole screen was searched."""
        self.screen = ("\u25cf Done. Until it is merged my message must not contain the phrase esc to interrupt, so I wrote it\n"
                       "  differently; the old check matched esc to interrupt anywhere on screen.\n\n" + self.IDLE_BOX)
        self.assertFalse(hb.status_line_working(self.screen))
        self.pane = "final\n"
        self.assertEqual(self.state(), "finished")

    def test_real_spinner_above_the_box_is_working(self):
        spin = "* Thundering\u2026 (2s \u00b7 \u2193 119 tokens \u00b7 esc to interrupt)\n\n"
        self.assertTrue(hb.status_line_working("\u25cf did a thing\n\n" + spin + self.IDLE_BOX))
        self.screen = "\u25cf did a thing\n\n" + spin + self.IDLE_BOX
        self.assertEqual(self.state(), "working")

    def test_footer_hint_under_the_box_is_working(self):
        box = self.IDLE_BOX.replace("(shift+tab to cycle)", "(shift+tab to cycle) \u00b7 esc to interrupt \u00b7 \u2190 for agents")
        self.assertTrue(hb.status_line_working("* Thundering\u2026 (2s)\n\n" + box))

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

    IMPORTS = ("\u2500" * 40 + "\n Allow external CLAUDE.md file imports?\n\n This project's CLAUDE.md imports files outside the current working directory. Never allow this for third-party"
               " repositories.\n\n \u276f 1. Yes, allow external imports\n   2. No, disable external imports\n\n Enter to confirm \u00b7 Esc to cancel\n")
    PERMISSION = ("\u276f fix the thing\n\u25cf Bash(rm x)\n" + "\u2500" * 40 + "\n Bash command\n\n   rm x\n\n Do you want to proceed?\n   1. Yes\n \u276f 2. Yes, and don't ask again\n   3. No\n\n Esc to cancel\n")
    BOX = "\n" + "\u2500" * 40 + "\n\u276f\xa0\n" + "\u2500" * 40 + "\n  \u23f5\u23f5 bypass permissions on\n"

    def test_question_text(self):
        self.assertEqual(hb.pane_question(self.IMPORTS), "Allow external CLAUDE.md file imports?")
        self.assertEqual(hb.pane_question(self.PERMISSION), "Do you want to proceed?")
        self.assertEqual(hb.pane_question("Pick a theme\n\u276f Dark\n  Light\nEnter to select"), "Pick a theme")
        for screen in ("", "$ ", "\u25cf Steps:\n  1. read\n  2. write\n", "\u25cf Do you want to proceed?\n  1. yes\n  2. no" + self.BOX,      # an answer, with the empty input box under it
                       "Do you want to proceed?\n\u276f 1. Yes\n  2. No\n  esc to interrupt\n"):
            self.assertEqual(hb.pane_question(screen), "", screen)

    def test_a_question_without_a_hook_is_blocked_after_a_minute(self):
        self.set("working\n")
        self.screen = self.IMPORTS
        self.assertEqual(self.state(), "working")                      # first seen now
        f = self.wd / "stuck.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), "since": time.time() - hb.STUCK_AFTER - 1}))
        self.assertEqual(hb.worker_state("proj")[:2], ("blocked", "Claude Code asks: Allow external CLAUDE.md file imports?"))
        f.write_text(json.dumps({"q": "Allow external CLAUDE.md file imports?", "since": time.time() - 9000, "seen": time.time() - 8000}))
        self.assertEqual(self.state(), "working")                      # an old look says nothing about now
        self.screen = "\u25cf thinking\n  esc to interrupt\n"          # answered: it works again, and the clock is gone
        self.assertEqual(self.state(), "working")
        self.assertFalse(f.exists())

    def test_one_look_is_enough_when_the_pane_has_been_silent(self):
        self.set("working\n")
        self.screen = self.IMPORTS
        with mock.patch.object(hb, "pane_quiet", lambda s: 7200):
            self.assertEqual(self.state(), "blocked")
            self.screen = "\u25cf Bash(long build)\n" + self.BOX
            self.assertEqual(self.state(), "working")                  # silent, but nothing is asked

    def test_no_prompt_taken_90_s_after_the_start_is_blocked(self):
        self.rec.pop("prompted")
        self.set("working\n", time=time.time() - 80)
        self.assertEqual(self.state(), "working")
        self.set("working\n", time=time.time() - 95)
        st, detail, _ = hb.worker_state("proj")
        self.assertEqual(st, "blocked")
        self.assertIn("not taken its prompt", detail)
        self.screen = "  esc to interrupt\n"
        self.assertEqual(self.state(), "working")
        self.screen = ""
        (self.wd / "session_id").write_text("s")                       # the prompt hook ran
        self.assertEqual(self.state(), "working")

    def test_status_and_wait_say_stuck(self):
        self.set("working\n")
        self.screen = self.IMPORTS
        self.pane = "Allow external?\nlast pane line"
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(hb, "pane_quiet", lambda s: 7200), mock.patch.object(hb, "scan", lambda: [{"name": "proj"}]), mock.patch.object(hb, "running_slots", lambda n: []), \
                mock.patch.object(hb, "running_sessions", lambda: {"proj", "claude-proj"}), mock.patch.object(hb, "load_manifests", lambda: {}), contextlib.redirect_stdout(out):
            hb.cmd_status(None)
            self.assertIn("worker stuck (Claude Code asks: Allow external CLAUDE.md file imports?)", out.getvalue())
            self.assertEqual(hb.project_json("proj", {}, "/nonexistent", {"claude-proj"}, None)["stuck"], [{"worker": "proj", "why": "Claude Code asks: Allow external CLAUDE.md file imports?"}])
            self.assertEqual(hb.cmd_wait(types.SimpleNamespace(names=["proj"], timeout=5)), 2)
        self.assertIn("last pane line", out.getvalue())
        self.screen = "  esc to interrupt\n"
        with mock.patch.object(hb, "pane_quiet", lambda s: 25 * 60), mock.patch.object(hb, "WAIT_POLL", 0.05), contextlib.redirect_stderr(err):
            self.assertEqual(hb.cmd_wait(types.SimpleNamespace(names=["proj"], timeout=0.1)), 1)
        self.assertIn("still working: proj (pane last changed 25m ago)", err.getvalue())

    SUGGEST = "\u2500" * 40 + "\n\u276f \x1b[2mFix the false blocked in wait and the stenographr restart\x1b[22m\n" + "\u2500" * 40 + "\n  \u23f5\u23f5 bypass permissions on\n"

    def test_idle_prompt_with_a_suggestion_and_a_report_is_done(self):
        self.screen = self.pane = self.SUGGEST
        # `send` was followed by a Stop whose report is newer, but the `prompted` write was lost: still done
        self.set("waiting finished responding\n", sent=time.time() - 40, prompted=0, report="r.md", reported=time.time() - 10)
        self.assertEqual(hb.worker_state("proj")[:2], ("finished", ""))

    def test_waiting_hook_state_with_esc_to_interrupt_or_no_question_is_working(self):
        self.set("waiting needs your input or permission\n")
        self.screen = "\u25cf Bash(sleep 600)\n  esc to interrupt\n"
        self.assertEqual(hb.worker_state("proj")[0], "working")
        self.screen = self.BOX                              # the prompt was answered, nothing is asked
        self.assertEqual(hb.worker_state("proj")[0], "working")
        self.screen = self.PERMISSION                       # a real question stands there
        self.assertEqual(hb.worker_state("proj")[0], "blocked")

    def test_started_json_is_written_through_a_rename(self):
        f = self.wd / "x.json"
        seen = []
        real = os.replace
        with mock.patch.object(os, "replace", lambda a, b: (seen.append((Path(a).read_text(), Path(a).name != f.name)), real(a, b))[1]):
            hb.write_json_atomic(f, {"a": 1})
        self.assertEqual(seen, [('{"a": 1}', True)])        # the data was complete in the temp file before it got the real name
        self.assertEqual(json.loads(f.read_text()), {"a": 1})
        self.assertEqual([p.name for p in self.wd.glob("*.tmp")], [])

    def test_read_is_retried_once(self):
        f = self.wd / "started.json"
        real, calls = Path.read_text, []
        def flaky(p, *a, **k):
            calls.append(1)
            return "{" if len(calls) == 1 else real(p, *a, **k)
        with mock.patch.object(Path, "read_text", flaky):
            self.assertEqual(hb.read_json_retry(f)["time"], self.rec["time"])
        self.assertEqual(len(calls), 2)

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
