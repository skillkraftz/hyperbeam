---
id: 2026-12-09-pace-early-nudges
status: implemented
topic: usage
prs: []
supersedes: []
---

# Pace nudges early, every 15 minutes

## Decision
`hyperbeam-pace.timer` runs every 15 min. The spare nudge goes out whenever the projected 5-hour use at the reset is below 60% (still also in the last 90 min below 85%) and the week is on budget, not only near the end. It names what to pull: night.md open items, then read-only audits of projects with no audit report in 3+ days (listed). Repeat rule: not within 45 min of the last one unless usage rose 10+ points or the window went under 60 min left since. No nudges in the `shift_night` window (the only quiet hours the config defines); the pane must be idle (existing check), else the next run retries.

## Why
12-09: lots of usage left, little time, and the manager was told only in the last 80 min.

## Rejected
A new quiet-hours setting (shift_night already says when Andy sleeps); one nudge per window (too late to matter).
