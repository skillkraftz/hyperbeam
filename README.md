# hyperbeam

A personal "senior engineer" for many AI-assisted prototype projects on one Linux laptop (Ubuntu, GNOME/Wayland, kitty, tmux, Claude Code).

![The loop: sidebar, work, wait, report, close](docs/img/loop.gif)

*A recording of the loop with two throwaway projects and a fake Claude (`tools/demo/`, made in the lab).*

## The problem
Prototypes built with AI pile up: a dozen projects, each with its own long Claude conversation. Long conversations drown in their own context, re-read it on every
turn and eat the usage limit (12 hyperbeam sessions re-read about 874M cached tokens). Docs stop matching the code, decisions live in old chats, and a test run
can break something live.

## How hyperbeam solves it
- **A manager to plan with.** The first row of the sidebar is a Claude on Opus. You talk with it about what to work on, across all projects. It is read-only on the projects.
- **A fresh worker per task.** After you say yes, the manager sends the piece of work to the project's own Claude as a worker (`hyperbeam work`), waits (`hyperbeam wait`: until the worker's report is written; a worker whose turn has ended is done when no background shells remain, or when what is left is a server or has used no CPU for 3 minutes (`close` stops them), and it stops with the pane's tail if the worker asks a question, sits at a permission prompt or died),
  reads the short report and closes the worker (`hyperbeam close`, which stops only the worker's own servers (the user's pids >= 300, checked against /proc before each signal; prints `stopped PID NAME (port N)`; `--dry-run` lists them without stopping anything), also stops the project's lab runs (`NAME` and `NAME--branch`) and removes the worktrees the worker added under `~/.cache/hyperbeam-work/` (even with a `.venv`) when nothing is uncommitted (untracked screenshots count) and no commit exists only there, and lists the others, worktrees outside that folder too as "left in place"; `hyperbeam status` lists worktrees left with no worker running; `hyperbeam tidy` lists and deletes merged branches, `--yes` to delete). The context never grows: each task starts clean. hyperbeam never starts Claude work by itself.
- **A short report** per task: the task, Claude's final message, branch, commits, PR, and a link to the full transcript for when you need the long form. `hyperbeam reports` lists them with what each cost (tokens, calls, active minutes, lab seconds); `hyperbeam copy-last` copies Claude's last message.
- **A session per project:** one tmux session with Claude Code, a shell, the services (started in order, on a fixed port) and logs. The sidebar shows status dots (running,
  Claude working or waiting, PR open) and `»` on a project with a worker. The phone attaches to the same sessions over SSH (Tailscale).
