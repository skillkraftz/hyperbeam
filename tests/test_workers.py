"""Manager workers (`hyperbeam work|wait|close`, the report written at Stop with HB_WORKER=1) and the one-time move of Claude's global model from opusplan to sonnet.
Runs in the lab: `hyperbeam hyperbeam test`. tmux is replaced by recorders; nothing real is started."""
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock
from contextlib import redirect_stdout
from pathlib import Path

from common import Repo, hb


class SonnetMigration(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.f = self.d / "settings.json"
        self.saved = hb.DATA_DIR
        hb.DATA_DIR = self.d / "data"
        self.addCleanup(setattr, hb, "DATA_DIR", self.saved)

    def model(self):
        return json.loads(self.f.read_text()).get("model")

    def test_opusplan_becomes_sonnet_once_and_a_manual_choice_is_left_alone(self):
        self.f.write_text('{"model": "opusplan"}')
        hb.install_hooks(str(self.f))
        self.assertEqual(self.model(), "sonnet")
        self.f.write_text(json.dumps({**json.loads(self.f.read_text()), "model": "opusplan"}))      # the user switches back by hand
        hb.install_hooks(str(self.f))
        self.assertEqual(self.model(), "opusplan")

    def test_another_model_is_not_touched_and_an_unset_one_stays_unset(self):
        self.f.write_text('{"model": "opus"}')
        hb.install_hooks(str(self.f))
        self.assertEqual(self.model(), "opus")
        g = self.d / "other.json"
        hb.DATA_DIR = self.d / "data2"
        hb.install_hooks(str(g))
        self.assertIsNone(json.loads(g.read_text()).get("model"))


class Workers(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        names = ("DATA_DIR", "tmux", "session_exists", "project_exists", "known_path", "running_sessions", "load_cfg")
        self.saved = {k: getattr(hb, k) for k in names}
        self.addCleanup(lambda: [setattr(hb, k, v) for k, v in self.saved.items()])
        hb.DATA_DIR = self.tmp / "data"
        self.proj = self.tmp / "proj"
        self.proj.mkdir()
        hb.known_path = lambda name: self.proj
        hb.project_exists = lambda name: True
        self.sessions = {"proj"}
        self.calls = []
        hb.session_exists = lambda s: s in self.sessions
        hb.running_sessions = lambda: set(self.sessions)

        def tmux(*a, check=True):
            self.calls.append(a)
            if a[0] == "show-environment":
                return types.SimpleNamespace(stdout="HB_WORKER=1\n" if self.is_worker else "", returncode=0)
            return types.SimpleNamespace(stdout=self.screen if a[0] == "capture-pane" else "", returncode=0)
        self.screen = ""
        self.is_worker = True
        hb.tmux = tmux
        self.prompt = self.tmp / "p.md"
        self.prompt.write_text("# Fix the thing\nmore\n")

    def test_work_refuses_a_second_worker(self):
        self.sessions.add("claude-proj")
        with self.assertRaises(SystemExit) as e:
            hb.cmd_work(types.SimpleNamespace(name="proj", prompt_file=str(self.prompt)))
        self.assertIn("already has a worker", str(e.exception))
        self.assertEqual(self.calls, [])                    # nothing was started

    def test_model_option_reaches_the_claude_command(self):
        self.assertIn("--model opus ", hb.claude_base(model="opus"))
        self.assertIn(f"--model {hb.cfg_get('claude_model')} ", hb.claude_base())
        sent = []
        with mock.patch.object(hb, "send_line", lambda pane, line: sent.append(line)), mock.patch.object(hb, "session_exists", lambda s: s == "proj"), \
                mock.patch.object(hb, "project_exists", lambda n: True), mock.patch.object(hb, "known_path", lambda n: self.tmp), \
                mock.patch.object(hb, "start_check", lambda n, p: ([], [])), mock.patch.object(hb, "trust_folder", lambda p: None), \
                mock.patch.object(hb, "new_pane", lambda a: "%9"), mock.patch.object(hb, "project_envargs", lambda *a: []), \
                mock.patch.object(hb, "claude_found", lambda: True), mock.patch.object(hb, "pane_command", lambda p: "claude"), \
                mock.patch.object(hb, "git_out", lambda *a: ""), mock.patch.object(hb, "git_refs", lambda *a: {}):
            hb.cmd_work(types.SimpleNamespace(name="proj", prompt_file=str(self.prompt), model="opus"))
        self.assertIn("claude --model opus ", sent[0])

    def start_work(self, found=True, pane_cmds=("bash",), sent=None):
        """cmd_work with the pane's command taken from pane_cmds in turn (the last one repeats); no real waiting."""
        cmds, clock = list(pane_cmds), [1000.0]             # a fake clock: sleep advances it
        sent = [] if sent is None else sent

        def pane_cmd(p):
            return cmds.pop(0) if len(cmds) > 1 else cmds[0]
        with mock.patch.object(hb, "send_line", lambda pane, line: sent.append(line)), mock.patch.object(hb, "start_check", lambda n, p: ([], [])), \
                mock.patch.object(hb, "trust_folder", lambda p: None), mock.patch.object(hb, "new_pane", lambda a: "%9"), mock.patch.object(hb, "project_envargs", lambda *a: []), \
                mock.patch.object(hb, "git_out", lambda *a: ""), mock.patch.object(hb, "git_refs", lambda *a: {}), mock.patch.object(hb, "claude_found", lambda: found), \
                mock.patch.object(hb, "pane_command", pane_cmd), mock.patch.object(hb, "CLAUDE_FIND_WAIT", 0), mock.patch.object(hb, "LAUNCH_WAIT", 2), \
                mock.patch.object(hb.time, "time", lambda: clock[0]), mock.patch.object(hb.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s)), redirect_stdout(io.StringIO()):
            return hb.cmd_work(types.SimpleNamespace(name="proj", prompt_file=str(self.prompt)))

    def test_work_without_a_claude_binary_fails_and_starts_nothing(self):
        with self.assertRaises(SystemExit) as e:
            self.start_work(found=False)
        self.assertIn("not found", str(e.exception))
        self.assertFalse([c for c in self.calls if c[0] == "new-session"])
        self.assertFalse((hb.project_dir("proj") / "worker" / "started.json").exists())

    def test_work_waits_for_a_claude_binary_that_appears(self):
        seen = iter([False, False, True])
        with mock.patch.object(hb, "claude_found", lambda: next(seen)), mock.patch.object(hb.time, "sleep", lambda s: None):
            self.assertTrue(hb.wait_for_claude(30))

    def test_work_retries_the_launch_once_when_the_pane_fell_back_to_the_shell(self):
        sent = []
        self.start_work(pane_cmds=("bash",) * 4 + ("claude",), sent=sent)
        self.assertEqual(len(sent), 2)

    def test_work_fails_loudly_and_clears_the_state_when_claude_never_starts(self):
        sent = []
        with self.assertRaises(SystemExit) as e:
            self.start_work(pane_cmds=("bash",), sent=sent)
        self.assertIn("did not start", str(e.exception))
        self.assertEqual(len(sent), 2)                      # the launch and one retry
        self.assertTrue([c for c in self.calls if c[0] == "kill-session" and c[2] == "=claude-proj"])
        self.assertFalse((hb.project_dir("proj") / "worker" / "started.json").exists())

    def test_wait_exits_2_with_the_pane_and_transcript_when_finished_but_no_report_appears(self):
        self.sessions.add("claude-proj")
        wd = hb.worker_dir("proj")
        (wd / "started.json").write_text(json.dumps({"time": time.time()}))
        (wd / "claude").write_text("waiting finished responding\n")
        (wd / "transcript").write_text("/tmp/t.jsonl\n")
        old = hb.REPORT_GRACE
        hb.REPORT_GRACE = 0.2
        self.addCleanup(setattr, hb, "REPORT_GRACE", old)
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(hb, "pane_tail", lambda t, n=50: "last pane line"), mock.patch.object(hb, "pane_dead", lambda s: False):
            code = hb.cmd_wait(types.SimpleNamespace(names=["proj"], timeout=5))
        self.assertEqual(code, 2)
        self.assertIn("no report appeared", out.getvalue())
        self.assertIn("last pane line", out.getvalue())
        self.assertIn("/tmp/t.jsonl", out.getvalue())

    def test_a_worker_whose_pane_is_at_the_shell_is_dead_in_status_and_wait_returns(self):
        self.sessions.add("claude-proj")
        wd = hb.worker_dir("proj")
        (wd / "started.json").write_text(json.dumps({"time": time.time()}))
        (wd / "claude").write_text("working\n")
        with mock.patch.object(hb, "pane_command", lambda p: "bash"), mock.patch.object(hb, "scan", lambda: [{"name": "proj"}]):
            self.assertEqual(hb.worker_state("proj")[0], "dead")
            out = io.StringIO()
            with redirect_stdout(out):
                hb.cmd_status(None)
            self.assertIn("worker dead", out.getvalue())
            with redirect_stdout(out):
                code = hb.cmd_wait(types.SimpleNamespace(names=["proj"], timeout=5))
        self.assertEqual(code, 2)
        self.assertIn("died", out.getvalue())
        with mock.patch.object(hb, "pane_command", lambda p: "claude"):
            self.assertEqual(hb.worker_state("proj")[0], "working")

    def test_close_ends_only_the_worker_session(self):
        self.sessions.add("claude-proj")
        hb.cmd_close(types.SimpleNamespace(name="proj"))
        kills = [a for a in self.calls if a[0] == "kill-session"]
        self.assertEqual(kills, [("kill-session", "-t", "=claude-proj")])

    def test_close_refuses_a_worker_that_works_or_has_no_report_unless_forced(self):
        self.sessions.add("claude-proj")
        for st in ("working", "finished"):
            with mock.patch.object(hb, "worker_state", return_value=(st, "", {"time": time.time()})):
                with self.assertRaises(SystemExit) as e:
                    hb.cmd_close(types.SimpleNamespace(name="proj"))
                self.assertIn("close --force", str(e.exception))
        self.assertFalse([a for a in self.calls if a[0] == "kill-session"])
        with mock.patch.object(hb, "worker_state", return_value=("working", "", {"time": time.time()})):
            hb.cmd_close(types.SimpleNamespace(name="proj", force=True))
        self.assertTrue([a for a in self.calls if a[0] == "kill-session"])

    def test_send_keeps_what_the_hooks_wrote_to_started_json(self):
        self.sessions.add("claude-proj")
        wd = hb.worker_dir("proj")
        (wd / "started.json").write_text(json.dumps({"time": 1, "reported": 5}))
        stale = {"time": 1}
        f = self.tmp / "fb.txt"
        f.write_text("more please")
        with mock.patch.object(hb, "worker_state", return_value=("finished", "", stale)), mock.patch.object(hb.time, "sleep"):
            hb.cmd_send(types.SimpleNamespace(name="proj", file=str(f)))
        rec = json.loads((wd / "started.json").read_text())
        self.assertEqual(rec["reported"], 5)
        self.assertIn("sent", rec)

    def test_send_clears_the_stuck_and_background_clocks(self):
        self.sessions.add("claude-proj")
        wd = hb.worker_dir("proj")
        (wd / "started.json").write_text(json.dumps({"time": 1}))
        for n in ("stuck.json", "bgstate.json"):
            (wd / n).write_text("{}")
        f = self.tmp / "fb.txt"
        f.write_text("more please")
        with mock.patch.object(hb, "worker_state", return_value=("finished", "", {})), mock.patch.object(hb.time, "sleep"):
            hb.cmd_send(types.SimpleNamespace(name="proj", file=str(f)))
        self.assertEqual([(wd / n).exists() for n in ("stuck.json", "bgstate.json")], [False, False])

    def test_recall_is_the_tool_recall(self):
        seen = []
        with mock.patch.object(hb, "cmd_tool", lambda a: seen.append((a.name, a.args))), mock.patch.object(sys, "argv", ["hyperbeam", "recall", "stats"]):
            with self.assertRaises(SystemExit):
                hb.main()
        self.assertEqual(seen, [("recall", ["stats"])])

    def test_close_leaves_a_session_that_is_not_a_worker(self):
        self.sessions.add("claude-proj")
        self.is_worker = False
        with self.assertRaises(SystemExit):
            hb.cmd_close(types.SimpleNamespace(name="proj"))
        self.assertFalse([a for a in self.calls if a[0] == "kill-session"])

    def test_close_without_a_worker_touches_nothing(self):
        with self.assertRaises(SystemExit):
            hb.cmd_close(types.SimpleNamespace(name="proj"))
        self.assertFalse([a for a in self.calls if a[0] == "kill-session"])

    def test_a_workers_claude_command_drops_mcp_plugins_and_skills_and_the_users_does_not(self):
        home = Path(tempfile.mkdtemp())
        (home / ".claude").mkdir()
        (home / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {"vercel@x": True, "stripe@x": True}}))
        with mock.patch.object(hb.Path, "home", return_value=home):
            flags = hb.worker_flags()
        for want in ("--strict-mcp-config", "--mcp-config", "--disable-slash-commands", "vercel@x", "stripe@x"):
            self.assertIn(want, flags)
        self.assertEqual(json.loads(__import__("shlex").split(flags.split("--settings ")[1])[0])["enabledPlugins"], {"vercel@x": False, "stripe@x": False})
        for cmd in (hb.claude_base(), hb.claude_cmd(), hb.claude_cmd(cont=True)):
            self.assertNotIn("--strict-mcp-config", cmd)
            self.assertNotIn("--settings", cmd)

    def test_the_worker_prompt_is_worker_md_the_problems_then_the_task_and_never_plan_mode(self):
        text = hb.worker_prompt_text(self.prompt, ["merge in progress"])
        self.assertTrue(text.startswith("The start check found problems"))
        self.assertIn("- merge in progress", text)
        self.assertIn("You are a worker", text)
        self.assertTrue(text.rstrip().endswith("more"))
        hb.load_cfg = lambda: {"claude_model": "opusplan"}
        hb.session_project = lambda s: "proj"
        self.assertNotIn("Plan mode first", hb.write_prompt("proj", text, plan=False).read_text())

    def test_wait_prints_the_report_of_a_finished_worker_and_times_out_on_a_busy_one(self):
        self.sessions.add("claude-proj")
        wd = hb.worker_dir("proj")
        (wd / "started.json").write_text(json.dumps({"time": 0, "prompted": 1}))
        (wd / "claude").write_text("working\n")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(hb.cmd_wait(types.SimpleNamespace(names=["proj"], timeout=1)), 1)
        (wd / "claude").write_text("waiting finished responding\n")
        rd = hb.reports_dir("proj")
        rd.mkdir(parents=True)
        (rd / "2026-11-15-1200-x.md").write_text("# x\n")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(hb.cmd_wait(types.SimpleNamespace(names=["proj"], timeout=5)), 0)
        self.assertIn("2026-11-15-1200-x.md", out.getvalue())

    def test_a_finished_worker_with_background_shells_ends_the_wait_and_can_be_closed(self):
        wd = self.worker("waiting finished responding\n")
        rd = hb.reports_dir("proj")
        rd.mkdir(parents=True)
        (rd / "2026-12-10-1200-x.md").write_text("# x\n")
        with mock.patch.object(hb, "pane_tail", lambda t, n=50: "answer\n  ⏵⏵ bypass permissions on · 1 shell · ↓ to manage\n"), \
                mock.patch.object(hb, "pane_working", lambda s: False), mock.patch.object(hb, "pane_dead", lambda s: False), \
                mock.patch.object(hb, "bg_procs", lambda n: []), mock.patch.object(hb, "BG_PANE_BUSY", 0):   # nothing runs (the real rules: test_worker_state)
            code, out = self.wait()
            self.assertEqual(code, 0)
            self.assertIn("2026-12-10-1200-x.md", out)
            self.assertIn("1 background shell(s) still running", out)
            with redirect_stdout(io.StringIO()):
                hb.cmd_close(types.SimpleNamespace(name="proj"))          # no "still working" refusal
        self.assertTrue([a for a in self.calls if a[0] == "kill-session"])

    def wait(self, timeout=5):
        out = io.StringIO()
        with redirect_stdout(out):
            code = hb.cmd_wait(types.SimpleNamespace(names=["proj"], timeout=timeout))
        return code, out.getvalue()

    def worker(self, state):
        self.sessions.add("claude-proj")
        wd = hb.worker_dir("proj")
        (wd / "started.json").write_text(json.dumps({"time": 0, "prompted": 1}))
        (wd / "claude").write_text(state)
        for k, v in (("WAIT_POLL", 0.05), ("BLOCKED_GRACE", 0.3)):
            self.addCleanup(setattr, hb, k, getattr(hb, k))
            setattr(hb, k, v)
        return wd

    def test_a_worker_with_a_question_ends_the_wait_at_once_with_status_2(self):
        self.worker("waiting asks you a question\n")
        self.screen = "\u276f fix\n" + "\u2500" * 40 + "\n Do you want to proceed?\n \u276f 1. Yes\n   2. No\n\n Esc to cancel\n"
        code, out = self.wait()
        self.assertEqual(code, 2)
        self.assertIn("blocked", out)

    def test_a_needs_input_state_is_waited_through_and_a_stuck_one_is_blocked_after_the_limit(self):
        wd = self.worker("waiting needs your input or permission\n")
        self.screen = "\u276f fix\n" + "\u2500" * 40 + "\n Do you want to proceed?\n \u276f 1. Yes\n   2. No\n\n Esc to cancel\n"
        t = time.time()
        code, out = self.wait()
        self.assertEqual(code, 2)
        self.assertGreaterEqual(time.time() - t, 0.3)
        self.assertIn("blocked", out)
        wd = self.worker("waiting needs your input or permission\n")
        self.screen = ""                                                    # Claude Code blocks the prompt itself and carries on, then finishes
        rd = hb.reports_dir("proj")
        rd.mkdir(parents=True, exist_ok=True)
        (rd / "r.md").write_text("# r\n")
        threading.Timer(0.1, lambda: (wd / "claude").write_text("waiting finished responding\n")).start()
        code, out = self.wait()
        self.assertEqual(code, 0)
        self.assertIn("r.md", out)

    def test_the_hooks_put_the_state_back_to_working_and_an_idle_notice_keeps_finished(self):
        events = {e for e, _, st in hb.HOOK_CMDS if st == "working"}
        self.assertTrue({"PostToolUse", "PostToolUseFailure", "PermissionDenied", "UserPromptSubmit"} <= events)
        state = Path(tempfile.mkdtemp())
        env = dict(os.environ, HB_PROJECT="proj", HB_STATE=str(state))
        env.pop("HB_WORKER", None)
        (state / "claude").write_text("waiting finished responding\n")
        run = lambda cmd, inp: subprocess.run(["sh", "-c", cmd], env=env, input=inp, text=True, check=True)
        note = hb.hook_command("waiting needs your input or permission", notification=True)
        run(note, '{"notification_type": "idle_prompt"}')
        self.assertEqual((state / "claude").read_text().strip(), "waiting finished responding")
        run(note, '{"notification_type": "permission_prompt"}')
        self.assertEqual((state / "claude").read_text().strip(), "waiting needs your input or permission")
        run(hb.hook_command("working"), "{}")
        self.assertEqual((state / "claude").read_text().strip(), "working")

    def test_send_refuses_while_the_worker_works_or_sits_at_a_prompt_and_pastes_when_it_waits(self):
        f = self.tmp / "fb.md"
        f.write_text("change X, same PR\n")
        a = types.SimpleNamespace(name="proj", file=str(f))
        wd = self.worker("working\n")
        for st in ("working\n", "waiting needs your input or permission\n"):
            (wd / "claude").write_text(st)
            with self.assertRaises(SystemExit):
                hb.cmd_send(a)
        self.assertEqual([c for c in self.calls if c[0] in ("paste-buffer", "send-keys")], [])
        (wd / "claude").write_text("waiting finished responding\n")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(hb.cmd_send(a), 0)
        kinds = [c[0] for c in self.calls]
        self.assertEqual(kinds[kinds.index("set-buffer"):][:3], ["set-buffer", "paste-buffer", "send-keys"])
        self.assertIn("change X, same PR", [c for c in self.calls if c[0] == "set-buffer"][0])
        self.assertIn("-p", [c for c in self.calls if c[0] == "paste-buffer"][0])
        self.assertEqual(hb.worker_state("proj")[0], "working")
        self.assertIn("sent", json.loads((wd / "started.json").read_text()))

    def test_send_reads_stdin_for_a_dash_and_refuses_without_a_worker(self):
        with self.assertRaises(SystemExit):
            hb.cmd_send(types.SimpleNamespace(name="proj", file="-"))

    def test_the_sidebar_row_marks_a_running_worker(self):
        row = dict(name="proj", recent=True, branch="main", worker=True)
        self.assertIn("»", hb.row_text(row, ("green", ""), 35).plain)
        row["worker"] = False
        self.assertNotIn("»", hb.row_text(row, ("green", ""), 35).plain)


