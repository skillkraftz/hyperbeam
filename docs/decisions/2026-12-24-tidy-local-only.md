---
id: 2026-12-24-tidy-local-only
status: implemented
topic: tidy
prs: [150]
---

# tidy: local only by default

## Decision
`hyperbeam tidy` deletes only local things (merged local branches, clean merged worktrees, empty dirs); merged remote branches need `--remote`, and never for a project with `hold = true` in its manifest (the AlgoViewz projects). Output is counts per project; skipped worktrees always say why and give `git -C PATH status`; `--verbose` lists every line.

## Why
The manager runs the safe part unattended at night and must never touch held projects' remotes.

## Rejected
A separate hold list in config.toml: the manifest already says per project how it is treated.
