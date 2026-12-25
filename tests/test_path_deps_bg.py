"""(1) uv path dependencies (../dep) are staged next to the project's lab copy; (2) `hyperbeam bg` and what `hyperbeam close` stops (bg commands, listening
servers the worker's session started). Runs in the lab: `hyperbeam hyperbeam test`. Nothing real is started in the lab itself (rsync/sudo are recorders)."""
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from common import hb


def pyproject(dir_, **paths):
    d = dir_
    d.mkdir(parents=True, exist_ok=True)
    src = "".join(f'{k} = {{ path = "{v}" }}\n' for k, v in paths.items())
    (d / "pyproject.toml").write_text(f'[project]\nname = "{d.name}"\nversion = "0"\n[tool.uv.sources]\n{src}')


class PathDeps(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp()).resolve()

    def test_finds_siblings_transitively_and_skips_the_rest(self):
        pyproject(self.t / "jam", a="../yamaha", b="../mpc", d="../missing", e="sub/inner")
        pyproject(self.t / "yamaha", z="../midi")
        pyproject(self.t / "mpc")
        pyproject(self.t / "midi")
        got = dict(hb.lab_path_deps(self.t / "jam"))
        self.assertEqual(got, {"yamaha": self.t / "yamaha", "mpc": self.t / "mpc", "midi": self.t / "midi"})

    def test_absolute_paths_under_the_projects_folder_are_staged_others_refused(self):
        with mock.patch.object(hb, "ROOT", self.t):
            pyproject(self.t / "jam", a=f"{self.t}/yamaha/sub")
            pyproject(self.t / "yamaha")
            self.assertEqual(hb.lab_path_deps(self.t / "jam"), [("yamaha", self.t / "yamaha")])
            self.assertIn('path = "../yamaha/sub"', hb.lab_rewrite_abs((self.t / "jam" / "pyproject.toml").read_text()))
            pyproject(self.t / "bad", a="/etc/x")
            with self.assertRaisesRegex(hb.LabDepError, "outside"):
                hb.lab_path_deps(self.t / "bad")
            pyproject(self.t / "bad2", a=f"{self.t}/../elsewhere")
            with self.assertRaises(hb.LabDepError):
                hb.lab_path_deps(self.t / "bad2")

    def test_lab_run_refuses_a_dependency_outside_the_projects_folder(self):
        pyproject(self.t / "jam", a="/etc/x")
        ns = types.SimpleNamespace(action="run", dir=str(self.t / "jam"), name=None, why="t", fresh=False, timeout=5, cmd=["--", "true"], quiet=True)
        calls = []
        with mock.patch.object(hb.subprocess, "run", lambda c, *a, **k: calls.append(list(c)) or subprocess.CompletedProcess(c, 0, "", "")), \
                mock.patch.object(hb, "lab_xvfb", return_value=True), mock.patch.object(hb, "lab_ready", return_value=None), mock.patch.object(hb, "lab_ensure_shims"):
            self.assertEqual(hb.cmd_lab(ns), 2)
        self.assertFalse([c for c in calls if c and c[0] == "rsync"])

    def test_no_pyproject_or_no_sources(self):
        (self.t / "p").mkdir()
        self.assertEqual(hb.lab_path_deps(self.t / "p"), [])
        (self.t / "p" / "pyproject.toml").write_text('[project]\nname = "p"\n')
        self.assertEqual(hb.lab_path_deps(self.t / "p"), [])

    def test_a_worktree_reads_the_deps_beside_the_main_checkout(self):
        main = self.t / "jam"
        pyproject(main, a="../yamaha")
        pyproject(self.t / "yamaha")
        g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=main, check=True, capture_output=True)
        g("init", "-q", "-b", "main")
        g("add", "-A")
        g("commit", "-q", "-m", "x")
        wt = self.t / "cache" / "branch"
        g("worktree", "add", "-q", str(wt), "-b", "b")
        self.assertEqual(hb.lab_path_deps(wt), [("yamaha", self.t / "yamaha")])

    def test_lab_run_copies_each_dep_next_to_the_project_copy(self):
        pyproject(self.t / "jam", a="../yamaha")
        pyproject(self.t / "yamaha")
        calls = []

        def run(cmd, *a, **k):
            calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, "", "")

        class P:
            stdout = []
            def wait(self):
                return 0

        ns = types.SimpleNamespace(action="run", dir=str(self.t / "jam"), name=None, why="t", fresh=False, timeout=5, cmd=["--", "true"], quiet=True)
        with mock.patch.object(hb.subprocess, "run", run), mock.patch.object(hb.subprocess, "Popen", lambda *a, **k: P()), mock.patch.object(hb, "lab_xvfb", return_value=True), mock.patch.object(hb, "lab_ready", return_value=None), \
                mock.patch.object(hb, "lab_ensure_shims"), mock.patch.object(hb, "lab_py"), mock.patch.object(hb, "lab_log_run"):
            self.assertEqual(hb.cmd_lab(ns), 0)
        rs = [c for c in calls if c and c[0] == "rsync"]
        self.assertIn(f"{self.t / 'yamaha'}/", [c[-2] for c in rs])
        dep = next(c for c in rs if c[-2] == f"{self.t / 'yamaha'}/")
        self.assertEqual(dep[-1], f"lab:{hb.LAB_HOME}/projects/yamaha/")
        self.assertTrue(any(c[-1] == f"lab:{hb.LAB_HOME}/projects/jam/" for c in rs))


SERVER = ("import socket,sys,time;s=socket.socket();s.bind(('127.0.0.1',0));s.listen();print(s.getsockname()[1],flush=True);time.sleep(60)")


