---
id: 2026-12-25-stale-worktrees-tidy-old
status: implemented
topic: workers
prs: []
---

# Stale worktrees say why, `tidy --old` clears them, orphan worker state goes, tests run per file

## Decision
`status` gives each `stale worktree:` its reason (dirty, not pushed, no branch, not merged, merged clean) and its size on disk. `tidy --old DAYS` lists worktrees with no worker and no commit or file change for DAYS days, and with `--yes` removes only the clean ones with nothing only local; dirty or unpushed ones are listed with `git -C DIR status`. Loose files in `~/.cache/hyperbeam-work` are listed with their size and deleted only with `--yes --old` once older than DAYS. `status` removes `worker-LABEL` state folders whose session is gone and whose report exists, and lists those without a report. `tidy` fetches and plans projects in parallel (`--no-fetch` skips the fetch) and runs `git status` once per worktree. `tests/run.py` runs one process per test file with its own tmux socket (`--serial` for the old run). `reports` caches transcript stats per file by mtime and size.

## Why
The 12-25 audit: 13 stale worktrees, 58 GB, and nothing said why each stayed. `tidy` took 17 s, the suite 147 s, `reports` 4 s, each run many times a day by the manager. Several tests call `kill-server` on the lab's default tmux server, so files run side by side need a server each. `test_hand_off_approved` was flaky because the fake manager created `turn-N.txt` empty before writing it; it now writes through a rename.

## Rejected
Deleting dirty or unpushed worktrees under `--old`: the work may exist only there. Removing the default `worker/` state folder as an orphan: it is the project's own slot, reused by the next `work`.
