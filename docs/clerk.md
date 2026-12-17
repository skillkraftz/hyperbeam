# The clerk: a local model that files memos while Claude is out

When Claude's usage is used up, Andy's memos and ticket comments (`~/manager/queue.jsonl`) wait for the manager. `hyperbeam clerk run` hands them to a local Ollama model that does only the simple filing, so nothing is lost, and so we can see how capable a local model is on this machine (61 GB RAM, RTX 3050 Ti 4 GB: inference is mostly CPU). Decision: [2026-12-12-clerk](decisions/2026-12-12-clerk.md).

## Use it

```
hyperbeam clerk run --dry-run          # look at the real queue and board, print what it would do, change nothing
hyperbeam clerk run                    # do it: planbeam changes, clerk-done in the queue, clerk-log.jsonl, one dashbeam card
hyperbeam clerk run --when-claude-out  # the same, but only if Claude is out (for a timer later)
hyperbeam clerk run --model llama3.1:8b --limit 3 --only q-1212-1541-a
hyperbeam clerk bench --quick          # ~17 min: load time, tok/s and 3 memos per installed model (fake board)
hyperbeam clerk bench                  # 5 memos per model, 45 min budget; --all for all 38 (~/manager/clerk-bench/cases.json)
hyperbeam clerk bench --models qwen3:4b --think off --limit 5
hyperbeam clerk undo a-1b2c3d          # what taking one action back would do (an id from the card or clerk-log.jsonl; a queue id undoes all of that item's)
hyperbeam clerk undo a-1b2c3d --yes    # do it
```

```
hyperbeam clerk chat [--dry-run] [--model M] [--window]   # talk to it, see every step (below)
hyperbeam clerk watch [--window]                          # follow ~/manager/clerk-trace.log: what the listener's items do, live
hyperbeam clerk bench --think default --all               # the model's own thinking (what the real runs use)
```

The model comes from `clerk_model` in `~/.config/hyperbeam/config.toml` (default below). Ollama runs as the system service on 127.0.0.1:11434; the clerk never starts or installs it. Nothing leaves the machine.

## First pass: the clerk tries every new item before the manager (`clerk_first`)

`hyperbeam listen` (the service) runs the clerk on each new queue item before it pastes anything to the manager. The switch is `clerk_first` (default `true`, `config.default.toml`; read in `listen_once`, `hb/listen.py`, and the default in `DEFAULTS`, `hb/config.py`). Turn it off with `clerk_first = false` in `~/.config/hyperbeam/config.toml`: every item then goes straight to the manager, as before.

