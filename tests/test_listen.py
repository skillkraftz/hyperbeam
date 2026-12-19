"""hyperbeam listen: memos.md items, planbeam comments (a fake Vikunja), the message, delivery only into an idle pane with an empty box (an isolated tmux
server with a cat pane that draws Claude's box), delivered items remembered. Runs in the lab: `hyperbeam hyperbeam test`."""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from common import hb

MEMOS = """# Memos for the manager

(header)

- [ ] 2026-12-04 11:40 #manager (dashbeam) call the plumber
  and ask about Friday
- [x] 2026-12-03 09:00 #task (dashbeam) done already
- [ ] 2026-12-04 12:00 #idea (stenographr) a thing
"""

TASKS = [{"id": 7, "title": "Fix the gate"}, {"id": 8, "title": "Taxes"}]
COMMENTS = {9: [{"id": 5, "comment": "<p>overslept, moved gym</p>"}], 10: [{"id": 6, "comment": "x"}], 7: [{"id": 1, "comment": "<p>go, do it</p>"}, {"id": 2, "comment": "<p>manager: on it</p>"}], 8: []}


def fake_get(cfg, path, params=None):
    if path == "/projects":
        return [{"id": 3, "title": "Life"}, {"id": 16, "title": "Plans"}, {"id": 5, "title": "Other"}]
    if path == "/projects/3/tasks":
        return TASKS
    if path == "/projects/16/tasks":
        return [{"id": 9, "title": "Week 49"}]
    if path == "/projects/5/tasks":
        return [{"id": 10, "title": "Nope"}]
    return COMMENTS[int(path.split("/")[2])]


