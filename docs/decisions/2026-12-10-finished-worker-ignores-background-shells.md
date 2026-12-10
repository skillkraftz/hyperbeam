---
id: 2026-12-10-finished-worker-ignores-background-shells
status: superseded
collapsed_into: 2026-12-10-wait-for-workers-own-background-run
topic: workers
prs: []
---

# A worker whose turn ended is done, even with background shells

## Decision
`worker_state` says "finished" once the Stop hook fired and the pane is idle, whatever the footer says about background shells or monitors; the detail is "done (N background shell(s) still running)" and `wait` prints it beside the report. `close` no longer refuses on them and stops every process tied to the worker (below its panes, or tagged with its `HB_STATE`), not only the listening ones, under the same guards as before.

## Why
Workers left a test run or server in the background after writing their final message: `close` refused ("still working") and `wait` timed out (moneybeam, jambeam, 12-09). The 10-minute stray timer only softened that.

## Rejected
Keeping "working" while a shell runs with a longer timer: the report is ready, the manager waits for nothing.
