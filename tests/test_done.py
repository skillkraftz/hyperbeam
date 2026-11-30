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
    open(out + f"/turn-{n}.txt", "w").write(text)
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
sys.stdout.flush()
tty.setraw(0)
buf = b""
while True:
    buf += os.read(0, 65536)
    if b"\x1b[200~" in buf and b"\x1b[201~" in buf and buf.endswith(b"\r"):
        _, rest = buf.split(b"\x1b[200~", 1)
        turn(rest.split(b"\x1b[201~", 1)[0].decode())
        buf = b""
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
        names = ("DATA_DIR", "MANIFESTS", "MANAGER_DIR", "known_path", "pane_command", "DONE_POLL", "DONE_BUSY_WAIT", "DONE_ANSWER_WAIT", "DONE_NO_CLAUDE_WAIT", "SELF")
        old = {k: getattr(hb, k) for k in names}
        self.addCleanup(lambda: [setattr(hb, k, v) for k, v in old.items()])
        hb.SELF = f"uv run --quiet --script {hb.HERE / 'hyperbeam'}"
        hb.DATA_DIR = self.tmp / "data"
        hb.MANIFESTS = self.tmp / "manifests"
        hb.MANIFESTS.mkdir()
        hb.MANAGER_DIR = self.mgr
        hb.known_path = lambda name: self.proj
        hb.pane_command = lambda pane: "claude"                     # the fake is a python script: tmux names it python3
        hb.DONE_POLL, hb.DONE_BUSY_WAIT, hb.DONE_ANSWER_WAIT, hb.DONE_NO_CLAUDE_WAIT = 0.2, 1.5, 6, 3
        self.state = hb.project_dir(hb.MENU)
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
        hb.pane_command = lambda pane: "bash"                                        # the pane is a plain shell: no Claude runs
        self.assertEqual(hb.manager_state(), "none")
        r = self.handoff(True)
        argv = json.loads((self.out / "argv.json").read_text())
        self.assertNotIn("--continue", argv)
        self.assertTrue(any(a.startswith("Done was pressed. Findings:") for a in argv))
        self.assertTrue(r["ok"], r)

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
