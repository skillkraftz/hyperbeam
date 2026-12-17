"""clerk_first: `hyperbeam listen` lets the clerk try new queue items before they are pasted to the manager. Scripted model, in-memory board, fake card/close (no Ollama, planbeam or dashbeam)."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from common import hb
from test_clerk import NOW, board, script


class First(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.claude_out = (True, "test")             # most tests model Claude being out: unstarted items wait for the clerk
        self.q, self.log = self.d / "queue.jsonl", self.d / "clerk-log.jsonl"
        self.q.write_text("".join(json.dumps(x) + "\n" for x in [
            {"id": "q-a", "source": "voice", "text": "add bananas to the errand list", "status": "new"},
            {"id": "q-b", "source": "voice", "text": "fix the app", "status": "new"},
            {"id": "q-c", "source": "card", "ref": "card:c-1", "text": "yes go", "status": "new"}]))
        self.state = {"memos": [], "comments": [], "queue": [], "seeded": True}
        self.cards, self.closed, self.pasted = [], [], []
        self.job = {"lock": threading.Lock(), "thread": None, "inflight": set(), "out": [], "current": None, "released": set()}
        self.patches = [mock.patch.object(hb, "DATA_DIR", self.d / "data"), mock.patch.object(hb, "load_cfg", return_value={}),
                        mock.patch.object(hb, "CLERK_LOG", lambda: self.log), mock.patch.object(hb, "CLERK_TRACE", lambda: self.d / "clerk-trace.log"),mock.patch.object(hb, "listen_pane", return_value="%1"),
                        mock.patch.object(hb, "clerk_claude_out", lambda *x: self.claude_out), mock.patch.object(hb, "pane_ready", return_value=True), mock.patch.object(hb, "paste_to", lambda p, t: self.pasted.append(t))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def chat(self):
        return script([("add_comment", {"id": 1, "text": "Bananas"})], [("finish", {"summary": "bananas on #1"})], [("leave_for_manager", {"reason": "software"})])

    def clerk(self, chat=None, b=None):
        def f(queue, state, qf):
            return hb.listen_clerk_first(queue, state, qf, board=b or board(), chat=chat or self.chat(), card=lambda *a: self.cards.append(a) or f"c-{len(self.cards)}",
                                         close=self.closed.append, job=self.job)
        return f

    def settle(self):
        t = self.job["thread"]
        if t:
            t.join(10)

    def once(self, **kw):
        return hb.listen_once(memos_file=self.d / "m.md", comments_fn=lambda: [], queue_file=self.q, say=lambda s: None, **kw)

    def test_default_is_on(self):
        self.assertIs(hb.cfg_get("clerk_first"), True)

    def test_filed_item_is_not_pasted_left_one_has_a_note(self):
        self.once(clerk=self.clerk())                                  # poll 1: the batch starts in the background; the card reply is not the clerk's and goes
        self.assertEqual(len(self.pasted), 1)
        self.assertIn("[q-c]", self.pasted[0])
        self.assertNotIn("[q-a]", self.pasted[0])                      # held while the clerk has it
        self.assertNotIn("[q-b]", self.pasted[0])
        self.settle()
        self.assertTrue(self.once(clerk=self.clerk()))                 # poll 2: results picked up
        msg = self.pasted[1]
        self.assertNotIn("bananas", msg)
        self.assertIn("[q-b]", msg)
        self.assertIn("clerk looked at it and left it: software", msg)
        self.assertEqual(msg.count("clerk looked at it"), 1)
        self.assertEqual([i["id"] for i in hb.parse_queue(self.q.read_text())], ["q-b", "q-c"])    # q-a is clerk-done
        self.assertEqual(self.cards[0][0], "Clerk did 1 thing")
        self.assertIn("/tasks/1", self.cards[0][1])

    def test_all_filed_pastes_nothing(self):
        self.q.write_text(json.dumps({"id": "q-a", "source": "voice", "text": "add bananas to the errand list", "status": "new"}) + "\n")
        self.assertFalse(self.once(clerk=self.clerk()))
        self.settle()
        self.assertFalse(self.once(clerk=self.clerk()))
        self.assertEqual(self.pasted, [])
        self.assertEqual(len(self.cards), 1)

    def test_not_tried_again_when_the_pane_is_busy(self):
        with mock.patch.object(hb, "pane_ready", return_value=False):
            self.once(clerk=self.clerk())
            self.settle()
            self.assertFalse(self.once(clerk=self.clerk()))            # q-b waits, left in the queue
        self.assertEqual([i["id"] for i in hb.parse_queue(self.q.read_text())], ["q-b", "q-c"])
        chat = self.chat()
        self.assertTrue(self.once(clerk=self.clerk(chat)))
        self.settle()
        self.assertEqual(chat.seen, [])                                # an hour has not passed: the model is not asked again
        self.assertIn("clerk looked at it and left it: software", self.pasted[0])

    def test_left_item_is_looked_at_again_after_an_hour_or_when_it_changes(self):
        with mock.patch.object(hb, "pane_ready", return_value=False):
            self.once(clerk=self.clerk())
            self.settle()
            self.once(clerk=self.clerk())
            st = hb.listen_load()["clerk_tried"]["q-b"]
            chat = self.chat()
            with mock.patch.object(hb.time, "time", return_value=st["at"] + 3601):
                self.once(clerk=self.clerk(chat))
                self.settle()
            self.assertGreater(len(chat.seen), 0)

    def test_pane_never_accepts_and_a_slow_item_does_not_block_the_listener(self):
        """Claude is out: the pane takes nothing. q-a hangs for its whole cap; the listener keeps polling, later items are handled in the next batch, nothing is lost."""
        gate = threading.Event()
        real = hb.clerk_handle

        def handle(item, model, b, chat=None, think=None, now=None, limit_s=120, **kw):
            if item["id"] == "q-a":
                gate.wait(10)
                return {"id": "q-a", "outcome": "left", "timeout": True, "summary": "timeout after 120 s", "actions": [], "calls": [], "bad_ids": [], "errors": [], "stats": {"wall_s": 120}}
            return real(item, model, b, chat, think, now, limit_s, **kw)
        with mock.patch.object(hb, "pane_ready", return_value=False), mock.patch.object(hb, "clerk_handle", handle):
            t0 = time.time()
            self.assertFalse(self.once(clerk=self.clerk()))
            self.assertLess(time.time() - t0, 2)                       # the poll did not wait for the clerk
            self.q.write_text(self.q.read_text() + json.dumps({"id": "q-d", "source": "voice", "text": "add bananas to the errand list", "status": "new"}) + "\n")
            self.assertFalse(self.once(clerk=self.clerk()))            # still polling while q-a hangs; q-d is waiting for the next batch
            gate.set()
            self.settle()
            self.once(clerk=self.clerk())                              # results of batch 1; batch 2 (q-d) starts
            self.settle()
            self.once(clerk=self.clerk(self.chat()))                   # batch 2 picked up
        self.assertEqual(self.pasted, [])
        ids = [i["id"] for i in hb.parse_queue(self.q.read_text())]
        self.assertEqual(ids, ["q-a", "q-b", "q-c"])                   # q-d: clerk-done; the others still `new`, none lost
        self.assertEqual(hb.listen_load()["queue"], [])
        self.assertTrue(self.once(clerk=self.clerk()))                 # the manager is back: pasted with the clerk's notes
        self.assertIn("timeout after 120 s", self.pasted[0])
        self.assertIn("[q-b]", self.pasted[0])

    def test_claude_in_unstarted_items_go_to_the_manager_while_the_clerk_is_on_a_long_one(self):
        """A long item holds only itself: the others are pasted at once and the clerk skips them."""
        self.claude_out = (False, "in")
        gate, started = threading.Event(), threading.Event()
        real = hb.clerk_handle

        def handle(item, model, b, chat=None, think=None, now=None, limit_s=None, **kw):
            if item["id"] == "q-a":
                started.set()
                gate.wait(10)
            return real(item, model, b, chat, think, now, limit_s, **kw)
        with mock.patch.object(hb, "clerk_handle", handle):
            self.assertTrue(self.once(clerk=self.clerk()))
            self.assertIn("[q-b]", self.pasted[0])                     # not started: the manager has it now
            self.assertIn("[q-c]", self.pasted[0])
            self.assertNotIn("[q-a]", self.pasted[0])                  # the clerk's
            started.wait(5)
            gate.set()
            self.settle()
            self.once(clerk=self.clerk())
        self.assertEqual(self.job["current"], None)
        self.assertEqual(hb.listen_load()["queue"], ["q-b", "q-c"])    # q-b was never given to the model

    def test_partial_item_reaches_the_manager_with_done_and_remaining(self):
        chat = script([("add_comment", {"id": 1, "text": "Bananas"}), ("leave_for_manager", {"done": "Bananas on #1.", "remaining": "Fix the app bug: the save button (#1 is the errand ticket).",
                                                                                              "context": "#1 Weekly errand run, Inbox", "reason": "software"})],
                      [("leave_for_manager", {"reason": "software"})], [("leave_for_manager", {"reason": "software"})])
        self.once(clerk=self.clerk(chat))
        self.settle()
        self.pasted.clear()
        self.once(clerk=self.clerk(chat))
        msg = "\n".join(self.pasted)
        self.assertIn("[q-a] (clerk-partial: only the part left for you is yours)", msg)
        self.assertIn("add bananas to the errand list", msg)                  # the memo as it was
        self.assertIn("clerk did: Bananas on #1.", msg)
        self.assertIn("left for you: Fix the app bug", msg)
        self.assertIn("context: #1 Weekly errand run, Inbox", msg)
        self.assertNotIn("looked at it and left it", msg.split("[q-a]")[1].split("[q-b]")[0])
        self.assertEqual([i["id"] for i in hb.clerk_items(self.q)], ["q-b"])      # q-a is not given to the clerk again

    def test_filed_item_that_moved_today_is_told_to_the_manager_once(self):
        chat = script([("get_ticket", {"id": 2}), ("move_ticket", {"id": 2, "bucket": "This week"}), ("finish", {"summary": "moved #2"})],
                      [("leave_for_manager", {"reason": "software"})], [("leave_for_manager", {"reason": "software"})])
        self.once(clerk=self.clerk(chat))
        self.settle()
        self.pasted.clear()
        self.once(clerk=self.clerk(chat))
        msg = "\n".join(self.pasted)
        self.assertIn("clerk note: Today changed: manager must rebuild today.json slots and check Week", msg)
        self.assertNotIn("[q-a]", msg)                                         # the filed item itself is not pasted
        self.pasted.clear()
        self.once(clerk=self.clerk(chat))
        self.assertNotIn("today.json", "\n".join(self.pasted))                 # once only

    def test_one_card_a_day_merged(self):
        st = self.state
        r1 = [{"id": "q-1", "outcome": "done", "summary": "s", "actions": [{"tool": "add_comment", "ticket": 1, "title": "Errands", "args": {"text": "a"}}]}]
        r2 = [{"id": "q-2", "outcome": "done", "summary": "s", "actions": [{"tool": "add_comment", "ticket": 2, "title": "Vet", "args": {"text": "b"}}]}]
        add = lambda *a: self.cards.append(a) or f"added c-{len(self.cards)}"
        hb.listen_clerk_card(st, r1, "m", add, self.closed.append)
        hb.listen_clerk_card(st, r2, "m", add, self.closed.append)
        self.assertEqual([c[0] for c in self.cards], ["Clerk did 1 thing", "Clerk did 2 things"])
        self.assertEqual(self.closed, ["c-1"])
        self.assertIn("Errands", self.cards[1][1])
        self.assertIn("Vet", self.cards[1][1])
        self.assertEqual(self.cards[1][2], [1, 2])

    def test_ollama_down_skips_silently(self):
        with mock.patch.object(hb, "clerk_model_ok", return_value="Ollama is not answering"):
            f = lambda q, s, qf: hb.listen_clerk_first(q, s, qf, job=self.job)
            self.once(clerk=f)
            self.settle()
            self.assertTrue(self.once(clerk=f))
        self.assertEqual(self.pasted[1].count("[q-"), 2)
        self.assertNotIn("clerk looked", self.pasted[1])
        self.assertEqual(self.cards, [])

    def test_switch_off(self):
        with mock.patch.object(hb, "load_cfg", return_value={"clerk_first": False}):
            self.once(clerk=lambda *a: self.fail("the clerk must not run"))
        self.assertIn("bananas", self.pasted[0])

    def test_clerk_error_does_not_lose_items(self):
        def boom(*a):
            raise RuntimeError("x")
        self.once(clerk=boom)
        self.assertEqual(self.pasted[0].count("[q-"), 3)
