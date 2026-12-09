---
id: 2026-12-09-pace-by-the-week
status: implemented
topic: usage
prs: []
supersedes: [2026-12-09-pace-early-nudges]
---

# Pace by the week, not by the 5-hour window

## Decision
The weekly limit is the one that matters; a full 5-hour window is about 12-13% of the week (measured 12-09, about 8 windows a week). Weekly line = elapsed share of the week since the last reset (Thu 04:00) x 100. Under budget: used <= line + 3; over: used >= line + 10.
- `hyperbeam pace` nudges whenever the week is 5+ points under the line (in the last 48 h before the reset: any spare), at most every 45 min, at any hour, skipped while the 5-hour window is at 95%+. The text gives the weekly numbers, the spare in full windows, and what to pull. The "projected under 60% at the 5-hour reset" trigger is gone, and so is the straight-line "runs out" projection.
- The shift's usage stop (`shift_stop_usage`, now 95) fires when the 5-hour window is at 95%+ or the week is over the line by 10+; no longer at 85% of the window.
- manager/CLAUDE.md "Usage" follows the same rule.

## Why
Andy 12-09: the 5-hour percentage is not the limit and stopping at 85% of it wasted weekly budget.

## Rejected
Keeping the 5-hour projection as a second trigger; a separate setting for the weekly margins (constants in hb/pace.py).
