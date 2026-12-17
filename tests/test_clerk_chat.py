"""hyperbeam clerk chat / watch / trace / report, the Ollama 500 retries, update_description and done tickets: a scripted model and an in-memory board."""
import json
import tempfile
import time
import unittest
from pathlib import Path

from common import hb
from test_clerk import NOW, item, script

CLERK_DESC = ("## Now (updated 12-12 20:50)\n\nOld text.\n\n**Next steps**\n\n- [ ] Check off item 1\n\n## History\n\n"
              "- 12-12 20:50 clerk (local model, from q-0): \"x\"\n")


def tasks():
    return [{"id": 10, "title": "Groceries", "project": "Life", "bucket": "Inbox", "labels": ["time-15m"], "description": "- [ ] milk", "done": False},
            {"id": 35, "title": "Clean the apartment (laps)", "project": "Life", "bucket": "Done", "labels": ["home"], "done": True,
             "description": "### Method\n\n1. **Trash lap**: empty every can\n2. **Laundry lap**: start a load\n3. **Floors last**: vacuum, mop\n" + "x" * 5000},
            {"id": 191, "title": "How to clean", "project": "Life", "bucket": "Inbox", "labels": ["time-30m"], "description": CLERK_DESC, "done": False},
            {"id": 192, "title": "Taxes", "project": "Life", "bucket": "Inbox", "labels": [], "description": "## Now\n\nmine, not the clerk's\n\n## History\n\n- Andy\n", "done": False},
            {"id": 48, "title": "Burnt pan", "project": "How-to", "bucket": "Inbox", "labels": [], "description": "vinegar", "done": True}]


def err500(body="error parsing tool call: raw='{bad'"):
    return hb.ClerkHTTPError(500, body)


def flaky(*steps):
    """script(), where a step that is an exception is raised instead of answered."""
    real = script(*[s for s in steps if not isinstance(s, Exception)])
    order = list(steps)

    def chat(model, messages, think=None):
        s = order.pop(0) if order else None
        chat.seen.append([dict(m) for m in messages])
        if isinstance(s, Exception):
            raise s
        return real(model, messages, think)
    chat.seen = []
    return chat


class Http500(unittest.TestCase):
    def test_retry_once_with_a_nudge_then_a_smaller_context(self):
        b = hb.ClerkBoard(tasks())
        chat = flaky(err500(), err500(), [("leave_for_manager", {"reason": "software"})])
        r = hb.clerk_handle(item("x"), "m", b, chat, now=NOW)
        self.assertEqual(r["outcome"], "left")
        self.assertIn("software", r["summary"])
        self.assertEqual(len(chat.seen), 3)
        self.assertEqual(chat.seen[1][-1]["content"], "Your last answer could not be read. Answer with exactly one valid tool call.")
        self.assertEqual(sum("error parsing tool call" in e for e in r["errors"]), 2)       # the body is kept, not only the code

    def test_third_failure_leaves_the_item_with_the_body(self):
        r = hb.clerk_handle(item("x"), "m", hb.ClerkBoard(tasks()), flaky(err500(), err500(), err500("boom: the real reason")), now=NOW)
        self.assertEqual(r["outcome"], "left")
        self.assertIn("boom: the real reason", r["summary"])
        self.assertEqual(r["raw"][-1]["status"], 500)

    def test_unreadable_answer_is_retried_and_a_4xx_is_not(self):
        r = hb.clerk_handle(item("x"), "m", hb.ClerkBoard(tasks()), flaky(ValueError("bad json"), [("leave_for_manager", {"reason": "r"})]), now=NOW)
        self.assertEqual(r["summary"], "r")
        chat = flaky(hb.ClerkHTTPError(404, "model not found"))
        r = hb.clerk_handle(item("x"), "m", hb.ClerkBoard(tasks()), chat, now=NOW)
        self.assertEqual(len(chat.seen), 1)
        self.assertIn("model not found", r["summary"])

    def test_old_tool_results_are_dropped_when_the_context_grows(self):
        msgs = [{"role": "system", "content": "s"}, {"role": "tool", "content": "x" * 100}, {"role": "tool", "content": "y" * 100}]
        self.assertTrue(hb.clerk_shrink(msgs))
        self.assertIn("dropped", msgs[1]["content"])
        self.assertEqual(msgs[2]["content"], "y" * 100)

    def test_http_error_body_is_read(self):
        import io
        import urllib.error
        from unittest import mock
        e = urllib.error.HTTPError("u", 500, "Internal Server Error", {}, io.BytesIO(b'{"error":"parse failed"}'))
        with mock.patch.object(hb.urllib.request, "urlopen", side_effect=e):
            with self.assertRaises(hb.ClerkHTTPError) as c:
                hb.clerk_ollama("/api/chat", {})
        self.assertEqual((c.exception.status, c.exception.body), (500, '{"error":"parse failed"}'))


