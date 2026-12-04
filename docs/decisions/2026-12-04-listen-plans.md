---
id: 2026-12-04-listen-plans
status: implemented
topic: manager
prs: []
---

# `hyperbeam listen` covers plan tickets

## Decision
`hyperbeam listen` watches comments on every planbeam project in the `listen_projects` setting (titles or ids; default Life and Plans) and the message names the project. The manager role gains plan tickets (weekly/daily, in the Plans project) and a friendly, linked style for asks.md.

## Why
The manager writes plan tickets and Andy comments on them from his phone; asks.md read like a caution list.

## Rejected
A hard-coded project id: a setting is as simple and survives renames.
