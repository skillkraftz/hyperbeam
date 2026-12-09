---
id: 2026-12-09-idle-stop-archived
status: implemented
topic: services
prs: []
---

# Stop what nobody uses; archived projects

## Decision
- Every service hyperbeam starts is recorded in `<state>/services.json` (who: `andy` via open/start/dashbeam, `worker` when `hyperbeam work` started the session, `unknown` for one already running when first seen; since; last connection).
- `hyperbeam close NAME` stops the services recorded as `worker`; Andy's stay up.
- Idle stop: a service with a port and no connection (an ESTABLISHED or TIME-WAIT socket on it) for 60 minutes is stopped, unless the manifest has `keep_running = true` (planbeam, dashbeam, daybeam). Checked every 30 s in the listen loop and on every `pace` run; each stop is a line in `<reports>/services.log`.
- `archived = true` in a manifest (`hyperbeam archive|unarchive NAME`): no services start, not in pace's audit suggestions, `status --json` has `"archived": true`. journal-system is archived.
- `hyperbeam status` shows, per running service, who started it and how long it has been idle.

## Why
Services nobody opened (plantlab `dev`, journal-system `previews`) kept running and loaded the laptop.

## Rejected
A new timer just for this: the listen loop already polls every 30 s, which is fine enough to see a TIME-WAIT socket (pace's 15 minutes is not). Stopping services without a port: no way to tell if they are used.
