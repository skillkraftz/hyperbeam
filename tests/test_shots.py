"""`hyperbeam shots`: the manifest's [shots] section, the spec and the lab command, the output folder and `latest`. (The browser part has its own test: tools/shots/test.)"""
import io
import os
import contextlib
import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from common import HERE, hb

MAN = {"path": "/tmp", "shots": {"live_url": "http://127.0.0.1:3140", "demo": "run-demo --port $PORT", "readme_images": {"docs/a.png": "inbox"},
                                 "pages": [{"name": "inbox", "path": "/?tab=inbox"}, {"name": "card", "path": "/?card=first", "actions": ["wait:500"]}]}}


class Spec(unittest.TestCase):
    def test_live_and_demo(self):
        s = hb.shots_spec("p", MAN, "live")
        self.assertEqual((s["base"], s["mode"], len(s["pages"]), s["pages"][1]["actions"]), ("http://127.0.0.1:3140", "live", 2, ["wait:500"]))
        self.assertEqual(s["readme_images"], {"docs/a.png": "inbox"})
        d = hb.shots_spec("p", MAN, "demo")
        self.assertEqual((d["base"], d["demo"]), ("demo", "run-demo --port $PORT"))
        self.assertEqual(hb.shots_spec("p", MAN, "auto")["mode"], "live")

    def test_waits_and_expect_errors_go_into_the_spec(self):
        m = {"shots": {**MAN["shots"], "load_wait": 1400, "step_wait": 500, "pages": [{"name": "a", "path": "/", "expect_errors": True}, {"name": "b", "path": "/"}]}}
        s = hb.shots_spec("p", m, "demo")
        self.assertEqual(s["waits"], {"load": 1400, "step": 500})
        self.assertEqual([p["expect_errors"] for p in s["pages"]], [True, False])
        self.assertNotIn("waits", hb.shots_spec("p", MAN, "demo"))

    def test_auto_without_live_url_is_demo(self):
        m = {"shots": {k: v for k, v in MAN["shots"].items() if k != "live_url"}}
        self.assertEqual(hb.shots_spec("p", m, "auto")["mode"], "demo")

    def test_errors_say_what_to_fix(self):
        for man, mode, word in [({}, "live", "[shots]"), ({"shots": {"pages": [{"name": "a", "path": "/"}]}}, "live", "live_url"),
                                ({"shots": {"live_url": "u", "pages": [{"name": "a", "path": "/"}]}}, "demo", "demo command"),
                                ({"shots": {"live_url": "u", "pages": [{"name": "a", "path": "x"}]}}, "live", "path"),
                                ({"shots": {"live_url": "u"}}, "live", "no [[shots.pages]]")]:
            with self.assertRaises(ValueError) as c:
                hb.shots_spec("p", man, mode)
            self.assertIn(word, str(c.exception))

    def test_the_four_real_manifests(self):
        import tomllib
        for n in ("dashbeam", "daybeam", "moneybeam", "planbeam"):
            m = tomllib.loads((HERE / "projects" / f"{n}.toml").read_text())
            s = hb.shots_spec(n, m, "live")
            self.assertTrue(s["base"].startswith("http://127.0.0.1:" + str(m["port"])), n)
            names = [p["name"] for p in s["pages"]]
            self.assertEqual(len(names), len(set(names)), n)
            self.assertTrue(set(s["readme_images"].values()) <= set(names), n)
            raw = {p["name"] for p in m["shots"]["pages"]}      # shots_spec drops unknown names, so check the manifest itself
            self.assertEqual(set(m["shots"].get("readme_images", {}).values()) - raw, set(), n)
            self.assertFalse([p for p in m["shots"]["pages"] if p.get("demo_only") and p.get("live_only")], n)
            self.assertTrue(any("demo=" in p["path"] for p in m["shots"]["pages"]) <= all(p.get("demo_only") for p in m["shots"]["pages"] if "demo=" in p["path"]), n)
            if "demo" in m["shots"]:
                d = hb.shots_spec(n, m, "demo")
                dn = [p["name"] for p in d["pages"]]
                self.assertEqual(len(dn), len(set(dn)), n)
                self.assertTrue(set(d["readme_images"].values()) <= set(dn), n)

    def test_demo_only_and_live_only_pages(self):
        man = {"shots": {"live_url": "u", "demo": "d", "readme_images": {"a.png": "card", "b.png": "inbox"},
                         "pages": [{"name": "inbox", "path": "/"}, {"name": "card", "path": "/?card=c-1", "demo_only": True}, {"name": "real", "path": "/#x", "live_only": True}]}}
        live, demo = hb.shots_spec("p", man, "live"), hb.shots_spec("p", man, "demo")
        self.assertEqual([p["name"] for p in live["pages"]], ["inbox", "real"])
        self.assertEqual([p["name"] for p in demo["pages"]], ["inbox", "card"])
        self.assertEqual(live["readme_images"], {"b.png": "inbox"})
        self.assertEqual(demo["readme_images"], {"a.png": "card", "b.png": "inbox"})


