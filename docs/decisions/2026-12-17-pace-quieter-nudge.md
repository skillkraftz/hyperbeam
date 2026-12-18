---
id: 2026-12-17-pace-quieter-nudge
status: implemented
topic: usage
prs: []
---

# Quieter spare nudge

## Decision
The `[pace]` spare nudge repeats after 6 h (was 45 min), or sooner when the week's spare is 5+ points higher than at the last nudge, or the week's reset time changed. Backlog items in the text are cut to 70 characters.

## Why
Each nudge is a paste into the manager pane, and each paste costs a full turn that re-reads the whole conversation (token cost). The same ~600-token text every 45 min was mostly noise.

## Rejected
Dropping the nudge: spare weekly usage is worth using; it just needs to be rare.