class Tools(unittest.TestCase):
    def test_done_life_tickets_are_found_and_read_but_not_changed(self):
        b = hb.ClerkBoard(tasks())
        r = hb.clerk_handle(item("find the old cleaning list"), "m", b, script([("search_tickets", {"query": "clean apartment"})], [("get_ticket", {"id": 35})],
                                                                             [("add_comment", {"id": 35, "text": "hi"})], [("leave_for_manager", {"reason": "r"})]), now=NOW)
        self.assertEqual(b.writes, [])
        self.assertTrue(any("read only" in e for e in r["errors"]))
        view = hb.clerk_ticket_view(b.show(35))
        self.assertTrue(view["done"])
        self.assertTrue(view["description"].endswith("...(trimmed)"))
        self.assertLess(len(view["description"]), 3100)
        hits = hb.clerk_search(b.tasks(with_done=True), "burnt pan vinegar")
        self.assertEqual(hits, [])                                                          # a done How-to ticket stays invisible
        self.assertTrue(hb.clerk_search(b.tasks(with_done=True), "clean apartment")[0].get("done"))
        self.assertNotIn(35, [h["id"] for h in hb.clerk_search(b.tasks(), "clean apartment laps")])      # the plain open-ticket search is unchanged

    def update(self, tid, **kw):
        b = hb.ClerkBoard(tasks())
        args = dict({"id": tid, "now": "Clean in laps.", "steps": ["Trash lap", "Floors last"]}, **kw)
        r = hb.clerk_handle(item("rewrite it from the old ticket", qid="q-7"), "m", b, script([("get_ticket", {"id": tid})], [("update_description", args)],
                                                                                          [("finish", {"summary": "rewritten"})]), now=NOW)
        return b, r

    def test_update_description_keeps_history(self):
        b, r = self.update(191)
        d = b.show(191)["description"]
        self.assertEqual(r["outcome"], "done")
        self.assertTrue(d.startswith("## Now (updated "))
        self.assertIn("- [ ] Trash lap\n- [ ] Floors last\n", d)
        self.assertNotIn("Old text", d)
        self.assertIn("## History\n\n- 12-12 20:50 clerk (local model, from q-0)", d)       # the old history stays
        self.assertTrue(d.rstrip().endswith("\"rewrite it from the old ticket\")"))          # and a new line is added
        a = r["actions"][0]
        self.assertEqual((a["tool"], a["before"], a["after"]), ("update_description", CLERK_DESC, d))

    def test_update_description_drops_headings_from_now(self):
        b, r = self.update(191, now="## Now (updated 12-12 20:53)\nClean in laps.")
        self.assertNotIn("20:53", b.show(191)["description"])
        self.assertEqual(b.show(191)["description"].count("## Now"), 1)
        b, r = self.update(191, now="## Now (updated 12-12 20:53)")
        self.assertTrue(any("now is empty" in e for e in r["errors"]))

    def test_update_description_works_on_a_ticket_the_clerk_did_not_make(self):
        b, r = self.update(192)                                   # Andy's own ticket: allowed now, with the old text saved and an undo line in the History
        d = b.show(192)["description"]
        self.assertEqual(r["outcome"], "done")
        self.assertEqual(r["actions"][0]["before"], "## Now\n\nmine, not the clerk's\n\n## History\n\n- Andy\n")
        self.assertIn("- Andy\n- ", d)
        self.assertIn(f"clerk rewrote the description (undo: `hyperbeam clerk undo {r['actions'][0]['id']}`", d)
        b = hb.ClerkBoard(tasks())
        r = hb.clerk_handle(item("x"), "m", b, script([("update_description", {"id": 191, "now": "n", "steps": []})], [("leave_for_manager", {"reason": "r"})]), now=NOW)
        self.assertTrue(any("call get_ticket 191" in e for e in r["errors"]))                # only a ticket seen in this item
        self.assertEqual(b.writes, [])

    def test_update_description_on_an_empty_ticket(self):
        t = tasks()
        t[0]["description"] = ""
        b = hb.ClerkBoard(t)
        r = hb.clerk_handle(item("x"), "m", b, script([("get_ticket", {"id": 10})], [("update_description", {"id": 10, "now": "n", "steps": ["a"]})],
                                                      [("finish", {"summary": "ok"})]), now=NOW)
        self.assertIn("## History", b.show(10)["description"])
        self.assertEqual(r["outcome"], "done")


