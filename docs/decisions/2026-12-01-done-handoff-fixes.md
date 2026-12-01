---
id: 2026-12-01-done-handoff-fixes
status: implemented
topic: work-loop
prs: []
---

# Done's hand-off: a Claude is there when the pane says so, never paste over typing, approved means walk away

## Decision
- Whether the manager has a Claude is decided from its pane (foreground command `claude`, or a `claude` process under the pane's pid). The hooks' state file only says working, prompt or idle; a missing or unknown state with a live Claude is idle. The manager's state file is `project_dir(MENU, MANAGER_DIR)/claude` (`claude_file`), the folder its hooks' `HB_STATE` points at.
- Text typed with `send_line` goes only into a pane whose foreground command is a shell (`send_shell_line`).
- Nothing is pasted into the manager while its input box has text (read with `capture-pane -p -e`; Claude's dim prompt suggestion is not typing). Done says "waiting for you to finish typing in the manager (send or clear it)" and polls every 2 s up to the usual limit, then falls back.
- After an approved paste the sidebar says "you can walk away" and Done stops waiting; only "not approved" waits for the wrap-up.
- The fresh start through an idle Claude types `/exit` into an empty input box, waits for the shell, then starts the fresh Claude. Busy, a prompt, text in the box, or no exit: the marker stays and the sidebar says why.

## Why
The first real Done typed `claude --model opus ...` into the live manager: its hooks write the state file in the `~/manager` data folder (`manager-8af979`), Done read the `~/projects/manager` one (`manager-80c097`), found no file and took the manager for gone. It also pasted over the user's half-typed message and sat waiting after the user said yes.

## Rejected
- Treating `finished` as a state to fix: it already parsed as waiting; the folder was wrong.
- `respawn-pane -k` to end an idle Claude: it kills the conversation without a clean exit.
