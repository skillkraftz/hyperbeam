---
id: 2026-12-12-clerk-first
status: implemented
topic: manager
prs: []
supersedes: []
---

Removed 2026-12-19 together with the clerk (see 2026-12-12-clerk): code deleted (see git history before this PR)

# The clerk tries first on new queue items (`clerk_first`)

## Decision
`hyperbeam listen` runs the clerk (`clerk_run`, the real run, one item at a time, `clerk_case_s` cap, default 1200 s; one round over 300 s is a hang, 12 rounds at most; unstarted items go to the manager at once while Claude is in) on each new queue item before pasting to the manager. Filed items become `clerk-done` and are not pasted; the others are pasted with "(clerk looked at it and left it: REASON)". Ollama down or model missing: skipped with one log line. One open "Clerk did N things" card per day (a new batch closes the earlier one and adds one with the whole day). Config `clerk_first`, default true; `false` sends everything to the manager as before. Card replies and close notes are never the clerk's.

## Why
Andy wants real examples of what the local model does before his weekly Claude tokens run out, and fewer simple memos reaching Opus.

## Rejected
- Only while Claude is out: gives too few examples.
- A new card per batch: noise; dashbeam has no card update, so close and re-add.
