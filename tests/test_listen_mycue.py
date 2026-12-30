"""manager_chat = "mycue" (decision 2026-12-30-listener-mycue): the listener reads mycue's inbox (a fake mycue HTTP server on port 0), pastes mycue commands, posts the
manager's answer through /api/say, keeps a cursor per source so a switch never replays; shift and pace name mycue. With the default "dashbeam" every message is
byte-identical to before (golden strings taken from main's code). Runs in the lab: `hyperbeam hyperbeam test`."""
import datetime
import http.server
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from common import hb

Q = [{"id": "q1", "source": "card", "ref": "card:c-1", "title": "Plumber", "text": "go\nnow"}, {"id": "q2", "source": "voice", "text": "milk"},
     {"id": "q3", "source": "ticket", "ref": "task:34", "title": "Taxes", "text": "done?"}]
M = [("h", "call the plumber\nFriday")]
C = [{"id": 5, "task": 9, "title": "Week", "project": "Plans", "text": "moved gym"}]
GOLDEN = [
    '[listener] 3 queue items, 1 memo, 1 ticket comment\n\n[q1] reply to card c-1 "Plumber": go\n  now\n[q2] voice memo: milk\n[q3] comment on task 34 "Taxes" '
    '(https://xps-1.tail9babd7.ts.net:10000/tasks/34): done?\nmemo: call the plumber\n  Friday\nticket comment in Plans on task 9 "Week" '
    '(https://xps-1.tail9babd7.ts.net:10000/tasks/9): moved gym\n\nHandle these per the manager role (Listener section): mark each queue item handled with `dashbeam queue done ID`.',
    '[listener] 1 queue item\n\n[q1] reply to card c-1 "Plumber": go\n  now\n\nHandle these per the manager role (Listener section): mark each queue item handled with `dashbeam queue done ID`.',
    '[listener] 1 memo\n\nmemo: call the plumber\n  Friday\n\nHandle these per the manager role (Listener section).',
]
SHIFT_GOLDEN = ('[shift] Afternoon shift over ({why}): finish the current step, then do the night prep: send the one Talk question "Tonight\'s list" (`dashbeam say --ask`) '
                "(what you need for each night item, with the default you'll use if he doesn't answer). Then idle.")


def iso(ts):
    return datetime.datetime.fromtimestamp(ts).isoformat(timespec="seconds")


