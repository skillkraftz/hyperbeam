"""hyperbeam listen on a real tmux server (isolated: HB_TMUX_SOCKET, no display) with a fake `claude` as the manager: a 20,000 character item arrives whole and is submitted
once, a new queue line is delivered within about 2 s, and the real Stop hook posts the turn's final message back through fake `dashbeam` / `planbeam` commands.
Runs in the lab: `hyperbeam hyperbeam test`."""
import datetime
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from common import hb

FAKE = r'''#!/usr/bin/env python3
# Claude's input box; a bracketed paste + Enter is a turn: written to the conversation file (in <pasted_content>, as Claude Code does), then the real Stop hook runs.
import datetime, json, os, subprocess, sys, tty
out = os.environ["FAKE_OUT"]
tp, n, typed, buf = out + "/transcript.jsonl", 0, "", b""

def draw():
    sys.stdout.write("\x1b[2J\x1b[H" + "\u2500" * 30 + "\r\n\u276f\xa0" + typed + "\r\n" + "\u2500" * 30)
    sys.stdout.flush()

def turn(text):
    global n
    n += 1
    open(out + f"/turn-{n}.txt", "w").write(text)
    rec = {"type": "user", "origin": {"kind": "human"}, "entrypoint": "cli", "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
           "message": {"role": "user", "content": f'\n\n<pasted_content id="ab12">\n{text}\n</pasted_content id="ab12">\n'}}
    open(tp, "a").write(json.dumps(rec) + "\n")
    subprocess.run(["sh", "-c", os.environ["FAKE_STOP"]], input=json.dumps({"session_id": "s", "transcript_path": tp, "last_assistant_message": f"answer {n}"}), text=True)

sys.stdout.write("\x1b[?2004h")
tty.setraw(0)
draw()
while True:
    buf += os.read(0, 65536)
    if b"\x1b[200~" in buf:
        if b"\x1b[201~" not in buf or not buf.endswith(b"\r"):
            continue
        text = buf.split(b"\x1b[200~", 1)[1].split(b"\x1b[201~", 1)[0].decode().replace("\r", "\n")
        buf = b""
        turn(text)
    else:
        typed, buf = ("" if b"\x15" in buf else typed + buf.decode("latin-1")), b""
    draw()
'''
POST = '#!/bin/sh\n{ echo "$(basename "$0") $*"; cat; echo; echo ==; } >> "$FAKE_OUT/posts.txt"\n'


