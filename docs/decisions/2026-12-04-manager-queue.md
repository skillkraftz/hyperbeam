---
id: 2026-12-04-manager-queue
status: implemented
topic: manager
prs: []
---

# One manager works the phone queue; cards replace asks.md

## Decision
`hyperbeam listen` reads dashbeam's `~/manager/queue.jsonl` (latest status per id `new`; memos.md only until the file exists) plus Vikunja comments (skipping `manager:`, `Andy (dashbeam):`, `Andy (voice):`) and pastes into the main manager pane (`listen_target = "manager"`; `"second"`, `listen_pane` and `@hb_listen` remain), only when idle with an empty box. The manager answers with dashbeam cards, marks items `queue done`, triages, and cleans up cards every round. `hyperbeam work NAME FILE --model M` picks the worker's model.

## Why
Andy wants one manager for everything; phone messages wait until it is free.

## Rejected
A second manager pane by default: two conversations to keep in step.
