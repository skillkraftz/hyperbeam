---
id: 2026-12-24-lab-browsers-current
status: implemented
topic: lab
prs: [148]
---

# The lab keeps Playwright's Chromium current by itself

## Decision
Every `lab run` first runs `tools/labbrowsers` on the project's copy: it installs the Chromium build each Playwright there wants into the shared cache, or, if that fails, symlinks the newest installed build and prints one warning line.

## Why
Projects' Playwright updated (build 1260) while the lab cache stayed at 1248/1255; every picture job failed first and workers each re-invented a symlink workaround.

## Rejected
Pinning the lab to one Playwright (projects choose their own); re-running lab/setup.sh (the user's, and not needed: hblab can install into its own cache).
