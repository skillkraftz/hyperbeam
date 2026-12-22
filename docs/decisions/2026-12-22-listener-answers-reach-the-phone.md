---
id: 2026-12-22-listener-answers-reach-the-phone
status: implemented
topic: manager
prs: []
---

# The manager's answer to a phone message is posted back by the Stop hook

## Decision
When a `[listener]` paste started the manager's turn, the Stop hook posts the turn's final message to where Andy wrote: Talk (`dashbeam say --to ID`) for an item without a ticket, a `manager:` comment for an item on a ticket. One post per place, not per item; nothing where the manager already answered during the turn; nothing for an empty message. The listener records each paste in a small file, and the hook posts only when the turn's prompt is that paste, so typing at the laptop, shifts, pace, workers and nested `claude -p` never post. The hook runs detached; a failure is a line in `listen.log`. Only the turn the paste started counts: when it starts a worker in the background, the later "worker done" turn posts nothing by itself.

## Why
68 of 137 general messages had no answer linked in Talk; some were answered only on the laptop screen. An instruction to the manager to always answer in Talk was already there and did not hold.

## Rejected
- A stronger instruction in the role: that is what failed.
- Posting every turn: Andy at the laptop would get his own conversation on the phone.
- One post per item: a paste of five items would send the same text five times.
