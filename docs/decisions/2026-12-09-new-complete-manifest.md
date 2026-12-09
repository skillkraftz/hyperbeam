---
id: 2026-12-09-new-complete-manifest
status: implemented
topic: new
prs: []
---

# `hyperbeam new` writes a complete manifest; jambeam's manifest

## Decision
- `hyperbeam new --web|--py-web` writes port (free, from 3100), a `[[service]]` and `[commands]`; `--cli` writes `[commands]`. `--py-web` is the new Python-with-a-page kind (`NAME run --http-port N`, `/version`).
- `--github private|public` creates skillkraftz/NAME with `gh` and pushes main; without it only the command is printed.
- `projects/jambeam.toml`: port 3150, service `uv run jambeam run --http-port $HB_PORT`, commands, shots. Shared with the phone the way the other projects are: `tailscale serve --https=8450` to 127.0.0.1:3150 (what `jambeam ui --tailscale` runs), so jambeam needs no change; dashbeam's `LINKS` table needs `"jambeam": TAILNET + ":8450"`.

## Why
- dashbeam's Projects lists manifests that have a `port`; jambeam's was `path` only (from the old `new --cli`), so it was missing and Open started nothing.

## Rejected
- Binding jambeam to 0.0.0.0 (its page only answers localhost and *.ts.net Host names anyway).
