# Slack Paper Bot

Slack bot that detects academic paper links in a channel and posts threaded replies with structured metadata (title, authors, abstract, DOI, APA citation, optional 🔧 Code & Data links, optional diagnostics footer). Runs on a cron.

## Architecture at a glance

```
cron (submit node)
  → run.py = dispatcher (flock data/dispatcher.lock)
      → fetch Slack msgs → filter → claim state in_flight
      → sbatch ONE worker per parent message  ─┐
                                               │
                                               ▼
                                    run.py --only-parent-ts <ts>  (compute node)
                                      → fetch the single msg
                                      → url_processor → extractors.resolve(url) per URL
                                           │
                                           │  Locator (URL → DOI/arXiv ID)
                                           │   → Resolver(s)     CrossRef, NCBI,
                                           │                     OpenAlex, EuroPMC,
                                           │                     arXivAPI
                                           │   → Enricher(s)     + CodeDataEnricher
                                           │   → [legacy HTML]   flag-gated
                                           │   → crawl4ai+LLM    last resort
                                           │                     (Ollama sbatched from worker)
                                      → post Slack replies
                                      → write data/post_logs/<stamp>-<ts>.html
                                      → state.mark_done
```

Stale in_flight entries (worker crashed / OOM / SLURM timeout) are reclaimed by the next dispatcher fire after `slurm.worker.time_min + grace_extra_min` minutes.

Multi-paper posts → one threaded reply per paper (default `chunked` layout, 4 cards/reply, cap 10).

Code & Data enricher runs on every resolved paper (toggle `extractors.code_data_links.enabled`): scans Europe PMC fulltext → arXiv ar5iv → crawl4ai-artifact for GitHub/GitLab/Bitbucket/Codeberg/HuggingFace/Zenodo/figshare/Dryad/OSF/Synapse URLs; HEAD-validates with 30-day diskcache; labels them via heuristic first, LLM (Qwen3.6 on Ollama) as fallback.

Diagnostics (`diagnostic_output: true` in config): every Slack reply carries a compact context footer with `resolved-via`, timings, optional LLM tokens/GPU/VRAM, hard errors, dependency-upgrade nudges. Dry-run mode writes a full HTML report under `dry_runs/`.

## Key files

| Where | What |
|---|---|
| `src/bot.py` | `run_dispatcher` (submit node, flock+sbatch fan-out) + `run_worker` (one parent-ts per sbatch job) + `main_dry_run`. |
| `src/slurm/worker_submit.py` | Builds + submits one sbatch per Slack parent message; `scancel` helper. Config at `slurm.worker.*`. |
| `src/url_processor.py` | `get_all_paper_urls` (order-preserving), `process_message` |
| `src/extractors/__init__.py` | Wires the DOI-first chain; `_build_code_data_enricher` |
| `src/extractors/base_extractor.py` | `Locator` / `Resolver` / `AbstractEnricher` / `DoiResolverExtractor` |
| `src/extractors/locators/`, `resolvers/` | Per-publisher / per-identifier modules |
| `src/enrichers/` | Code & Data — patterns, validator, heuristic + LLM labelers, sources |
| `src/fallback/` | crawl4ai fetcher + LLM metadata extractor |
| `src/llm/` | Reusable Ollama client + sbatch runner + Pydantic schemas |
| `src/formatters/` | `slack_formatter` (Block Kit), `html_formatter` (dry-run), `multipaper_renderer` (chunked/compact/per_paper) |
| `src/diagnostics.py` | `ChainTrace`, `StepTiming`, `UpgradeAvailable` |
| `src/post_log.py` | Gitignored HTML audit log per live run → `data/post_logs/YYYY-MM-DD-HHMM.html`; auto-pruned after `diagnostics.post_logs.retention_days` (30d default). |
| `config/config.yaml` | Single source of truth. Comments describe each knob. |
| `scripts/delete_bot_messages.py` | Ops utility — delete bot's own posts via chat.delete. Modes: `--all --lookback-hours N` / `--parent-ts TS…` / `--reply-ts TS…`. Flags: `--dry-run`, `--clear-state`. |

## Running

```bash
uv venv                                # once
uv pip install -e '.[dev]'             # core + test tools
uv pip install -e '.[fallback]'        # optional: crawl4ai + ollama + pydantic

# first-run Playwright (Phase 2 only; ~230 MB into browsers/)
PLAYWRIGHT_BROWSERS_PATH="$(pwd)/browsers" uv run playwright install chromium

uv run run.py --dry-run --lookback-hours 48   # preview; never posts
uv run run.py                                  # live cron entry
uv run run.py --all-messages                   # ignore max_message_age_days

./set_cron_job.sh --minutes 10                 # install cron entry
./set_cron_job.sh --remove                     # remove it

# Undo bot posts (chat.delete wrapper; only touches OUR bot's messages)
uv run scripts/delete_bot_messages.py --all --lookback-hours 48 --dry-run
uv run scripts/delete_bot_messages.py --all --lookback-hours 48 --clear-state   # + re-post on next run.py
uv run scripts/delete_bot_messages.py --parent-ts 1776686397.003369
```

## Testing

```bash
uv run pytest                      # offline (skips @live + @live_gpu)
uv run pytest -m live              # hits CrossRef/NCBI/OpenAlex/EuropePMC/arXiv
uv run pytest -m live_gpu          # requires a warm Ollama endpoint
```

## Secrets + env vars (`config/.env`, gitignored)

```
SLACK_BOT_TOKEN=xoxb-…
SLACK_CHANNEL_ID=C…
CONTACT_MAILTO=you@example.org     # polite-pool UA for CrossRef/NCBI/OpenAlex
NCBI_API_KEY=…                     # optional; lifts 3→10 rps
```

`config/config.yaml` stores a `CONTACT_MAILTO` placeholder only — the env var wins at runtime.

## Adding a new publisher

Usually ≤30 LOC:

1. `src/extractors/locators/<name>_locator.py`: subclass `Locator`, set `publisher_name` + `domain_patterns`, implement `locate(url) -> ResolvedIdentifier | None`.
2. Register in `src/extractors/__init__.py::_build_extractor()` and add to `tests/unit/test_locators.py` + `tests/integration/test_end_to_end.py`.

No resolver work needed — CrossRef / NCBI / OpenAlex / Europe PMC already handle every CrossRef-registered DOI.

## Conventions

- `main` is the working branch; no PR flow (single-contributor project).
- uv-managed venv at `.venv/` (`uv.lock` committed).
- Incremental commits, conventional messages, no force-push.
- `NEVER` write personal data (emails, API keys) into committed files — use env vars.
- Match existing patterns before inventing new ones; the DOI-first chain is the load-bearing abstraction.

## Design history

- **Plans** — `docs/plans/` (living design docs).
- **Brainstorms** — `docs/brainstorms/` (WHAT-to-build).
- **Research** — `docs/research/<topic>/` (verbatim deepen-plan agent outputs).
- **References** — `docs/references/` (API cheatsheets, e.g. PubMed E-utilities).
- **Shipped plans are marked `status: completed` in their frontmatter.**

The DOI-first chain + Code & Data enrichment + multi-paper posts are all described end-to-end in the two 2026-04-22 plans under `docs/plans/`.
