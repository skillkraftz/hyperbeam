---
id: 2026-12-22-one-conversation-less-noise
status: implemented
topic: manager
prs: []
---

# Talk is the only inbox; pace nudges only for approved work

## Decision
- **Pace:** the "spare" nudge is sent only when work Andy approved is open: an item on the night list, or an open backlog line tagged `[go]`. It names those items and nothing else (no other backlog lines, no audit suggestions). The "slow down" warning, usage log and weekly note are unchanged.
- **The manager talks to Andy in Talk only** (`dashbeam say`, `--ask` for what he must answer). Cards are retired in the role and in the shift prompts.
- **Day plans** are `today.json` and the Today column; no day tickets. The week's ticket stays.

## Why
The audit of 2026-12-22: 95 of 146 cards were news or reports in a second inbox; the day plan was kept in four places; 25 nudges since 12-17, and the recent ones only got "nothing to start". Each nudge costs a turn that re-reads the whole conversation.

## Rejected
- Dropping the nudge: spare usage is worth using when there is approved work.
- Letting the manager pull unapproved backlog items or audits when usage is spare: it may not start them without a yes, so the nudge could only produce a "nothing to start".
