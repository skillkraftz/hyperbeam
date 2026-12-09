---
id: 2026-12-09-update-untracked-aside
status: implemented
topic: update
prs: []
---

# update: untracked files aside

## Decision
When `NAME update` (and Merge's local pull) fails only because untracked files would be overwritten by the incoming commits, hyperbeam moves those files to `<project data>/aside/YYYYMMDD-HHMMSS/<path>`, says which, and retries the pull once. Any other failure stops with the old message.

## Why
`uv run` leaves an untracked `uv.lock`; when a PR then commits one, every update stuck on "would be overwritten by merge", and the manager cannot touch ~/projects.

## Rejected
Deleting the files (data loss); `git clean` or `git pull` with force (touches more than the blocking files).