class ListenLoop(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        bin_, self.out = self.tmp / "bin", self.tmp / "out"
        bin_.mkdir()
        self.out.mkdir()
        (self.tmp / "manager").mkdir()
        for name, text in (("claude", FAKE), ("dashbeam", POST), ("planbeam", POST)):
            (bin_ / name).write_text(text)
            (bin_ / name).chmod(0o755)
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        for k in ("WAYLAND_DISPLAY", "DISPLAY", "TMUX", "HB_WORKER", "HB_STATE", "HB_REPORTS"):
            os.environ.pop(k, None)
        os.environ.update({"HB_TMUX_SOCKET": f"hblst-{os.getpid()}-{self.id().split('.')[-1][:16]}", "FAKE_OUT": str(self.out), "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}",
                           "XDG_DATA_HOME": str(self.tmp / "data"), "HB_MANAGER": str(self.tmp / "manager"), "PLANBEAM_CONFIG": str(self.tmp / "none.toml")})
        names = ("DATA_DIR", "MANAGER_DIR", "SELF", "pane_command")
        old = {k: getattr(hb, k) for k in names}
        self.addCleanup(lambda: [setattr(hb, k, v) for k, v in old.items()])
        hb.DATA_DIR = self.tmp / "data" / "hyperbeam"
        hb.MANAGER_DIR = self.tmp / "manager"
        hb.SELF = f"uv run --quiet --script {hb.HERE / 'hyperbeam'}"
        real = hb.pane_command
        hb.pane_command = lambda p: "claude" if real(p) in ("python3", "python") else real(p)
        os.environ["FAKE_STOP"] = hb.hook_command("waiting finished responding", stop=True)
        self.state = self.tmp / "state"
        self.state.mkdir()
        self.addCleanup(lambda: hb.tmux("kill-server", check=False))
        hb.tmux("new-session", "-d", "-s", hb.MENU, "-n", "home", "-x", "120", "-y", "30", "-e", f"HB_PROJECT={hb.MENU}", "-e", f"HB_STATE={self.state}", str(bin_ / "claude"))
        self.pane = hb.find_claude_pane(hb.MENU)
        self.q = self.tmp / "manager" / "queue.jsonl"
        self.q.write_text("")
        self.until(lambda: hb.pane_ready(self.pane))

    def until(self, f, ceiling=60):
        end = time.time() + ceiling
        while not f():
            self.assertLess(time.time(), end, "timed out")
            time.sleep(0.05)

    def add(self, **item):
        with self.q.open("a") as f:
            f.write(json.dumps({"status": "new", "source": "voice", **item}) + "\n")

    def turns(self):
        return sorted(self.out.glob("turn-*.txt"))

    def posts(self):
        try:
            return (self.out / "posts.txt").read_text()
        except OSError:
            return ""

    def test_20000_characters_arrive_whole_and_are_submitted_once_and_the_answer_is_posted(self):
        body = "".join(f"line {i} of a long memo, with \"quotes\" and $HOME\n" for i in range(1000))[:19990] + "THE END!!!"
        self.add(id="q-1", ref=None, text=body)
        self.assertTrue(hb.listen_once(comments_fn=None, queue_file=self.q))
        self.until(self.turns)
        got = self.turns()[0].read_text()
        self.assertIn(body.replace("\n", "\n  "), got)
        self.assertNotIn("cut here", got)
        self.until(lambda: "==" in self.posts())
        self.assertEqual(self.posts(), "dashbeam say --to q-1 -\nanswer 1\n==\n")
        time.sleep(1)
        self.assertEqual(len(self.turns()), 1)

    def test_the_loop_delivers_a_new_line_fast_and_never_over_typing(self):
        stop = threading.Event()

        def sleep(s, real=time.sleep):
            if stop.is_set():
                raise SystemExit
            real(s)
        a = mock.Mock(install=False, dry_run=False, once=False)
        with mock.patch.object(hb, "planbeam_comments", lambda: []), mock.patch.object(hb, "manager_state_write", lambda: None), mock.patch.object(hb, "idle_tick", lambda: []), \
                mock.patch.object(hb, "listen_wrap", lambda: None), mock.patch.object(hb, "listen_compact", lambda: None), mock.patch.object(hb, "shift_usage_check", lambda: False), \
                mock.patch.object(hb, "shift_stop_retry", lambda: None), mock.patch.dict(os.environ, {"HOME": str(self.tmp)}), mock.patch.object(hb.time, "sleep", sleep):
            t = threading.Thread(target=hb.cmd_listen, args=(a,), daemon=True)
            t.start()
            try:
                self.until(lambda: "started" in ((hb.DATA_DIR / "listen.log").read_text() if (hb.DATA_DIR / "listen.log").exists() else ""))
                time.sleep(2)                                                        # past the first full poll: the next one is 30 s away
                t0 = time.time()
                self.add(id="q-2", text="quick one")
                self.until(self.turns, 15)
                took = time.time() - t0
                print(f"\npicked up in {took:.1f} s")
                self.assertLess(took, 6)                                             # about 2 s; slack for a loaded machine
                hb.tmux("send-keys", "-t", self.pane, "-l", "half a thought")
                self.until(lambda: not hb.pane_ready(self.pane))
                self.add(id="q-3", text="while typing")
                time.sleep(4)
                self.assertEqual(len(self.turns()), 1)
                hb.tmux("send-keys", "-t", self.pane, "C-u")
                t0 = time.time()
                self.until(lambda: len(self.turns()) == 2, 15)
                self.assertLess(time.time() - t0, 7)
            finally:
                stop.set()
                t.join(10)


class Reply(unittest.TestCase):
    """listen_reply: which turns are answered, where, and what is skipped."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "pb.toml").write_text('url = "http://x"\ntoken = "t"\n')
        for p in (mock.patch.object(hb, "DATA_DIR", self.tmp / "data"), mock.patch.object(hb, "MANAGER_DIR", self.tmp), mock.patch.dict(os.environ, {"PLANBEAM_CONFIG": str(self.tmp / "pb.toml")})):
            p.start()
            self.addCleanup(p.stop)
        self.sent, self.comments = [], {}

    def paste(self, queue=(), comments=()):
        hb.listen_turn_save([], list(comments), list(queue))
        return hb.listen_message([], list(comments), list(queue))

    def stop(self, prompt, msg="the answer", after=(), origin="human", **kw):
        now = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
        recs = [{"type": "user", "origin": {"kind": origin}, "timestamp": now, "message": {"role": "user", "content": prompt}, **kw}, *after]
        tp = self.tmp / "t.jsonl"
        tp.write_text("\n".join(json.dumps(r) for r in recs))
        self.sent = []
        return hb.listen_reply({"transcript_path": str(tp), "last_assistant_message": msg}, post=lambda c, t: self.sent.append((" ".join(c), t)), get=lambda cfg, path: self.comments.get(path, []))

    Q = [{"id": "q-1", "source": "voice", "text": "a"}, {"id": "q-2", "source": "card", "ref": "card:c-1", "text": "b"}, {"id": "q-3", "source": "voice", "ref": "task:7", "text": "c"},
         {"id": "q-4", "source": "ticket", "ref": "task:7", "text": "d"}]
    C = [{"id": 5, "task": 9, "title": "Week", "text": "e"}]

    def test_once_per_place(self):
        self.stop(self.paste(self.Q, self.C))
        self.assertEqual(self.sent, [("dashbeam say --to q-2 -", "the answer"), ("planbeam comment 7 -", "manager: the answer"), ("planbeam comment 9 -", "manager: the answer")])

    def test_a_second_stop_and_other_turns_post_nothing(self):
        text = self.paste(self.Q)
        for other in ("fix the thing", "[pace] week 20% used", "[shift] Night shift started", "what does [listener] mean? " + "x" * 300):
            self.assertEqual(self.stop(other), [])
        self.assertEqual(self.stop(text, entrypoint="sdk-cli"), [])                                    # a nested claude -p
        notice = {"type": "user", "origin": {"kind": "task-notification"}, "message": {"role": "user", "content": "<task-notification>worker done</task-notification>"}}
        self.assertEqual(self.stop(text, after=[notice]), [])                                          # a later turn, started by a background task
        self.assertTrue(self.stop(text))
        self.assertEqual(self.stop(text), [])

    def test_an_empty_final_message_posts_nothing(self):
        self.assertEqual(self.stop(self.paste(self.Q), msg="  \n"), [])

    def test_what_was_answered_during_the_turn_is_skipped(self):
        text = self.paste(self.Q)
        at = lambda d: (datetime.datetime.now() + datetime.timedelta(seconds=d)).isoformat(timespec="seconds")
        utc = lambda d: (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=d)).isoformat(timespec="seconds").replace("+00:00", "Z")
        (self.tmp / "talk.jsonl").write_text(json.dumps({"id": "t-0", "at": at(-60), "reply_to": "q-1"}) + "\n" + json.dumps({"id": "t-1", "at": at(5), "reply_to": "q-2"}) + "\n")
        self.comments = {"/tasks/7/comments": [{"author": {"username": "claude"}, "created": utc(5), "comment": "<p>manager: done</p>"}]}
        self.stop(text)
        self.assertEqual(self.sent, [("dashbeam say --to q-1 -", "the answer")])                       # q-1's reply is older than the paste; q-2 and ticket 7 are answered

    def test_older_comments_and_andys_own_do_not_count_as_answers(self):
        text = self.paste(self.Q[2:3])
        self.comments = {"/tasks/7/comments": [{"author": {"username": "claude"}, "created": "2026-01-01T00:00:00Z", "comment": "manager: old"},
                                               {"author": {"username": "claude"}, "created": "2099-01-01T00:00:00Z", "comment": "<p>Andy (dashbeam): more</p>"},
                                               {"author": {"username": "andy"}, "created": "2099-01-01T00:00:00Z", "comment": "hm"}]}
        self.assertEqual(self.stop(text), ["task 7"])

    def test_a_failure_is_logged_and_the_other_places_still_get_it(self):
        text = self.paste(self.Q)
        tp = self.tmp / "t.jsonl"
        tp.write_text(json.dumps({"type": "user", "origin": {"kind": "human"}, "message": {"role": "user", "content": text}}))
        done = []

        def post(cmd, t):
            if cmd[0] == "dashbeam":
                raise RuntimeError("exit 1: no")
            done.append(cmd[0])
        hb.listen_reply({"transcript_path": str(tp), "last_assistant_message": "x"}, post=post, get=lambda cfg, path: [])
        self.assertEqual(done, ["planbeam"])
        self.assertIn("not posted to talk q-2: exit 1: no", (hb.DATA_DIR / "listen.log").read_text())

    def test_the_hook_starts_it_only_for_the_manager_and_does_not_wait(self):
        ran = self.tmp / "ran"
        fake = self.tmp / "hb"
        fake.write_text(f'#!/bin/sh\nsleep 3\ncat > {ran}.new\nmv {ran}.new {ran}\n')
        fake.chmod(0o755)
        with mock.patch.object(hb, "SELF", str(fake)):
            cmd = hb.hook_command("waiting finished responding", stop=True)
        payload = json.dumps({"last_assistant_message": "é \\n % " + "x" * 200})
        for env in ({"HB_PROJECT": "proj"}, {}, {"HB_PROJECT": hb.MENU}):
            base = {k: v for k, v in os.environ.items() if not k.startswith("HB_")}
            t0 = time.time()
            subprocess.run(["sh", "-c", cmd], input=payload, text=True, env={**base, "HB_STATE": str(self.tmp), **env}, check=True, capture_output=True)
            self.assertLess(time.time() - t0, 2.5)
        end = time.time() + 30
        while not ran.exists() and time.time() < end:
            time.sleep(0.1)
        self.assertEqual(ran.read_text(), payload)
        with mock.patch.dict(os.environ, {"HB_PROJECT": hb.MENU, "HB_WORKER": "1"}), mock.patch.object(hb, "listen_reply", side_effect=AssertionError("a worker")):
            self.assertEqual(hb.cmd_listen_reply(None), 0)


class Clip(unittest.TestCase):
    def test_whole_up_to_the_limit_then_a_plain_line(self):
        line = hb.queue_line({"id": "q-9", "source": "voice", "text": "x" * 20000})
        self.assertEqual(line, "[q-9] voice memo: " + "x" * 20000)
        line = hb.queue_line({"id": "q-9", "source": "voice", "text": "x" * 20123})
        self.assertTrue(line.endswith("\n  [cut here: 123 more characters are missing; the full text is in ~/manager/queue.jsonl under id q-9]"), line[-200:])


if __name__ == "__main__":
    unittest.main()
