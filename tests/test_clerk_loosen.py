"""The clerk used first (PR clerk-loosen): rewrite any open Life description with an undo trail, comments on How-to/Ideas, the no-clerk label, today_sync, the partial hand-off,
`hyperbeam clerk undo`. Scripted model, in-memory board."""
import json
import tempfile
import unittest
from pathlib import Path

from common import hb
from test_clerk import NOW, item, script

DESC13 = "## Now (updated 12-08 14:35)\n\n**Nothing to do today.**\n\n- [ ] Read the balances\n- [ ] Tell the manager\n\n## History\n\n- 12-08: moved (Andy)."


def tasks():
    return [
        {"id": 13, "title": "Put real balances into moneybeam", "project": "Life", "bucket": "Today", "due": "2026-12-11", "labels": ["money"], "description": DESC13, "done": False},
        {"id": 14, "title": "Plain ticket without history", "project": "Life", "bucket": "Inbox", "due": None, "labels": [], "description": "Call about the thing.", "done": False},
        {"id": 15, "title": "Taxes (private)", "project": "Life", "bucket": "This week", "due": None, "labels": ["no-clerk"], "description": "## Now\n\nsecret\n\n## History\n\n- x", "done": False},
        {"id": 16, "title": "Burnt pan", "project": "How-to", "bucket": "To-Do", "due": None, "labels": [], "description": "vinegar", "done": False},
        {"id": 17, "title": "Song idea", "project": "Ideas", "bucket": "New", "due": None, "labels": [], "description": "a tune", "done": False},
        {"id": 18, "title": "Sprint plan", "project": "Plans", "bucket": "To-Do", "due": None, "labels": [], "description": "plan", "done": False},
        {"id": 19, "title": "Long one", "project": "Life", "bucket": "Inbox", "due": None, "labels": [], "description": "x" * 3500, "done": False},
    ]


def run(text, *steps, b=None, ref=None):
    b = b or hb.ClerkBoard(tasks())
    return b, hb.clerk_handle(item(text, ref=ref, qid="q-1"), "m", b, script(*steps), now=NOW)


BAL = {"id": 13, "now": "Balances: checking $120, card $40.", "steps": ["Read the balances", "Tell the manager"]}


class Rewrite(unittest.TestCase):
    def test_numbers_into_ticket_13(self):
        b, r = run("put my balances into ticket 13's description: checking 120, card 40", [("get_ticket", {"id": 13})], [("update_description", BAL)], [("finish", {"summary": "done"})])
        d = b.show(13)["description"]
        self.assertEqual(r["outcome"], "done")
        a = r["actions"][0]
        self.assertEqual(a["before"], DESC13)                                   # the old text, whole, for the log
        self.assertIn("Balances: checking $120", d)
        self.assertIn("## History\n\n- 12-08: moved (Andy).\n- ", d)            # the old history stays
        self.assertIn(f"clerk rewrote the description (undo: `hyperbeam clerk undo {a['id']}`", d)

    def test_a_ticket_without_history_is_fine_and_gets_one(self):
        b, r = run("x", [("get_ticket", {"id": 14})], [("update_description", {"id": 14, "now": "Call.", "steps": ["Call"]})], [("finish", {"summary": "s"})])
        self.assertEqual(r["outcome"], "done")
        self.assertIn("## History\n\n- ", b.show(14)["description"])

    def test_it_must_have_read_the_ticket_and_short_ones_only(self):
        b, r = run("x", [("search_tickets", {"query": "balances"})], [("update_description", BAL)], [("leave_for_manager", {"reason": "r"})])
        self.assertTrue(any("get_ticket 13" in e for e in r["errors"]))
        self.assertEqual(b.writes, [])
        b, r = run("x", [("get_ticket", {"id": 19})], [("update_description", {"id": 19, "now": "n", "steps": []})], [("leave_for_manager", {"reason": "r"})])
        self.assertTrue(any("too long" in e for e in r["errors"]))
        self.assertEqual(b.writes, [])

    def test_the_comment_ticket_counts_as_read(self):
        b, r = run("put the numbers in", [("update_description", BAL)], [("finish", {"summary": "s"})], ref="task:13")
        self.assertEqual(r["outcome"], "done")

    def test_no_clerk_label_blocks_every_write(self):
        for call in [("update_description", {"id": 15, "now": "n", "steps": []}), ("add_comment", {"id": 15, "text": "hi"}), ("move_ticket", {"id": 15, "bucket": "Today"})]:
            b, r = run("x", [("get_ticket", {"id": 15})], [call], [("leave_for_manager", {"reason": "no-clerk"})])
            self.assertEqual(b.writes, [], call)
            self.assertTrue(any("no-clerk" in e for e in r["errors"]), call)
        view = hb.clerk_ticket_view(hb.ClerkBoard(tasks()).show(15))
        self.assertFalse(view["update_description_allowed"])


