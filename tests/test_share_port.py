"""free_share_port skips ports tailscale serve or the machine already uses; start/restart warn when share_port serves another backend."""
import contextlib
import io
import unittest
from unittest import mock

from common import hb

SERVE = """https://box.ts.net (tailnet only)
|-- / proxy http://127.0.0.1:8080

https://box.ts.net:8444 (tailnet only)
|-- / proxy http://127.0.0.1:4533

https://box.ts.net:8445 (tailnet only)
|-- / proxy http://127.0.0.1:3105
"""
SS = """LISTEN 0 4096 127.0.0.1:4533 0.0.0.0:*
LISTEN 0 4096 100.64.0.1:8446 0.0.0.0:*
LISTEN 0 4096 [::]:8447 [::]:*
"""


class SharePort(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(hb.parse_serve_status(SERVE), {443: ["http://127.0.0.1:8080"], 8444: ["http://127.0.0.1:4533"], 8445: ["http://127.0.0.1:3105"]})
        self.assertEqual(hb.parse_ss(SS), {4533, 8446, 8447})
        self.assertEqual(hb.parse_serve_status("No serve config\n"), {})

    def test_free_skips_served_and_listening(self):
        with mock.patch.object(hb, "load_manifests", lambda: {}), mock.patch.object(hb, "tailscale_serve_ports", lambda: hb.parse_serve_status(SERVE)), \
                mock.patch.object(hb, "listening_ports", lambda: hb.parse_ss(SS)):
            self.assertEqual(hb.free_share_port(), 8448)

    def test_tools_missing(self):
        with mock.patch.object(hb.subprocess, "run", side_effect=FileNotFoundError):
            self.assertEqual(hb.tailscale_serve_ports(), {})
            self.assertEqual(hb.listening_ports(), set())

    def test_notes(self):
        with mock.patch.object(hb, "tailscale_serve_ports", lambda: hb.parse_serve_status(SERVE)):
            n = hb.share_port_notes({"port": 3105, "share_port": 8444})
            self.assertEqual(len(n), 1)
            self.assertIn("share_port 8444", n[0])
            self.assertIn("127.0.0.1:4533", n[0])
            self.assertEqual(hb.share_port_notes({"port": 3105, "share_port": 8445}), [])      # its own backend
            self.assertEqual(hb.share_port_notes({"port": 3105, "share_port": 8470}), [])      # not served yet
            self.assertEqual(hb.share_port_notes({"port": 3105}), [])

    def test_start_warns(self):
        man = {"port": 3105, "share_port": 8444}
        err = io.StringIO()
        with mock.patch.object(hb, "load_manifests", lambda: {"p": man}), mock.patch.object(hb, "ensure_services", lambda n, m: []), \
                mock.patch.object(hb, "stop_services", lambda n, m: []), mock.patch.object(hb, "tailscale_serve_ports", lambda: hb.parse_serve_status(SERVE)), \
                contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            hb.cmd_start(type("A", (), {"name": "p"})())
            hb.cmd_restart(type("A", (), {"name": "p"})())
        lines = err.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("hyperbeam start: p: warning: share_port 8444 is served by"))
        self.assertTrue(lines[1].startswith("hyperbeam restart: p: warning:"))


if __name__ == "__main__":
    unittest.main()
