# Slack Paper Bot 📄

Monitors a Slack channel for academic paper links and posts formatted metadata (title, authors, abstract, DOI, APA citation, optional 🔧 Code & Data section) as threaded replies. Resolves every supported publisher via a **DOI-first chain** over CrossRef / NCBI / OpenAlex / Europe PMC / arXiv — no HTML scraping in the happy path. Falls back to a headless-browser + local-LLM pipeline on an HPC GPU node for unknown publishers.

> 📐  For architectural rationale, model-selection reasoning, GPU-job details, and full configuration reference, see [`design_decisions_and_rationale.md`](design_decisions_and_rationale.md).

---

## What you get

A threaded Slack reply per paper URL:

```
📄 Research Paper
   *Multiomics and deep learning dissect regulatory syntax…*
   👥  Vaswani, Chen, Delgado, Ekatov (+17 more) (2026)
   📝  We introduce a framework combining single-cell multiomics with spatial…
   🔗  • DOI: doi.org/10.1038/s41586-026-10326-9
       • Paper: View on nature.com

   🔧 *Code & Data*
   Code:  • github.com/org/scifoundry
   Data:  • zenodo.org/10.5281/... — Single-cell expression matrix
          • huggingface.co/org/scifoundry — Pretrained model checkpoints

   📚  Citation (APA 7th)
   ```Vaswani, A., Chen, B., Delgado, C., … (2026). Multiomics and deep… Nature, 628, 12–20.```
   ⏱ Resolved via crossref · 1.8s
```

### Multi-paper posts

When one Slack message carries many paper links (digest-style posts), the bot resolves them all in source order. Layout is configurable:

| `slack.multi_paper_layout` | Shape | Best for |
|---|---|---|
| `chunked` (default) | Full cards, 4 per threaded reply | Normal channels |
| `compact` | One reply, 1–2 lines per paper | Link-dumps |
| `per_paper` | One full reply per paper | Quiet channels |

Cap via `slack.max_papers_per_post` (default 10); overflow gets a `+N skipped` note.

---

## Supported publishers

| Source | Path | Method |
|---|---|---|
| arXiv | `arxiv.org/...` | arXiv API |
| bioRxiv / medRxiv | `biorxiv.org`, `medrxiv.org`, `doi.org/10.1101/*`, `doi.org/10.64898/*` | CrossRef + NCBI |
| Nature (all journals) | `nature.com/articles/...` | URL → DOI → CrossRef |
| Cell Press (all) | `cell.com/<journal>/fulltext/S...` | PII → CrossRef |
| Elsevier | `sciencedirect.com/.../pii/S...` | PII → CrossRef |
| Science (AAAS) | `science.org/doi/10.1126/science.*` | URL → DOI |
| Oxford | `academic.oup.com/.../doi/10.1093/*/*` | URL → DOI |
| Any DOI | `doi.org/10.*` | GenericDoiLocator → CrossRef |
| Anything with `citation_*` meta | anywhere | crawl4ai (no LLM) |
| Anything else | anywhere | crawl4ai + local LLM |

---

## Quick install

### 1. Venv

```bash
git clone <this repo>
cd slack-paper-bot

uv venv                          # creates .venv/
uv pip install -e '.[dev]'       # core + test tooling
uv pip install -e '.[fallback]'  # optional: crawl4ai + Ollama support
```

### 2. Playwright chromium (only needed for the crawl4ai fallback)

```bash
PLAYWRIGHT_BROWSERS_PATH="$(pwd)/browsers" \
  uv run playwright install chromium --only-shell
```

The crawl4ai fallback exports `PLAYWRIGHT_BROWSERS_PATH` to this location at runtime, so the bot is self-contained (no reliance on system-wide browsers).

### 3. Slack app

Create a Slack app at <https://api.slack.com/apps> → **Create New App** → **From scratch**.

Required Bot Token Scopes: `channels:history`, `channels:read`, `chat:write`.

Install to workspace, copy the Bot User OAuth Token (`xoxb-…`), and grab the target channel's ID from **Channel details**.

### 4. Secrets

```bash
cp config/.env.example config/.env
$EDITOR config/.env
```

Minimum:

```bash
SLACK_BOT_TOKEN=xoxb-...
SLACK_CHANNEL_ID=C01234567
CONTACT_MAILTO=you@example.org   # polite-pool UA for CrossRef / NCBI
# Optional:
NCBI_API_KEY=...                  # lifts NCBI rate cap 3 → 10 rps
OLLAMA_SCRIPTS_DIR=...            # your project-local Ollama install
```