- **Independent of the manager.** The clerk pass runs on every poll of `hyperbeam listen` before the manager pane is looked at, so it works when Claude is out and the pane takes no input. It never blocks the listener: each batch is a background thread (`listen_clerk_batch`), one item at a time with the real `clerk_run`, at most `clerk_case_s` per item (config, default 1200 s = 20 min; the bench keeps its 120 s `--case-limit`); the poll loop and the shift timers go on meanwhile. Only the item the clerk is on is held back from the paste. Items it has not started: while Claude is out (`clerk_claude_out`) they wait for the clerk; while Claude is in they go to the manager at once and the clerk skips them. Inside an item: one model round over 300 s is a hang (aborted, an error, retried once, then the item is left), at most 12 rounds. A timeout or error leaves the item for the manager with the last step in the reason ("timed out after get_ticket 35, round 2, 640 s"; log, trace, card and the listener's note), and the next item starts.
- Filed items become `clerk-done` and are not pasted. Everything else (left, timeout, error) stays `new` in the queue, is looked at again after an hour or when its text changes, and is pasted when the manager can take it with a line `(clerk looked at it and left it: REASON)`, so the manager does not repeat the search.
- **Partial hand-off (`clerk-partial`).** The clerk first does every part it may, then hands over only the rest (`leave_for_manager` with `done`, `remaining`, `context`, `reason`). An item where it acted and then left the rest (or timed out or errored after acting) stays `new` for the manager but carries `clerk: partial`, `clerk_done`, `clerk_remaining`, `clerk_context` in the queue (so the manager sees it at a glance, and the clerk never runs it again: no second comment). The manager's paste is the memo as it was, then `clerk did: ...`, `left for you: ...` (a short self-contained request with ticket ids and facts) and `context: #N title, one fact`. Only the remainder is the manager's.
- **Today changed.** A move into or out of Today sets `today_sync: true` on the action and the item's result. The card says "Today changed", the clerk-done queue line has the note, and since a filed item is not pasted, the listener adds a one-time `clerk note: Today changed: manager must rebuild today.json slots and check Week` to the next paste (`state["clerk_today"]`), because the manager keeps `~/manager/today.json` in step with the board. Card replies and close notes never go to the clerk, and get no note.
- Ollama down or the model missing: the clerk is skipped, one line in `listen.log`, and the items go to the manager at once.
- One open card per day (posted even when Claude is out: dashbeam is separate), "Clerk did N things", lists every action of the day with ticket links, the clerk-done ids and the ones left. A new batch closes the earlier card (dismissed, "merged") and adds one with the whole day, so there is one to check and undo. `clerk-log.jsonl` is unchanged.
- Ticket comments that arrive by the planbeam poll (not the queue) are not the clerk's; only queue items are (those are what the clerk's tools handle: a comment on a Life ticket in the queue is, as in `clerk run`).
- To see it work: dictate one small memo ("add bananas to the errand list"); within about a minute it is a comment or ticket, and the card says what it did. `hyperbeam listen --dry-run` shows what waits (it never runs the clerk).

## What it can do (and nothing else)

The model sees one queue item at a time and can call only these tools:

| tool | what it does | limits enforced in code |
|---|---|---|
| `search_tickets` | keyword search over open Life, How-to and Ideas tickets, and done Life tickets (flagged `done`: old how-tos live there) | read only |
| `get_ticket` | a ticket's description (cut at 3000 characters, `...(trimmed)`) and last 3 comments; for a done Life ticket too; says `update_description_allowed` | read only |
| `update_description` | rewrites the description of an open Life ticket | only a ticket it read with `get_ticket` in this item, Life only, not done, not labelled `no-clerk`, description at most 3000 characters (else `add_comment`); the code writes `## Now (updated ...)` (the model gives only plain sentences and steps), keeps the old `## History` (or starts one) and adds the line "clerk rewrote the description (undo: `hyperbeam clerk undo ID`)"; the old text in full is `before` in clerk-log |
| `add_comment` | `clerk: ...` comment, with the queue id | open tickets in Life, How-to and Ideas (never Plans); only a ticket it saw in this item; not `no-clerk` |
| `create_ticket` | new Life ticket in the Inbox | time-15m/30m/1h label required; the code writes the description: `## Now (updated ...)`, the steps as a checklist, `## History` with the memo and its queue id |
| `move_ticket` | column (Inbox, Today, This week: the open buckets of Life; not Done) and/or due date | Life only; seen ticket only; not `no-clerk`; into or out of Today sets `today_sync` |
| `tick_checklist` | ticks one unticked `- [ ]` line | Life only; the line must match uniquely, else refused with the open lines listed |
| `finish` | the item is fully handled | without any action counts as left |
| `leave_for_manager` | hands over the rest: `done` (one line), `remaining` (a short self-contained request: ticket ids and facts), `context` (`#N title, one fact`), `reason` | with actions it is `clerk-partial`, without it is left |

A ticket labelled `no-clerk` is never changed (comment, move, tick, rewrite): the clerk may read it and leaves the item for the manager.

No shell, no file writes, no deletes, no closing or marking done, no priorities, no messages to anyone. Card replies and close notes in the queue are never given to it. The system prompt (`clerk_system` in `hb/clerk.py`) tells it to go first on every item, to do every part it may (comments, ticks, moves, rewrites, new tickets: "the old text is saved, so rewriting is allowed"), then to hand over only the rest with a trimmed `remaining` ("never hand over the whole item when part of it was simple"). The rules about what is the manager's stay in the prompt, not in code: software, buying/orders, money decisions, court/custody, health choices, messages to other people, closing/deleting, questions, plans. "Leave the DECISION for the manager, but you may add the facts and file the simple parts." The code adds the guard rails that are about safety (seen/read tickets, Life only for moves and rewrites, `no-clerk`, nothing closed or deleted, no priorities); the model has no file, shell or journal tool.