class Comments(unittest.TestCase):
    def test_howto_and_ideas_yes_plans_no(self):
        for tid, ok in ((16, True), (17, True), (18, False)):
            b, r = run("x", [("get_ticket", {"id": tid})], [("add_comment", {"id": tid, "text": "a fact"})], [("leave_for_manager", {"reason": "r"})])
            self.assertEqual(len(b.writes), 1 if ok else 0, tid)
        b, r = run("x", [("get_ticket", {"id": 16})], [("move_ticket", {"id": 16, "bucket": "Today"})], [("leave_for_manager", {"reason": "r"})])
        self.assertEqual(b.writes, [])                                          # moves and rewrites stay Life only


class Moves(unittest.TestCase):
    def test_today_sync(self):
        b, r = run("push 13", [("get_ticket", {"id": 13})], [("move_ticket", {"id": 13, "bucket": "This week"})], [("finish", {"summary": "s"})])
        self.assertTrue(r["today_sync"])
        self.assertTrue(r["actions"][0]["today_sync"])
        b, r = run("pull 14", [("get_ticket", {"id": 14})], [("move_ticket", {"id": 14, "bucket": "Today"})], [("finish", {"summary": "s"})])
        self.assertTrue(r["today_sync"])
        b, r = run("pull 14", [("get_ticket", {"id": 14})], [("move_ticket", {"id": 14, "bucket": "This week"})], [("finish", {"summary": "s"})])
        self.assertFalse(r["today_sync"])                                       # Inbox -> This week: Today is untouched
        b, r = run("done", [("get_ticket", {"id": 14})], [("move_ticket", {"id": 14, "bucket": "Done"})], [("leave_for_manager", {"reason": "r"})])
        self.assertEqual(b.writes, [])                                          # no closing

    def test_card_and_cli_mention_today(self):
        b, r = run("push 13", [("get_ticket", {"id": 13})], [("move_ticket", {"id": 13, "bucket": "This week"})], [("finish", {"summary": "s"})])
        text = hb.clerk_card_text([r], "m")
        self.assertIn("**Today changed**", text)
        self.assertIn("manager must rebuild today.json slots and check Week", text)


