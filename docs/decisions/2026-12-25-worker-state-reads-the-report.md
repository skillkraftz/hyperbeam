---
id: 2026-12-25-worker-state-reads-the-report
status: implemented
topic: workers
prs: [151]
---

# A worker's state follows its report, not a stale hook field

## Decision
`worker_state` takes a Stop as the answer to a `send` when the report is newer than `sent` and `prompted`; a `waiting` Notification state is `working` unless a question stands on the screen. State files (`started.json`, `stuck.json`, `bgstate.json`) are written through a temp file and a rename and read twice. `REPORT_GRACE` is 90 s, `close` looks again for the report before refusing, `send` clears `stuck.json` and `bgstate.json`. A manifest key `units` lists systemd user units that `update` and `restart` restart. `hyperbeam recall` is `hyperbeam tool recall`.

## Why
The 12-25 audit: a finished worker looked busy for 90 minutes, a long command after a permission prompt read as stuck, a half-written `started.json` was read as "no worker", and `stenographr update` left its phone service on old code.

## Rejected
Ignoring "esc to interrupt" once a report exists: Claude can wake itself after a Stop, and then it is working.