class Command(unittest.TestCase):
    def run_cmd(self):
        d = Path(tempfile.mkdtemp())
        seen = {}

        def fake_lab(ns):                        # what the lab would do: run the tool, then collect into collect_to
            seen["ns"] = ns
            to = Path(ns.collect_to)
            to.mkdir(parents=True)
            (to / "checks.json").write_text(json.dumps([{"page": "inbox"}] * 3))
            (to / "sheet-phone-390.png").write_bytes(b"x")
            (to / "checks.md").write_text("x")
            return 0
        a = types.SimpleNamespace(project="p", live=False, demo=False, zip=False, readme=False, timeout=600)
        out = io.StringIO()
        with mock.patch.object(hb, "SHOTS_DIR", d), mock.patch.object(hb, "cmd_lab", fake_lab), mock.patch.object(hb, "load_manifests", lambda: {"p": MAN}), contextlib.redirect_stdout(out):
            rc = hb.cmd_shots(a)
        return rc, seen.get("ns"), out.getvalue(), d

    def test_runs_the_tool_in_the_lab_and_saves_outside_the_project(self):
        rc, ns, out, d = self.run_cmd()
        self.assertEqual(rc, 0)
        self.assertEqual(ns.dir, "/tmp")
        self.assertIn("/tools/shots/shots", ns.cmd[1])
        self.assertEqual(json.loads(ns.cmd[3])["base"], "http://127.0.0.1:3140")
        dest = Path(ns.collect_to)
        self.assertEqual(dest.parent, d / "p")
        self.assertTrue((d / "p" / "latest").is_symlink())
        self.assertEqual((d / "p" / "latest").resolve(), dest.resolve())
        self.assertIn("3 findings", out)
        self.assertIn("sheet-phone-390.png", out)
        self.assertIn("live data", out)

    def test_failed_run_leaves_no_folder_and_keeps_latest(self):
        d = Path(tempfile.mkdtemp())
        (d / "p" / "2020-01-01-0000-1").mkdir(parents=True)
        (d / "p" / "latest").symlink_to("2020-01-01-0000-1")
        a = types.SimpleNamespace(project="p", live=False, demo=False, zip=False, readme=False, timeout=600)

        def partial_lab(ns):                     # collected something, then failed
            Path(ns.collect_to).mkdir(parents=True)
            return 1
        with mock.patch.object(hb, "SHOTS_DIR", d), mock.patch.object(hb, "cmd_lab", partial_lab), mock.patch.object(hb, "load_manifests", lambda: {"p": MAN}), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(hb.cmd_shots(a), 1)
        self.assertEqual(sorted(x.name for x in (d / "p").iterdir()), ["2020-01-01-0000-1", "latest"])
        self.assertEqual(os.readlink(d / "p" / "latest"), "2020-01-01-0000-1")

    def test_timeout_keeps_the_finished_pictures_and_lists_the_missing(self):
        d = Path(tempfile.mkdtemp())
        a = types.SimpleNamespace(project="p", live=False, demo=False, zip=False, readme=False, timeout=600)

        def killed_lab(ns):                      # the tool was stopped: pictures and missing.txt, no (or an old) rc 0
            to = Path(ns.collect_to)
            to.mkdir(parents=True)
            (to / "inbox-desktop.png").write_bytes(b"x")
            (to / "missing.txt").write_text("inbox-phone-390\n")
            return 1
        err = io.StringIO()
        with mock.patch.object(hb, "SHOTS_DIR", d), mock.patch.object(hb, "cmd_lab", killed_lab), mock.patch.object(hb, "load_manifests", lambda: {"p": MAN}), contextlib.redirect_stderr(err):
            rc = hb.cmd_shots(a)
        self.assertEqual(rc, 1)
        kept = list((d / "p").glob("*/inbox-desktop.png"))
        self.assertEqual(len(kept), 1)
        self.assertIn("INCOMPLETE", err.getvalue())
        self.assertIn("inbox-phone-390", err.getvalue())

    def test_only_and_jobs_reach_the_tool_and_unknown_pages_are_refused(self):
        d = Path(tempfile.mkdtemp())
        cap = {}
        name = MAN["shots"]["pages"][0]["name"]
        a = types.SimpleNamespace(project="p", live=False, demo=False, zip=False, readme=False, timeout=600, only=name, jobs=3)
        with mock.patch.object(hb, "SHOTS_DIR", d), mock.patch.object(hb, "cmd_lab", lambda ns: cap.update(ns=ns) or 1), mock.patch.object(hb, "load_manifests", lambda: {"p": MAN}), \
                contextlib.redirect_stderr(io.StringIO()):
            hb.cmd_shots(a)
            cmd = cap["ns"].cmd
            self.assertEqual(cmd[cmd.index("--only") + 1], name)
            self.assertEqual(cmd[cmd.index("--jobs") + 1], "3")
            self.assertEqual(cmd[cmd.index("--deadline") + 1], "540")        # 600 s minus 10%, so the tool stops before the lab kills it
            a.only = "nope"
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(hb.cmd_shots(a), 2)
            self.assertIn("no page nope", err.getvalue())

    def test_flags_reach_the_tool(self):
        d = Path(tempfile.mkdtemp())
        a = types.SimpleNamespace(project="p", live=False, demo=True, zip=True, readme=True, timeout=600)
        cap = {}
        with mock.patch.object(hb, "SHOTS_DIR", d), mock.patch.object(hb, "cmd_lab", lambda ns: cap.update(ns=ns) or 1), mock.patch.object(hb, "load_manifests", lambda: {"p": MAN}), \
                contextlib.redirect_stderr(io.StringIO()):
            rc = hb.cmd_shots(a)
        self.assertEqual(rc, 1)                                  # the lab failed: nothing saved
        self.assertIn("--zip", cap["ns"].cmd)
        self.assertIn("--readme", cap["ns"].cmd)
        self.assertEqual(json.loads(cap["ns"].cmd[3])["base"], "demo")

    def test_phone_widths_from_manifest_and_flag(self):
        man = {"shots": {"live_url": "u", "pages": [{"name": "a", "path": "/"}]}}
        self.assertNotIn("phone_widths", hb.shots_spec("p", man, "live"))                       # the tool's default
        man["shots"]["phone_widths"] = [390]
        self.assertEqual(hb.shots_spec("p", man, "live")["phone_widths"], [390])
        self.assertEqual(hb.shots_spec("p", man, "live", widths=[360, 390])["phone_widths"], [360, 390])
        man["shots"]["phone_widths"] = "390"
        with self.assertRaises(ValueError):
            hb.shots_spec("p", man, "live")

    def test_dir_must_be_a_worktree_of_the_project(self):
        import subprocess
        t = Path(tempfile.mkdtemp())
        g = lambda *x, cwd=t / "repo": subprocess.run(["git", *x], cwd=cwd, check=True, capture_output=True)
        (t / "repo").mkdir()
        g("init", "-q", "-b", "main")
        g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x")
        g("worktree", "add", "-q", str(t / "wt"), "-b", "br")
        (t / "other").mkdir()
        g("init", "-q", cwd=t / "other")
        man = dict(MAN, path=str(t / "repo"))
        seen = {}
        d = Path(tempfile.mkdtemp())

        def run(dirp, demo=True):
            a = types.SimpleNamespace(project="p", live=False, demo=demo, zip=False, readme=False, timeout=1, dir=str(dirp))
            with mock.patch.object(hb, "SHOTS_DIR", d), mock.patch.object(hb, "cmd_lab", lambda ns: seen.update(ns=ns) or 1), \
                    mock.patch.object(hb, "load_manifests", lambda: {"p": man}), contextlib.redirect_stderr(io.StringIO()):
                return hb.cmd_shots(a)
        self.assertEqual(run(t / "wt"), 1)                       # got as far as the lab
        self.assertEqual(seen["ns"].dir, str((t / "wt").resolve()))
        seen.clear()
        self.assertEqual(run(t / "other"), 2)
        self.assertEqual(run(t / "wt", demo=False), 2)
        self.assertNotIn("ns", seen)

    def test_unknown_project_and_missing_section(self):
        a = types.SimpleNamespace(project="nope", live=False, demo=False, zip=False, readme=False, timeout=1)
        err = io.StringIO()
        with mock.patch.object(hb, "load_manifests", lambda: {"p": {"path": "/tmp"}}), contextlib.redirect_stderr(err):
            self.assertEqual(hb.cmd_shots(a), 2)
            a.project = "p"
            self.assertEqual(hb.cmd_shots(a), 2)
        self.assertIn("no [shots] section", err.getvalue())


if __name__ == "__main__":
    unittest.main()