class Partial(unittest.TestCase):
    LEAVE = ("leave_for_manager", {"done": "Put the balances on #13.", "remaining": "Pay the RG&E bill from the house fund. #22 is the errand ticket (due 12-19).",
                                   "context": "#22 Errands, due 12-19", "reason": "paying is the manager's"})

    def test_partial_when_something_was_done(self):
        b, r = run("balances on 13 and pay the RG&E bill", [("get_ticket", {"id": 13})], [("add_comment", {"id": 13, "text": "checking 120"}), self.LEAVE])
        self.assertEqual(r["outcome"], "partial")
        self.assertEqual((r["done"], r["context"]), ("Put the balances on #13.", "#22 Errands, due 12-19"))
        self.assertIn("RG&E", r["remaining"])
        self.assertEqual(r["summary"], "paying is the manager's")

    def test_left_when_nothing_was_done(self):
        b, r = run("fix the app", [self.LEAVE])
        self.assertEqual(r["outcome"], "left")
        self.assertEqual(b.writes, [])

    def test_a_timeout_after_an_action_is_partial(self):
        def chat(model, msgs, think=None):
            if len(msgs) < 4:
                return {"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "get_ticket", "arguments": {"id": 13}}},
                                                                                       {"function": {"name": "add_comment", "arguments": {"id": 13, "text": "a"}}}]}}
            raise TimeoutError("slow")
        r = hb.clerk_handle(item("x"), "m", hb.ClerkBoard(tasks()), chat, now=NOW, limit_s=None)
        self.assertEqual(r["outcome"], "partial")

    def test_the_prompt_says_do_the_parts_first(self):
        s = hb.clerk_system(NOW)
        self.assertIn("Never hand over the whole item when part of it was simple", s)
        self.assertIn("Leave the DECISION for the manager, but you may add the facts and file the simple parts", s)
        self.assertIn("no-clerk", s)
        names = [t["function"]["name"] for t in hb.clerk_tools()]
        self.assertNotIn("run_shell", names)
        self.assertEqual(sorted(names), sorted(["search_tickets", "get_ticket", "add_comment", "create_ticket", "move_ticket", "tick_checklist", "update_description", "finish", "leave_for_manager"]))

    def test_score_partial_and_remaining(self):
        case = {"expect": {"actions": [["add_comment", 13]], "outcome": "partial", "remaining_has": ["RG&E"]}}
        b, r = run("x", [("get_ticket", {"id": 13})], [("add_comment", {"id": 13, "text": "a"}), self.LEAVE])
        self.assertTrue(hb.clerk_score(case, r)["action"])
        case["expect"]["remaining_has"] = ["mortgage"]
        self.assertFalse(hb.clerk_score(case, r)["action"])
        self.assertTrue(hb.clerk_score({"expect": {"actions": [["add_comment", 13]], "outcome": "left"}}, r)["action"])     # an old "left" case still takes a partial


