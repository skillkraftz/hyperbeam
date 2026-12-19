---
id: 2026-12-19-worker-compact
status: implemented
topic: workers
prs: []
supersedes: []
---

# Workers are compacted automatically: `worker_compact`

## Decision
`hyperbeam listen` (every poll) pastes `/compact Keep: ... Drop: ...` into a worker's pane when its conversation (found by the session id its first prompt recorded) re-reads at least `worker_compact` tokens per request (default 100000, 0 = off) and the pane is idle with an empty input and no background shells. Again only after the size was seen below the limit, 10 minutes apart, at most 6 times per conversation. The manager is not touched.

## Why
Worker conversations of 150-330k tokens were most of the re-read cost; Claude Code compacts by itself only very late.

## Rejected
A new daemon; matching panes by working folder (the user's own session shares the folder).
