---
id: 2026-12-09-service-verbs
status: implemented
topic: sessions
prs: []
---

# Service control verbs and `status --json` for dashbeam

## Decision
- `hyperbeam start NAME`: the session exists and every manifest service runs. A missing session is started; in an existing one each service, in manifest order, gets its window made if missing, its command typed if the window is idle or has exited, then the ready wait. Idempotent; exit 0 when all answer, else non-zero and one line why. `open` (also `--detach`) on an existing session runs the same code.
- `stop NAME --services`: the `stop` commands, Ctrl-C, wait for the port, kill the service windows; the session and Claude stay. `restart NAME`: that, then `start`.
- `status --json`: one object per project (manifest or git folder in ~/projects): ports, share url, session, services up/down/exited, dot and problems, worker, git branch/dirty/cached PR count/repo URL. No network beyond `tailscale status`.
- `new --json`: progress text to stderr, one object on stdout.

## Why
`open` on a session made before the manifest had a `[[service]]` never created the service window (jambeam: 20 s timeout). dashbeam's Projects tab needs these as stable calls.

## Rejected
Starting services in `open_project` itself: the sidebar's Open would block on a slow service.
