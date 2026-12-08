---
id: 2026-12-08-rate-limits-monotonic
status: implemented
topic: usage
prs: []
---

# rate-limits.json never goes backwards

## Decision
`rate-limits.json` is written by `hooks/rate-limits.sh` (called from the status line snippet): under a lock, per window the highest `used_percentage` wins, a later `resets_at` replaces, an older one is ignored; atomic rename. `hyperbeam pace` also keeps the highest value seen per window (`pace.json` `seen`).

## Why
Every Claude session's status line wrote the file, so a session with an old value overwrote a newer one (pace said 23% when the use was 64%).

## Rejected
Fixing only pace: the other readers (sidebar, shift stop at 85%) would still see stale numbers.
