# Vendored snapshot — compound-engineering plugin

This directory is a **verbatim copy** of the `compound-engineering` plugin as it existed when this project's architecture was built. It is vendored here so that:

1. Anyone cloning the repo can see exactly which `/ce:*` slash commands and skills were used to produce the plans, brainstorms, and solutions under `docs/`.
2. The work is reproducible on a machine that doesn't happen to have the plugin installed globally — just copy `.claude/plugins/` into `~/.claude/plugins/cache/` (or point Claude Code at the project-local location via its loader).
3. Future archaeology: if the upstream plugin evolves and something behaves differently, this snapshot is the source of truth for "what we ran".

## Provenance

- **Plugin:** `compound-engineering@compound-engineering-plugin`
- **Version:** `2.38.1`
- **Installed from commit:** `69f2a96e662b38d7df41f66d5fa064458ca72f10`
- **Original install path (at vendoring time):** `~/.claude/plugins/cache/compound-engineering-plugin/compound-engineering/2.38.1/`
- **Vendored on:** 2026-04-22

## What was used in this repo

| Command | Where it appears in the history |
|---|---|
| `/ce:brainstorm` | `docs/brainstorms/2026-04-22-*.md` |
| `/ce:plan`       | `docs/plans/2026-04-22-*.md` |
| `/ce:work`       | Every implementation commit listed in those plans' "Implementation Plan" sections |
| `/ce:compound`   | `docs/solutions/*/*.md` |
| `/deepen-plan`   | `docs/research/2026-04-22-doi-first-extractor-deepen/` |

## What this directory is NOT

- Not the active plugin source for Claude Code at runtime — the globally-installed copy under `~/.claude/plugins/` is what executes during a live session.
- Not a fork — do not edit files here expecting upstream patches. If you need to modify a skill, either fork the upstream plugin and bump the version recorded in this file, or copy the specific skill into `.claude/skills/` (project-local) and edit it there.

## License

See [`LICENSE`](LICENSE) — MIT, per the upstream plugin.