class Listen(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.memos = self.d / "memos.md"
        self.memos.write_text(MEMOS)
        (self.d / "pb.toml").write_text('url = "http://x"\ntoken = "t"\n')
        self.env = mock.patch.dict(os.environ, {"PLANBEAM_CONFIG": str(self.d / "pb.toml"), "HOME": str(self.d)})
        self.env.start()
        self.dd = mock.patch.object(hb, "DATA_DIR", self.d / "data")
        self.dd.start()
        self.comments = lambda: hb.planbeam_comments(fake_get)

    def tearDown(self):
        self.dd.stop()
        self.env.stop()

    def test_parse_and_comments(self):
        m = hb.parse_memos(MEMOS)
        self.assertEqual([t.split("\n")[0][-16:] for _, t in m], ["call the plumber", "ographr) a thing"])
        self.assertIn("and ask about Friday", m[0][1])
        c = self.comments()
        self.assertEqual([x["id"] for x in c], [1, 5])       # the manager's own comment is skipped; Other is not watched
        self.assertEqual([x["project"] for x in c], ["Life", "Plans"])
        self.assertEqual(c[0]["text"], "go, do it")

    def test_manager_author_skipped(self):
        cm = {9: [{"id": 20, "comment": "<p>plain reply</p>", "author": {"username": "claude"}},
                  {"id": 21, "comment": "<p>from andy</p>", "author": {"username": "andy"}},
                  {"id": 22, "comment": "<p>manager: prefixed</p>", "author": {"username": "andy"}}]}
        get = lambda cfg, path, params=None: fake_get(cfg, path, params) if "comments" not in path else cm.get(int(path.split("/")[2]), [])
        self.assertEqual([x["id"] for x in hb.planbeam_comments(get)], [21])

    def test_message_and_dry_run(self):
        out = []
        hb.listen_once(dry_run=True, memos_file=self.memos, comments_fn=self.comments, say=out.append)
        msg = out[0]
        print("\n" + msg)
        self.assertTrue(msg.startswith("[listener] 2 memos, 2 ticket comments"))
        self.assertIn('ticket comment in Plans on task 9 "Week 49" (https://xps-1.tail9babd7.ts.net:10000/tasks/9): overslept, moved gym', msg)
        self.assertIn('in Life on task 7 "Fix the gate" (https://xps-1.tail9babd7.ts.net:10000/tasks/7): go, do it', msg)
        self.assertTrue(msg.endswith("Handle these per the manager role (Listener section)."))
        self.assertFalse(hb.listen_state_file().exists())     # dry run saves nothing

    def test_first_run_seeds_comments(self):
        with mock.patch.object(hb, "listen_pane", return_value=None):
            hb.listen_once(memos_file=self.memos, comments_fn=self.comments)
        st = hb.listen_load()
        self.assertTrue(st["seeded"])
        self.assertEqual(st["comments"], [1, 5])
        self.assertEqual(st["memos"], [])                    # nothing delivered: no pane

    def test_a_waiting_queue_is_logged_once_per_wait(self):
        logs = []
        with mock.patch.object(hb, "listen_pane", return_value=None), mock.patch.object(hb, "listen_log", logs.append):
            hb.listen_once(memos_file=self.memos, comments_fn=self.comments)
            hb.listen_once(memos_file=self.memos, comments_fn=self.comments)
        self.assertEqual(len([l for l in logs if "waiting" in l]), 1)
        self.assertIn("not there", [l for l in logs if "waiting" in l][0])

    def test_delivery_only_when_ready(self):
        sock = f"hbl{os.getpid()}"
        env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "DISPLAY", "TMUX")}
        box = "printf '\\n\\342\\224\\200\\342\\224\\200\\n\\342\\235\\257\\302\\240'; cat > %s"
        got = self.d / "got.txt"
        hb.listen_save({"memos": [], "comments": [], "seeded": True})
        run = lambda *a: subprocess.run(["tmux", "-L", sock, *a], capture_output=True, text=True, env=env)
        with mock.patch.dict(os.environ, {"HB_TMUX_SOCKET": sock}), mock.patch.object(hb, "claude_in_pane", return_value=True), \
                mock.patch.object(hb.time, "sleep"):
            try:
                run("new-session", "-d", "-s", "t", "-x", "80", "-y", "20", "sh -c " + __import__("shlex").quote(box % got))
                pane = run("list-panes", "-t", "t", "-F", "#{pane_id}").stdout.strip()
                time.sleep(0.5)
                self.assertTrue(hb.pane_ready(pane))
                # Andy is typing: the box is not empty
                run("send-keys", "-t", pane, "-l", "half a thought")
                time.sleep(0.3)
                self.assertFalse(hb.pane_ready(pane))
                with mock.patch.object(hb, "listen_pane", return_value=pane):
                    self.assertFalse(hb.listen_once(memos_file=self.memos, comments_fn=self.comments))
                    self.assertEqual(hb.listen_load()["memos"], [])          # kept for the next poll
                    run("send-keys", "-t", pane, "C-u")
                    run("kill-session", "-t", "t")
                    run("new-session", "-d", "-s", "t", "-x", "80", "-y", "20", "sh -c " + __import__("shlex").quote(box % got))
                    pane2 = run("list-panes", "-t", "t", "-F", "#{pane_id}").stdout.strip()
                time.sleep(0.5)
                with mock.patch.object(hb, "listen_pane", return_value=pane2):
                    self.assertTrue(hb.listen_once(memos_file=self.memos, comments_fn=self.comments))
                    time.sleep(0.5)
                    run("send-keys", "-t", pane2, "C-d")
                    time.sleep(0.3)
                    self.assertIn("[listener] 2 memos, 2 ticket comments", got.read_text())
                    self.assertEqual(len(hb.listen_load()["memos"]), 2)
                    self.assertFalse(hb.listen_once(memos_file=self.memos, comments_fn=self.comments))    # nothing new
            finally:
                run("kill-server")

    def test_listen_pane_second_claude(self):
        rows = "%1\tclaude\thome\t0\t\n%2\tclaude\thome\t1\t\n%3\tbash\thome\t2\t\n"
        fake = lambda *a, check=True: types_ns(stdout=rows)
        with mock.patch.object(hb, "tmux", fake), mock.patch.object(hb, "manager_pane", return_value="%1"), mock.patch.object(hb, "load_cfg", return_value={"listen_target": "second"}):
            self.assertEqual(hb.listen_pane(), "%2")
        with mock.patch.object(hb, "tmux", fake), mock.patch.object(hb, "load_cfg", return_value={"listen_pane": "%3"}):
            self.assertEqual(hb.listen_pane(), "%3")
        tagged = rows.replace("%3\tbash\thome\t2\t", "%3\tbash\thome\t2\t1")
        with mock.patch.object(hb, "tmux", lambda *a, check=True: types_ns(stdout=tagged)), mock.patch.object(hb, "load_cfg", return_value={}):
            self.assertEqual(hb.listen_pane(), "%3")