class FakeMycue:
    """GET /api/inbox(?new=1), GET /api/talk, POST /api/say (recorded)."""

    def __init__(self):
        self.inbox, self.talk, self.said = [], [], []
        fake = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, obj):
                b = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("content-length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                if self.path.startswith("/api/inbox"):
                    return self.reply([i for i in fake.inbox if "new=1" not in self.path or i.get("status", "new") == "new"])
                if self.path == "/api/talk":
                    return self.reply({"messages": fake.talk})
                self.send_error(404)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                if self.path == "/api/say":
                    fake.said.append(body)
                    return self.reply({"id": "t-x"})
                self.send_error(404)

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()


class Base(unittest.TestCase):
    chat = "mycue"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.mc = FakeMycue()
        self.addCleanup(self.mc.stop)
        cfg = {**hb.load_cfg(), "manager_chat": self.chat}
        self.pasted = []
        for p in (mock.patch.object(hb, "DATA_DIR", self.tmp / "data"), mock.patch.object(hb, "MANAGER_DIR", self.tmp),
                  mock.patch.object(hb, "load_cfg", lambda: cfg), mock.patch.dict(os.environ, {"HB_MYCUE_URL": self.mc.url, "HOME": str(self.tmp)}),
                  mock.patch.object(hb, "listen_pane", return_value="%9"), mock.patch.object(hb, "pane_ready", return_value=True),
                  mock.patch.object(hb, "paste_to", lambda pane, text: self.pasted.append(text))):
            p.start()
            self.addCleanup(p.stop)

    def no_planbeam(self):
        raise AssertionError("planbeam must not be read")


class DashbeamUnchanged(Base):
    chat = "dashbeam"

    def test_messages_are_byte_identical(self):
        self.assertEqual(hb.listen_chat(), "dashbeam")
        self.assertEqual(hb.listen_message(M, C, Q), GOLDEN[0])
        self.assertEqual(hb.listen_message([], [], Q[:1]), GOLDEN[1])
        self.assertEqual(hb.listen_message(M, [], []), GOLDEN[2])
        self.assertEqual(hb.SHIFT_PROMPTS[("afternoon", "stop")], SHIFT_GOLDEN)
        self.assertIn("`dashbeam say --ask`", hb.shift_message("afternoon", "stop", "17:30"))

    def test_the_dashbeam_path_reads_the_queue_and_never_mycue(self):
        q = self.tmp / "manager" / "queue.jsonl"
        q.parent.mkdir()
        q.write_text("".join(json.dumps(i) + "\n" for i in Q))
        self.mc.inbox = [{"id": "q-m", "source": "memo", "text": "from mycue", "at": iso(time.time())}]
        self.assertTrue(hb.listen_once(comments_fn=lambda: [], queue_file=q))
        self.assertEqual(self.pasted, [hb.listen_message([], [], hb.parse_queue(q.read_text()))])
        st = json.loads((self.tmp / "data" / "listen.json").read_text())
        self.assertEqual(st["queue"], ["q1", "q2", "q3"])
        self.assertNotIn("mycue", st)
        self.assertNotIn("chat", st)
        rec = json.loads(next((self.tmp / "data" / "listen-turns").glob("*.json")).read_text())
        self.assertNotIn("chat", rec)
        self.assertEqual(rec["tasks"], [34])

    def test_pace_says_through_dashbeam(self):
        with mock.patch.object(hb.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            hb.pace_say_default("hi")
        self.assertEqual(run.call_args[0][0], ["dashbeam", "say", "hi"])
        self.assertEqual(self.mc.said, [])


class Mycue(Base):
    def items(self):
        now = time.time()
        return [{"id": "q-1", "status": "new", "source": "voice", "at": iso(now), "ref": None, "text": "buy milk", "files": []},
                {"id": "q-2", "status": "new", "source": "memo", "at": iso(now), "ref": "task:12", "thing": 12, "text": "On the ticket “Gate” (mycue task 12):\nlooks good", "files": []},
                {"id": "q-3", "status": "new", "source": "files", "at": iso(now), "ref": "talk:t-5", "text": "📷 1 photo", "files": ["media/a.jpg"]},
                {"id": "q-0", "status": "handled", "source": "memo", "at": iso(now - 99), "text": "old"}]

    def test_inbox_items_are_pasted_with_mycue_commands_and_remembered(self):
        self.mc.inbox = self.items()
        self.assertTrue(hb.listen_once(comments_fn=self.no_planbeam, queue_file=self.tmp / "no-queue.jsonl"))
        msg = self.pasted[0]
        print("\n" + msg)
        self.assertTrue(msg.startswith("[listener] 3 inbox items (mycue)\n\n[q-1] voice memo: buy milk\n[q-2] comment on mycue task 12: On the ticket “Gate” (mycue task 12):\n  looks good\n"
                                       "[q-3] reply to t-5: 📷 1 photo\n  files: media/a.jpg\n"))
        self.assertIn("`mycue queue done ID --note TEXT`", msg)
        self.assertIn("`mycue say --to ID`", msg)
        self.assertNotIn("dashbeam", msg)
        self.assertNotIn("q-0", msg)
        st = hb.listen_load()
        self.assertEqual(st["mycue"], ["q-1", "q-2", "q-3"])
        self.assertEqual(st["queue"], [])
        self.assertFalse(hb.listen_once(comments_fn=self.no_planbeam))                 # nothing twice
        rec = json.loads(next((self.tmp / "data" / "listen-turns").glob("*.json")).read_text())
        self.assertEqual((rec["chat"], rec["talk"], rec["tasks"]), ("mycue", ["q-1", "q-2", "q-3"], []))     # a mycue ticket is not a planbeam task

    def test_mycue_down_is_logged_and_nothing_is_marked(self):
        self.mc.stop()
        out = []
        self.assertFalse(hb.listen_once(say=out.append))
        self.assertTrue(out[0].startswith("listen: mycue: "))
        self.assertNotIn("mycue", json.loads((self.tmp / "data" / "listen.json").read_text()))

    def test_switching_back_and_forth_never_replays(self):
        t = time.time()
        q = self.tmp / "manager" / "queue.jsonl"
        q.parent.mkdir()
        q.write_text(json.dumps({"id": "d-1", "status": "new", "source": "voice", "at": iso(t - 100), "text": "old in dashbeam"}) + "\n")
        hb.listen_save({"memos": [], "comments": [], "queue": ["d-0"], "seeded": True, "delivered_at": t - 50})
        self.mc.inbox = [{"id": "q-old", "status": "new", "source": "memo", "at": iso(t - 60), "text": "bridged, delivered by dashbeam"},
                         {"id": "q-new", "status": "new", "source": "memo", "at": iso(t - 10), "text": "fresh"}]
        self.assertTrue(hb.listen_once())
        self.assertIn("[q-new]", self.pasted[-1])
        self.assertNotIn("q-old", self.pasted[-1])
        st = hb.listen_load()
        self.assertEqual((st["chat"], sorted(st["mycue"]), st["queue"]), ("mycue", ["q-new", "q-old"], ["d-0"]))
        with q.open("a") as f:      # while on mycue the bridge copied q-new into dashbeam's queue; then a new one arrives after the switch back
            f.write(json.dumps({"id": "d-2", "status": "new", "source": "voice", "at": iso(st["delivered_at"] - 1), "text": "bridged copy"}) + "\n")
            f.write(json.dumps({"id": "d-3", "status": "new", "source": "voice", "at": iso(st["delivered_at"] + 5), "text": "after the switch"}) + "\n")
        self.assertTrue(hb.listen_once(comments_fn=lambda: [], queue_file=q, chat="dashbeam"))
        self.assertTrue(self.pasted[-1].startswith("[listener] 1 queue item\n\n[d-3] voice memo: after the switch"))
        st = hb.listen_load()
        self.assertNotIn("chat", st)
        self.assertEqual(sorted(st["queue"]), ["d-0", "d-1", "d-2", "d-3"])
        self.assertEqual(sorted(st["mycue"]), ["q-new", "q-old"])           # kept for the next switch
        self.mc.inbox.append({"id": "q-later", "status": "new", "source": "memo", "at": iso(time.time() + 5), "text": "later"})
        self.assertTrue(hb.listen_once())
        self.assertTrue(self.pasted[-1].startswith("[listener] 1 inbox item (mycue)\n\n[q-later] memo: later"))

    def test_the_fast_loop_picks_up_a_new_item(self):
        st = {}
        self.assertFalse(hb.listen_fast(st, now=100))
        self.mc.inbox = self.items()[:1]
        self.assertFalse(hb.listen_fast(st, now=101))                       # not looked again before MYCUE_TICK
        self.assertTrue(hb.listen_fast(st, now=100 + hb.MYCUE_TICK))
        self.assertIn("[q-1]", self.pasted[0])
        self.assertFalse(st["waiting"])

    def test_the_answer_goes_through_mycue_say_and_skips_what_was_answered(self):
        self.mc.inbox = self.items()
        hb.listen_once()
        rec_at = json.loads(next((self.tmp / "data" / "listen-turns").glob("*.json")).read_text())["at"]
        self.mc.talk = [{"id": "t-1", "who": "manager", "ts": rec_at + 3, "reply_to": "q-3"}, {"id": "t-0", "who": "manager", "ts": rec_at - 100, "reply_to": "q-2"},
                        {"id": "q-9", "who": "andy", "ts": rec_at + 3, "reply_to": "q-2"}]
        tp = self.tmp / "t.jsonl"
        now = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
        tp.write_text(json.dumps({"type": "user", "origin": {"kind": "human"}, "timestamp": now, "message": {"role": "user", "content": self.pasted[0]}}))
        done = hb.listen_reply({"transcript_path": str(tp), "last_assistant_message": "the answer"}, get=self.no_planbeam)
        self.assertEqual(done, ["talk q-2"])                                 # the newest not answered during the turn (q-3 was)
        self.assertEqual(self.mc.said, [{"text": "the answer", "to": "q-2"}])

    def test_shift_and_pace_name_mycue(self):
        msg = hb.shift_message("afternoon", "stop", "17:30")
        self.assertIn("`mycue say --ask`", msg)
        self.assertNotIn("dashbeam", msg)
        hb.pace_say_default("Usage this week: fine")
        self.assertEqual(self.mc.said, [{"text": "Usage this week: fine"}])


if __name__ == "__main__":
    unittest.main()
