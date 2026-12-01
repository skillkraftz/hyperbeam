---
id: 2026-12-01-done-fresh-now
status: implemented
topic: work-loop
prs: []
---

# Done restarts the manager fresh right away when nothing was approved

## Decision
- A completed Done with nothing approved (no offer, not approved, timed out) restarts the manager fresh at once (`done_finish`), before the sidebar window closes: it waits up to 30 s for an idle Claude with an empty input box, then uses `manager_fresh_if_pending` with all its guards. If a guard says no, the marker stays and the sidebar says why.
- Approved work: the manager carries on, the marker waits for the next open ("the manager restarts fresh when you next open it after its work"). Fallback paths: no marker, no restart.

## Why
After PR #80 the fresh start waited for the next open; the user pressed Done inside the manager, stayed there, and got the same old conversation.

## Rejected
- Doing the restart in the `_close-sidebar` helper: the restart runs in the menu process before the helper is started, so nothing depends on the window surviving.
