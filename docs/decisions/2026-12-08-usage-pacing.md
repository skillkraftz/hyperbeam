---
id: 2026-12-08-usage-pacing
status: implemented
topic: usage
prs: []
---

# Usage pacing every 30 minutes

## Decision
`hyperbeam pace` (user timer `hyperbeam-pace.timer`, every 30 min, set up by `hyperbeam update`) reads rate-limits.json and pastes a `[pace]` line into the main manager pane when it is idle. Spare: last 90 min of the 5-hour window, projected use at the reset below 85%, week on budget; once per window. Week guard: used above elapsed share x 100 + 10, or the straight-line projection reaches 100% before the reset (projection only after ~8 h into the week); the same text goes to the manager pane and, in plain words, through `dashbeam say`, once per day. Over budget turns the spare message off. Data older than 2 h: nothing, logged once. A busy manager pane: not marked as sent, retried at the next run.

## Why
12-08: a 5-hour window was thrown away at 55% with 70 min left, and a night shift used up the whole weekly limit.

## Rejected
Pasting the week warning every 30 min (spam); retrying inside one run (the timer is the retry).
