"""projects/vevor-linux-cutter.toml: the service line hands the port over from the old systemd unit (fake systemctl and vevor-pnc, no real service)."""
import os
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

from common import hb

MAN = Path(__file__).resolve().parent.parent / "projects" / "vevor-linux-cutter.toml"


class VevorManifest(unittest.TestCase):
    def setUp(self):
        self.man = tomllib.loads(MAN.read_text())

    def test_fields(self):
        self.assertEqual((self.man["port"], self.man["share_port"]), (3170, 8460))
        self.assertEqual([s["name"] for s in self.man["service"]], ["serve"])
        self.assertEqual(self.man["service"][0]["ready_port"], 3170)

    def test_service_line_disables_old_unit_then_execs_server(self):
        tmp = Path(tempfile.mkdtemp())
        log = tmp / "log"
        (tmp / ".local/bin").mkdir(parents=True)
        (tmp / "bin").mkdir()
        sc = tmp / "bin" / "systemctl"
        sc.write_text(f'#!/bin/sh\necho "systemctl $*" >> {log}\nexit 5\n')   # fails like an absent unit: must be ignored
        vp = tmp / ".local/bin/vevor-pnc"
        vp.write_text(f'#!/bin/sh\necho "vevor-pnc $*" >> {log}\n')
        sc.chmod(0o755)
        vp.chmod(0o755)
        line = hb.service_line(self.man, "vevor-linux-cutter", self.man["service"][0])
        env = dict(os.environ, HOME=str(tmp), PATH=f"{tmp}/bin:{os.environ['PATH']}")
        r = subprocess.run(["bash", "-c", line], env=env, capture_output=True, text=True)
        self.assertEqual(log.read_text().splitlines(), [
            "systemctl --user disable --now vevor-pnc.service",
            "vevor-pnc serve --no-open --port 3170 --allow-host xps-1.tail9babd7.ts.net"])
        self.assertIn("exited: 0", r.stdout)


if __name__ == "__main__":
    unittest.main()