class Report(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.state = Path(tempfile.mkdtemp())
        self.reports = Path(tempfile.mkdtemp()) / "reports"
        head = self.repo.git("rev-parse", "HEAD")
        (self.state / "started.json").write_text(json.dumps({"time": 0, "head": head, "task": "Fix the Thing!", "path": str(self.repo.r)}))
        self.repo.git("checkout", "-qb", "fix-thing")
        self.repo.write("a.txt", "a\n")
        self.repo.commit("Fix the thing")
        self.transcript = self.state / "t.jsonl"
        recs = [{"type": "user", "message": {"role": "user", "content": "go"}},
                {"type": "assistant", "message": {"id": "m1", "role": "assistant", "content": [{"type": "text", "text": "Done. Branch fix-thing, PR https://github.com/me/proj/pull/7"}]}}]
        self.transcript.write_text("\n".join(json.dumps(r) for r in recs))

    def env(self, worker):
        e = {k: v for k, v in os.environ.items() if k not in ("HB_WORKER", "HB_REPORTS")}
        e.update(HB_PROJECT="proj", HB_STATE=str(self.state))
        if worker:
            e.update(HB_WORKER="1", HB_REPORTS=str(self.reports))
        return e

    def test_the_report_has_the_task_the_message_the_commits_the_pr_and_the_transcript(self):
        saved = dict(os.environ)
        os.environ.update(self.env(True))
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        import sys
        old = sys.stdin
        sys.stdin = io.StringIO(json.dumps({"transcript_path": str(self.transcript)}))
        self.addCleanup(setattr, sys, "stdin", old)
        hb.cmd_worker_report(None)
        (f,) = list(self.reports.glob("*.md"))
        self.assertRegex(f.name, r"^\d{4}-\d\d-\d\d-\d{6}-fix-the-thing\.md$")
        text = f.read_text()
        for want in ("# Fix the Thing!", "Done. Branch fix-thing", "branch: fix-thing", "PR: https://github.com/me/proj/pull/7", "Fix the thing", str(self.transcript)):
            self.assertIn(want, text)

    def stop(self, stdin="{}"):
        saved = dict(os.environ)
        os.environ.update(self.env(True))
        import sys
        old = sys.stdin
        sys.stdin = io.StringIO(stdin)
        try:
            hb.cmd_worker_report(None)
        finally:
            os.environ.clear()
            os.environ.update(saved)
            sys.stdin = old

    def start(self, **extra):
        self.repo.git("checkout", "-q", "main")
        rec = {"time": time.time() - 60, "head": self.repo.git("rev-parse", "HEAD"), "refs": hb.git_refs(self.repo.r), "task": "T", "path": str(self.repo.r), **extra}
        (self.state / "started.json").write_text(json.dumps(rec))
        return rec

    def test_two_stops_make_one_report_and_a_send_round_keeps_the_earlier_message(self):
        self.start()
        self.stop(json.dumps({"last_assistant_message": "first answer"}))
        self.stop(json.dumps({"last_assistant_message": "first answer, again"}))
        (f,) = list(self.reports.glob("*.md"))
        self.assertNotIn("Earlier rounds", f.read_text())
        rec = json.loads((self.state / "started.json").read_text())
        rec["sent"] = time.time() + 1                               # `send` happened
        (self.state / "started.json").write_text(json.dumps(rec))
        self.stop(json.dumps({"last_assistant_message": "second answer"}))
        (f,) = list(self.reports.glob("*.md"))
        text = f.read_text()
        self.assertEqual(hb.section(text, "Claude's final message"), "second answer")
        self.assertEqual(hb.section(text, "Earlier rounds"), "first answer, again")

    def _wake_transcript(self, with_followup=True):
        a = lambda i, t: {"type": "assistant", "message": {"id": i, "role": "assistant", "content": [{"type": "text", "text": t}]}}
        recs = [{"type": "user", "message": {"role": "user", "content": "go"}}, a("m1", "SUMMARY: what changed, tests, what to try"),
                {"type": "assistant", "message": {"id": "m2", "role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "Bash", "input": {}}]}},
                {"type": "user", "message": {"role": "user", "content": "<task-notification>background command finished</task-notification>"}}]
        if with_followup:
            recs.append(a("m3", "FOLLOWUP: the background run passed."))
        self.transcript.write_text("\n".join(json.dumps(r) for r in recs))

    def test_a_wake_up_after_the_summary_keeps_both_messages_and_a_second_stop_updates_the_same_report(self):
        self.start()
        self._wake_transcript(False)
        self.stop(json.dumps({"transcript_path": str(self.transcript)}))
        (f,) = list(self.reports.glob("*.md"))
        self._wake_transcript(True)
        self.stop(json.dumps({"transcript_path": str(self.transcript)}))
        (f2,) = list(self.reports.glob("*.md"))
        self.assertEqual(f, f2)
        msg = hb.section(f2.read_text(), "Claude's final message")
        self.assertIn("SUMMARY: what changed", msg)
        self.assertLess(msg.index("SUMMARY"), msg.index("FOLLOWUP"))
        self.assertNotIn("tool_use", msg)

    def test_the_pr_is_found_by_the_branch_when_the_message_does_not_name_it(self):
        self.start()
        self.repo.git("checkout", "-q", "fix-thing")
        self._wake_transcript(True)
        bindir = Path(tempfile.mkdtemp())
        (bindir / "gh").write_text('#!/bin/sh\necho "$@" > "$GH_LOG"\necho https://github.com/me/proj/pull/155\n')
        (bindir / "gh").chmod(0o755)
        log = bindir / "log"
        with mock.patch.dict(os.environ, {"PATH": f"{bindir}:{os.environ['PATH']}", "GH_LOG": str(log)}):
            self.stop(json.dumps({"transcript_path": str(self.transcript)}))
        (f,) = list(self.reports.glob("*.md"))
        self.assertIn("PR: https://github.com/me/proj/pull/155", f.read_text())
        self.assertIn("--head", log.read_text())

    def test_a_commit_on_an_unrelated_branch_from_before_the_start_is_not_listed(self):
        self.start()                                                # fix-thing (with its commit) existed at the start
        self.repo.git("checkout", "-qb", "mine")
        self.repo.write("m.txt", "m\n")
        self.repo.commit("My change")
        self.stop()
        c = hb.section(next(self.reports.glob("*.md")).read_text(), "Commits since the worker started")
        self.assertIn("My change [mine]", c)
        self.assertNotIn("Fix the thing", c)

    def test_reports_prints_the_numbers_of_a_report_and_its_transcript(self):
        t0 = "2026-11-16T10:00:00+00:00"
        recs = [{"type": "user", "timestamp": t0, "message": {"role": "user", "content": "go"}}]
        for i, (ts, mid) in enumerate([("2026-11-16T10:01:00+00:00", "a"), ("2026-11-16T10:03:00+00:00", "a"), ("2026-11-16T10:05:00+00:00", "b"), ("2026-11-16T11:00:00+00:00", "c")]):
            recs.append({"type": "assistant", "timestamp": ts, "message": {"id": mid, "role": "assistant", "content": [], "usage": {"input_tokens": 10, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 1000, "output_tokens": 5}}})
        self.transcript.write_text("\n".join(json.dumps(r) for r in recs))
        data = Path(tempfile.mkdtemp())
        rd = data / "projects" / "proj-abc123" / "reports"
        rd.mkdir(parents=True)
        (rd / "r.md").write_text("# Refactor the thing\n\n- project: proj\n- started: 2026-11-16 10:00:00\n- finished: 2026-11-16 10:06:00\n- branch: b\n- PR: https://github.com/me/proj/pull/9\n"
                                 f"- transcript (the long form): {self.transcript}\n\n## Claude's final message\n\nok\n\n## Commits since the worker started\n\nabc one [b]\ndef two [b]\n")
        (data / "lab-runs.jsonl").write_text(json.dumps({"time": "2026-11-16T10:02:00", "project": "proj", "command": "x", "seconds": 12.0, "exit": 0}) + "\n"
                                             + json.dumps({"time": "2026-11-16T12:02:00", "project": "proj", "command": "x", "seconds": 99.0, "exit": 0}) + "\n")
        out = io.StringIO()
        with mock.patch.object(hb, "DATA_DIR", data), redirect_stdout(out):
            hb.cmd_reports(types.SimpleNamespace(names=[], since=None, since_refactor=False))
        text = out.getvalue()
        self.assertIn("#9", text)
        # 3 calls (a, b, c): in+cc 3*110, cache 3*1000, out 15; active: 10:00..10:05 = 5 min (the hour gap is dropped), lab 12 s
        self.assertRegex(text, r"\s2\s+330\s+3000\s+15\s+3\s+5\s+12\n")
        self.assertRegex(text.splitlines()[-1], r"^total\s+1 reports.*\s2\s+330\s+3000\s+15\s+3\s+5\s+12$")

    def test_commits_made_in_a_worktree_branch_are_listed(self):
        self.start()
        wt = self.repo.d / "wt"
        self.repo.git("worktree", "add", "-q", "-b", "wt-branch", str(wt), "main")
        (wt / "w.txt").write_text("w\n")
        for c in (["add", "-A"], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "From the worktree"]):
            subprocess.run(["git", *c], cwd=wt, check=True, capture_output=True)
        saved = dict(os.environ)
        os.environ.update(self.env(True))
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        import sys
        old = sys.stdin
        sys.stdin = io.StringIO("{}")
        self.addCleanup(setattr, sys, "stdin", old)
        hb.cmd_worker_report(None)
        text = next(self.reports.glob("*.md")).read_text()
        self.assertIn("From the worktree [wt-branch]", text)
        self.assertNotIn("none\n", text.split("## Commits since the worker started")[1][:10])

    def test_the_stop_hook_writes_state_for_everyone_and_calls_the_report_only_for_workers(self):
        cmd = hb.hook_command("waiting finished responding", stop=True)
        self.assertIn("_worker-report", cmd)
        self.assertIn('[ -n "$HB_WORKER" ] &&', cmd)
        subprocess.run(["sh", "-c", cmd], env=self.env(False), check=True)          # no HB_WORKER: no report (and no uv start)
        self.assertEqual((self.state / "claude").read_text().strip(), "waiting finished responding")
        self.assertFalse(self.reports.exists())
        self.assertNotIn("_worker-report", hb.hook_command("working"))


if __name__ == "__main__":
    unittest.main()


class Tidy(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.work = Path(tempfile.mkdtemp()) / "work"
        self.work.mkdir()
        self.saved = hb.WORK_ROOT
        hb.WORK_ROOT = self.work
        self.addCleanup(setattr, hb, "WORK_ROOT", self.saved)
        self.repo.merge_pr(1)                                # pr1: merged, still a local and remote branch
        self.repo.git("push", "-q", "origin", "pr1")
        self.repo.git("checkout", "-qb", "open", "main")     # an unmerged branch
        self.repo.write("o.txt", "o\n")
        self.repo.commit("open")
        self.repo.git("push", "-q", "origin", "open")
        self.repo.git("checkout", "-q", "main")

    def run_tidy(self, yes, remote=False, verbose=True):
        out = io.StringIO()
        row = dict(name="r", path=self.repo.r, git=True, remote="x")
        with redirect_stdout(out), mock.patch.object(hb, "scan", lambda: [row]):     # no NAME: all projects, and the empty dirs
            hb.cmd_tidy(types.SimpleNamespace(name=None, yes=yes, remote=remote, verbose=verbose))
        return out.getvalue()

    def setup_known(self):
        saved = hb.known_path
        hb.known_path = lambda n: self.repo.r
        self.addCleanup(setattr, hb, "known_path", saved)

    def refs(self):
        return self.repo.git("for-each-ref", "--format=%(refname:short)").split()

    def test_lists_without_yes_and_deletes_only_merged_with_yes(self):
        self.setup_known()
        out = self.run_tidy(False, remote=True)
        self.assertIn("local branch pr1", out)
        self.assertIn("origin/pr1", out)
        self.assertIn("skipped open: not merged", out)
        self.assertIn("pr1", self.refs())
        self.run_tidy(True, remote=True)
        refs = self.refs()
        self.assertNotIn("pr1", refs)
        self.assertNotIn("origin/pr1", refs)
        self.assertEqual(self.repo.git("ls-remote", "--heads", "origin", "pr1"), "")
        self.assertIn("open", refs)
        self.assertIn("origin/open", refs)
        self.assertIn("main", refs)

    def test_remote_untouched_without_flag_or_when_held(self):
        self.setup_known()
        out = self.run_tidy(True, verbose=False)             # --yes, no --remote
        self.assertIn("1 local branches", out)
        self.assertIn("left alone, add --remote", out)
        self.assertNotIn("pr1", self.repo.git("for-each-ref", "--format=%(refname:short)", "refs/heads").split())
        self.assertNotEqual(self.repo.git("ls-remote", "--heads", "origin", "pr1"), "")
        with mock.patch.object(hb, "load_manifests", lambda: {"r": {"hold": True}}):
            out = self.run_tidy(True, remote=True)           # held: even --remote leaves it
        self.assertIn("held, never touched", out)
        self.assertNotEqual(self.repo.git("ls-remote", "--heads", "origin", "pr1"), "")

    def test_a_dirty_worktree_is_refused_and_a_clean_merged_one_removed(self):
        self.setup_known()
        self.repo.git("branch", "done", "main")
        self.repo.git("branch", "dirty", "main")
        clean, dirty = self.work / "chore" / "done", self.work / "dirty"
        self.repo.git("worktree", "add", "-q", str(clean), "done")
        self.repo.git("worktree", "add", "-q", str(dirty), "dirty")
        (dirty / "x.txt").write_text("wip\n")
        (self.work / "empty").mkdir()
        out = self.run_tidy(True)
        self.assertIn("uncommitted changes", out)
        self.assertIn("1 files changed", out)
        self.assertIn(f"git -C {dirty} status", out)
        self.assertFalse(clean.exists())
        self.assertFalse((self.work / "chore").exists())     # its emptied parent goes too
        self.assertFalse((self.work / "empty").exists())
        self.assertTrue(dirty.exists())
        refs = self.repo.git("for-each-ref", "--format=%(refname:short)", "refs/heads").split()
        self.assertIn("dirty", refs)                         # still checked out
        self.assertNotIn("done", refs)

    def started(self, before=()):
        (self.work / "pd" / "worker").mkdir(parents=True, exist_ok=True)
        (self.work / "pd" / "worker" / "started.json").write_text(json.dumps({"time": 1, "worktrees": [str(x) for x in before]}))

    def close(self):
        with mock.patch.object(hb, "session_exists", lambda s: True), mock.patch.object(hb, "project_dir", lambda n: self.work / "pd"), \
                mock.patch.object(hb, "tmux", lambda *a, check=True: types.SimpleNamespace(stdout="HB_WORKER=1\n", returncode=0)), redirect_stdout(io.StringIO()) as out:
            hb.cmd_close(types.SimpleNamespace(name="r", force=True))   # these tests are about the worktrees, not the worker state
        return out.getvalue()

    def test_close_force_removes_the_workers_merged_worktree_with_untracked_files(self):
        self.setup_known()
        before = self.work / "old"
        self.repo.git("worktree", "add", "-q", "--detach", str(before), "main")     # there before the worker started: not its own
        self.started([before])
        self.repo.git("branch", "done", "main")
        wt, det = self.work / "done-before", self.work / "fix" / "pics"
        self.repo.git("worktree", "add", "-q", str(wt), "done")
        self.repo.git("worktree", "add", "-q", "--detach", str(det), "main")
        (wt / ".gitignore").write_text(".venv/\n")          # ignored files (a .venv): plain `worktree remove` refuses, close removes it anyway
        self.repo.git("-C", str(wt), "add", ".gitignore")
        self.repo.git("-C", str(wt), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "ignore")
        self.repo.git("-C", str(wt), "push", "-q", "origin", "done")
        (wt / ".venv").mkdir()
        (wt / ".venv" / "x").write_text("x\n")
        out = self.close()
        self.assertFalse(wt.exists())
        self.assertFalse(det.exists())
        self.assertFalse((self.work / "fix").exists())       # its emptied parent goes too
        self.assertTrue(before.exists())
        self.assertNotIn("left in place", out)
        self.assertIn("pr1", self.refs())                    # close does not touch branches
        self.assertIn("done", self.refs())

    def test_close_refuses_a_dirty_worktree_and_removes_a_clean_pushed_unmerged_one(self):
        self.setup_known()
        self.started()
        dirty, pushed = self.work / "dirty", self.work / "open"
        self.repo.git("branch", "dirty-b", "main")
        self.repo.git("worktree", "add", "-q", str(dirty), "dirty-b")
        (dirty / "shot.png").write_text("png\n")             # untracked
        self.repo.git("worktree", "add", "-q", str(pushed), "open")          # not merged, on the remote, clean: nothing is lost
        out = self.close()
        self.assertTrue(dirty.exists())
        self.assertIn("uncommitted changes", out)
        self.assertFalse(pushed.exists())

    def test_close_removes_a_worktree_whose_remote_branch_is_gone(self):
        self.setup_known()
        self.started()
        self.repo.git("checkout", "-q", "-b", "squashed", "main")
        self.repo.git("push", "-q", "origin", "squashed")
        self.repo.git("checkout", "-q", "main")
        wt = self.work / "squashed"
        self.repo.git("worktree", "add", "-q", str(wt), "squashed")
        self.repo.git("push", "-q", "origin", "--delete", "squashed")
        self.close()
        self.assertFalse(wt.exists())

    def test_close_keeps_unpushed_worktrees_and_says_why(self):
        self.setup_known()
        self.started()
        local = self.work / "unpushed"
        self.repo.git("checkout", "-q", "-b", "unpushed", "main")
        self.repo.write("u.txt", "u\n")
        self.repo.commit("only here")
        self.repo.git("checkout", "-q", "main")
        self.repo.git("worktree", "add", "-q", str(local), "unpushed")
        out = self.close()
        self.assertTrue(local.exists())
        self.assertIn("commits that are on no remote branch", out)

    def test_close_never_touches_a_worktree_outside_the_work_root(self):
        self.setup_known()
        self.started()
        outside = Path(tempfile.mkdtemp()) / "elsewhere"
        self.repo.git("worktree", "add", "-q", "--detach", str(outside), "main")
        out = self.close()
        self.assertTrue(outside.exists())
        self.assertTrue(self.repo.r.exists())
        self.assertIn(f"left in place: {outside}", out)
        with mock.patch.object(hb, "scan", lambda: [dict(name="r", path=str(self.repo.r), git=True, remote="x")]), mock.patch.object(hb, "running_sessions", lambda: set()), \
                redirect_stdout(io.StringIO()) as o2:
            hb.cmd_status(None)
        self.assertIn(f"left in place: {outside}", o2.getvalue())

    def test_scan_skips_a_linked_worktree_inside_a_project(self):
        wt = self.repo.r / "nested-wt"
        self.repo.git("worktree", "add", "-q", "--detach", str(wt), "main")
        with mock.patch.object(hb, "ROOT", self.repo.r.parent):
            paths = [r["path"] for r in hb.scan() if r["git"]]
        self.assertIn(self.repo.r, paths)
        self.assertNotIn(wt, paths)

    def test_status_lists_stale_worktrees_only_without_a_worker(self):
        wt = self.work / "stale"
        self.repo.git("worktree", "add", "-q", "--detach", str(wt), "main")
        row = dict(name="r", path=str(self.repo.r), git=True, remote="x")
        for running, expect in ((set(), True), ({"claude-r"}, False)):
            with mock.patch.object(hb, "scan", lambda: [row]), mock.patch.object(hb, "running_sessions", lambda: running), redirect_stdout(io.StringIO()) as out:
                hb.cmd_status(None)
            self.assertEqual("stale worktree" in out.getvalue(), expect, out.getvalue())