Invite the bot to the channel: `/invite @<bot-name>`.

### 5. First run — dry-run

Verify without posting:

```bash
uv run run.py --dry-run --lookback-hours 48
```

Emits a stdout table and an HTML artifact under `dry_runs/<YYYY-MM-DD-HHMM>.html` — open it in a browser to see what *would* be posted per message, complete with per-step timings and any dependency-upgrade nudges.

### 6. Go live

```bash
uv run run.py                    # normal run
uv run run.py --all-messages     # process all ages
uv run run.py --lookback-hours 480  # one-off backfill (20 days)
```

### 7. Cron

```bash
./set_cron_job.sh --minutes 10          # every 10 min
./set_cron_job.sh --daily-at 08:30      # once a day at 08:30
./set_cron_job.sh --remove              # uninstall
```

The cron command is `run.py` in **dispatcher** mode — it runs lightly on the submit node, fetches new Slack messages, and `sbatch`es one worker job per parent message (compute-node work). Details + state-model diagram: [`docs/diagrams/07-dispatcher-worker.md`](docs/diagrams/07-dispatcher-worker.md).

### 8. Deleting bot messages

Undo recent bot posts (test iterations, a bad resolve, a paper the bot shouldn't have annotated):

```bash
# Dry-run preview
uv run scripts/delete_bot_messages.py --all --lookback-hours 48 --dry-run

# Delete + forget state → next cron re-posts
uv run scripts/delete_bot_messages.py --all --lookback-hours 48 --clear-state

# Or specific parents / replies
uv run scripts/delete_bot_messages.py --parent-ts 1776686397.003369
uv run scripts/delete_bot_messages.py --reply-ts 1776846494.574979
```

Only messages where `user == our bot user id` are deleted — human messages and other bots' posts are never touched.

---

## Configuration

All knobs live in `config/config.yaml` with inline comments. Sections you'll tweak most:

- `slack.*` — channel, lookback, multi-paper layout and caps
- `extractors.*` — polite-pool mailto, NCBI key, legacy HTML flags, Code & Data enricher
- `fallback.*` — crawl4ai + Ollama (model, context, sbatch block)
- `slurm.worker.*` — per-parent compute budget (time/mem/CPUs, grace window)
- `diagnostics.post_logs.*` — live-run audit HTML retention

For the full schema + rationale, see [`design_decisions_and_rationale.md`](design_decisions_and_rationale.md).

---

## Diagnostics

With `diagnostic_output: true`, every live Slack post carries a small `context`-block footer:

```
:stopwatch: Resolved via crossref · 1.9s · DOI 10.1038/s41586-026-10326-9
:arrow_up: crawl4ai 0.8.2 → 0.9.0 (PyPI)
```

The upgrade line only appears when `UpgradeChecker` finds a newer dependency release on PyPI / GitHub Releases; results are cached 24 h.

### Live-run audit log

Every live cron fire writes a gitignored `data/post_logs/<stamp>-<parent_ts>.html` using the same template as dry-run reports. Open it in a browser to audit what actually went out — useful when a Slack post renders oddly (missing Code & Data, wrong publisher, etc.). Auto-pruned after `diagnostics.post_logs.retention_days` (default 30 days).

---

## Repository layout

```
slack-paper-bot/
├── config/
│   ├── config.yaml                 # single source of truth (inline-commented)
│   └── .env                        # SLACK_BOT_TOKEN, SLACK_CHANNEL_ID, CONTACT_MAILTO, ...
├── src/
│   ├── bot.py                      # run_dispatcher + run_worker + main_dry_run
│   ├── slack_client.py             # thin slack_sdk wrapper
│   ├── url_processor.py            # text → paper URLs → extractors.resolve
│   ├── state.py                    # dict-shaped messages[ts] = {state,since,job_id}
│   ├── post_log.py                 # per-run HTML audit artifact
│   ├── diagnostics.py              # ChainTrace / StepTiming / UpgradeAvailable
│   ├── extractors/                 # Locator + Resolver + Enricher chain
│   │   ├── locators/               # URL → identifier
│   │   ├── resolvers/              # identifier → PaperMetadata
│   │   └── base_extractor.py       # orchestrator
│   ├── enrichers/                  # Code & Data link discovery + validation + labeling
│   ├── llm/                        # OllamaClient + OllamaRunner + schemas
│   ├── fallback/                   # crawl4ai fetcher + LLM metadata extractor
│   ├── slurm/                      # submit_worker + scancel (per-message sbatch)
│   ├── formatters/                 # slack / html / multipaper / citation
│   ├── models/paper_metadata.py
│   ├── dryrun/                     # stdout table + HTML report driver
│   └── upgrades/                   # PyPI + GitHub Releases version check
├── tests/
│   ├── unit/                       # offline
│   ├── integration/                # @pytest.mark.live (hits real APIs)
│   └── cassettes/                  # pytest-recording VCR
├── docs/
│   ├── plans/                      # dated living design docs
│   ├── brainstorms/                # WHAT-to-build discussions
│   ├── research/                   # deepen-plan research outputs
│   ├── references/                 # API cheatsheets
│   └── diagrams/                   # mermaid architecture renders
├── run.py                          # dispatcher entry + --dry-run / --only-parent-ts / ...
├── set_cron_job.sh                 # install / remove cron entry
├── scripts/
│   └── delete_bot_messages.py      # chat.delete wrapper
├── design_decisions_and_rationale.md   # ← the "why" document
├── CLAUDE.md                       # repo-wide agent-facing notes
├── AGENTS.md                       # companion agent notes (if present)
└── pyproject.toml
```

---

## Testing

```bash
uv run pytest                      # offline unit tests (skips live/live_gpu)
uv run pytest -m live              # hits CrossRef / NCBI / OpenAlex / EuropePMC / arXiv
uv run pytest -m live_gpu          # requires Ollama sbatch to be up
```

---

## Adding a new publisher

Usually ≤ 30 LOC. For DOI-bearing URLs, just add the domain to `publishers.supported` in `config.yaml` — `GenericDoiLocator` takes it from there.

For bespoke URL shapes (like Cell's PII):

1. Create `src/extractors/locators/newpub_locator.py` (subclass `Locator`, set `publisher_name` + `domain_patterns`, implement `locate(url) -> ResolvedIdentifier`).
2. Register in `src/extractors/__init__.py::_build_extractor`.
3. Add a URL + expected-DOI row to `tests/unit/test_locators.py` and a case to `tests/integration/test_end_to_end.py`.

No resolver work needed — CrossRef / NCBI / OpenAlex / Europe PMC cover every registered DOI.

---

## Troubleshooting

**`not_in_channel` on startup.** The bot isn't a member of the target channel. In Slack: `/invite @<bot-name>`.

**CrossRef 406 errors.** `Accept: text/html` sneaked into a request. Resolvers set `Accept: application/json`; check any custom HTTP work.

**Dry-run shows "no paper URL" for a message that clearly has one.** Either the URL is filtered by `publishers.code_platforms` / `publishers.blogs` in `config.yaml`, or no locator claims its domain. Check `src/extractors/locators/__init__.py` — adding one is usually < 30 LOC.

**`ollama ps` shows CONTEXT < 128000 or PROCESSOR not 100% GPU.** GPU doesn't have enough VRAM for the configured context. Either lower `fallback.llm.context_length` or allocate more VRAM via `fallback.llm.sbatch.gpus_per_node` / `--constraint=...`.

**Cell / ScienceDirect / Science returns HTTP 403.** Doesn't matter for the happy path — these are resolved via CrossRef `alternative-id` (Cell PII → DOI) without touching the paywalled HTML. If crawl4ai ever needs to fetch one, bootstrap the persistent profile with `.venv/bin/crwl profiles`.

See also [`design_decisions_and_rationale.md`](design_decisions_and_rationale.md) for deeper context on architectural choices.

---

## Design docs

- [`design_decisions_and_rationale.md`](design_decisions_and_rationale.md) — the "why" document
- [`docs/plans/`](docs/plans/) — dated feature plans (living design docs)
- [`docs/brainstorms/`](docs/brainstorms/) — WHAT-to-build conversations
- [`docs/research/`](docs/research/) — verbatim research reports from deepen-plan passes
- [`docs/solutions/`](docs/solutions/) — structured records of solved problems, per `/ce:compound`
- [`docs/diagrams/`](docs/diagrams/) — mermaid architecture renders
- [`.claude/plugins/compound-engineering/`](.claude/plugins/compound-engineering/) — vendored snapshot (v2.38.1) of the compound-engineering plugin that produced the plans / brainstorms / solutions. See [`VENDORED.md`](.claude/plugins/compound-engineering/VENDORED.md) for provenance.

---

## License

MIT
