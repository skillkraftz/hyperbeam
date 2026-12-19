---
id: 2026-12-12-clerk-chat
status: implemented
topic: manager
prs: [134]
supersedes: []
---

Removed 2026-12-19 together with the clerk (see 2026-12-12-clerk): code deleted (see git history before this PR)

# The clerk can be watched and talked to; Ollama errors are retried; it can rewrite a clerk-made description

## Decision
- `hyperbeam clerk chat` (REPL, same loop as the batch: `clerk_handle`) and `hyperbeam clerk watch` (tail of `~/manager/clerk-trace.log`, which the batch path fills live for every item, rotated at 2 MB). `/report` writes one item's full trace to `~/manager/clerk-reports/`. `--window` opens either in a tmux window of the manager session. Chat items are logged to clerk-log.jsonl with `source: chat` (dry ones are not).
- HTTP errors from Ollama keep their body; a 5xx or unreadable answer is retried once with a "answer with one valid tool call" message, once with a smaller context, then the item is left with the body in the reason. Ticket descriptions are cut at 3000 characters.
- Search and `get_ticket` also see done Life tickets (flagged done, never changed). New tool `update_description`: Life, not done, seen in this item, and only when the description is empty or its History names `clerk (local model`; the code writes the `## Now (updated ...)` block, keeps `## History` and adds a line; before/after go to the log.
- `clerk bench` keeps a "last run" table in `~/manager/clerk-bench/CAPABILITIES.md` (between bench markers); `--think default` benches with the model's own thinking.

## Why
Andy needs to see what the local model does, talk to it, report odd behaviour to the manager, and know what it can handle. The 500 had no recorded cause (the body was thrown away); old how-to lists live in done tickets, which the clerk could not see.

## Rejected
File or shell tools for the clerk (a later choice for Andy; CAPABILITIES.md lists the candidates and their risk). Letting it rewrite any ticket's description (a person's own text is never replaced: add_comment instead).
