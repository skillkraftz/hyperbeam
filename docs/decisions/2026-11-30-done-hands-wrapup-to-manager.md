---
id: 2026-11-30-done-hands-wrapup-to-manager
status: implemented
topic: work-loop
prs: []
---

# Done hands the wrap-up to the manager; the manager restarts fresh with a handoff

## Decision
Done writes its findings (wrap-up check, not onboarded, open PRs, an open worker, stray worktrees, usage) to `~/.local/share/hyperbeam/done/<time>.md` and pastes a message into the manager's Claude (or starts it fresh with the message). The manager resolves what is its own, queues or offers workers, writes `~/manager/handoff.md` and an answer file; one dialog with a 90 s countdown (no answer = No) approves the offered workers; then clean sessions stop. A completed Done leaves a marker, and the next manager start or open is a fresh conversation with a prompt to read `now.md` and `handoff.md`. A busy manager, no answer or an error: Done says so, keeps the findings file, stops only clean sessions, still closes the window.

**This is the one exception to "hyperbeam never sends Claude a prompt by itself" (2026-11-15-no-automatic-prompts, #61): the user asked for it.** hyperbeam types into the manager only after the user pressed Done, and never into a Claude that is working or at a permission prompt. Workers still start only after the user's yes (the dialog).

## Why
moneybeam and daybeam served ports through systemd but their manifests held only `path`: never onboarded, and nothing said so. Done only checked git, and the manager reopened with `--continue` into one ever-longer conversation.

## Rejected
Done asking the user a question per finding (the manager resolves it, the user answers once); starting workers without the dialog; `--continue` after Done (long conversations cost usage and lose the thread; the handoff file carries it).
