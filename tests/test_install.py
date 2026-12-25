"""install.sh, where the project "hyperbeam" lives (known_path), how Claude is started (permissions flags, plan mode), the Go tool build, and the `hyperbeam new` scaffold."""
import contextlib
import io
import json
import os
import tomllib
import shutil
import subprocess
import tempfile
import types
import unittest
from pathlib import Path

from common import HERE, hb


@unittest.skipUnless(shutil.which("uv") and shutil.which("git"), "install.sh needs uv and git")
class InstallSh(unittest.TestCase):
    """install.sh against a throwaway origin, with every destination redirected."""

    def setUp(self):
        self.t = Path(tempfile.mkdtemp())
        self.dev = self.t / "dev"
        self.dev.mkdir()
        self.git(self.dev, "init", "-q", "-b", "main")
        self.git(self.dev, "config", "user.email", "t@t")
        self.git(self.dev, "config", "user.name", "t")
        for f in ("install.sh", "hyperbeam", "hyperbeam.conf", "guard.py", "config.default.toml"):
            shutil.copy(HERE / f, self.dev / f)
        shutil.copytree(HERE / "hb", self.dev / "hb", ignore=shutil.ignore_patterns("__pycache__"))
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-qm", "one")
        self.git(self.t, "clone", "-q", "--bare", str(self.dev), str(self.t / "origin.git"))
        self.git(self.dev, "remote", "add", "origin", str(self.t / "origin.git"))
        self.settings = self.t / "settings.json"
        self.settings.write_text('{"hooks": {}}')
        self.env = {**os.environ, "HB_LIB": str(self.t / "lib/hyperbeam"), "HB_BIN": str(self.t / "bin"), "HB_TMUXCONF": str(self.t / "tmux/hyperbeam.conf"),
                    "HB_SETTINGS": str(self.settings), "XDG_DATA_HOME": str(self.t / "data"), "XDG_CONFIG_HOME": str(self.t / "cfg")}

    def git(self, cwd, *a):
        subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)

    def install(self):
        return subprocess.run(["bash", str(self.dev / "install.sh")], env=self.env, capture_output=True, text=True, timeout=120)

    def test_clone_links_and_hook_path(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        lib = self.t / "lib/hyperbeam"
        self.assertEqual(os.readlink(self.t / "bin/hyperbeam"), str(lib / "hyperbeam"))
        self.assertEqual(os.readlink(self.t / "tmux/hyperbeam.conf"), str(lib / "hyperbeam.conf"))
        self.assertEqual(os.readlink(self.t / "bin/kk"), str(lib / "hyperbeam"))
        self.assertIn(f"exec /usr/bin/python3 {lib}/guard.py", self.settings.read_text())
        self.assertEqual(subprocess.run(["git", "-C", str(lib), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True).stdout.strip(), "main")

    def test_running_again_fast_forwards(self):
        self.assertEqual(self.install().returncode, 0)
        (self.dev / "newfile").write_text("x")
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-qm", "two")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.assertEqual(self.install().returncode, 0)
        self.assertTrue((self.t / "lib/hyperbeam/newfile").exists())
        self.assertEqual(self.install().returncode, 0)                    # nothing new: still fine


class WhereHyperbeamLives(unittest.TestCase):
    def setUp(self):
        self.saved = (hb.ROOT, dict(hb._PATHS), hb.load_manifests)
        hb._PATHS.clear()
        hb.load_manifests = lambda: {}

    def tearDown(self):
        hb.ROOT, hb.load_manifests = self.saved[0], self.saved[2]
        hb._PATHS.clear()
        hb._PATHS.update(self.saved[1])

    def test_the_project_is_the_dev_folder_when_it_exists(self):
        root = Path(tempfile.mkdtemp())
        (root / "hyperbeam").mkdir()
        hb.ROOT = root
        self.assertEqual(hb.known_path("hyperbeam"), root / "hyperbeam")

    def test_without_a_dev_folder_it_is_the_app_itself(self):
        hb.ROOT = Path(tempfile.mkdtemp())
        self.assertEqual(hb.known_path("hyperbeam"), hb.HERE)


class StartingClaude(unittest.TestCase):
    def setUp(self):
        self.saved = {k: getattr(hb, k) for k in ("load_cfg", "pane_command", "send_line")}
        self.cfg = {}
        hb.load_cfg = lambda: self.cfg
        self.typed = []
        hb.send_line = lambda pane, text: self.typed.append(text)
        hb.pane_command = lambda pane: "bash"

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(hb, k, v)

    def test_default_is_no_permission_prompts(self):
        self.assertEqual(hb.cfg_get("claude_permissions"), "skip")
        self.assertEqual(hb.claude_base(), "claude --model sonnet --effort medium --dangerously-skip-permissions")

    def test_plan_mode_allows_bypass_but_does_not_turn_it_on(self):
        self.cfg = {"claude_model": "opusplan"}
        self.assertEqual(hb.claude_base(plan=True), "claude --model opusplan --effort medium --permission-mode plan --allow-dangerously-skip-permissions")

    def test_ask_turns_the_flags_off(self):
        self.cfg = {"claude_permissions": "ask", "claude_model": "opusplan"}
        self.assertEqual(hb.claude_base(), "claude --model opusplan --effort medium")
        self.assertEqual(hb.claude_base(plan=True), "claude --model opusplan --effort medium --permission-mode plan")

    def test_an_invalid_value_falls_back_to_the_default(self):
        self.cfg = {"claude_permissions": "bogus"}
        self.assertEqual(hb.cfg_get("claude_permissions"), "skip")

    def test_sonnet_is_the_default_and_never_starts_in_plan_mode(self):
        self.assertEqual(hb.cfg_get("claude_model"), "sonnet")
        self.assertEqual(hb.claude_base(plan=True), "claude --model sonnet --effort medium --dangerously-skip-permissions")
        self.assertEqual(hb.inject_prompt("%1", "/x/P.md"), "started")
        self.assertNotIn("plan", self.typed[0])
        hb.pane_command = lambda pane: "claude"
        self.assertEqual(hb.inject_prompt("%1", "/x/P.md"), "injected")
        self.assertEqual(self.typed[-1], "Read /x/P.md and follow it.")

    def test_injecting_into_a_shell_pane_starts_claude_in_plan_mode(self):
        self.cfg = {"claude_model": "opusplan"}
        self.assertEqual(hb.inject_prompt("%1", "/x/P.md"), "started")
        self.assertIn("--permission-mode plan --allow-dangerously-skip-permissions --continue", self.typed[0])
        self.assertIn('"$(cat /x/P.md)"', self.typed[0])

    def test_injecting_into_a_running_claude_uses_plan_command(self):
        self.cfg = {"claude_model": "opusplan"}
        hb.pane_command = lambda pane: "claude"
        self.assertEqual(hb.inject_prompt("%1", "/x/P.md"), "injected")
        self.assertEqual(self.typed, ["/plan Read /x/P.md and follow it."])

    def test_a_fresh_start_has_no_continue(self):
        hb.start_claude_with_prompt("%1", "/x/P.md", cont=False)
        self.assertNotIn("--continue", self.typed[0])


class GoToolBuild(unittest.TestCase):
    def setUp(self):
        saved = os.environ.pop("HB_LAB", None)           # `cmd_tool` refuses inside the lab (HB_LAB=1); these tests run it with a fake tools folder
        if saved is not None:
            self.addCleanup(os.environ.__setitem__, "HB_LAB", saved)

    def test_a_missing_go_is_a_message_not_a_traceback(self):
        tools = Path(tempfile.mkdtemp())
        (tools / "t").mkdir()
        (tools / "t/go.mod").write_text("module t\n")
        (tools / "t/main.go").write_text("package main\nfunc main() {}\n")
        saved, path = hb.TOOLS_SRC, os.environ["PATH"]
        hb.TOOLS_SRC = tools
        os.environ["PATH"] = ""
        try:
            self.assertEqual(hb.build_tool("t"), "go is not installed (it builds this tool)")
        finally:
            hb.TOOLS_SRC, os.environ["PATH"] = saved, path

    def test_a_script_tool_needs_no_build(self):
        tools = Path(tempfile.mkdtemp())
        (tools / "s").mkdir()
        (tools / "s/s").write_text("#!/bin/sh\n")
        saved = hb.TOOLS_SRC
        hb.TOOLS_SRC = tools
        try:
            self.assertIsNone(hb.build_tool("s"))
        finally:
            hb.TOOLS_SRC = saved


    def test_a_host_tool_runs_as_the_user_not_in_the_lab(self):
        tools = Path(tempfile.mkdtemp())
        (tools / "h").mkdir()
        (tools / "h/h").write_text("#!/bin/sh\necho host-ran $1 > \"$2\"\n")
        (tools / "h/h").chmod(0o755)
        (tools / "h/host").write_text("runs as the user\n")
        out = tools / "out.txt"
        saved = hb.TOOLS_SRC
        hb.TOOLS_SRC = tools
        try:
            rc = hb.cmd_tool(types.SimpleNamespace(list=False, test=False, name="h", args=["x", str(out)], dir=None, timeout=5))
        finally:
            hb.TOOLS_SRC = saved
        self.assertEqual((rc, out.read_text().strip()), (0, "host-ran x"))

    def test_tool_dir_uses_that_folders_tools(self):
        d = Path(tempfile.mkdtemp())
        (d / "tools/h").mkdir(parents=True)
        (d / "tools/h/h").write_text("#!/bin/sh\necho dir-tool > \"$1\"\n")
        (d / "tools/h/h").chmod(0o755)
        (d / "tools/h/host").write_text("host\n")
        out = d / "out.txt"
        saved = hb.TOOLS_SRC
        try:
            rc = hb.cmd_tool(types.SimpleNamespace(list=False, test=False, name="h", args=[str(out)], dir=str(d), timeout=5))
            self.assertEqual((rc, out.read_text().strip(), hb.TOOLS_SRC), (0, "dir-tool", d.resolve() / "tools"))
        finally:
            hb.TOOLS_SRC = saved


class NewScaffold(unittest.TestCase):
    def test_new_project_gets_decision_records(self):
        home = Path(tempfile.mkdtemp())
        saved_env = {k: os.environ.get(k) for k in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "HB_CONFIG", "HB_MANIFESTS")}
        saved = (hb.ROOT, hb.MANIFESTS, hb.DATA_DIR)
        os.environ.update(XDG_DATA_HOME=str(home / "data"), XDG_CONFIG_HOME=str(home / "cfg"), HB_CONFIG=str(home / "config.toml"), HB_MANIFESTS=str(home / "man"))
        (home / "projects").mkdir()
        hb.ROOT, hb.MANIFESTS, hb.DATA_DIR = home / "projects", home / "man", home / "data"
        try:
            hb.cmd_new(types.SimpleNamespace(name="demo", cli=True, web=False, about="a demo", no_open=True))
        finally:
            hb.ROOT, hb.MANIFESTS, hb.DATA_DIR = saved
            for k, v in saved_env.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        docs = home / "projects/demo/docs"
        self.assertEqual(sorted(p.name for p in docs.iterdir()), ["DECISIONS.md", "decisions"])
        rec = next((docs / "decisions").iterdir())
        self.assertTrue(rec.name.endswith("-created.md"))
        self.assertIn("status: implemented", rec.read_text())
        self.assertIn("Generated by", (docs / "DECISIONS.md").read_text())


class NewManifest(unittest.TestCase):
    def new(self, **flags):
        home = Path(tempfile.mkdtemp())
        saved_env = {k: os.environ.get(k) for k in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "HB_CONFIG", "HB_MANIFESTS")}
        saved = (hb.ROOT, hb.MANIFESTS, hb.DATA_DIR, hb.port_open, hb.new_github)
        os.environ.update(XDG_DATA_HOME=str(home / "data"), XDG_CONFIG_HOME=str(home / "cfg"), HB_CONFIG=str(home / "config.toml"), HB_MANIFESTS=str(home / "man"))
        (home / "projects").mkdir()
        (home / "man").mkdir()
        (home / "man/other.toml").write_text('path = "~/projects/other"\nport = 3100\nshare_port = 8444\n')
        hb.ROOT, hb.MANIFESTS, hb.DATA_DIR, hb.port_open = home / "projects", home / "man", home / "data", lambda p: False
        gh = []
        hb.new_github = lambda *a: gh.append(a)
        args = dict(name="demo", cli=False, web=False, py_web=False, about="a demo", no_open=True, github=None)
        try:
            hb.cmd_new(types.SimpleNamespace(**{**args, **flags}))
            man = tomllib.loads((home / "man/demo.toml").read_text())
        finally:
            hb.ROOT, hb.MANIFESTS, hb.DATA_DIR, hb.port_open, hb.new_github = saved
            for k, v in saved_env.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        return home / "projects/demo", man, gh

    def test_py_web_gets_port_service_and_verbs(self):
        proj, man, _ = self.new(py_web=True)
        self.assertEqual(man["port"], 3101)                                   # 3100 is taken by another manifest
        self.assertEqual(man["share_port"], 8445)                             # 8444 is taken by another manifest
        self.assertIn("--https=8445 http://127.0.0.1:3101", (proj / "README.md").read_text())
        self.assertEqual(man["service"], [{"name": "dev", "cmd": "uv run demo run --http-port $HB_PORT"}])
        self.assertEqual(sorted(man["commands"]), ["help", "test", "version"])
        self.assertIn("serve(a.http_port)", (proj / "src/demo/cli.py").read_text())
        self.assertTrue((proj / "tests/test_web.py").is_file())

    def test_web_gets_port_and_service_cli_gets_none(self):
        _, man, _ = self.new(web=True)
        self.assertEqual((man["port"], man["service"][0]["cmd"], man["share_port"]), (3101, "npm run dev", 8445))
        _, man, _ = self.new(cli=True)
        self.assertEqual((man.get("port"), man.get("service"), man.get("share_port")), (None, None, None))
        self.assertIn("test", man["commands"])

    def test_github_flag_is_passed_on(self):
        self.assertEqual(self.new(github="private")[2][0][2], "private")
        self.assertEqual(self.new()[2][0][2], None)

    def test_new_github_without_flag_prints_the_command_and_runs_nothing(self):
        calls = []
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertFalse(hb.new_github("demo", "/x", None, run=lambda *a, **k: calls.append(a)))
        self.assertEqual(calls, [])
        self.assertIn("gh repo create skillkraftz/demo", out.getvalue())

    def test_new_github_creates_and_pushes_when_logged_in(self):
        calls = []

        def run(cmd, **k):
            calls.append(cmd)
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(hb.new_github("demo", "/x", "public", run=run))
        self.assertEqual([c[:3] for c in calls], [["gh", "auth", "status"], ["gh", "repo", "create"], ["git", "remote", "add"], ["git", "push", "-q"]])
        self.assertEqual(calls[1], ["gh", "repo", "create", "skillkraftz/demo", "--public"])

    def test_new_github_not_logged_in_creates_nothing(self):
        calls = []

        def run(cmd, **k):
            calls.append(cmd)
            return types.SimpleNamespace(returncode=1, stdout="", stderr="")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(hb.new_github("demo", "/x", "private", run=run))
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
