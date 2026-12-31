---
id: 2026-12-30-mycue-shots-new-screens
status: implemented
topic: shots
prs: [165]
---

# mycue shots: the new screens, and WebGL pictures

## Decision
`projects/mycue.toml`'s `[shots]` covers the screens added since the first pages: Places, a place (the Kitchen's plan, a cabinet with a sweep's photos, notes and proposed items), the sweep (picker and a done sweep), match locations, a for-sale thing's Listing panel, the wall view, the 3D kitchen (plain, Tours list, mid-tour), Recipes with a chip selected, the FAQ page (one chip, two chips), a long ticket with a table, the Settings cutover card, the Talk composer with a draft (2 photos, a recording, text), Today's routine streak and the body graph. A page finds its place, thing, ticket or tour by name through mycue's API and then sets `location.hash`, because the demo's ids change.
`tools/shots/shots` gets the `waitfor:SEL` action (element visible, at most 20 s, else `action-failed`) and starts Chromium with software WebGL (`--use-angle=swiftshader --enable-unsafe-swiftshader --ignore-gpu-blocklist`, as mycue's own 3D test does), so the 3D pages are really drawn, not faked. `tests/test_mycue_manifest.py` checks the manifest parses, actions are known, the 3D pages wait for the canvas and every route is in mycue's router.

## Why
Nobody could regression-check these screens; several PRs listed their pages as text only. The lab has no GPU, so WebGL needs the software renderer.

## Rejected
- Fixed ids in the paths (`#place/43`): the demo's ids moved already between the places PR and now.
- Skipping the 3D pages: software WebGL works in the lab (about 2 s to draw the kitchen).
