---
id: 2026-12-02-manager-profile
status: implemented
topic: manager
prs: []
---

# The manager reads and keeps the user's profile (~/manager/profile/)

## Decision
- `manager/CLAUDE.md`: every conversation starts with `now.md` and a skim of `profile/andy.md` (deeper profile notes when the topic touches them), then the project note.
- `profile/` is the user's namespace; the rest of `~/manager` is the manager's. On a conflict with a profile note the manager quotes it and asks which is right, then fixes the note in the same turn; new facts go into the matching note; changed decisions get a dated line in `profile/decisions.md`; questions in dependency order. `income-2027/` (git-ignored) is never pushed or sent.
- The fresh-start prompt after Done also says to skim `profile/andy.md`.

## Why
The rule lived only in Claude's auto-memory. The role file is what the manager reads at every start (and it changes with `hyperbeam update`).

## Rejected
- Copying profile files from the template: the user's `~/manager` is theirs; hyperbeam only creates missing template files.