class Trace(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def run_batch(self):
        q, log = self.d / "queue.jsonl", self.d / "clerk-log.jsonl"
        q.write_text(json.dumps({"id": "q-a", "source": "voice", "ref": None, "text": "add milk to groceries", "status": "new"}) + "\n")
        out = []
        chat = script([("search_tickets", {"query": "groceries"})], [("add_comment", {"id": 10, "text": "milk"})], [("finish", {"summary": "milk on #10"})])
        hb.clerk_run(False, "m", hb.ClerkBoard(tasks()), q, log, chat, out.append, card=lambda *a: "c", now=NOW)
        return self.d / "clerk-trace.log"

    def test_batch_writes_a_readable_trace_block(self):
        text = self.run_batch().read_text()
        for want in ("== ", "q-a (voice) m", "memo: add milk to groceries", "-- round 1: ", "> search_tickets {\"query\": \"groceries\"}", "< {\"tickets\"", "> add_comment",
                     "=> clerk-done: milk on #10"):
            self.assertIn(want, text)

    def test_rotation(self):
        f = self.d / "clerk-trace.log"
        f.write_text("x" * (hb.CLERK_TRACE_MAX + 1))
        hb.clerk_trace_write(f, ["new"])
        self.assertEqual(f.read_text(), "new\n")
        self.assertEqual(len(f.with_name("clerk-trace.log.1").read_text()), hb.CLERK_TRACE_MAX + 1)

    def test_watch_prints_the_tail_in_colour_only_on_a_tty(self):
        f = self.run_batch()
        out = []
        hb.clerk_watch(f, out=out.append, color=False, lines=3, follow=False)
        self.assertEqual(len(out), 3)
        self.assertNotIn("\033", "".join(out))
        out = []
        hb.clerk_watch(f, out=out.append, color=True, lines=50, follow=False)
        self.assertTrue(any(l.startswith("\033[1;32m=> clerk-done") for l in out))

    def test_watch_follows_new_lines(self):
        f = self.d / "t.log"
        f.write_text("== old\n")
        out, n = [], [0]

        def stop():
            n[0] += 1
            if n[0] == 1:
                with open(f, "a") as fh:
                    fh.write("== new\npartial")
            return n[0] > 2
        real = hb.time.sleep
        hb.time.sleep = lambda s: None
        try:
            hb.clerk_watch(f, out=out.append, color=False, lines=5, stop=stop)
        finally:
            hb.time.sleep = real
        self.assertEqual(out, ["== old", "== new"])             # the half line waits


class Capabilities(unittest.TestCase):
    def test_bench_keeps_the_last_run_table_up_to_date(self):
        from test_clerk import SAMPLE
        d = Path(tempfile.mkdtemp())
        (d / "cases.json").write_text(json.dumps(SAMPLE))
        caps = d / "CAPABILITIES.md"
        caps.write_text("# What it can do\n\nhand-written text\n")
        rows = [{"model": "m", "right_action": 1, "n": 1, "right_ticket": 1, "act_cases": 1, "left_ok": 0, "leave_cases": 0, "acted_wrongly": 0, "hallucinated_ids": 0,
                 "load_s": 1, "s_median": 3, "s_worst": 3, "s_per_item": 3, "gen_tps": 10, "prompt_tps": 100, "tokens_per_item": 5}]
        detail = [{"model": "m", "case": "s01", "timeout": False, "score": {"action": True, "ticket": True}, "stats": {"wall_s": 3}, "actions": [{"tool": "add_comment", "ticket": 1}],
                   "outcome": "done"}]
        for _ in range(2):
            hb.clerk_capabilities_update(caps, rows, detail, "quick", d / "cases.json")
        text = caps.read_text()
        self.assertTrue(text.startswith("# What it can do\n\nhand-written text\n"))
        self.assertEqual(text.count("## Last bench run"), 1)
        self.assertIn("| s01 |", text)
        self.assertIn("add_comment:1", text)


class Chat(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.out = []

    def repl(self, lines, chat, dry=False, board=None):
        it = iter(lines)
        self.board = board or hb.ClerkBoard(tasks())
        rc = hb.clerk_chat_repl("m", dry, None, self.board, chat, inp=lambda p: next(it), out=self.out.append, color=False, report_dir=self.d / "reports",
                                log_file=self.d / "log.jsonl", trace_file=self.d / "t.log", now=NOW)
        return rc, "\n".join(self.out)

    def test_session(self):
        chat = script([("search_tickets", {"query": "groceries"})], [("add_comment", {"id": 10, "text": "milk"})], [("finish", {"summary": "milk on #10"})],
                      [("leave_for_manager", {"reason": "the other one is software"})])
        rc, out = self.repl(["add milk to groceries", "no, the other ticket", "/history", "/report", "/quit"], chat)
        self.assertEqual(rc, 0)
        self.assertIn("LIVE: changes go to planbeam", out)
        self.assertIn("   > add_comment", out)
        self.assertIn("=> clerk-done: milk on #10", out)
        self.assertIn("=> left for the manager: the other one is software", out)
        second = chat.seen[-1]                                                                   # the second line saw the first one's conversation
        self.assertTrue(any("add milk to groceries" in str(m.get("content")) for m in second))
        self.assertEqual(second[-1]["content"].split("\n")[2], "no, the other ticket")
        log = [json.loads(l) for l in (self.d / "log.jsonl").read_text().splitlines()]
        self.assertEqual([(x["tool"], x["source"]) for x in log], [("add_comment", "chat"), ("finish", "chat"), ("leave_for_manager", "chat")])
        rep = (self.d / "reports").iterdir().__next__()
        self.assertIn(str(rep), out)
        text = rep.read_text()
        self.assertIn("no, the other ticket", text)
        self.assertIn("## Raw answers from Ollama", text)
        self.assertIn("## What the model was given", text)
        self.assertIn(" 1 ", out.split("\n")[-3] + " 1 ")

    def test_dry_writes_nothing_and_new_forgets(self):
        chat = script([("get_ticket", {"id": 10})], [("add_comment", {"id": 10, "text": "milk"})], [("finish", {"summary": "ok"})], [("leave_for_manager", {"reason": "r"})])
        rc, out = self.repl(["milk", "/live", "/new", "again", "/model other", "/bogus", "/full", "/quit"], chat, dry=True)
        self.assertIn("DRY RUN", out)
        self.assertIn("would add_comment", out)
        self.assertEqual([json.loads(l)["tool"] for l in (self.d / "log.jsonl").read_text().splitlines()], ["leave_for_manager"])    # only the live one was logged
        self.assertEqual(len(chat.seen[-1]), 2)                                                  # /new: system + the new line only
        self.assertIn("unknown command /bogus", out)

    def test_http_error_shows_in_the_chat(self):
        chat = flaky(err500("kaputt"), err500("kaputt"), err500("kaputt"))
        rc, out = self.repl(["hello", "/quit"], chat)
        self.assertIn("   ! ollama HTTP 500", out)
        self.assertIn("kaputt", out)
        self.assertIn("=> left for the manager: error: HTTP 500: kaputt", out)

    def test_window_needs_the_manager_session(self):
        from unittest import mock
        with mock.patch.object(hb, "session_exists", return_value=False):
            self.assertEqual(hb.clerk_window("clerk", ["chat"]), 1)
        calls = []
        with mock.patch.object(hb, "session_exists", return_value=True), mock.patch.object(hb, "tmux", lambda *a, **k: calls.append(a) or mock.Mock(stdout="menu\n")):
            self.assertEqual(hb.clerk_window("clerk", ["chat", "--dry-run"]), 0)
        self.assertEqual(calls[1][:6], ("new-window", "-d", "-t", "=manager:", "-n", "clerk"))
        self.assertTrue(calls[1][-1].endswith("hyperbeam clerk chat --dry-run"))


if __name__ == "__main__":
    unittest.main()
