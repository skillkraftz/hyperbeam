---
id: 2026-12-30-share-port-not-already-served
status: implemented
topic: new
prs: [158]
---

# A new project's share_port is one nothing already serves

## Decision
`hyperbeam new` takes the next share_port from 8444 up that no manifest has, that `tailscale serve status` does not list as an https port, and that nothing listens on (`ss -ltn`). A missing or failing `tailscale` or `ss` counts as nothing used. `hyperbeam start` and `restart` print one warning line to stderr (`hyperbeam start: NAME: warning: share_port 8444 is served by `tailscale serve` for http://127.0.0.1:4533, not this project's port 3105: ...`) when the manifest's share_port is served for another backend; they still succeed.

## Why
`hyperbeam new mycue` got 8444, which Navidrome already had through `tailscale serve` (in no manifest), so the phone opened Navidrome's login.

## Rejected
Failing start on the mismatch: the project itself runs fine, only the phone link is wrong.
