---
id: 2026-12-19-worker-slots
status: implemented
topic: workers
prs: []
supersedes: []
---

# More than one worker per project: `work NAME FILE --slot LABEL`

## Decision
A project can have further workers beside the default `claude-NAME`: `hyperbeam work NAME FILE --slot LABEL` (also `NAME:LABEL`) starts session `claude-NAME-LABEL` in its own git worktree `~/.cache/hyperbeam-work/NAME-LABEL` (new branch from origin/main), with state in `<project data>/worker-LABEL/` and reports named `<time>-<slug>@LABEL.md`. `wait`, `send`, `close`, `bg` take `NAME:LABEL`; `close` of a slot ends only it, never stops services, removes only its own clean worktree. The same label twice is refused. Without `--slot` nothing changes. The manager decides whether two jobs collide; hyperbeam does not detect it.

## Why
Andy: the one-worker-per-project rule was only a suggestion; two jobs that do not collide may run together. A long queue (jambeam) kept a small independent job waiting for hours.

## Rejected
Two workers in one checkout (they would edit the same files and the services run from it). Detecting collisions between tasks automatically (the manager knows the tasks). A numeric slot id (a label says what the slot is for).