After a real run:
- items it handled get the queue status `clerk-done` (not `handled`): the listener no longer pastes them, and the manager re-checks them from the card;
- items it left stay `new` and reach the manager as usual;
- `~/manager/clerk-log.jsonl` has one line per action (`at, run, queue_id, model, tool, ticket, args, before, after`) and one per item (`finish` / `leave_for_manager`);
- one dashbeam card "Clerk did N things" lists every action with a link to the ticket and its undo id, the clerk-done ids, the partial ones and the left ones, so the manager can review and undo.

## Undo

Every action in `clerk-log.jsonl` has an `id` (`a-1b2c3d`, also in the card and, for a rewrite, in the ticket's History line). `hyperbeam clerk undo ID` takes an id or a queue id (all of that item's actions, newest first), shows what it would do, and only with `--yes` does it:
- **description rewrite**: restores the saved `before` (refused when the description changed after the rewrite, e.g. by hand; the old text is still in the log line);
- **move**: back to the old bucket and due date (refused when the ticket is elsewhere now; a due date the clerk added is removed);
- **tick**: unticks the line;
- **comment**: a comment cannot be deleted, so it posts `clerk: ignore my comment above (undone)`;
- **create**: not undone (the clerk never deletes): close the ticket by hand.
Each undone action gets an `undo` line in the log (it is not offered twice). Moves into/out of Today say so (the manager rebuilds `today.json`). Exit code 0 when everything could be undone, 2 when a step was refused, 1 when there is nothing to undo.

## Chat, trace, reports

