---
id: 2026-12-09-audit-smaller-items
status: implemented
topic: workers
prs: []
---

# The audit's smaller items (12-09)

## Decision
- `close NAME` refuses while the worker is working or finished without a report (`--force` overrides); dead, blocked and ended workers close as before.
- `send` re-reads `started.json` just before writing `sent`, so `reported`/`prompted` from the hooks survive.
- `shift_running` ignores a record whose `until` passed more than an hour ago (a stop timer that never fired no longer blocks the next start).
- `pace`: `dashbeam say` with a non-zero exit counts as failed; the week message to Andy is retried at the next run (`week_said`), the paste is not repeated.
- `listen`: `--once` takes the service's lock (refuses while it runs; `--dry-run` needs none). One log line per wait when the pane is busy or missing.

## Why
Each could lose a record, kill a working worker, block a shift or leave Andy uninformed.

## Rejected
- Spare nudges that skip shifts: the nudge at any hour, night shift included, was chosen on purpose (pace-early).
- Pruning `comments` in listen.json: an id dropped while the ticket still has the comment would be delivered again.
- Batching planbeam requests (one per task, 8 s timeout): works, slow only when planbeam is; not worth a new API path.
- Hook timeout of 20 s: `wait` reports "finished, no report" (exit 2), so it is not silent.
