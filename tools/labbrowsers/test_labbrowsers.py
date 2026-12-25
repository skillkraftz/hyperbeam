import json, os, subprocess, tempfile, unittest
from pathlib import Path

SCRIPT = Path(__file__).parent / "labbrowsers"


def fake_project(root, rev, installs):
    pkg = root / "node_modules" / "playwright-core"
    pkg.mkdir(parents=True)
    (pkg / "browsers.json").write_text(json.dumps({"browsers": [{"name": "chromium", "revision": rev}, {"name": "chromium-headless-shell", "revision": rev},
                                                                {"name": "firefox", "revision": "1"}]}))
    body = ("const fs=require('fs'),p=require('path');for(const n of ['chromium','chromium_headless_shell'])"
            f"fs.mkdirSync(p.join(process.env.PLAYWRIGHT_BROWSERS_PATH,n+'-{rev}'),{{recursive:true}});" if installs else "process.exit(1);")
    (pkg / "cli.js").write_text(body)


class LabBrowsers(unittest.TestCase):
    def run_tool(self, installs):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            cache = t / "cache"
            (cache / "chromium-1248").mkdir(parents=True)
            (cache / "chromium-1255").mkdir()
            (cache / "chromium_headless_shell-1255").mkdir()
            fake_project(t / "proj", "1260", installs)
            r = subprocess.run([str(SCRIPT), str(t / "proj")], env={**os.environ, "PLAYWRIGHT_BROWSERS_PATH": str(cache)}, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0)
            return r.stderr, {p.name: (os.readlink(p) if p.is_symlink() else None) for p in cache.iterdir()}

    def test_installed(self):
        err, have = self.run_tool(True)
        self.assertIn("chromium-1260", have)
        self.assertIsNone(have["chromium-1260"])
        self.assertEqual(err, "")

    def test_fallback_symlink_and_one_warning_per_build(self):
        err, have = self.run_tool(False)
        self.assertEqual(have["chromium-1260"], "chromium-1255")
        self.assertEqual(have["chromium_headless_shell-1260"], "chromium_headless_shell-1255")
        self.assertEqual(err.count("\n"), 1)
        self.assertIn("chromium-1260 -> chromium-1255", err)

    def test_nothing_wanted_missing(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            (t / "cache" / "chromium-5").mkdir(parents=True)
            (t / "cache" / "chromium_headless_shell-5").mkdir()
            fake_project(t / "p", "5", False)
            r = subprocess.run([str(SCRIPT), str(t / "p")], env={**os.environ, "PLAYWRIGHT_BROWSERS_PATH": str(t / "cache")}, capture_output=True, text=True)
            self.assertEqual(r.stderr, "")


if __name__ == "__main__":
    unittest.main()