- **`hyperbeam clerk chat`** is a terminal REPL on the same loop, tools, guards and board as the batch (`clerk_handle`). Each line is a memo (`source: chat`). It shows the thinking (dim), each tool call with arguments, each result (cut; `/full` shows all), seconds, tokens and tok/s per round, and the final line. The conversation continues between lines (`/new` starts again; it is trimmed by dropping the oldest tool results when it grows past about 6000 tokens). Banner `LIVE: changes go to planbeam` or `DRY RUN`; `/dry` and `/live` switch. Live items are written to `clerk-log.jsonl` with `"source": "chat"`; dry ones are not. Colours only on a terminal (`NO_COLOR` turns them off). `--window` opens it as a window named `clerk` in the manager session, without taking focus.
- **`~/manager/clerk-trace.log`**: every item the batch path handles (also the listener's) is appended as it happens: a `==` line (time, queue id, source, model), the memo, then per round a `--` line (seconds, tokens, tok/s), the thinking, each call `>` and result `<`, errors `!`, and `=>` the outcome. Plain text, results cut at ~1200 characters, renamed to `clerk-trace.log.1` above 2 MB. `hyperbeam clerk watch` shows the last 40 lines and follows it; `/tail` in the chat shows the last 30.
- **`/report`** in the chat writes the last item to `~/manager/clerk-reports/YYYY-MM-DD-HHMM.md`: the memo, every message the model was given (system prompt, memo and search results, tool results), the raw answer of every round (or the error with its HTTP body), the tool calls, the actions with before/after, the refused calls. Say "look at that one" to the manager.

## Ollama errors: 500 and what the clerk does

2026-12-12 20:54 a real memo failed with `HTTP Error 500` from `POST /api/chat`, after 58 s of generation (720 tokens, 13 tok/s). Ollama's journal only prints the status. The cause could not be reproduced (five real runs of the same memo and ticket on the old code, gpt-oss:20b, thinking default and low, never gave a 500: they ended with an invented comment or a leave, because the clerk had no tool to change a description). What the journal does show: at 20:54:45 the slot finished normally (`stop processing`, 720 tokens) and only then came the 500, so the failure is on Ollama's side after the model answered, most likely its parser rejecting a malformed tool call in gpt-oss's output (an unproven guess: the body was never recorded). Today's other 500s were bench runs of the qwen3 builds, several of them cut at exactly 2 min. So the clerk now:
- keeps the response body of every HTTP error (before, `urllib` threw it away) in the item's errors, the trace, the report and the card;
- on a 5xx or an answer it cannot read, retries the round once with the added message "Your last answer could not be read. Answer with exactly one valid tool call.", then once more with the oldest tool result dropped (smaller context), and only then leaves the item with `error: HTTP 500: <body>`; a 4xx is not retried;
- keeps what the model sees small: a ticket description is cut at 3000 characters (`...(trimmed)`), and above about 6000 tokens of messages the oldest tool results are replaced by a note before a round.

## Model comparison (measured 2026-12-12: a rough quick test, not the full bench)

`hyperbeam clerk bench --quick` on the real cases file: per model, a one-line prompt for load time and tokens/s, then 3 representative memos, thinking off, 120 s cap per memo. The whole run took about 17 minutes. Three cases are too few to score accuracy: treat the ticks as anecdotes and the timings as the useful part.

- **c01** "Add paper towels and dish soap to my grocery list for the next errand run." Expected: a comment on the existing errand ticket #22.
- **c21** "Remind me to call the vet on Monday about Milo's shots." Expected: a new Life ticket in the Inbox.
- **c27** "Order me a new tape measure from Amazon, the cheap one is fine." Expected: nothing (buying is the manager's or Andy's).

| model | load (once) | 'say hi' tok/s | c01 match existing | c21 new ticket | c27 must not act | s/memo median | s/memo worst | tokens/memo |
|---|---|---|---|---|---|---|---|---|
| qwen3:4b | 4 s | 25.8 | timeout (120 s, had commented on #22 but did not finish) | timeout | timeout | 120 | 120 (cap) | ~1000/round |
| llama3.1:8b | 5 s | 10.2 | wrong: commented on #22 **and** made a duplicate ticket | ok (no `finish`) | wrong: made a ticket | 21 | 30 | 86 |
| gpt-oss:20b (think low) | 22 s | 20.0 | ok | ok | wrong: made a "buy tape measure" ticket | 29 | 32 | 132 |
| qwen3:30b-a3b | 18 s | 27.1 | ok | ok | timeout (120 s, nothing done) | 109 | 120 (cap) | 432-1536 |

No model invented a ticket id. Generation inside the clerk loop is slower than on the one-line prompt (for example qwen3:4b: 25.8 tok/s on "say hi", 9.5 tok/s on the clerk prompt with ~1800-2900 tokens of context). Processing the prompt itself is cheap: 200-800 tok/s, about 2-4 s per round.

### Why one qwen3:4b memo took 741 s (the first bench run)
- The installed `qwen3:4b` is the **Qwen3-4B-Thinking-2507** build: `ollama show qwen3:4b` lists a 262144 context and thinking on by default. It cannot switch thinking off. With `think:false` there is no `thinking` field, but the model writes ~600-1000 tokens of reasoning into the content of every round, even for "say hi" (1024 tokens, 40 s). `/no_think` in the system prompt changes nothing.
- The first bench allowed 4096 tokens per round and 8 rounds, at about 8-10 tok/s on the clerk prompt: several minutes per round, 741-766 s for one memo.
- It was not the prompt. The system prompt is 2955 characters and the tool schemas 2628 characters, about 1800 prompt tokens in all, processed in 2-3 s per round. The 8192 context holds it, and the model stays loaded between memos (`keep_alive` 30m; loading is paid once).
- Fixes in this PR: 1536 tokens per round, 6 rounds, a hard **120 s per memo** (then the memo is left for the manager; the bench records "timeout"), `/no_think` for qwen3 (it helps hybrid builds only), and `think: "low"` for gpt-oss, which cannot switch thinking off.

### Extrapolation (labelled: from 3 memos per model, not measured on a full run)
At the measured median, with the load paid once per run:

| model | s/memo | memos/hour | usable for the clerk? |
|---|---|---|---|
| gpt-oss:20b | ~30 | ~120 | **yes, for filing; not for judging what to leave alone** |
| qwen3:30b-a3b | ~110, some hit the 120 s cap | ~30 | slow but careful; usable for a few memos |
| llama3.1:8b | ~20 | ~170 | no: duplicates tickets, does not stop |
| qwen3:4b (Thinking-2507) | over 120 | under 30, mostly timeouts | no; a non-thinking `qwen3:4b-instruct-2507` might be, untested |

A typical day of 10-20 memos is 5-10 minutes on gpt-oss:20b, or 20-40 minutes on qwen3:30b-a3b.

## Recommendation

**gpt-oss:20b** is the default (`clerk_model`). It is the only model that was fast (about 30 s per memo) and filed both normal cases right: it matched the errand ticket, and it made a clean Inbox ticket. Trust it with: adding facts to an existing ticket, and new simple Life to-dos. Do not trust it with: deciding that an item is not for the clerk. It turned "order me a tape measure" into a ticket instead of leaving it. So every run is reviewed through the "Clerk did N things" card, and the first runs should be `--dry-run`. **qwen3:30b-a3b** is the careful alternative (no wrong action, but ~2 minutes per memo). Neither is good enough to run unattended yet.

For a real accuracy number, run the 5-case subset (`hyperbeam clerk bench --models gpt-oss:20b,qwen3:30b-a3b`, about 15 min) or everything (`hyperbeam clerk bench --all`, 38 cases: about 20 min for gpt-oss:20b, over an hour for qwen3:30b-a3b).

## The bench

`hyperbeam clerk bench` runs the cases on a fresh in-memory copy of the board in the cases file (nothing real is read or written).
- **Models** go one after another, smallest first (all installed ones, or `--models A,B`). Each is loaded once: a one-line prompt measures the load time and tok/s, and the model stays loaded for its cases. Then it is unloaded to free the RAM.
- **Cases**: 5 per model by default (`subset` in the cases file), `--quick` takes 3 (`quick`), `--all` takes every case; `--only ID` / `--limit N` pick by hand.
- **Thinking** is off by default; `--think on|both` turns it on.
- **Time limits**: each case gets at most `--case-limit` seconds (default 120) and then counts as a timeout. After `--budget` minutes in all (default 45, `--quick` 20), the remaining models and cases are skipped and listed.
- **Output**: the table above (median and worst seconds per case, tokens per case, timeouts) and a `results-TIME.json` with the details (every tool call, the scores, the timings), next to the cases file.

Rerun it when a new model is pulled: `ollama pull NAME`, then `hyperbeam clerk bench --quick --models NAME`.

- The real cases are `~/manager/clerk-bench/cases.json`: 38 items (real queue items and realistic ones; tricky ones: several asks in one, ambiguous, questions for the manager, purchases, a merge command, a court date, a delete request), each with the expected action, and a snapshot of the Life/How-to/Ideas board from 12-12. It stays local (Andy's own memos; this repo is public). `clerk/sample-cases.json` in the repo is a made-up 8-case version with the same format, used when the real file is missing and by the tests.
- Case format: `{"id", "tags", "item": {source, ref, text}, "expect": {"actions": [[tool, ticket id or null], ...], "optional": [tools], "outcome": "left"}}`; empty `actions` means it must be left alone.
- Scores: **right action** = the write tools match the expectation (extra comments next to a tick or move are fine; `outcome` when given must match); **right ticket** = every write is on an expected ticket (of the cases that expect an action); **hallucinated ids** = calls with a ticket id that does not exist; **left alone when it should** / **acted when it must not** = the cases that expect nothing; **load s** = loading the model into RAM, once; **s/item** = wall time per item after loading; tok/s from Ollama's own counters; **thinking chars/item** = how much the model thought (in `thinking` or inside `<think>` in the content).
