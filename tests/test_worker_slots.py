"""More than one worker per project: `work NAME FILE --slot LABEL`, the NAME:LABEL forms, session/worktree/report names, the default slot unchanged.
tmux, Claude and the pane are replaced by recorders; the git repo is a real throwaway one. Runs in the lab: `hyperbeam hyperbeam test`."""
import io
import json
import os
import tempfile
import time
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from common import Repo, hb


class Names(unittest.TestCase):
    def test_split_and_check(self):
        self.assertEqual(hb.split_slot("jambeam"), ("jambeam", ""))
        self.assertEqual(hb.split_slot("jambeam:docs"), ("jambeam", "docs"))
        self.assertEqual(hb.check_label("fix-2"), "fix-2")
        for bad in ("", "Docs", "a b", "-x", "a/b", "a:b"):
            with self.assertRaises(SystemExit, msg=bad):
                hb.check_label(bad)

    def test_session_names_default_unchanged(self):
        self.assertEqual(hb.worker_sess("proj"), "claude-proj")
        self.assertEqual(hb.worker_sess("proj:docs"), "claude-proj-docs")

    def test_state_dir_report_dir_and_worktree(self):
        with mock.patch.object(hb, "DATA_DIR", Path(tempfile.mkdtemp()) / "data"):
            d, s = hb.worker_state_dir("proj"), hb.worker_state_dir("proj:docs")
            self.assertEqual((d.name, s.name), ("worker", "worker-docs"))
            self.assertEqual(d.parent, s.parent)
            self.assertEqual(hb.reports_dir("proj:docs"), hb.reports_dir("proj"))
        self.assertEqual(hb.slot_worktree("proj:docs"), hb.WORK_ROOT / "proj-docs")

    def test_report_files_are_told_apart_by_slot(self):
        with mock.patch.object(hb, "DATA_DIR", Path(tempfile.mkdtemp()) / "data"):
            r = hb.reports_dir("proj")
            r.mkdir(parents=True)
            (r / "2026-12-19-100000-fix.md").write_text("x")
            (r / "2026-12-19-110000-docs@docs.md").write_text("x")
            self.assertEqual(hb.newest_report("proj").name, "2026-12-19-100000-fix.md")
            self.assertEqual(hb.newest_report("proj:docs").name, "2026-12-19-110000-docs@docs.md")
            self.assertIsNone(hb.newest_report("proj:other"))