class BgAndClose(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp())
        self.saved = hb.DATA_DIR
        hb.DATA_DIR = self.t / "data"
        self.addCleanup(setattr, hb, "DATA_DIR", self.saved)
        p = mock.patch.object(hb, "project_exists", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        self.kids = []
        self.addCleanup(lambda: [(k.kill(), k.wait(), k.stdout and k.stdout.close()) for k in self.kids if k.poll() is None])

    def alive(self, pid):
        return pid in hb.proc_table() and hb.proc_table()[pid][2] != "Z"

    def test_bg_records_and_close_stops_the_whole_group(self):
        out = io.StringIO()
        with redirect_stdout(out):
            hb.cmd_bg(types.SimpleNamespace(name="proj", cmd=["--", "sh", "-c", "sleep 60 & sleep 60; wait"]))
        recs = json.loads((hb.worker_dir("proj") / "bg.json").read_text())
        self.assertEqual(len(recs), 1)
        pid = recs[0]["pid"]
        table = hb.proc_table()
        group = [p for p, v in table.items() if v[1] == pid]
        self.assertGreaterEqual(len(group), 3)                     # sh and its two sleeps: one group of its own
        self.assertNotEqual(os.getpgrp(), pid)
        hb.stop_worker_processes("proj", set())
        t = hb.proc_table()
        self.assertFalse([p for p in group if p in t and t[p][2] != "Z"])

    def test_bg_without_a_command_or_project(self):
        with self.assertRaises(SystemExit):
            hb.cmd_bg(types.SimpleNamespace(name="proj", cmd=["--"]))
        with mock.patch.object(hb, "project_exists", return_value=False), self.assertRaises(SystemExit):
            hb.cmd_bg(types.SimpleNamespace(name="nope", cmd=["true"]))

    def listener(self, env=None, via_shell=False):
        cmd = ["sh", "-c", f'{sys.executable} -c "{SERVER}" & wait'] if via_shell else [sys.executable, "-c", SERVER]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, env={**os.environ, **(env or {})})
        self.kids.append(p)
        return p

    def port_of(self, p):
        return int(p.stdout.readline())

    def test_close_stops_a_listener_under_the_session_pane(self):
        pane = self.listener(via_shell=True)                       # stands for the pane's shell, with a server below it
        port = self.port_of(pane)
        n = hb.stop_worker_processes("proj", {pane.pid})
        self.assertGreaterEqual(n, 1)
        time.sleep(0.2)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=1)

    def test_close_stops_a_reparented_listener_by_the_workers_state_tag(self):
        env = {"HB_STATE": str(hb.worker_dir("proj"))}
        p = self.listener(env)
        port = self.port_of(p)
        hb.stop_worker_processes("proj", set())
        p.wait(timeout=5)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=1)

    def test_close_leaves_processes_that_are_not_the_workers_alone(self):
        other = self.listener()                                    # not under the pane, no tag
        self.port_of(other)
        quiet = subprocess.Popen(["sleep", "30"])                  # listens on nothing, no tag
        self.kids.append(quiet)
        hb.stop_worker_processes("proj", set())
        time.sleep(0.2)
        self.assertIsNone(other.poll())
        self.assertIsNone(quiet.poll())

    def test_close_stops_a_quiet_background_shell_of_the_worker(self):
        tagged = subprocess.Popen(["sleep", "30"], env={**os.environ, "HB_STATE": str(hb.worker_dir("proj"))})   # a background shell that listens on nothing
        pane = subprocess.Popen(["sh", "-c", "sleep 30 & wait"])    # and one below the session's pane
        self.kids += [tagged, pane]
        time.sleep(0.3)
        hb.stop_worker_processes("proj", {pane.pid})
        tagged.wait(timeout=5)

    def record_signals(self):
        got = []
        for name in ("kill", "killpg"):
            p = mock.patch.object(os, name, lambda pid, sig, got=got: got.append(pid))
            p.start()
            self.addCleanup(p.stop)
        return got

    def test_close_never_signals_kernel_threads_pid1_or_the_users_own_tree(self):
        got = self.record_signals()
        with mock.patch.object(hb.time, "sleep"):
            for roots in ({1}, {2}, {0}, {os.getppid()}):           # init, kthreadd, nothing, the caller's parent
                hb.stop_worker_processes("proj", roots)
        self.assertEqual([p for p in got if p < 300 or p in (os.getpid(), os.getppid())], [])

    def test_close_refuses_pids_not_the_users_even_if_they_listen_under_a_root(self):
        got = self.record_signals()
        with mock.patch.object(hb, "pid_uid", lambda p: 0), mock.patch.object(hb.time, "sleep"):
            pane = self.listener(via_shell=True)
            self.port_of(pane)
            hb.stop_worker_processes("proj", {pane.pid})
        self.assertEqual(got, [])

    def test_dry_run_prints_pid_comm_and_port_and_signals_nothing(self):
        got = self.record_signals()
        pane = self.listener(via_shell=True)
        port = self.port_of(pane)
        lines = []
        n = hb.stop_worker_processes("proj", {pane.pid}, lines.append, dry_run=True)
        self.assertEqual(got, [])
        self.assertTrue(any(f"(port {port})" in l and l.startswith("would stop ") for l in lines), lines)
        self.assertIsNone(pane.poll())

    def test_stopped_line_names_pid_comm_and_port(self):
        pane = self.listener(via_shell=True)
        port = self.port_of(pane)
        lines = []
        hb.stop_worker_processes("proj", {pane.pid}, lines.append)
        self.assertTrue(any(l.startswith("stopped ") and l.endswith(f"(port {port})") and "python" in l for l in lines), lines)

    def test_listener_ports_reads_the_ports_of_a_listening_process(self):
        pane = self.listener()
        port = self.port_of(pane)
        self.assertEqual(hb.listener_ports({pane.pid})[pane.pid], [port])


if __name__ == "__main__":
    unittest.main()
