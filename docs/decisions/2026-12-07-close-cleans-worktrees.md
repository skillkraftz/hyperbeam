---
id: 2026-12-07-close-cleans-worktrees
status: implemented
topic: workers
prs: []
---

# `close` removes the worktrees the worker added

## Decision
`hyperbeam work` records the worktrees under ~/.cache/hyperbeam-work in `started.json`; `hyperbeam close NAME` removes the ones added since, with `--force`, when the branch is merged or gone from origin (or HEAD is detached) and no commit exists on no remote branch. Otherwise it keeps them and prints why. `status` lists worktrees there with no worker running. WORKER.md: extra worktrees only under that folder.

## Why
`-before` / `-pics` worktrees hold screenshots or a `.venv`, so the worker's plain `git worktree remove` refuses them and its guard blocks `--force`; they piled up.

## Rejected
Keeping the old rule (clean worktrees whose branch is merged or pushed): it never removes the untracked-file ones. A pushed, unmerged branch's worktree is now kept (open PR).
