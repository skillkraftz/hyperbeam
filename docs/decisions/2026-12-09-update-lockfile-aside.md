---
id: 2026-12-09-update-lockfile-aside
status: implemented
topic: update
prs: []
---

# `NAME update` sets dirty lockfiles aside

## Decision
When the only dirty tracked files are lockfiles (uv.lock, package-lock.json, pnpm-lock.yaml, Cargo.lock), update copies them to `<project data>/aside/<file>.<time>`, restores them with `git checkout`, says so in one line, and pulls. Any other dirty file still refuses. After the pull, if the project's install/update leaves uv.lock dirty, update says "uv.lock is stale on main: needs a lock PR".

## Why
`uv sync` (run by update/start) rewrites uv.lock when main's lock is stale; the next update then refused on "1 uncommitted change (uv.lock)" (moneybeam, twice).

## Rejected
Silently discarding the lockfile (nothing is ever deleted); auto-committing the lock (a lock PR is the user's call).
