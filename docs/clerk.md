# The clerk: a local model that files memos while Claude is out

When Claude's usage is used up, Andy's memos and ticket comments (`~/manager/queue.jsonl`) wait for the manager. `hyperbeam clerk run` hands them to a local Ollama model that does only the simple filing, so nothing is lost, and so we can see how capable a local model is on this machine (61 GB RAM, RTX 3050 Ti 4 GB: inference is mostly CPU). Decision: [2026-12-12-clerk](decisions/2026-12-12-clerk.md).

## Use it

```
hyperbeam clerk run --dry-run          # look at the real queue and board, print what it would do, change nothing
hyperbeam clerk run                    # do it: planbeam changes, clerk-done in the queue, clerk-log.jsonl, one dashbeam card
hyperbeam clerk run --when-claude-out  # the same, but only if Claude is out (for a timer later)
hyperbeam clerk run --model llama3.1:8b --limit 3 --only q-1212-1541-a
hyperbeam clerk bench                  # score every installed model on ~/manager/clerk-bench/cases.json (fake board)
hyperbeam clerk bench --models qwen3:4b --think off --limit 5
```

The model comes from `clerk_model` in `~/.config/hyperbeam/config.toml` (default below). Ollama runs as the system service on 127.0.0.1:11434; the clerk never starts or installs it. Nothing leaves the machine.

## What it can do (and nothing else)

The model sees one queue item at a time and can call only these tools:

| tool | what it does | limits enforced in code |
|---|---|---|
| `search_tickets` | keyword search over open Life, How-to and Ideas tickets | read only |
| `get_ticket` | a ticket's description and last 3 comments | read only |
| `add_comment` | `clerk: ...` comment, with the queue id | Life only; only a ticket it saw in this item |
| `create_ticket` | new Life ticket in the Inbox | time-15m/30m/1h label required; the code writes the description: `## Now (updated ...)`, the steps as a checklist, `## History` with the memo and its queue id |
| `move_ticket` | column (Inbox, Today, This week) and/or due date | Life only; seen ticket only |
| `tick_checklist` | ticks one unticked `- [ ]` line | the line must match uniquely, else refused with the open lines listed |
| `finish` / `leave_for_manager` | ends the item | finish without any action counts as left |

No shell, no file writes, no deletes, no closing or marking done, no priorities, no messages to anyone. Card replies and close notes in the queue are never given to it. The system prompt (`clerk_system` in `hb/clerk.py`) tells it to search before creating, to use an existing ticket for the same goal, and to leave anything about software, money, buying, court/custody, health choices, questions, plans, closing or commands for the manager, and to file only the simple part of a mixed item and leave the rest.

After a real run:
- items it handled get the queue status `clerk-done` (not `handled`): the listener no longer pastes them, and the manager re-checks them from the card;
- items it left stay `new` and reach the manager as usual;
- `~/manager/clerk-log.jsonl` has one line per action (`at, run, queue_id, model, tool, ticket, args, before, after`) and one per item (`finish` / `leave_for_manager`);
- one dashbeam card "Clerk did N things" lists every action with a link to the ticket, the clerk-done ids and the left ones, so the manager can review and undo.

## Model comparison

RESULTS

## Recommendation

RECOMMENDATION

## The bench

`hyperbeam clerk bench [--cases FILE] [--models A,B] [--think off|on|both] [--limit N] [--only ID]` runs every case on a fresh in-memory copy of the board in the cases file (nothing real is read or written), once per model and, for models that can think, with thinking off and on. It prints the table above and writes the details (every tool call, the scores, the timings) to `results-TIME.json` next to the cases file. Rerun it when a new model is pulled: `ollama pull NAME`, then `hyperbeam clerk bench --models NAME`.

- The real cases are `~/manager/clerk-bench/cases.json`: 38 items (real queue items and realistic ones; tricky ones: several asks in one, ambiguous, questions for the manager, purchases, a merge command, a court date, a delete request), each with the expected action, and a snapshot of the Life/How-to/Ideas board from 12-12. It stays local (Andy's own memos; this repo is public). `clerk/sample-cases.json` in the repo is a made-up 8-case version with the same format, used when the real file is missing and by the tests.
- Case format: `{"id", "tags", "item": {source, ref, text}, "expect": {"actions": [[tool, ticket id or null], ...], "optional": [tools], "outcome": "left"}}`; empty `actions` means it must be left alone.
- Scores: **right action** = the write tools match the expectation (extra comments next to a tick or move are fine; `outcome` when given must match); **right ticket** = every write is on an expected ticket (of the cases that expect an action); **hallucinated ids** = calls with a ticket id that does not exist; **left alone when it should** / **acted when it must not** = the cases that expect nothing; **load s** = loading the model into RAM, once; **s/item** = wall time per item after loading; tok/s from Ollama's own counters; **thinking chars/item** = how much the model thought (in `thinking` or inside `<think>` in the content).
