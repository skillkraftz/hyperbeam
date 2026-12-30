---
id: 2026-12-30-night-tickets-mycue
status: implemented
topic: manager
prs: []
---

# Night tickets come from mycue with manager_chat = "mycue"

## Decision
With `manager_chat = "mycue"`, `night_tickets` reads `GET /api/tasks?label=night` (open tickets of the `listen_projects`, same `{id, title, project}` shape) instead of planbeam; the shift start message and `night status` use it, name `mycue task show ID` instead of a planbeam link, and say "mycue not read" on an error. With "dashbeam" nothing changes (a test proves planbeam is the only source). `manager-state.json` is written as before: mycue has no reader of it (checked: only dashbeam's `mstate.py`), so its fields are documented in docs/REFERENCE.md for a future mycue Talk indicator.

## Why
Cutover: dashbeam and planbeam go off, the night routine must not depend on them.

## Rejected
- Creating the `night` label in mycue: labels there are free text on a ticket.
- Changing the file's shape or adding an endpoint for mycue: nothing reads it yet.
