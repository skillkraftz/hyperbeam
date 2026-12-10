---
id: 2026-12-10-lab-runs-clean-up-after-themselves
status: implemented
topic: lab
prs: []
---

# Lab runs clean up after themselves, and a full /tmp is reported

## Decision
`hyperbeam close NAME` also stops the lab runs of NAME and `NAME--branch` (`--dry-run` lists them). A run older than 6 h not started with `--keep` is stopped by the next `lab run` or `lab status` and logged. Every run gets its own `TMPDIR` under `/srv/hblab/tmp/<id>`, removed when the run ends, is stopped or is found dead. `hyperbeam pace` and the shift messages warn when `/tmp` has under 10% of inodes or space free, with the top owners.

## Why
On 12-10 seven lab runs left by workers (demo servers for screenshots, alive 37-107 h) and their temp dirs used all of /tmp's inodes: every command and worker failed.

## Rejected
- Killing every run after its `--timeout` regardless of children: the timeout already covers the main command; the leftovers are the children, found by age.
- Cleaning /tmp by pattern: a per-run TMPDIR is exact and puts the files on the lab disk, not in /tmp.