- **The lab.** All agent testing runs as a separate user (`hyperbeam lab run --why TEXT -- COMMAND`; the reason is logged, options go before the command), so tests and test servers can't touch your live sessions. Each checkout and each git worktree has its own copy there.
- **Search over everything said and done:** `hyperbeam tool recall search QUERY` looks through Claude Code transcripts, claude.ai exports, dictation notes and the manager's notes (see below).
- **The same verbs everywhere:** `install`, `update`, `test`, `version`, `help`, `restart`, for every project, plus **Merge** (merges a project's open PRs oldest first, then updates it). An update never stops on an untracked file the pull brings (e.g. `uv.lock`): it is moved to the project data `aside/` folder and the pull retried. If the only dirty files are lockfiles (`uv.lock`, `package-lock.json`, `pnpm-lock.yaml`, `Cargo.lock`, e.g. rewritten by `uv sync`), they are copied to `aside/` and restored before the pull; if `uv sync` dirties `uv.lock` again after it, update says "uv.lock is stale on main: needs a lock PR".
- **One set of rules** (RULES.md) every project follows, and memory in the repo (CLAUDE.md, `docs/decisions/`).

## The project loop
For a project you want in shape, the manager runs one worker task at a time, reading each report and PR (and sending feedback with `send`) before the next:
align + audit (one PR plus the audit in the report) → fixes for the biggest problems, one PR each → re-audit (read-only) → refactor and cleanup → README with pictures.
**The usage rule:** before each task the manager reads the 5-hour limit (`hyperbeam usage`): under 50% it builds and fixes; from 50% only refactor, docs and README.

![The sidebar](docs/img/sidebar.png)
![Two workers running](docs/img/workers.png)

## Install
```
git clone https://github.com/skillkraftz/hyperbeam ~/projects/hyperbeam
cd ~/projects/hyperbeam && bash install.sh
sudo bash lab/setup.sh     # once, for the lab
```
`install.sh` puts the app in `~/.local/lib/hyperbeam` (kept current by `hyperbeam update` and Merge) and links `hyperbeam`, `kk` and a tmux conf to it. You work on
hyperbeam itself in `~/projects/hyperbeam`, on branches, like any project.

## The commands that matter
| | |
|---|---|
| `hyperbeam` (Ctrl+Alt+H) | the sidebar: click a row, double-click to open its session |
| `hyperbeam bg NAME -- CMD...` | a worker's way to start a server: `close` stops it (and servers its session left listening) |
| `hyperbeam work NAME FILE` / `wait NAME` / `send NAME FILE` / `close NAME` | the manager's loop: start a worker, wait for its report, send it review feedback, end it |
| `hyperbeam status` / `reports [NAME]` | which sessions and workers exist and what they are doing / the reports with their cost |
| `hyperbeam tidy [NAME] [--yes]` | list (and with `--yes` delete) merged branches and worktrees |
| `hyperbeam copy-last [NAME]` | copy Claude's last message to the clipboard |
| `hyperbeam NAME update` (also `install`, `test`, `version`, `help`, `restart`) | the same verbs for every project |
| `kk` (`hyperbeam info`) | a project's URLs: services, ports, Tailscale, open PRs |
| `hyperbeam lab run --why TEXT -- COMMAND` | run anything test-like in the lab |
| `hyperbeam tool recall search QUERY` | search old conversations, notes and dictation |
| `hyperbeam night add TEXT` | put an item on the manager's night list |
| `hyperbeam new NAME --cli`, `--web` (Node) or `--py-web` (Python with a page); `--github private\|public` | a new project that already has the verbs; the web kinds also get a port, a service and the commands in the manifest, so dashbeam lists them; `--github` creates skillkraftz/NAME and pushes main (no flag: the command is printed) |
| `hyperbeam usage`, `hyperbeam list`, `hyperbeam phone` | limits, the project list, the phone link |

![A worker's report](docs/img/report.png)

## Pictures of web projects (`hyperbeam shots`)
`hyperbeam shots moneybeam` opens the pages listed in `projects/moneybeam.toml` (`[shots]`) in headless Chromium, in the lab, at two phone sizes (390x844 and 360x800; `phone_widths` in the manifest or `--widths 390` changes it) and desktop size, and saves viewport-sized pictures (`--full`: the whole page; desktop is 1280x800) (`list-phone-390.png`, `list-phone-360.png`, `list-desktop.png`), contact sheets (`sheet-phone-390.png`, `sheet-phone-360.png`, `sheet-desktop.png`) and a list of layout problems (`checks.md`: sideways scroll, text on text, tap targets under 40 px, tiny text) in `~/.local/share/hyperbeam/shots/moneybeam/<date>/` (never in git: they show your real data). The pages' `actions` run in the order listed (`click:SEL`, `wait:MS`, `js:CODE`, `scroll:PX`, `mock:file|voice|voicedown`, `fakemic`, `offline:N`, `upload:SEL`); an unknown one stops the run with the page name. `--zip` adds `screenshots.zip`, `--readme` a `readme-compare.png` of each README picture next to the page as it looks now, `--demo` uses the project's made-up-data command instead of the running app; `--demo --dir PATH` runs it from a worktree of the project (a branch's after-pictures).

## More
Roadmap: [IDEAS.md](IDEAS.md) · the map: [docs/SYSTEM.md](docs/SYSTEM.md) · details: [docs/REFERENCE.md](docs/REFERENCE.md) · the why: [docs/decisions/](docs/decisions/) ·
the rules: [RULES.md](RULES.md) · how this repo works: [CLAUDE.md](CLAUDE.md) · the sidebar's design: [docs/UI.md](docs/UI.md).

Regenerate the pictures (in the lab): `bash tools/demo/regen`.

## Searching old conversations (`hyperbeam tool recall`)
`hyperbeam tool recall search QUERY [--source code|web|steno|notes] [--project NAME] [--since DATE] [--limit N]` searches a local index (SQLite) of Claude Code transcripts, claude.ai exports, stenographr notes and the manager's notes; `show ID [--context N]` prints the surroundings of a hit, `index` and `stats` do what they say (a search updates the index first). Secrets are masked before they are stored. To add claude.ai conversations, put the export in `~/manager/inbox/`: the zip as it came (every `conversations.json` in it counts) or any `*.json` that is a list of conversations; other `.json` files are skipped with a note, and so are notes, dictation and export files over 20 MB.

## Phone memos and ticket comments (`hyperbeam listen`)
The phone queue (`~/manager/queue.jsonl`: memos, card replies, voice notes, dashbeam ticket comments; `memos.md` until that file exists) and comments on planbeam tickets (projects in `listen_projects` in config.toml, default Life and Plans) are pasted into the main manager pane by a user service (`hyperbeam-listen.service`, set up by `hyperbeam update`), only while that Claude is idle with an empty input box, so items wait while you type or it works. The manager answers with cards (`dashbeam card add`) or a `manager:` ticket comment. `hyperbeam listen --dry-run` shows what would be sent; `--once` checks once. `listen_target = "second"` in config.toml pastes into a second manager pane instead; `listen_pane` (a pane id) or `tmux set -p @hb_listen 1` pick any pane. `hyperbeam work NAME FILE --model opus` picks the worker's model.

## Usage pacing (`hyperbeam pace`)
A user timer (`hyperbeam-pace.timer`, every 15 min, set up by `hyperbeam update` or `hyperbeam pace --install`) reads the usage the status line saves (`rate-limits.json`) and pastes a `[pace]` line into the main manager pane when it is idle:
- **The weekly line:** the week, not the 5-hour window, is the limit (a full window is about 12-13% of the week). The line is the share of the week elapsed since the last reset (Thu 04:00) x 100; under budget = used within line + 3.
- **Spare usage:** when the week is 5+ points under the line (in the last 48 h before the reset: any spare), it says the numbers ("week 35% used, line 82%: ~47 points spare ≈ 4 full windows; reset Thu 04:00") and what to pull: night.md open items first, then the next 3 open items of `~/manager/backlog.md` (`- [ ] project: task`, top = next; archived projects skipped), then read-only audits of the projects without an audit report in the last 3 days (listed; not archived, not `ask_first`). If all three are empty it says "Backlog empty: add to ~/manager/backlog.md". Not repeated within 45 min; skipped while the 5-hour window is at 95%+. At any hour, nights included, and only while the manager's Claude is idle (otherwise the next run, 15 min later).
- **Week guard:** 10+ points over the line: a "slow down" line to the manager and the same in plain words to you through `dashbeam say`. Once per day. While the week is over there are no spare messages.
- `rate-limits.json` never goes backwards: every Claude session's status line writes it through `hooks/rate-limits.sh` (a lock and an atomic rename), which keeps the highest percentage inside one window, lets a later `resets_at` replace the entry and ignores an older one; `hyperbeam update` swaps the old snippet in your status line script for it. Pace also trusts the highest value it has seen for a window. Each pace run also logs the reading to `usage-log.jsonl`: `hyperbeam usage --week` (or `--week --last`) shows used per day, week points per 5-hour window and line vs actual, pace uses the measured points per window once a week has finished, and at each reset a 5-line note goes to `~/manager/usage/`.
- Data older than 2 h: nothing is sent (logged once in `listen.log`).
- `hyperbeam pace --dry` prints the numbers and what it would send, and sends nothing.

## When Claude is out: the clerk (`hyperbeam clerk`)
`hyperbeam clerk run --dry-run` lets a local Ollama model look at the unhandled queue and print what it would file on planbeam (a comment, a new Life ticket in the Inbox, a move, a ticked checklist line); without `--dry-run` it does it, marks those items `clerk-done` for the manager to re-check, logs every action to `~/manager/clerk-log.jsonl` and leaves one "Clerk did N things" card. It may also rewrite the description of any open Life ticket (the old text is saved), comment on Life, How-to and Ideas tickets and move Life tickets between Inbox, Today and This week; a ticket labelled `no-clerk` is never touched. Anything about software, money decisions, buying, court or a question stays for the manager: when only part of a memo is the manager's, the clerk does the rest first and the manager gets the memo plus `clerk did`, `left for you` and `context` lines (marked `clerk-partial`). A move into or out of Today tells the manager to rebuild `today.json`. `hyperbeam clerk undo ID` (an id from the card or the log; `--yes` to do it) takes an action back: it shows first what it would do. `hyperbeam listen` also runs it first on every new queue item (`clerk_first = true` in the config; `false` turns it off): what it files is not pasted to the manager, what it leaves is, with a note. The clerk may take up to `clerk_case_s` (default 1200 s) per item, in the background; an item it cannot finish is left for the manager with the last step as the reason. `--when-claude-out` exits unless Claude's usage is at its limit. `hyperbeam clerk bench` compares the installed models (docs/clerk.md has the results and which model to trust with what; `~/manager/clerk-bench/CAPABILITIES.md` says in plain words what it handles and what not).

To see it work and talk to it: `hyperbeam clerk chat --window` opens a `clerk` window in the manager session (`hyperbeam clerk chat` runs it right here; `--dry-run` reads for real but writes nothing). You type a line like a memo; it shows the model's thinking (dim), each tool call and result, seconds and tokens per second, and how it ended. The conversation goes on between lines; `/new`, `/model NAME`, `/dry`, `/live`, `/full`, `/history`, `/tail`, `/quit`. When it does something odd, type `/report`: the whole item (prompt, every raw answer, calls, results, errors) goes to `~/manager/clerk-reports/` and you tell the manager "look at that one". `hyperbeam clerk watch --window` opens a window that follows `~/manager/clerk-trace.log`, where every item the listener hands the clerk is traced as it happens.

## The manager's shifts (`hyperbeam shift`, `hyperbeam night`)
The manager works two shifts of its own: the **afternoon** (12:30-17:30: proposals, designs and questions for tonight's items, ending with one "Tonight's list" question card you answer in the evening) and the **night** (02:00-06:00: the night list, your goals, tomorrow's plan, cleanup, approved project work; one report card in the morning). Timers paste a `[shift]` prompt into the main manager pane when it is idle; a shift also stops when the 5-hour usage reaches 95% (it is about to block) or the week is 10+ points over its line.
- `hyperbeam night add buy a new filter` puts an item on the night list (`~/manager/night.md`); a planbeam ticket labelled `night` counts too. A phone memo or card reply starting `night:` does the same through the manager.
- `hyperbeam night start --now` starts the night shift now (the manager does this when you say "start your night routines"); `hyperbeam night stop` ends it; `hyperbeam night status` shows it and the list.
- `hyperbeam shift start afternoon --now`, `hyperbeam shift stop`, `hyperbeam shift status`; `--dry-run` prints the prompt. Times: `shift_afternoon`, `shift_night`, `shift_stop_usage` (95) in config.toml.
- Timers: `hyperbeam shift install` (writes and enables `hyperbeam-{afternoon,night}-{start,stop}.timer`; run it again after changing the times). `systemctl --user list-timers 'hyperbeam-*'` shows them.
- `~/.local/share/hyperbeam/manager-state.json` (written by `hyperbeam listen` every poll) says whether a shift runs and whether the manager is busy, for dashbeam.