QUEUE = "\n".join(json.dumps(r) for r in [
    {"id": "q1", "status": "new", "source": "card_reply", "ref": "card:c-1204-1342-a", "title": "Plumber", "text": "go"},
    {"id": "q2", "status": "new", "source": "voice", "text": "buy milk"},
    {"id": "q3", "status": "new", "source": "comment", "ref": "task:34", "title": "Taxes", "text": "later"},
    {"id": "q4", "status": "new", "source": "memo", "text": "old"},
    {"id": "q4", "status": "done"},
]) + "\nnot json\n"


class Queue(Listen):
    test_parse_and_comments = test_message_and_dry_run = test_first_run_seeds_comments = test_delivery_only_when_ready = test_listen_pane_second_claude = None

    def setUp(self):
        super().setUp()
        self.q = self.d / "queue.jsonl"
        self.q.write_text(QUEUE)

    def test_fold_and_lines(self):
        items = hb.parse_queue(QUEUE)
        self.assertEqual([i["id"] for i in items], ["q1", "q2", "q3"])      # q4's latest status is done
        self.assertEqual(hb.queue_line(items[0]), '[q1] reply to card c-1204-1342-a "Plumber": go')
        self.assertEqual(hb.queue_line(items[1]), "[q2] voice memo: buy milk")
        self.assertIn('[q3] comment on task 34 "Taxes" (', hb.queue_line(items[2]))

    def test_queue_replaces_memos_and_marker_comments_are_skipped(self):
        c = {7: [{"id": 7, "comment": "<p>real</p>"}], 9: [{"id": 5, "comment": "<p>Andy (dashbeam): hi</p>"}, {"id": 6, "comment": "<p>andy (voice): x</p>"}]}
        get = lambda cfg, path, params=None: fake_get(cfg, path, params) if not path.startswith("/tasks") else c.get(int(path.split("/")[2]), [])
        out = []
        hb.listen_once(dry_run=True, memos_file=self.memos, comments_fn=lambda: hb.planbeam_comments(get), say=out.append, queue_file=self.q)
        msg = out[0]
        print("\n" + msg)
        self.assertTrue(msg.startswith("[listener] 3 queue items, 1 ticket comment"))
        self.assertNotIn("plumber", msg)                                    # memos.md is not read while the queue exists
        self.assertNotIn("Andy (dashbeam)", msg)
        self.assertIn("real", msg)
        self.assertIn("dashbeam queue done ID", msg)

    def test_old_clerk_keys_are_ignored_and_queue_items_go_to_the_manager(self):
        """Old clerk keys in listen.json and in config.toml do nothing: every queue item is pasted to the manager."""
        hb.listen_save({"memos": [], "comments": [], "queue": [], "seeded": True, "clerk_tried": {"q1": {"at": 1}}, "clerk_card": {"date": "x"}, "clerk_skip_logged": "y"})
        self.assertNotIn("clerk_tried", hb.listen_load())
        cfg = {**hb.load_cfg(), "clerk_first": True, "clerk_model": "x", "clerk_case_s": 5}
        pasted = []
        with mock.patch.object(hb, "load_cfg", return_value=cfg), mock.patch.object(hb, "listen_pane", return_value="%9"), mock.patch.object(hb, "pane_ready", return_value=True), \
                mock.patch.object(hb, "paste_to", lambda pane, text: pasted.append(text)):
            self.assertTrue(hb.listen_once(memos_file=self.memos, comments_fn=lambda: [], queue_file=self.q))
        self.assertEqual(hb.listen_load()["queue"], ["q1", "q2", "q3"])
        for i in ("q1", "q2", "q3"):
            self.assertIn(f"[{i}]", pasted[0])
        self.assertNotIn("clerk", pasted[0])

    def test_no_queue_file_falls_back_to_memos(self):
        out = []
        hb.listen_once(dry_run=True, memos_file=self.memos, comments_fn=self.comments, say=out.append, queue_file=self.d / "none.jsonl")
        self.assertIn("2 memos", out[0])

    def test_target(self):
        rows = "%1\tclaude\thome\t0\t\n%2\tclaude\thome\t1\t\n"
        fake = lambda *a, check=True: types_ns(stdout=rows)
        with mock.patch.object(hb, "tmux", fake), mock.patch.object(hb, "manager_pane", return_value="%1"):
            with mock.patch.object(hb, "load_cfg", return_value={}):
                self.assertEqual(hb.listen_pane(), "%1")
            with mock.patch.object(hb, "load_cfg", return_value={"listen_target": "second"}):
                self.assertEqual(hb.listen_pane(), "%2")
            with mock.patch.object(hb, "load_cfg", return_value={"listen_pane": "%2"}):
                self.assertEqual(hb.listen_pane(), "%2")


