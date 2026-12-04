"""hyperbeam listen: memos.md items, planbeam comments (a fake Vikunja), the message, delivery only into an idle pane with an empty box (an isolated tmux
server with a cat pane that draws Claude's box), delivered items remembered. Runs in the lab: `hyperbeam hyperbeam test`."""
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
        self.env = mock.patch.dict(os.environ, {"PLANBEAM_CONFIG": str(self.d / "pb.toml")})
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
        with mock.patch.object(hb, "tmux", fake), mock.patch.object(hb, "manager_pane", return_value="%1"), mock.patch.object(hb, "load_cfg", return_value={}):
            self.assertEqual(hb.listen_pane(), "%2")
        with mock.patch.object(hb, "tmux", fake), mock.patch.object(hb, "load_cfg", return_value={"listen_pane": "%3"}):
            self.assertEqual(hb.listen_pane(), "%3")
        tagged = rows.replace("%3\tbash\thome\t2\t", "%3\tbash\thome\t2\t1")
        with mock.patch.object(hb, "tmux", lambda *a, check=True: types_ns(stdout=tagged)), mock.patch.object(hb, "load_cfg", return_value={}):
            self.assertEqual(hb.listen_pane(), "%3")


def types_ns(**k):
    import types
    return types.SimpleNamespace(**k)


if __name__ == "__main__":
    unittest.main()
