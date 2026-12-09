---
id: 2026-12-09-wait-close-shift-fixes
status: implemented
topic: workers
prs: []
---

# wait, close, shift stop and scan fixes (audit 12-09)

## Decision
- `wait`: a Stop hook "finished" is `working` while the pane shows "esc to interrupt". The 10-minute background-shell limit applies only when the footer has read the same for 10 minutes (kept in the `wait` process); a footer that still lists a shell counts as running until then.
- `close`: a worktree under ~/.cache/hyperbeam-work with uncommitted changes (untracked files count, ignored ones do not) is refused and listed; a clean one with no commit on no remote is removed, merged or not. Worktrees outside that folder are listed as "left in place" by `close` and `status`.
- `scan` skips linked worktrees (a `.git` file pointing into `.git/worktrees`), so one inside a project is not a project.
- `shift stop` records `stop_pasted` (null until the paste lands) and logs the outcome in listen.log; listen retries a null one every poll, once the stop command's own wait is over.

## Why
Audit found `wait` returning while Claude worked, strays holding `wait` for hours or ending it early, `close` deleting dirty worktrees, and a stop message silently lost.

## Rejected
Keeping the "unmerged and on the remote" rule: the rev-list check already proves nothing is lost.
