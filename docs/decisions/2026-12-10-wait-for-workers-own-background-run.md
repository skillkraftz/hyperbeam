---
id: 2026-12-10-wait-for-workers-own-background-run
status: implemented
topic: workers
prs: []
supersedes: [2026-12-10-finished-worker-ignores-background-shells]
---

# A finished worker with background shells is done only once its pane is idle for 3 minutes

## Decision
`worker_state` says "finished" when the Stop hook fired and either no background shell is listed in the footer, or the pane (shells listed) has not changed for `BG_IDLE` (180 s; clock in `worker/bgidle.json`). Otherwise it stays "working" ("waiting on N background shell(s)"). The idle detail stays "done (N background shell(s) still running)"; `close` still stops the shells.

## Why
Workers end a turn on purpose to wait for their own background test run; Claude Code wakes them when it ends. #129 made `wait` return early with "PR: none" (dashbeam, 12-10). A server left running prints nothing, so the idle rule still lets `wait` end.

## Rejected
Done as soon as the turn ends (#129): returns before the work is done. Waiting until shells are gone: never ends with a server left running.
