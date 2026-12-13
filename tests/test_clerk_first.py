"""clerk_first: `hyperbeam listen` lets the clerk try new queue items before they are pasted to the manager. Scripted model, in-memory board, fake card/close (no Ollama, planbeam or dashbeam)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from common import hb
from test_clerk import NOW, board, script


class First(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.q, self.log = self.d / "queue.jsonl", self.d / "clerk-log.jsonl"
        self.q.write_text("".join(json.dumps(x) + "\n" for x in [
            {"id": "q-a", "source": "voice", "text": "add bananas to the errand list", "status": "new"},
            {"id": "q-b", "source": "voice", "text": "fix the app", "status": "new"},
            {"id": "q-c", "source": "card", "ref": "card:c-1", "text": "yes go", "status": "new"}]))
        self.state = {"memos": [], "comments": [], "queue": [], "seeded": True}
        self.cards, self.closed, self.pasted = [], [], []
        self.patches = [mock.patch.object(hb, "DATA_DIR", self.d / "data"), mock.patch.object(hb, "load_cfg", return_value={}),
                        mock.patch.object(hb, "CLERK_LOG", lambda: self.log), mock.patch.object(hb, "listen_pane", return_value="%1"),
                        mock.patch.object(hb, "pane_ready", return_value=True), mock.patch.object(hb, "paste_to", lambda p, t: self.pasted.append(t))]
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
                                         close=self.closed.append)
        return f

    def once(self, **kw):
        return hb.listen_once(memos_file=self.d / "m.md", comments_fn=lambda: [], queue_file=self.q, say=lambda s: None, **kw)

    def test_default_is_on(self):
        self.assertIs(hb.cfg_get("clerk_first"), True)

    def test_filed_item_is_not_pasted_left_one_has_a_note(self):
        self.assertTrue(self.once(clerk=self.clerk()))
        msg = self.pasted[0]
        self.assertNotIn("bananas", msg)
        self.assertIn("[q-b]", msg)
        self.assertIn("clerk looked at it and left it: software", msg)
        self.assertIn("[q-c]", msg)                                 # card reply: never the clerk's, no note
        self.assertNotIn("(clerk looked at it and left it: )", msg)
        self.assertEqual(msg.count("clerk looked at it"), 1)
        self.assertEqual([i["id"] for i in hb.parse_queue(self.q.read_text())], ["q-b", "q-c"])    # q-a is clerk-done
        self.assertEqual(self.cards[0][0], "Clerk did 1 thing")
        self.assertIn("/tasks/1", self.cards[0][1])
        self.assertEqual(hb.listen_load()["queue"], ["q-b", "q-c"])

    def test_all_filed_pastes_nothing(self):
        self.q.write_text(json.dumps({"id": "q-a", "source": "voice", "text": "add bananas to the errand list", "status": "new"}) + "\n")
        self.assertFalse(self.once(clerk=self.clerk()))
        self.assertEqual(self.pasted, [])

    def test_not_tried_twice_when_the_pane_is_busy(self):
        with mock.patch.object(hb, "pane_ready", return_value=False):
            self.assertFalse(self.once(clerk=self.clerk()))
        chat = self.chat()
        self.assertTrue(self.once(clerk=self.clerk(chat)))
        self.assertEqual(chat.seen, [])                              # nothing asked the model again
        self.assertIn("clerk looked at it and left it: software", self.pasted[0])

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
            self.assertTrue(self.once(clerk=lambda q, s, f: hb.listen_clerk_first(q, s, f)))
        self.assertEqual(self.pasted[0].count("[q-"), 3)
        self.assertNotIn("clerk looked", self.pasted[0])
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