class RunSide(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.q, self.log = self.d / "queue.jsonl", self.d / "clerk-log.jsonl"
        self.q.write_text("".join(json.dumps(x) + "\n" for x in [{"id": "q-p", "source": "voice", "text": "balances to 13 and pay the bill", "status": "new"},
                                                                 {"id": "q-m", "source": "voice", "text": "push 13 to this week", "status": "new"}]))

    def go(self, *steps, only=None, dry=False):
        out, cards = [], []
        hb.clerk_run(dry, "m", hb.ClerkBoard(tasks()), self.q, self.log, script(*steps), out.append, card=lambda *a: cards.append(a) or "c-1", now=NOW, only=only)
        return "\n".join(out), cards

    def test_partial_item_is_marked_in_the_queue_and_not_retried(self):
        out, cards = self.go([("get_ticket", {"id": 13})], [("add_comment", {"id": 13, "text": "x"}), Partial.LEAVE], only={"q-p"})
        q = {i["id"]: i for i in hb.parse_queue(self.q.read_text())}["q-p"]
        self.assertEqual((q["status"] if "status" in q else "new", q["clerk"], q["clerk_remaining"][:12]), ("new", "partial", "Pay the RG&E"))
        self.assertIn("balances to 13", q["text"])                              # the memo itself is untouched
        self.assertEqual([i["id"] for i in hb.clerk_items(self.q)], ["q-m"])    # the clerk does not run it again
        log = [json.loads(l) for l in self.log.read_text().splitlines()]
        self.assertTrue(log[0]["id"].startswith("a-"))
        self.assertTrue(log[-1]["partial"])
        self.assertIn("clerk-partial", out)
        self.assertIn("Partly done (clerk-partial)", cards[0][1])

    def test_today_sync_in_the_queue_note_and_output(self):
        out, cards = self.go([("get_ticket", {"id": 13})], [("move_ticket", {"id": 13, "bucket": "This week"}), ("finish", {"summary": "moved"})], only={"q-m"})
        last = json.loads(self.q.read_text().splitlines()[-1])
        self.assertEqual((last["status"], last["today_sync"]), ("clerk-done", True))
        self.assertIn("today.json", last["note"])
        self.assertIn("today.json", out)
        self.assertIn("today.json", cards[0][1])

    def test_dry_run_writes_nothing(self):
        before = self.q.read_text()
        self.go([("get_ticket", {"id": 13})], [("add_comment", {"id": 13, "text": "x"}), Partial.LEAVE], only={"q-p"}, dry=True)
        self.assertEqual(self.q.read_text(), before)
        self.assertFalse(self.log.exists())


class Undo(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.q, self.log = self.d / "queue.jsonl", self.d / "clerk-log.jsonl"
        self.q.write_text(json.dumps({"id": "q-1", "source": "voice", "text": "stuff", "status": "new"}) + "\n")
        self.b = hb.ClerkBoard(tasks())
        self.out = []
        hb.clerk_run(False, "m", self.b, self.q, self.log, script([("get_ticket", {"id": 13}), ("get_ticket", {"id": 14})],
                     [("update_description", BAL), ("move_ticket", {"id": 13, "bucket": "This week", "due": "2026-12-20"}), ("tick_checklist", {"id": 13, "item": "Tell the manager"}),
                      ("add_comment", {"id": 14, "text": "a fact"}), ("create_ticket", {"title": "New", "now": "n", "steps": ["s"], "time_label": "time-15m"})],
                     [("finish", {"summary": "s"})]), self.out.append, card=lambda *a: "c-1", now=NOW)
        self.acts = {json.loads(l)["tool"]: json.loads(l) for l in self.log.read_text().splitlines()}

    def undo(self, ident, yes=False):
        out = []
        rc = hb.clerk_undo(ident, yes, self.b, self.log, out.append)
        return rc, "\n".join(out)

    def test_preview_changes_nothing(self):
        n = len(self.b.writes)
        rc, out = self.undo(self.acts["update_description"]["id"])
        self.assertIn("restore the description of #13", out)
        self.assertIn("preview", out)
        self.assertEqual(len(self.b.writes), n)
        self.assertIn("Balances", self.b.show(13)["description"])

    def test_restore_description_by_log_id(self):
        a = self.acts["update_description"]
        self.b.update(13, bucket="Today", desc=a["after"])                      # (move and tick came after: put the text back as the clerk left it)
        rc, out = self.undo(a["id"], yes=True)
        self.assertEqual(rc, 0)
        self.assertEqual(self.b.show(13)["description"], DESC13)
        rc, out = self.undo(a["id"], yes=True)                                   # a second time: nothing left
        self.assertEqual(rc, 1)
        self.assertIn("no action to undo", out)

    def test_a_description_changed_since_is_not_overwritten(self):
        a = self.acts["update_description"]
        self.b.t[13]["description"] += "\nAndy added a line"
        rc, out = self.undo(a["id"], yes=True)
        self.assertEqual(rc, 2)
        self.assertIn("cannot", out)
        self.assertIn("Andy added a line", self.b.show(13)["description"])

    def test_by_queue_id_undoes_everything_it_can(self):
        rc, out = self.undo("q-1", yes=True)
        self.assertIn("untick", out)
        self.assertIn("move #13", out)
        self.assertIn("ignore my comment above (undone)", out)
        self.assertIn("never deletes", out)                                      # the created ticket
        self.assertEqual(rc, 2)                                                  # one step could not be done
        t = self.b.show(13)
        self.assertEqual((t["bucket"], t["due"]), ("Today", "2026-12-11"))
        self.assertIn("- [ ] Tell the manager", t["description"])
        self.assertEqual(self.b.show(14)["comments"][-1]["text"].split("\n")[0], "clerk: ignore my comment above (undone)")
        self.assertEqual(self.b.show(13)["description"].count("[x]"), 0)
        undone = [json.loads(l) for l in self.log.read_text().splitlines() if json.loads(l)["tool"] == "undo"]
        self.assertEqual(len(undone), 4)

    def test_move_back_clears_a_due_date_it_added(self):
        self.b.t[14]["due"] = None
        a = {"id": "a-x", "tool": "move_ticket", "ticket": 14, "before": {"bucket": "Inbox", "due": None}, "after": {"bucket": "This week", "due": "2026-12-20"}}
        self.b.t[14].update(bucket="This week", due="2026-12-20")
        what, fn, why = hb.clerk_undo_step(self.b, a)
        fn()
        self.assertEqual((self.b.show(14)["bucket"], self.b.show(14)["due"]), ("Inbox", None))

    def test_unknown_id(self):
        rc, out = self.undo("a-nope")
        self.assertEqual(rc, 1)
