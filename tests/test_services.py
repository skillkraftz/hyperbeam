"""start / stop --services / restart / status --json: a session that exists without its service window gets it (the jambeam bug). Real tmux (the lab gives
each run its own server). Runs in the lab:
hyperbeam lab run --why "tests" -- uv run --quiet --with textual python3 -m unittest discover -s tests -v"""
import json
import shutil
import socket
import tempfile
import time
import unittest
from pathlib import Path

from common import hb


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Services(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = {k: getattr(hb, k) for k in ("DATA_DIR", "known_path", "load_manifests", "project_envargs", "ROOT", "tailnet_host", "project_status")}
        hb.DATA_DIR = self.tmp / "data"
        self.proj = self.tmp / "proj"
        self.proj.mkdir()
        self.port = free_port()
        self.man = {"path": str(self.proj), "port": self.port, "share_port": 8444,
                    "service": [{"name": "dev", "cmd": f"python3 -m http.server {self.port} --bind 127.0.0.1", "ready_timeout": 20}]}
        hb.load_manifests = lambda: {"proj": self.man}
        hb.known_path = lambda n: self.proj
        hb.project_envargs = lambda *a, **k: []
        hb.tailnet_host = lambda: "box.ts.net"
        hb.ROOT = self.tmp
        hb.tmux("kill-server", check=False)
        hb.tmux("new-session", "-d", "-s", "proj", "-n", "work", "-c", str(self.proj))     # the old session: no service window
        self.addCleanup(self.cleanup)

    def cleanup(self):
        hb.tmux("kill-server", check=False)
        for k, v in self.saved.items():
            setattr(hb, k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def windows(self):
        return hb.tmux("list-windows", "-t", "=proj", "-F", "#{window_name}", check=False).stdout.split()

    def test_start_adds_missing_service_window_and_is_idempotent(self):
        self.assertEqual(self.windows(), ["work"])
        self.assertEqual(hb.ensure_services("proj", self.man, lambda m: None), [])
        self.assertTrue(hb.port_open(self.port))
        self.assertEqual(sorted(self.windows()), ["dev", "work"])
        self.assertEqual(hb.ensure_services("proj", self.man, lambda m: None), [])
        self.assertEqual(sorted(self.windows()), ["dev", "work"])

    def test_service_command_sees_the_session_env(self):
        out = self.tmp / "env.txt"
        self.man["service"] = [{"name": "dev", "cmd": f'echo "$HB_PORT $HOST $HB_PROJECT" > {out}; python3 -m http.server {self.port} --bind 127.0.0.1', "ready_timeout": 20}]
        self.assertEqual(hb.ensure_services("proj", self.man, lambda m: None), [])
        self.assertEqual(out.read_text().strip(), f"{self.port} 0.0.0.0 proj")

    def test_stop_services_keeps_session_then_start_and_restart(self):
        hb.ensure_services("proj", self.man, lambda m: None)
        self.assertEqual(hb.stop_services("proj", self.man, lambda m: None), [])
        self.assertFalse(hb.port_open(self.port))
        self.assertEqual(self.windows(), ["work"])
        self.assertTrue(hb.session_exists("proj"))
        hb.ensure_services("proj", self.man, lambda m: None)
        self.assertTrue(hb.port_open(self.port))
        self.assertEqual(hb.stop_services("proj", self.man, lambda m: None) + hb.ensure_services("proj", self.man, lambda m: None), [])
        self.assertTrue(hb.port_open(self.port))

    def test_a_service_that_never_answers_is_reported(self):
        self.man["service"] = [{"name": "dev", "cmd": "true", "ready_port": free_port(), "ready_timeout": 2}]
        problems = hb.ensure_services("proj", self.man, lambda m: None)
        self.assertEqual(len(problems), 1)
        self.assertIn("service dev", problems[0])

    def test_status_json(self):
        hb.project_status = lambda n, m: ("green", "running")
        out = json.loads(json.dumps(hb.status_json()))
        self.assertEqual(len(out), 1)
        p = out[0]
        self.assertEqual((p["name"], p["port"], p["share_port"], p["session"], p["worker"]), ("proj", self.port, 8444, True, False))
        self.assertEqual(p["share_url"], "https://box.ts.net:8444")
        self.assertEqual(p["services"], [{"name": "dev", "port": self.port, "state": "down"}])
        self.assertEqual(p["dot"], "green")
        self.assertEqual(set(p["git"]), {"branch", "dirty", "open_prs", "repo_url"})
        hb.ensure_services("proj", self.man, lambda m: None)
        self.assertEqual(hb.status_json()[0]["services"][0]["state"], "up")
        hb.tmux("kill-session", "-t", "=proj")
        p = hb.status_json()[0]
        self.assertEqual((p["session"], p["dot"], p["services"][0]["state"]), (False, None, "down"))

    def test_status_json_manifest_url_is_share_url_without_share_port(self):
        hb.project_status = lambda n, m: ("green", "running")
        p = hb.project_json("x", {"url": "https://box.ts.net"}, "/nonexistent", set(), None)
        self.assertEqual((p["url"], p["share_url"]), (None, "https://box.ts.net"))
        p = hb.project_json("x", {"url": "https://box.ts.net", "port": 3111}, "/nonexistent", set(), None)
        self.assertEqual((p["url"], p["share_url"]), ("http://127.0.0.1:3111", "https://box.ts.net"))


if __name__ == "__main__":
    unittest.main()
