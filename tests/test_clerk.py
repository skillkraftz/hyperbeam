"""hyperbeam clerk: the tools, the loop, the queue/log/card side effects and the bench, with a scripted model (no Ollama) and an in-memory board (no planbeam)."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from common import HERE, hb

SAMPLE = json.loads((HERE / "clerk" / "sample-cases.json").read_text())
NOW = SAMPLE["now"]


def script(*steps):
    """A fake clerk_chat: each step is a list of (tool, args) calls, or a string (a reply with no tool call). Records the messages it was given."""
    steps, seen = list(steps), []

    def chat(model, messages, think=None):
        seen.append([dict(m) for m in messages])
        s = steps.pop(0) if steps else [("leave_for_manager", {"reason": "script ran out"})]
        msg = {"role": "assistant", "content": s} if isinstance(s, str) else \
            {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in s]}
        return {"message": msg, "eval_count": 10, "eval_duration": 1e9, "prompt_eval_count": 100, "prompt_eval_duration": 1e9, "load_duration": 0}
    chat.seen = seen
    return chat


def board():
    return hb.ClerkBoard(SAMPLE["board"])


def item(text, ref=None, source="voice", qid="q-1"):
    return {"id": qid, "source": source, "ref": ref, "text": text}


class Tools(unittest.TestCase):
    def test_search_finds_by_title_and_prefix(self):
        hits = hb.clerk_search(board().tasks(), "grocery list")
        self.assertEqual(hits[0]["id"], 1)
        self.assertNotIn(6, [h["id"] for h in hb.clerk_search(board().tasks(), "sprint plan music")])     # Plans is not the clerk's

    def test_comment_is_prefixed_and_logged(self):
        b = board()
        r = hb.clerk_handle(item("add bananas"), "m", b, script([("search_tickets", {"query": "grocery"})], [("add_comment", {"id": 1, "text": "Bananas"})],
                                                                [("finish", {"summary": "bananas on #1"})]), now=NOW)
        self.assertEqual(r["outcome"], "done")
        self.assertTrue(b.show(1)["comments"][-1]["text"].startswith("clerk: Bananas"))
        self.assertEqual(r["actions"][0]["ticket"], 1)

    def test_write_needs_a_seen_id_and_unknown_ids_count(self):
        b = board()
        r = hb.clerk_handle(item("x"), "m", b, script([("add_comment", {"id": 2, "text": "hi"})], [("add_comment", {"id": 99, "text": "hi"})],
                                                      [("leave_for_manager", {"reason": "unsure"})]), now=NOW)
        self.assertEqual(b.writes, [])
        self.assertEqual(r["bad_ids"], [99])
        self.assertEqual(r["outcome"], "left")

    def test_only_life_tickets_change(self):
        b = board()
        r = hb.clerk_handle(item("x"), "m", b, script([("get_ticket", {"id": 5})], [("move_ticket", {"id": 5, "bucket": "Today"})], [("finish", {"summary": "s"})]), now=NOW)
        self.assertEqual(b.writes, [])
        self.assertEqual(r["outcome"], "left")       # finish without an action is not done

    def test_tick_and_move(self):
        b = board()
        r = hb.clerk_handle(item("did litter", ref="task:2", source="ticket"), "m", b,
                            script([("tick_checklist", {"id": 2, "item": "litter boxes"}), ("move_ticket", {"id": 2, "bucket": "This week", "due": "2026-12-13"})],
                                   [("finish", {"summary": "ok"})]), now=NOW)
        self.assertIn("- [x] Litter boxes scooped", b.show(2)["description"])
        self.assertEqual((b.show(2)["bucket"], b.show(2)["due"]), ("This week", "2026-12-13"))
        self.assertEqual([a["tool"] for a in r["actions"]], ["tick_checklist", "move_ticket"])
        self.assertEqual(r["actions"][1]["before"], {"bucket": "Today", "due": None})

    def test_tick_refuses_an_unclear_line(self):
        with self.assertRaises(ValueError):
            hb.clerk_checklist_line(board().show(4)["description"], "ask")

    def test_create_ticket_style(self):
        b = board()
        r = hb.clerk_handle(item("call the vet monday", qid="q-9"), "m", b,
                            script([("search_tickets", {"query": "vet"})], [("create_ticket", {"title": "Call the vet", "now": "Call Monday.", "steps": ["Call the vet"], "time_label": "time-2h"})],
                                   [("create_ticket", {"title": "Call the vet", "now": "Call Monday.", "steps": ["Call the vet"], "time_label": "time-15m", "due": "2026-12-14"})],
                                   [("finish", {"summary": "made it"})]), now=NOW)
        self.assertEqual(len(r["actions"]), 1)                     # time-2h was refused
        t = b.show(r["actions"][0]["ticket"])
        self.assertLess(t["id"], 0)
        self.assertTrue(t["description"].startswith("## Now (updated"))
        self.assertIn("- [ ] Call the vet", t["description"])
        self.assertIn("q-9", t["description"])
        self.assertEqual((t["bucket"], t["labels"], t["project"]), ("Inbox", ["time-15m"], "Life"))

    def test_no_tool_call_twice_leaves(self):
        r = hb.clerk_handle(item("hm"), "m", board(), script("I think...", "still thinking"), now=NOW)
        self.assertEqual(r["outcome"], "left")

    def test_think_tags_are_stripped(self):
        self.assertEqual(hb.clerk_strip_think("<think>long</think>\n\nhi"), ("hi", len("<think>long")))

    def test_claude_out(self):
        rl = {"five_hour": {"used_percentage": 100, "resets_at": NOW + 600}, "seven_day": {"used_percentage": 40, "resets_at": NOW + 9999}}
        self.assertTrue(hb.clerk_claude_out(rl, "", NOW)[0])
        rl["five_hour"]["used_percentage"] = 50
        self.assertFalse(hb.clerk_claude_out(rl, "> \n", NOW)[0])
        self.assertTrue(hb.clerk_claude_out(rl, "...\n5-hour limit reached ∙ resets 3pm\n", NOW)[0])
        rl["five_hour"] = {"used_percentage": 100, "resets_at": NOW - 5}      # an old window does not count
        self.assertFalse(hb.clerk_claude_out(rl, "", NOW)[0])


class Run(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.q, self.log = self.d / "queue.jsonl", self.d / "clerk-log.jsonl"
        lines = [{"id": "q-a", "source": "voice", "ref": None, "text": "add bananas to the errand list", "status": "new"},
                 {"id": "q-b", "source": "voice", "ref": None, "text": "fix the app", "status": "new"},
                 {"id": "q-c", "source": "card", "ref": "card:c-1", "text": "yes go", "status": "new"},
                 {"id": "q-d", "source": "voice", "ref": None, "text": "old", "status": "new"}, {"id": "q-d", "status": "handled"}]
        self.q.write_text("".join(json.dumps(x) + "\n" for x in lines))
        self.cards = []

    def chat(self):
        return script([("search_tickets", {"query": "errand"})], [("add_comment", {"id": 1, "text": "Bananas"})], [("finish", {"summary": "bananas on #1"})],
                      [("leave_for_manager", {"reason": "software"})])

    def run_clerk(self, dry):
        out = []
        rc = hb.clerk_run(dry, "m", board(), self.q, self.log, self.chat(), out.append, card=lambda *a: self.cards.append(a) or "c-9", now=NOW)
        return rc, "\n".join(out)

    def test_real_run(self):
        rc, out = self.run_clerk(False)
        self.assertEqual(rc, 0)
        last = [json.loads(l) for l in self.q.read_text().splitlines()][-1]
        self.assertEqual((last["id"], last["status"]), ("q-a", "clerk-done"))
        self.assertEqual([i["id"] for i in hb.clerk_items(self.q)], ["q-b"])        # q-b stays new for the manager; the card reply is never the clerk's
        log = [json.loads(l) for l in self.log.read_text().splitlines()]
        self.assertEqual([(x["queue_id"], x["tool"]) for x in log], [("q-a", "add_comment"), ("q-a", "finish"), ("q-b", "leave_for_manager")])
        self.assertEqual(log[0]["model"], "m")
        title, text, refs = self.cards[0]
        self.assertEqual(title, "Clerk did 1 thing")
        self.assertIn("/tasks/1)", text)
        self.assertIn("q-b", text)
        self.assertEqual(refs, [1])

    def test_dry_run_writes_nothing(self):
        before = self.q.read_text()
        rc, out = self.run_clerk(True)
        self.assertEqual(self.q.read_text(), before)
        self.assertFalse(self.log.exists())
        self.assertEqual(self.cards, [])
        self.assertIn("would add_comment", out)


class Bench(unittest.TestCase):
    def test_bench_scores(self):
        d = Path(tempfile.mkdtemp())
        f = d / "cases.json"
        data = dict(SAMPLE, cases=[c for c in SAMPLE["cases"] if c["id"] in ("s01", "s05", "s08")])
        f.write_text(json.dumps(data))
        chat = script([("search_tickets", {"query": "grocery"})], [("add_comment", {"id": 1, "text": "Bananas"})], [("finish", {"summary": "ok"})],   # s01 right
                      [("leave_for_manager", {"reason": "software"})],                                                                              # s05 right
                      [("get_ticket", {"id": 3})], [("move_ticket", {"id": 3, "bucket": "Inbox"})], [("finish", {"summary": "moved"})])              # s08 acted: wrong
        out = []
        hb.clerk_bench(f, ["fake"], [None], out=out.append, chat=chat, json_out=d / "r.json", pick="all")
        row = json.loads((d / "r.json").read_text())["rows"][0]
        self.assertEqual((row["right_action"], row["right_ticket"], row["left_ok"], row["acted_wrongly"], row["n"]), (2, 1, 1, 1, 3))
        self.assertIn("| fake | 2/3 |", "\n".join(out))

    def test_quick_pick_timeout_and_budget(self):
        d = Path(tempfile.mkdtemp())
        f = d / "cases.json"
        f.write_text(json.dumps(SAMPLE))

        def slow(model, messages, think=None):          # every round "takes" 70 s: the second round passes the 120 s limit
            slow.t += 70
            return {"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "search_tickets", "arguments": {"query": "x"}}}]},
                    "eval_count": 900, "eval_duration": 30e9}
        slow.t = 0
        real = hb.time.time
        hb.time.time = lambda: 1000.0 + slow.t
        try:
            out = []
            hb.clerk_bench(f, ["a", "b"], [False], out=out.append, chat=slow, json_out=d / "r.json", pick="quick", budget_s=250)
        finally:
            hb.time.time = real
        res = json.loads((d / "r.json").read_text())
        self.assertEqual([x["case"] for x in res["detail"]], ["s01", "s04"])      # quick = s04, s01, s05 (file order); the budget ends after two
        self.assertTrue(all(x["timeout"] and x["turns"] == 2 for x in res["detail"]))
        self.assertEqual(res["rows"][0]["timeouts"], 2)
        self.assertIn("not run (budget of 4 min used up): a think=off s05, b", "\n".join(out))

    def test_sample_file_is_valid(self):
        ids = {t["id"] for t in SAMPLE["board"]}
        for c in SAMPLE["cases"]:
            for tool, tid in c["expect"]["actions"]:
                self.assertIn(tool, {t["function"]["name"] for t in hb.clerk_tools()})
                self.assertTrue(tid is None or tid in ids)


if __name__ == "__main__":
    unittest.main()
