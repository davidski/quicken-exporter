# Project agent memory

quicken-exporter: this file is the always-loaded memory for agents working in this repo.
It is kept short on purpose - every line here is paid on every session.

## Learnings

- None recorded yet. backpass adds evidence-backed entries here from real sessions.
- The query skill (`skills/quicken-sqlite-query/`) and `docs/sqlite-schema.md` describe only the current schema. Never add version history ("schema NN+", "before schema NN", old names); on a schema change, update the stated `schema_version` and the current names, and leave history to the changelog.
- Every SQLite schema change must include a review of `demos/dashboard.html`, `demos/wrapped.html`, `demos/register.html` and `demos/lots.html` against the new schema; update their supported-version check, queries, labels, and limitations as needed, and verify affected tabs and slides.

## Maintaining this file

Keep this file for knowledge useful to almost every future agent session in this project.
Do not repeat what the codebase already shows; point to the authoritative file or command instead.
Prefer rewriting or pruning existing entries over appending new ones.
When updating this file, preserve this bar for all agents and keep entries concise.