def types_ns(**k):
    import types
    return types.SimpleNamespace(**k)


if __name__ == "__main__":
    unittest.main()


class ContextWrap(Listen):
    """listen_wrap: the manager's conversation at >= context_wrap tokens gets one wrap-up paste per session id, only when the pane is idle."""

    def run_wrap(self, size, ready=True, sid="s1"):
        pasted = []
        with mock.patch.object(hb, "conversation_sizes", lambda **k: [(hb.MENU, sid, size, 0)]), mock.patch.object(hb, "listen_pane", lambda: "%1"), \
                mock.patch.object(hb, "pane_ready", lambda p: ready), mock.patch.object(hb, "paste_to", lambda p, t: pasted.append(t)), \
                mock.patch.object(hb, "cfg_get", lambda k: {"context_wrap": 110000}.get(k)):
            hb.listen_wrap()
        return pasted

    def test_trigger(self):
        self.assertEqual(self.run_wrap(109999), [])                 # under the limit
        self.assertEqual(self.run_wrap(120000, ready=False), [])    # busy: nothing is remembered
        first = self.run_wrap(120000)
        self.assertEqual(len(first), 1)
        self.assertIn("wrap-up committed", first[0])
        self.assertEqual(self.run_wrap(130000), [])                 # once per session id
        self.assertEqual(len(self.run_wrap(120000, sid="s2")), 1)   # a new conversation counts again


class WorkerCompact(Listen):
    """listen_compact: worker conversations at >= worker_compact tokens get /compact pasted when idle; regrowth, spacing and cap rules; the manager is not a worker."""

    def run_c(self, size, ready=True, busy=False, now=1000000.0, sid="w1", spec="jam:viz", limit=100000):
        pasted = []
        with mock.patch.object(hb, "worker_conversations", lambda: [(spec, sid, size)]), mock.patch.object(hb, "pane_ready", lambda p: ready), \
                mock.patch.object(hb, "worker_pane_busy", lambda p: busy), mock.patch.object(hb, "paste_to", lambda p, t: pasted.append((p, t))), \
                mock.patch.object(hb, "cfg_get", lambda k: {"worker_compact": limit}.get(k)):
            hb.listen_compact(now)
        return pasted

    def test_trigger_and_idle(self):
        self.assertEqual(self.run_c(99999), [])
        self.assertEqual(self.run_c(150000, ready=False), [])      # busy or text in the input: nothing remembered
        self.assertEqual(self.run_c(150000, busy=True), [])        # background shell/monitor
        self.assertEqual(self.run_c(150000, limit=0), [])          # off
        got = self.run_c(143000)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][0], "=claude-jam-viz:")            # slot worker's session
        self.assertTrue(got[0][1].startswith("/compact Keep:"))

    def test_regrowth_spacing_cap(self):
        t = 1000000.0
        self.assertEqual(len(self.run_c(150000, now=t)), 1)
        self.assertEqual(self.run_c(150000, now=t + 5000), [])     # size never fell: not again
        self.assertEqual(self.run_c(40000, now=t + 20), [])          # falls (nothing pasted)
        self.assertEqual(self.run_c(150000, now=t + 100), [])      # regrown but under 10 minutes
        self.assertEqual(len(self.run_c(150000, now=t + 700)), 1)
        for i in range(2, 6):
            self.run_c(40000, now=t + 1000 * i)
            self.assertEqual(len(self.run_c(150000, now=t + 1000 * i + 700)), 1)   # 3rd..6th
        self.run_c(40000, now=t + 9000)
        self.assertEqual(self.run_c(150000, now=t + 10000), [])    # capped at 6
        self.assertIn("close and restart", (hb.DATA_DIR / "listen.log").read_text())

    def test_default_worker_and_manager_excluded(self):
        self.assertEqual(self.run_c(150000, spec="jam", sid="w2")[0][0], "=claude-jam:")
        # conversation_sizes also lists the manager and the user's sessions: only ids a worker recorded are looked at
        with mock.patch.object(hb, "conversation_sizes", lambda **k: [(hb.MENU, "m1", 500000, 0)]), mock.patch.object(hb, "scan", lambda: [{"name": "jam"}]), \
                mock.patch.object(hb, "running_workers", lambda n: [n]), mock.patch.object(hb, "worker_state_dir", lambda s: Path("/nonexistent")):
            self.assertEqual(hb.worker_conversations(), [])
