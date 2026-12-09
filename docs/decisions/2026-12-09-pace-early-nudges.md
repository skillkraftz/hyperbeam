---
id: 2026-12-09-pace-early-nudges
status: superseded
collapsed_into: 2026-12-09-pace-by-the-week
topic: usage
prs: []
supersedes: []
---

# Pace nudges early, every 15 minutes

## Decision
`hyperbeam-pace.timer` runs every 15 min. The spare nudge goes out whenever the projected 5-hour use at the reset is below 60% (still also in the last 90 min below 85%) and the week is on budget, not only near the end. It names what to pull: night.md open items, then read-only audits of projects with no audit report in 3+ days (listed). Repeat rule: not within 45 min of the last one unless usage rose 10+ points or the window went under 60 min left since. Nudges go out at any hour, the night shift included (nights are when spare usage is best used; the 45-min repeat rule still applies); the pane must be idle (existing check), else the next run retries.

## Why
12-09: lots of usage left, little time, and the manager was told only in the last 80 min.

## Rejected
Quiet hours, either a new setting or the shift_night window (Andy: nights are when the manager should use spare usage most); one nudge per window (too late to matter).
