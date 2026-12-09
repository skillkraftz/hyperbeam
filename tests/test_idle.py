"""Idle stop, who started a service, close stops a worker's services, archived projects. Real tmux (the lab gives each run its own server). Runs in the lab:
hyperbeam lab run --why "tests" -- uv run --quiet --with textual python3 -m unittest discover -s tests -v"""
import argparse
import contextlib
import io
import json
import os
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


class Idle(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = {k: getattr(hb, k) for k in ("DATA_DIR", "known_path", "load_manifests", "project_envargs", "ROOT", "port_active", "scan")}
        hb.DATA_DIR = self.tmp / "data"
        self.proj = self.tmp / "proj"
        self.proj.mkdir()
        self.port = free_port()
        self.man = {"path": str(self.proj), "port": self.port,
                    "service": [{"name": "dev", "cmd": f"python3 -m http.server {self.port} --bind 127.0.0.1", "ready_timeout": 20}]}
        hb.load_manifests = lambda: {"proj": self.man}
        hb.known_path = lambda n: self.proj
        hb.project_envargs = lambda *a, **k: []
        hb.ROOT = self.tmp
        hb.port_active = lambda port: False
        hb.scan = lambda: []
        os.environ.pop("HB_STARTED_BY", None)
        hb.tmux("kill-server", check=False)
        hb.tmux("new-session", "-d", "-s", "proj", "-n", "work", "-c", str(self.proj))
        self.addCleanup(self.cleanup)

    def cleanup(self):
        hb.tmux("kill-server", check=False)
        os.environ.pop("HB_STARTED_BY", None)
        for k, v in self.saved.items():
            setattr(hb, k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def start(self, by=None):
        if by:
            os.environ["HB_STARTED_BY"] = by
        self.assertEqual(hb.ensure_services("proj", self.man, lambda m: None), [])

    def test_start_records_who_started_it(self):
        self.start()
        rec = hb.svc_records("proj")["dev"]
        self.assertEqual(rec["by"], "andy")
        os.environ["HB_WORKER"] = "1"
        self.addCleanup(os.environ.pop, "HB_WORKER", None)
        self.assertEqual(hb.starter(), "worker")

    def test_idle_service_is_stopped_and_logged(self):
        self.start()
        now = time.time()
        self.assertEqual(hb.idle_tick(now + 59 * 60), [])
        self.assertTrue(hb.port_open(self.port))
        self.assertEqual(hb.idle_tick(now + 61 * 60), [("proj", "dev")])
        self.assertFalse(hb.port_open(self.port))
        log = (hb.reports_dir("proj") / "services.log").read_text()
        self.assertIn("dev", log)
        self.assertIn("idle", log)

    def test_a_connection_resets_the_idle_clock(self):
        self.start()
        now = time.time()
        hb.port_active = lambda port: True
        self.assertEqual(hb.idle_tick(now + 50 * 60), [])
        hb.port_active = lambda port: False
        self.assertEqual(hb.idle_tick(now + 100 * 60), [])          # only 50 minutes since the last connection
        self.assertEqual(hb.idle_tick(now + 111 * 60), [("proj", "dev")])

    def test_keep_running_and_archived_are_never_stopped(self):
        self.man["keep_running"] = True
        self.start()
        self.assertEqual(hb.idle_tick(time.time() + 600 * 60), [])
        self.assertTrue(hb.port_open(self.port))

    def test_close_stops_only_services_a_worker_started(self):
        self.start(by="worker")
        self.assertTrue(hb.port_open(self.port))
        hb.stop_worker_services("proj", self.man)
        self.assertFalse(hb.port_open(self.port))
        hb.tmux("kill-session", "-t", "=proj")
        hb.tmux("new-session", "-d", "-s", "proj", "-n", "work", "-c", str(self.proj))
        self.start(by="andy")
        hb.stop_worker_services("proj", self.man)
        self.assertTrue(hb.port_open(self.port))

    def test_status_shows_who_and_idle(self):
        self.start()
        hb.scan = lambda: [{"name": "proj", "path": str(self.proj), "git": False}]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            hb.cmd_status(argparse.Namespace(json=False))
        self.assertRegex(buf.getvalue(), r"dev: started by andy, idle \d+m")

    def test_archived(self):
        self.man["archived"] = True
        hb.tmux("kill-session", "-t", "=proj")
        self.assertEqual(hb.ensure_services("proj", self.man, lambda m: None), [])
        self.assertFalse(hb.port_open(self.port))
        hb.project_status = lambda n, m: ("green", "")
        p = hb.project_json("proj", self.man, str(self.proj), set(), None)
        self.assertIs(p["archived"], True)
        self.assertIs(hb.project_json("x", {}, "/nonexistent", set(), None)["archived"], False)
        self.assertNotIn("proj", hb.pace_unaudited(time.time()))

    def test_archive_and_unarchive_edit_the_manifest(self):
        m = self.tmp / "m"
        m.mkdir()
        f = m / "proj.toml"
        f.write_text('# c\npath = "~/x"\nport = 1\n\n[[service]]\nname = "dev"\ncmd = "true"\n')
        saved = hb.MANIFESTS
        hb.MANIFESTS = m
        self.addCleanup(setattr, hb, "MANIFESTS", saved)
        hb.set_archived("proj", True)
        import tomllib
        self.assertIs(tomllib.loads(f.read_text())["archived"], True)
        hb.set_archived("proj", True)
        self.assertEqual(f.read_text().count("archived"), 1)
        hb.set_archived("proj", False)
        self.assertNotIn("archived", f.read_text())


if __name__ == "__main__":
    unittest.main()
