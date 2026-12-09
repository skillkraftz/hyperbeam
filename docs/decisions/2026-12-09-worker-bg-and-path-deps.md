---
id: 2026-12-09-worker-bg-and-path-deps
status: implemented
topic: workers
prs: []
---

# Workers start servers with `hyperbeam bg`; the lab stages uv path dependencies

## Decision
`hyperbeam bg NAME -- CMD...` starts a recorded background command in its own process group; `hyperbeam close NAME` stops those groups and any listening process the worker's session started (descendant of its panes, or tagged with the worker's `HB_STATE`). The lab (`lab run`, so `shots`) copies `path = "../dep"` entries of `[tool.uv.sources]` next to the project's lab copy.

## Why
The guard blocks `kill` for workers, so test servers (jambeam `--port fake`) outlived their worker. And jambeam's path dependencies did not resolve in the lab, so a worker took pictures by hand.

## Rejected
Letting workers kill: the guard exists because of the tmux-server incident. Killing the worker's own process group: it contains Claude. Mounting the siblings read-only: an rsync copy matches how the project copy is made.
