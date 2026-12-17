---
id: 2026-12-13-clerk-first-loosened
status: implemented
topic: manager
prs: []
supersedes: []
---

# The clerk goes first on most items: looser code rules, an undo trail, a partial hand-off

## Decision
The bench (qwen4-32k, 41/44 right, 2 wrong acts) showed the model is good enough; what limited it was the code's guard rails ("the problem isn't ability, it's rules"; example: "put my balances into ticket 13's description" was refused because the clerk had not made ticket 13). So, in `hb/clerk.py`:
- `update_description` works on any open Life ticket the model read with `get_ticket` in the item (not done, not `no-clerk`, description up to 3000 characters). The code keeps the `## Now` block shape and `## History` and adds the line "clerk rewrote the description (undo: `hyperbeam clerk undo ID`)"; the old text is saved in full as `before` in `clerk-log.jsonl`.
- Every log line has an `id`. `hyperbeam clerk undo ID [--yes]` (a log id or a queue id) shows, then does: restore the description, move a ticket back (bucket and due), untick a line, post "clerk: ignore my comment above (undone)" for a comment (comments are not deleted); a created ticket is not deleted (close it by hand). Changes made since are never overwritten.
- `add_comment` works on open tickets in Life, How-to and Ideas (not Plans). A ticket labelled `no-clerk` is read only for every write tool.
- `move_ticket` takes the open buckets of Life (Inbox, Today, This week; Done is closing and stays out). A move into or out of Today sets `today_sync: true` (action, result, card, queue note, and a one-time note in the listener's next paste: "Today changed: manager must rebuild today.json slots and check Week"), because the manager keeps `~/manager/today.json` in step with the board.
- `leave_for_manager` takes `done`, `remaining` (a short self-contained request with ticket ids and facts), `context`, `reason`. An item where the clerk acted and then left the rest (or stopped after acting) is `clerk-partial`: still `new` for the manager, with `clerk`, `clerk_done`, `clerk_remaining`, `clerk_context` in the queue; the clerk never runs it again; the paste is the memo, `clerk did`, `left for you`, `context`. A fully handled item stays `clerk-done`.
- The prompt says: do every part you may first, hand over only the rest, never the whole item when part was simple; leave the decision for software, buying/orders, money decisions, court/custody, health choices, messages to other people, closing/deleting, but add the facts and file the simple parts. No file, shell or journal tool.

## Why
The manager's tokens are the scarce thing (Claude Pro, 5-hour limits). The clerk is local and free, so it should take every part of a memo or ticket comment it can, with a trail that makes any action reversible, and pass on only a trimmed remainder.

## Rejected
More guard rails in code for what the prompt already says (software, money, court): the prompt keeps those. Deleting comments or created tickets on undo (the clerk has no delete, and nothing else would be safe to automate). Changing the configured `clerk_model` (a separate decision). Refusing partial hand-offs when the clerk's `remaining` is empty (the manager still sees the memo and `clerk did`).
