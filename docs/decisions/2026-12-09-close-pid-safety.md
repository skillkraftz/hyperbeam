---
id: 2026-12-09-close-pid-safety
status: implemented
topic: workers
prs: []
---

# `close` checks every pid before it signals

## Decision
`hyperbeam close` stops a process only if it is the user's, has pid >= 300, is not hyperbeam (or an ancestor), the manager's session, or a dashbeam/daybeam/hyperbeam service, and is still tied to the worker (below a pane root, or HB_STATE in /proc/PID/environ), checked again right before each signal. It prints `stopped PID NAME (port N)`. `close --dry-run` prints `would stop ...` and touches nothing.

## Why
A 12-09 close printed kernel-thread pids (10, 22, 25...). Nothing broke, but a wrong pid could have hit a user process.

## Rejected
Parsing `ss -ltnp`: the code reads /proc, so there is no text to mis-parse.
