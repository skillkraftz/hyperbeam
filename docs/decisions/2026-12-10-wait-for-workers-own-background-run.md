---
id: 2026-12-10-wait-for-workers-own-background-run
status: implemented
topic: workers
prs: []
supersedes: [2026-12-10-finished-worker-ignores-background-shells]
---

# A finished worker with background shells is done only once its pane is idle for 3 minutes

## Decision
`worker_state` says "finished" when the Stop hook fired and either no background shell is listed in the footer, or the worker's background processes (below its pane roots, except the roots and Claude itself) are all listeners (a LISTEN socket) or have used no CPU for `BG_IDLE` (180 s; utime+stime+cutime+cstime from /proc, sampled at each poll, clock in `worker/bgstate.json`) and the pane has been quiet for `BG_PANE_BUSY` (60 s, an extra "working" signal only). Otherwise it stays "working". The idle detail stays "done (N background shell(s) still running)"; `close` still stops the shells.

## Why
Workers end a turn on purpose to wait for their own background test run; Claude Code wakes them when it ends. #129 made `wait` return early with "PR: none" (dashbeam, 12-10). A background test run writes to a file, so the pane looks idle for its whole length (minutes): the processes' CPU is the signal. A server left running has a listener or no CPU, so `wait` still ends.

## Rejected
A pane-hash idle rule alone (the first version of this PR): the pane stays unchanged during a quiet test run. Done as soon as the turn ends (#129): returns before the work is done. Waiting until shells are gone: never ends with a server left running.
