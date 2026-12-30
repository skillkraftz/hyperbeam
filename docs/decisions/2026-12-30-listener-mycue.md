---
id: 2026-12-30-listener-mycue
status: implemented
topic: manager
prs: []
---

# The listener, shifts and pace work with mycue behind one setting

## Decision
`manager_chat` in `~/.config/hyperbeam/config.toml`: `"dashbeam"` (the default: everything as before, the messages byte-identical) or `"mycue"`. With `"mycue"`, `hyperbeam listen` reads mycue's inbox (`GET http://127.0.0.1:3105/api/inbox?new=1`: voice, memos, tray Send, ticket and journal comments, photos) instead of `~/manager/queue.jsonl` and memos.md, and does not read planbeam comments (mycue ticket comments arrive in the inbox). Between two polls it looks at the inbox every 3 s. The paste names `mycue queue done ID --note TEXT` and `mycue say --to ID`; the manager's final message goes back through `POST /api/say` (`{"text", "to"}`, what `mycue say --to ID -` does), to the newest item the manager did not answer during the turn (manager messages with `reply_to` in `GET /api/talk`). A ticket comment is an ordinary item: the answer shows on the ticket too. The afternoon shift's stop prompt says `mycue say --ask`; pace's message to Andy goes through `/api/say`. listen.json keeps a cursor per source (`queue` for dashbeam, `mycue` for mycue) and the source last read (`chat`); on the first look after a switch, the new source's items that are not newer than the last delivery are marked seen, not sent (mycue's bridge copies Andy's messages into dashbeam's queue, so they were most likely delivered through the other side). A flip is one config line plus `hyperbeam listen --install` (restarts the service).

## Why
Andy replaces dashbeam and planbeam with mycue; without a switch the cutover would cut the manager off from the phone. A switch lets him flip and flip back at once.

## Rejected
- A `[manager]` table in config.toml: the Settings screen appends new keys at the end of the user's file, so they would land inside the table.
- Calling the `mycue` command for the reply: it is not on PATH (it runs as `uv run mycue` in its folder); the API is the same thing and is always there while mycue runs.
- Replaying or dropping everything on a switch: the bridge would paste each message twice, or new ones would be lost.
