---
id: 2026-12-25-shots-parallel-partial
status: implemented
topic: shots
prs: [152]
---

# shots: parallel browser processes, and a stopped run keeps what it took

## Decision
`tools/shots/shots` splits the work in tasks (8 pages of one size) taken by 8 forked processes (`--jobs`), each with its own Chromium; each finished page is appended to a file of its own. Waits are "settle" waits (fonts loaded, animations done, DOM quiet 400 ms, at most the manifest's wait). `--only PAGE,..` takes named pages. `hyperbeam shots` passes `--deadline` (timeout minus 10%): at the deadline, on SIGTERM or a crash the tool makes sheets and `checks.md` from what is done, writes `missing.txt`, exits 1, and `hyperbeam shots` keeps the folder (only a run with no picture is removed).

## Why
dashbeam (140 pages x 3 sizes) timed out at 600 s and lost every picture; the manager reviews UI PRs by pictures. dashbeam now takes about 2 minutes instead of 21.

## Rejected
Cutting the 5 s network-idle wait: dashbeam polls, so it never idles, and the wait is also what lets its status data arrive. A thread pool on one Playwright: the sync API is not thread-safe.
