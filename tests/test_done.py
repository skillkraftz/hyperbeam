"""Done's hand-off to the manager on a real tmux server (isolated: HB_TMUX_SOCKET, no display) with a fake `claude` that plays the manager: it takes the
first prompt or a bracketed paste, runs the real hook commands, and on "Done was pressed" writes the answer file named in the message.
Covers: findings file, message pasted, answer read, approval/No, a busy manager, no answer, the fresh start after the marker, the countdown dialog.
Runs in the lab: `hyperbeam hyperbeam test`."""
import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from common import hb

FAKE = r'''#!/usr/bin/env python3
import json, os, re, subprocess, sys, termios, tty
out = os.environ["FAKE_OUT"]
n = 0
open(out + "/argv.json", "w").write(json.dumps(sys.argv[1:]))

def hook(cmd):
    subprocess.run(["sh", "-c", cmd], input="{}", text=True)

def turn(text):
    global n
    n += 1
    hook(os.environ["FAKE_UPS"])
    open(out + f"/turn-{n}.tmp", "w").write(text)
    os.replace(out + f"/turn-{n}.tmp", out + f"/turn-{n}.txt")      # atomic: a test that sees the file sees all of it (an empty one made test_hand_off_approved flaky)
    m = re.search(r"Answer file: (\S+)", text)
    if m and os.path.exists(out + "/answer.json"):
        open(m.group(1), "w").write(open(out + "/answer.json").read())
    hook(os.environ["FAKE_STOP"])

first = next((a for a in sys.argv[1:] if a.startswith(("Done was", "Fresh start"))), None)
if first:
    turn(first)
else:
    hook(os.environ["FAKE_STOP"])
sys.stdout.write("\x1b[?2004h")
RULE = "\x1b[38;5;244m" + "\u2500" * 30 + "\x1b[39m"
typed = ""

def draw(first=False):
    # like Claude's box: rule, prompt line (a dim suggestion while empty), rule; typing shows after the prompt
    body = typed if typed else "\x1b[2msuggestion\x1b[0m"
    sys.stdout.write(("\r\n" + RULE + "\r\n" if first else "") + "\r\x1b[2K\u276f\xa0" + body)
    sys.stdout.flush()

draw(True)
tty.setraw(0)
buf = b""
while True:
    buf += os.read(0, 65536)
    while buf:
        if buf.startswith(b"\x1b[200~"):
            if b"\x1b[201~" not in buf:
                break
            text, buf = buf[6:].split(b"\x1b[201~", 1)
            pasted = text.decode()
            typed = typed + "[Pasted]" if typed else "[Pasted]"
            draw()
        elif buf[:1] == b"\r":
            buf = buf[1:]
            if typed == "/exit":
                sys.exit(0)
            send, typed = (pasted if typed == "[Pasted]" else typed), ""
            sys.stdout.write("\r\n")
            if send != "":
                turn(send)
            draw(True)
        elif buf[:1] == b"\x15":
            buf, typed = buf[1:], ""
            draw()
        elif buf[:1] == b"\x1b":
            buf = buf[1:]
        else:
            typed += buf[:1].decode("latin-1") if buf[0] < 128 else ""
            buf = buf[1:]
            draw()
'''
ANSWER = {"offer": [{"project": "proj", "prompt": "outbox/proj.md", "why": "onboard it"}], "needs_you": ["run the update by hand"], "summary": "one thing to onboard"}


class DoneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        bin_ = self.tmp / "bin"
        bin_.mkdir()
        (bin_ / "claude").write_text(FAKE)
        (bin_ / "claude").chmod(0o755)
        self.out = self.tmp / "out"
        self.out.mkdir()
        self.proj = self.tmp / "proj"
        self.proj.mkdir()
        self.mgr = self.tmp / "manager"
        self.mgr.mkdir()
        saved = dict(os.environ)
        os.environ.update({"HB_TMUX_SOCKET": f"hbdone-{os.getpid()}-{self.id().split('.')[-1][:22]}", "FAKE_OUT": str(self.out),
                           "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}"})
        for k in ("WAYLAND_DISPLAY", "DISPLAY", "TMUX", "HB_WORKER", "HB_STATE"):
            os.environ.pop(k, None)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        names = ("DATA_DIR", "MANIFESTS", "MANAGER_DIR", "known_path", "pane_command", "DONE_POLL", "DONE_BUSY_WAIT", "DONE_ANSWER_WAIT", "DONE_NO_CLAUDE_WAIT", "DONE_FRESH_WAIT", "SELF")
        old = {k: getattr(hb, k) for k in names}
        self.addCleanup(lambda: [setattr(hb, k, v) for k, v in old.items()])
        hb.SELF = f"uv run --quiet --script {hb.HERE / 'hyperbeam'}"
        hb.DATA_DIR = self.tmp / "data"
        hb.MANIFESTS = self.tmp / "manifests"
        hb.MANIFESTS.mkdir()
        hb.MANAGER_DIR = self.mgr
        hb.known_path = lambda name: self.proj
        real_pc = hb.pane_command
        hb.pane_command = lambda pane: "claude" if real_pc(pane) in ("python3", "python") else real_pc(pane)    # the fake is a python script: tmux names it python3
        hb.DONE_POLL, hb.DONE_BUSY_WAIT, hb.DONE_ANSWER_WAIT, hb.DONE_NO_CLAUDE_WAIT, hb.DONE_FRESH_WAIT = 0.2, 1.5, 6, 3, 2
        self.state = hb.project_dir(hb.MENU, hb.MANAGER_DIR)             # where ensure_menu points HB_STATE, so the hooks write here (not project_dir(MENU): known_path differs)
        self.state.mkdir(parents=True, exist_ok=True)
        os.environ["FAKE_UPS"] = hb.hook_command("working", prompt=True)
        os.environ["FAKE_STOP"] = hb.hook_command("waiting finished responding", stop=True)
        self.addCleanup(lambda: hb.tmux("kill-server", check=False))
        hb.tmux("new-session", "-d", "-s", hb.MENU, "-n", "home", "-c", str(self.mgr), "-e", f"HB_PROJECT={hb.MENU}", "-e", f"HB_STATE={self.state}")
        self.pane = hb.find_claude_pane(hb.MENU)
        self.said, self.asked = [], []

    def start_fake(self):
        hb.send_line(self.pane, "claude")
        self.until(lambda: (self.state / "claude").exists() and hb.manager_state() == "idle")

    def until(self, f, t=15):
        end = time.time() + t
        while time.time() < end:
            if f():
                return
            time.sleep(0.1)
        self.fail("timed out")

    def findings(self):
        f = self.tmp / "findings.md"
        f.write_text("x")
        return f

    def handoff(self, yes=True):
        def approve(text, offer):
            self.asked.append((text, offer))
            return yes
        return hb.done_handoff(self.findings(), ["proj"], self.said.append, approve)

    def turns(self):
        return sorted(p.read_text() for p in self.out.glob("turn-*.txt"))

    def type_into_box(self, text):
        hb.tmux("send-keys", "-t", self.pane, "-l", text)
        self.until(lambda: hb.input_box_text(self.pane) == text)

    def clear_box(self):
        hb.tmux("send-keys", "-t", self.pane, "C-u")
        self.until(lambda: hb.input_box_text(self.pane) == "")

    def test_input_box_fixtures_from_the_real_pane(self):
        fx = Path(__file__).parent / "fixtures"
        self.assertEqual(hb.parse_input_box((fx / "manager-pane-idle-suggestion.txt").read_text()), "")      # the dim suggestion is not typing
        self.assertEqual(hb.parse_input_box((fx / "manager-pane-idle-typed.txt").read_text()), "half a sentence to the manager")
        self.assertEqual(hb.parse_input_box((fx / "manager-pane-working.txt").read_text()), "")
        self.assertIsNone(hb.parse_input_box("just a shell\n$ ls\n"))

    def test_idle_manager_with_the_real_finished_state_gets_a_paste_never_a_claude_line(self):
        self.start_fake()
        self.assertEqual((self.state / "claude").read_text().strip(), "waiting finished responding")      # what the Stop hook writes
        (self.out / "answer.json").write_text(json.dumps(ANSWER))
        self.assertEqual(hb.manager_state(), "idle")
        (self.state / "claude").unlink()                                                                  # a missing state file with a live Claude is idle too
        self.assertEqual(hb.manager_state(), "idle")
        r = self.handoff(True)
        self.assertTrue(r["ok"] and r["approved"], r)
        self.assertTrue((self.out / "turn-1.txt").read_text().startswith("Done was pressed."))
        self.assertFalse(any("claude --model" in t for t in self.turns()))
        self.until(lambda: (self.out / "turn-2.txt").exists())
        self.assertFalse(any("claude --model" in t for t in self.turns()))

    def test_text_in_the_input_box_means_no_paste_until_it_is_empty(self):
        self.start_fake()
        (self.out / "answer.json").write_text(json.dumps(ANSWER))
        self.type_into_box("half typed")
        hb.DONE_BUSY_WAIT = 30
        res = []
        t = threading.Thread(target=lambda: res.append(self.handoff(True)))
        t.start()
        time.sleep(1.5)
        self.assertEqual(self.turns(), [])
        self.assertTrue(any("waiting for you to finish typing in the manager (send or clear it)" in x for x in self.said))
        self.assertEqual(hb.input_box_text(self.pane), "half typed")                                       # the user's text is untouched
        self.clear_box()
        t.join(30)
        self.assertTrue(res and res[0]["ok"], res)
        self.assertTrue((self.out / "turn-1.txt").read_text().startswith("Done was pressed."))

    def test_typing_that_never_stops_falls_back_without_pasting(self):
        self.start_fake()
        self.type_into_box("still typing")
        r = self.handoff(True)
        self.assertIn("typing", r["fallback"])
        self.assertEqual(self.turns(), [])

    def test_the_approval_waits_for_typing_too(self):
        self.start_fake()
        (self.out / "answer.json").write_text(json.dumps(ANSWER))
        hb.DONE_BUSY_WAIT = 30

        def approve(text, offer):
            self.type_into_box("my own words")
            threading.Timer(1.0, lambda: hb.tmux("send-keys", "-t", self.pane, "C-u")).start()
            return True
        r = hb.done_handoff(self.findings(), ["proj"], self.said.append, approve)
        self.assertTrue(r["ok"] and r["approved"], r)
        self.until(lambda: (self.out / "turn-2.txt").exists())
        self.assertEqual((self.out / "turn-2.txt").read_text(), "Approved: start the offered workers.")      # one clean message, not mixed with the typing

    def test_approved_does_not_wait_for_the_wrapup(self):
        self.start_fake()
        (self.out / "answer.json").write_text(json.dumps(ANSWER))
        t0 = time.time()
        r = self.handoff(True)
        self.assertTrue(r["ok"] and r["approved"], r)
        self.assertEqual(self.said[-1], "Approved: the manager runs the workers now; you can walk away")
        self.assertFalse(any("wrap-up committed" in x for x in self.said))
        self.assertLess(time.time() - t0, 10)

    def test_fresh_start_through_an_idle_claude_exits_it_then_starts_fresh(self):
        self.start_fake()
        hb.DATA_DIR.mkdir(parents=True, exist_ok=True)
        hb.fresh_marker().write_text("x")
        self.assertTrue(hb.manager_fresh_if_pending(self.said.append))
        self.until(lambda: (self.out / "turn-1.txt").exists())
        self.assertTrue((self.out / "turn-1.txt").read_text().startswith("Fresh start after Done."))
        self.assertFalse(hb.fresh_marker().exists())
        self.assertEqual(len(self.turns()), 1)                                                              # the old Claude was ended, not given the command as input
        self.assertNotIn("--continue", json.loads((self.out / "argv.json").read_text())[:-2])

    def test_fresh_start_waits_while_the_input_box_has_text(self):
        self.start_fake()
        hb.DATA_DIR.mkdir(parents=True, exist_ok=True)
        hb.fresh_marker().write_text("x")
        self.type_into_box("not sent yet")
        self.assertFalse(hb.manager_fresh_if_pending(self.said.append))
        self.assertTrue(hb.fresh_marker().exists())
        self.assertTrue(any("text in its input box" in x for x in self.said))
        self.assertEqual(hb.input_box_text(self.pane), "not sent yet")
        self.assertEqual(self.turns(), [])
        self.clear_box()
        self.assertTrue(hb.manager_fresh_if_pending(self.said.append))

    def test_nothing_is_typed_into_a_pane_that_is_not_a_shell(self):
        self.start_fake()
        with self.assertRaises(RuntimeError):
            hb.start_manager_fresh("anything")
        with self.assertRaises(RuntimeError):
            hb.send_shell_line(self.pane, "claude --model opus x")
        time.sleep(0.5)
        self.assertEqual(self.turns(), [])
        self.assertEqual(hb.input_box_text(self.pane), "")

    def test_findings_file(self):
        (hb.DATA_DIR / "rate-limits.json").write_text(json.dumps({"at": time.time(), "five_hour": {"used_percentage": 42, "resets_at": time.time() + 999}}))
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.proj)], check=True)
        g = lambda *a: subprocess.run(["git", "-C", str(self.proj), "-c", "user.email=t@t", "-c", "user.name=t", *a], check=True, capture_output=True)
        g("commit", "-q", "--allow-empty", "-m", "x")
        g("worktree", "add", "-q", str(self.tmp / "wt"), "-b", "side")
        hb.tmux("new-session", "-d", "-s", "claude-proj")
        f, per = hb.write_done_findings(["proj"], [])
        self.assertEqual(f.parent, hb.DATA_DIR / "done")
        text = f.read_text()
        self.assertIn("Usage: 42%", text)
        self.assertIn("never onboarded", text)
        self.assertIn("stray worktree", text)
        self.assertIn("branch side", text)
        self.assertIn("claude-proj is still open", text)
        self.assertIn("## proj", text)

    def test_hand_off_approved(self):
        self.start_fake()
        (self.out / "answer.json").write_text(json.dumps(ANSWER))
        r = self.handoff(True)
        self.assertTrue(r["ok"] and r["approved"], r)
        self.assertEqual(r["offered"], ["proj"])
        first = (self.out / "turn-1.txt").read_text()
        self.assertTrue(first.startswith("Done was pressed. Findings: "))
        self.assertIn('Usage: unknown%. Follow "When Done is pressed" in your role. Answer file: ', first)
        self.assertTrue(first.endswith("findings.md.answer.json"))
        text, offer = self.asked[0]
        self.assertIn("one thing to onboard", text)
        self.assertIn("run the update by hand", text)
        self.assertIn("Start these 1 workers while you're away?", text)
        self.assertIn("- proj: onboard it", text)
        self.until(lambda: (self.out / "turn-2.txt").exists())
        self.assertEqual((self.out / "turn-2.txt").read_text(), "Approved: start the offered workers.")

    def test_not_approved_waits_for_the_manager_to_finish(self):
        self.start_fake()
        (self.out / "answer.json").write_text(json.dumps(ANSWER))
        r = self.handoff(False)
        self.assertTrue(r["ok"] and not r["approved"], r)
        self.assertEqual((self.out / "turn-2.txt").read_text(), "Not approved (or no answer): queue them.")
        self.assertEqual(hb.manager_state(), "idle")

    def test_no_offer_still_shows_the_dialog_and_pastes_not_approved(self):
        self.start_fake()
        (self.out / "answer.json").write_text(json.dumps({"offer": [], "needs_you": ["x"], "summary": "all fine"}))
        r = self.handoff(True)
        self.assertTrue(r["ok"] and not r["approved"], r)
        self.assertEqual(self.asked[0][1], [])
        self.assertNotIn("Start these", self.asked[0][0])

    def test_busy_manager_falls_back_and_nothing_is_pasted(self):
        self.start_fake()
        (self.state / "claude").write_text("working\n")
        r = self.handoff()
        self.assertIn("busy", r["fallback"])
        self.assertFalse(r["ok"])
        self.assertTrue(any("busy, Done waits" in s for s in self.said))
        self.assertEqual(self.turns(), [])
        (self.state / "claude").write_text("waiting permission_prompt\n")          # a permission prompt counts as busy too
        self.assertIn("busy", self.handoff()["fallback"])

    def test_no_answer_falls_back(self):
        self.start_fake()                                                           # the fake writes no answer file without answer.json
        r = self.handoff()
        self.assertTrue(r["fallback"], r)
        self.assertFalse(r["ok"])
        self.assertEqual(self.asked, [])
        self.assertEqual(len(self.turns()), 1)

    def test_no_manager_claude_starts_one_fresh_with_the_message(self):
        (self.out / "answer.json").write_text(json.dumps(ANSWER))
        self.assertEqual(hb.manager_state(), "none")
        r = self.handoff(True)
        argv = json.loads((self.out / "argv.json").read_text())
        self.assertNotIn("--continue", argv)
        self.assertTrue(any(a.startswith("Done was pressed. Findings:") for a in argv))
        self.assertTrue(r["ok"], r)

    def finish_after(self, yes, answer=ANSWER):
        self.start_fake()
        (self.out / "answer.json").write_text(json.dumps(answer))
        r = self.handoff(yes)
        self.assertTrue(r["ok"], r)
        return hb.done_finish(r, self.said.append)

    def test_done_not_approved_restarts_the_manager_fresh(self):
        self.assertTrue(self.finish_after(False))
        self.until(lambda: any(t.startswith("Fresh start after Done.") for t in self.turns()))
        self.assertFalse(hb.fresh_marker().exists())

    def test_done_with_no_offer_restarts_the_manager_fresh(self):
        self.assertTrue(self.finish_after(True, {"offer": [], "needs_you": [], "summary": "fine"}))
        self.until(lambda: any(t.startswith("Fresh start after Done.") for t in self.turns()))
        self.assertFalse(hb.fresh_marker().exists())

    def test_done_approved_keeps_the_marker_and_does_not_restart(self):
        self.assertFalse(self.finish_after(True))
        self.assertTrue(hb.fresh_marker().exists())
        self.assertEqual(self.said[-1], "manager: restarts fresh when you next open it after its work")
        self.assertFalse(any(t.startswith("Fresh start") for t in self.turns()))

    def test_done_text_in_the_box_keeps_the_marker_and_says_why(self):
        self.start_fake()
        (self.out / "answer.json").write_text(json.dumps(ANSWER))
        r = self.handoff(False)
        self.type_into_box("half typed")
        self.assertFalse(hb.done_finish(r, self.said.append))
        self.assertTrue(hb.fresh_marker().exists())
        self.assertTrue(any("text in its input box" in x for x in self.said))
        self.assertEqual(hb.input_box_text(self.pane), "half typed")

    def test_marker_starts_the_manager_fresh_when_idle(self):
        self.start_fake()
        hb.DATA_DIR.mkdir(parents=True, exist_ok=True)
        hb.fresh_marker().write_text("x")
        self.assertTrue(hb.manager_fresh_if_pending())
        self.until(lambda: (self.out / "turn-1.txt").exists())
        self.assertTrue((self.out / "turn-1.txt").read_text().startswith("Fresh start after Done. Read now.md and handoff.md (and any unread findings in "))
        self.assertIn("Tell the user in three lines where we left off and what waits on them.", (self.out / "turn-1.txt").read_text())
        self.assertNotIn("--continue", json.loads((self.out / "argv.json").read_text())[:-2])
        self.assertFalse(hb.fresh_marker().exists())

    def test_marker_is_kept_while_the_manager_works_and_without_it_nothing_happens(self):
        self.start_fake()
        self.assertFalse(hb.manager_fresh_if_pending())                              # no marker
        hb.DATA_DIR.mkdir(parents=True, exist_ok=True)
        hb.fresh_marker().write_text("x")
        (self.state / "claude").write_text("working\n")
        self.assertFalse(hb.manager_fresh_if_pending())
        self.assertTrue(hb.fresh_marker().exists())
        self.assertFalse((self.out / "turn-1.txt").exists())

    def test_launch_command_uses_the_marker_once(self):
        self.assertIn("--continue", hb.manager_launch_cmd(cont=True))
        hb.DATA_DIR.mkdir(parents=True, exist_ok=True)
        hb.fresh_marker().write_text("x")
        cmd = hb.manager_launch_cmd(cont=True)
        self.assertNotIn("--continue", cmd)
        self.assertIn("Fresh start after Done", cmd)
        self.assertFalse(hb.fresh_marker().exists())
        self.assertIn("--continue", hb.manager_launch_cmd(cont=True))

    def test_the_dialog_counts_down_and_no_answer_is_no(self):
        got = []

        class A(hb.App):
            def on_mount(self):
                self.push_screen(hb.TimedConfirm("Start these 1 workers?", 2), got.append)

        async def run():
            async with A().run_test() as pilot:
                await pilot.pause(0.3)
                self.assertIn("in 2 s", str(pilot.app.screen.query_one("#count").render()))
                await pilot.pause(2.6)
        asyncio.run(run())
        self.assertEqual(got, [False])


if __name__ == "__main__":
    unittest.main()
