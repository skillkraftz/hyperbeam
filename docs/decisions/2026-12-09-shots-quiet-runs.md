---
id: 2026-12-09-shots-quiet-runs
status: implemented
topic: shots
prs: []
---

# shots: quiet runs

## Decision
`hyperbeam shots` matches dashbeam's tools/surfaces.py where that explains noise: service workers blocked, per-project waits in the manifest (`load_wait`, `step_wait`, `end_wait`), aborted requests ignored, links in running text and CSS-sized images not flagged. Pages that fail on purpose carry `expect_errors = true` in the manifest.

## Why
A clean dashbeam demo run reported 1318 findings, so real problems were lost. Console errors were only on the two deliberate pages; the bulk was tap-target and image checks on links in paragraphs and CSS-sized thumbnails.

## Rejected
A global filter on errors (hides real failures on every page).