class Slots(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.tmp = Path(tempfile.mkdtemp())
        self.sessions, self.panes, self.sent = {"proj"}, [], []
        self.prompt = self.tmp / "p.md"
        self.prompt.write_text("# Do the thing\nmore\n")
        self.patches = [mock.patch.object(hb, k, v) for k, v in {
            "DATA_DIR": self.tmp / "data", "WORK_ROOT": self.tmp / "work", "known_path": lambda n: self.repo.r, "project_exists": lambda n: True,
            "session_exists": lambda s: s in self.sessions, "running_sessions": lambda: set(self.sessions), "start_check": lambda n, p: ([], []),
            "trust_folder": lambda p: None, "project_envargs": lambda name, man, path, extra: [f"{k}={v}" for k, v in extra.items()],
            "claude_found": lambda: True, "pane_command": lambda p: "claude", "send_line": lambda pane, line: self.sent.append(line),
            "new_pane": self.new_pane, "tmux": self.tmux, "stop_worker_processes": lambda *a, **k: 0, "stop_worker_lab_runs": lambda *a, **k: 0,
            "stop_worker_services": lambda *a, **k: None}.items()]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.stopped = []

    def new_pane(self, args):
        self.panes.append(args)
        self.sessions.add(args[args.index("-s") + 1])
        return "%9"

    def tmux(self, *a, check=True):
        if a[0] == "show-environment":
            return types.SimpleNamespace(stdout="HB_WORKER=1\n", returncode=0)
        if a[0] == "kill-session":
            self.sessions.discard(a[2][1:])
        return types.SimpleNamespace(stdout="", returncode=0)

    def work(self, name="proj", **kw):
        with redirect_stdout(io.StringIO()) as out:
            hb.cmd_work(types.SimpleNamespace(name=name, prompt_file=str(self.prompt), **kw))
        return out.getvalue()

    def test_default_slot_is_unchanged(self):
        self.work()
        args = self.panes[-1]
        self.assertEqual(args[args.index("-s") + 1], "claude-proj")
        self.assertEqual(args[args.index("-c") + 1], str(self.repo.r))
        self.assertFalse(any(a.startswith("HB_SLOT") for a in args))
        rec = json.loads((hb.project_dir("proj") / "worker" / "started.json").read_text())
        self.assertEqual((rec["path"], rec["slot"], rec["worktree"]), (str(self.repo.r), "", ""))
        self.assertFalse((hb.WORK_ROOT / "proj-docs").exists())

    def test_slot_gets_its_own_worktree_branch_session_and_state(self):
        self.work()
        out = self.work(slot="docs")
        wt = hb.WORK_ROOT / "proj-docs"
        args = self.panes[-1]
        self.assertEqual(args[args.index("-s") + 1], "claude-proj-docs")
        self.assertEqual(args[args.index("-c") + 1], str(wt))
        self.assertIn(f"HB_STATE={hb.project_dir('proj') / 'worker-docs'}", args)
        self.assertIn("HB_SLOT=docs", args)
        self.assertEqual(self.repo.git("-C", str(wt), "rev-parse", "--abbrev-ref", "HEAD"), "proj-docs")
        self.assertEqual(self.repo.git("-C", str(wt), "rev-parse", "HEAD"), self.repo.git("rev-parse", "origin/main"))
        rec = json.loads((hb.project_dir("proj") / "worker-docs" / "started.json").read_text())
        self.assertEqual((rec["path"], rec["slot"], rec["branch"]), (str(wt), "docs", "proj-docs"))
        self.assertTrue((hb.project_dir("proj") / "worker" / "started.json").exists())     # the default worker's state is untouched
        self.assertIn("claude-proj-docs", out)
        self.assertIn(hb.SHARED_LINE, hb.worker_prompt_text(self.prompt, [], hb.SHARED_LINE))

    def test_the_colon_form_is_the_same_as_slot(self):
        self.work("proj:docs")
        self.assertIn("claude-proj-docs", self.sessions)
        self.assertTrue((hb.WORK_ROOT / "proj-docs").is_dir())

    def test_second_slot_with_the_same_label_is_refused(self):
        self.work(slot="docs")
        n = len(self.panes)
        with self.assertRaises(SystemExit) as e:
            self.work(slot="docs")
        self.assertIn("already has a worker", str(e.exception))
        self.assertEqual(len(self.panes), n)

    def test_a_bad_label_and_a_conflicting_slot_are_refused(self):
        for kw in ({"slot": "Bad Label"}, {"name": "proj:a", "slot": "b"}):
            with self.assertRaises(SystemExit):
                self.work(**kw)
        self.assertEqual(self.panes, [])

    def test_branch_name_taken_gets_a_number(self):
        self.repo.git("branch", "proj-docs")
        self.work(slot="docs")
        self.assertEqual(self.repo.git("-C", str(hb.WORK_ROOT / "proj-docs"), "rev-parse", "--abbrev-ref", "HEAD"), "proj-docs-2")

    def test_running_slots_and_workers(self):
        self.assertEqual(hb.running_slots("proj"), [])
        self.work(slot="docs")
        self.work(slot="fix")
        self.assertEqual(hb.running_slots("proj"), ["docs", "fix"])
        self.assertEqual(hb.running_workers("proj"), ["proj:docs", "proj:fix"])
        self.work()
        self.assertEqual(hb.running_workers("proj"), ["proj", "proj:docs", "proj:fix"])
        self.assertTrue(hb.has_worker("proj", set(self.sessions)))

    def test_close_a_slot_ends_only_it_and_removes_its_clean_worktree(self):
        self.work()
        self.work(slot="docs")
        self.work(slot="fix")
        with redirect_stdout(io.StringIO()):
            hb.cmd_close(types.SimpleNamespace(name="proj:docs", force=True, dry_run=False))
        self.assertNotIn("claude-proj-docs", self.sessions)
        self.assertIn("claude-proj-fix", self.sessions)
        self.assertIn("claude-proj", self.sessions)
        self.assertFalse((hb.WORK_ROOT / "proj-docs").exists())
        self.assertTrue((hb.WORK_ROOT / "proj-fix").is_dir())                                # another running slot's worktree stays
        self.assertFalse((hb.project_dir("proj") / "worker-docs").exists())
        self.assertTrue((hb.project_dir("proj") / "worker-fix").is_dir())

    def test_close_a_slot_keeps_a_worktree_with_commits_on_no_remote(self):
        self.work(slot="docs")
        wt = hb.WORK_ROOT / "proj-docs"
        (wt / "x.txt").write_text("x")
        self.repo.git("-C", str(wt), "add", "x.txt")
        self.repo.git("-C", str(wt), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x")
        with redirect_stdout(io.StringIO()) as out:
            hb.cmd_close(types.SimpleNamespace(name="proj:docs", force=True, dry_run=False))
        self.assertTrue(wt.is_dir())
        self.assertIn("left in place", out.getvalue())

    def test_closing_the_default_worker_leaves_running_slots_worktrees(self):
        self.work()
        self.work(slot="docs")
        with redirect_stdout(io.StringIO()):
            hb.cmd_close(types.SimpleNamespace(name="proj", force=True, dry_run=False))
        self.assertTrue((hb.WORK_ROOT / "proj-docs").is_dir())
        self.assertIn("claude-proj-docs", self.sessions)

    def test_wait_and_send_take_the_slot(self):
        self.work(slot="docs")
        sd = hb.project_dir("proj") / "worker-docs"
        (sd / "claude").write_text("waiting finished responding\n")
        r = hb.reports_dir("proj")
        r.mkdir(parents=True)
        (r / "2026-12-19-100000-fix.md").write_text("default")        # the default worker's report must not answer the slot's wait
        rep = r / f"{time.strftime('%Y-%m-%d-%H%M%S')}-do-the-thing@docs.md"
        rep.write_text("slot")
        with mock.patch.object(hb, "pane_working", lambda s: False), mock.patch.object(hb, "background_count", lambda n: 0), redirect_stdout(io.StringIO()) as out:
            code = hb.cmd_wait(types.SimpleNamespace(names=["proj:docs"], timeout=5))
        self.assertEqual(code, 0)
        self.assertIn(str(rep), out.getvalue())
        self.assertEqual(hb.worker_state("proj:docs")[0], "finished")
        self.assertEqual(hb.worker_state("proj")[0], "none")

    def test_the_stop_hook_names_the_report_with_the_slot(self):
        self.work(slot="docs")
        sd = hb.project_dir("proj") / "worker-docs"
        env = {"HB_REPORTS": str(hb.reports_dir("proj")), "HB_STATE": str(sd), "HB_PROJECT": "proj", "HB_SLOT": "docs"}
        with mock.patch.dict(os.environ, env), mock.patch.object(hb.sys, "stdin", io.StringIO(json.dumps({"last_assistant_message": "done"}))):
            hb.cmd_worker_report(None)
        fs = list(hb.reports_dir("proj").glob("*.md"))
        self.assertEqual(len(fs), 1)
        self.assertTrue(fs[0].name.endswith("-do-the-thing@docs.md"), fs[0].name)
        self.assertIn("slot docs", fs[0].read_text())

    def test_update_warns_about_other_workers(self):
        self.work()
        self.work(slot="docs")
        said = []
        hb.warn_other_workers("proj", said.append, "update")
        self.assertIn("claude-proj, claude-proj-docs", said[0])
        said.clear()
        with mock.patch.dict(os.environ, {"HB_STATE": str(hb.project_dir("proj") / "worker")}):
            hb.warn_other_workers("proj", said.append, "update")
        self.assertNotIn("claude-proj,", said[0])                         # the caller's own worker is not "other"
        self.assertIn("claude-proj-docs", said[0])


if __name__ == "__main__":
    unittest.main()
