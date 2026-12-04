---
id: 2026-12-04-manager-shifts
status: implemented
topic: manager
prs: []
---

# The manager works its own shifts: afternoon (prep) and night (the list)

## Decision
The day is four blocks of about one 5-hour usage window: morning (Andy), afternoon shift 12:30-17:30 (the manager), evening (Andy, light, cards on the phone), night shift 02:00-06:00 (the manager). Times are config (`shift_afternoon`, `shift_night`).
`hyperbeam shift start|stop afternoon|night` pastes a `[shift]` prompt into the main manager pane with listen's code (idle + empty box; retries every 30 s up to 15 min) and records the shift in `~/.local/share/hyperbeam/night/<date>.json`. A start outside the window is refused unless `--now` (Andy's "start your night routines"). Four systemd user timers (`hyperbeam shift install`, Persistent=false: a missed shift is skipped) start and stop them; `hyperbeam listen` stops a running shift when `five_hour` usage reaches `shift_stop_usage` (85), checked every 5 min, and writes `manager-state.json` (shift, until, busy, source, next shift) every poll for dashbeam.
The night list is `~/manager/night.md` (checklist + `## Done`) plus planbeam tickets labelled `night` in Life and Plans (the label is created if missing); `hyperbeam night add|done|list|start|stop|status`.
The afternoon shift prepares night items so they need no decisions and ends with one question card, "Tonight's list"; the night shift never asks, skips unanswered items, and ends with one report card. The role (`manager/CLAUDE.md`, Afternoon shift / Night shift) holds the order of work and the Never rules.

## Why
The manager mostly waited on Andy. Usage windows reset while he sleeps; the night can't stop to ask, so the questions are asked in the afternoon and answered in the evening.

## Rejected
A night shift alone (its questions would wait until morning). Running a missed shift late (Persistent=true would start it at 9am, in Andy's morning). Stopping a usage-limited shift from the listen loop itself (the stop paste can wait 15 min; a detached `hyperbeam shift stop` does it while listen keeps polling).
