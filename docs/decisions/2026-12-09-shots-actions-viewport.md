---
id: 2026-12-09-shots-actions-viewport
status: implemented
topic: shots
prs: []
---

# shots: page actions and viewport pictures

## Decision
`hyperbeam shots` runs the manifest's page actions the way dashbeam's tools/surfaces.py does (`click`, `wait`, `js`, `scroll`, `mock:file|voice|voicedown`, `fakemic`, `offline`, `upload`), in the order listed, and takes viewport-sized pictures (phone 390x844, 360x800, desktop 1280x800); `--full` keeps full-page. An unknown action stops the run before the browser starts, naming the page.

## Why
Pages that need a recording state or an opened ticket came out wrong, and the dashbeam README worker had to fall back to surfaces.py (dashbeam #93).

## Rejected
Making the mocks configurable in the manifest: the canned answers are dashbeam's, kept in the tool next to the same ones in surfaces.py; simplest thing that works.
