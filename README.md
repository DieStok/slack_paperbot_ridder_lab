# Slack Paper Bot 📄

Monitors a Slack channel for academic paper links and posts formatted metadata (title, authors, abstract, DOI, APA citation) as threaded replies. Uses a **DOI-first resolution chain** against CrossRef / NCBI / OpenAlex / Europe PMC / arXiv — no HTML scraping for any supported publisher in the happy path. Falls back to a headless-browser + local-LLM pipeline on an HPC GPU node for unknown publishers or paywalled pages.

```
Slack message
   │
   ▼
url_processor  ──►  [locator: Nature / Cell / ScienceDirect / Science / OUP /
                     bioRxiv / arXiv / generic doi.org]
                         │
                         ▼
                   CrossRef /works/{doi}
                         │  (or DOI content-negotiation for brand-new DOIs)
                         ▼
                   NCBI E-utilities (clean plain-text abstract)
                         │
                         ▼
                   OpenAlex (fills Elsevier / Cell / Science abstracts
                              CrossRef often lacks)
                         │
                         ▼
                   Europe PMC (biomedical last-tier)
                         │
                         ▼
                   [optional] legacy HTML extractors  (flag-gated)
                         │
                         ▼
                   crawl4ai + local LLM (Qwen3.6-35B on HPC via Ollama)
                         │
                         ▼
                   Slack Block Kit reply  +  ChainTrace diagnostics footer
```

Every step is instrumented; the dry-run mode (`run.py --dry-run`) writes an HTML report showing what *would* be posted and how each paper was resolved, without ever touching Slack.

---

## What the Slack reply looks like

A typical reply carries title + authors + abstract + DOI/arXiv links + an
optional **🔧 Code & Data** section when the bot finds shared code or data
URLs in the paper's full text, and finishes with an APA citation + a
(configurable) diagnostics footer. Example:

```
📄  Research Paper
   ────────────────────────────────────────
   *Multiomics and deep learning dissect regulatory syntax…*
   👥  Vaswani, Chen, Delgado, Ekatov (+17 more) (2026)
   📝  We introduce a framework combining single-cell multiomics with spatial…
   🔗  • DOI: doi.org/10.1038/s41586-026-10326-9
       • Paper: View on Nature

   🔧 *Code & Data*
   *Code:*  • github.com/org/scifoundry
   *Data:*  • doi.org/10.5281/zenodo.13245678 — Single-cell expression matrix (100k cells)
             • huggingface.co/org/scifoundry — Pretrained model checkpoints

   📚  Citation (APA 7th)
   ```Vaswani, A., Chen, B., Delgado, C., … (2026). Multiomics and deep… Nature, 628, 12–20.```

   ⏱ Resolved via crossref · 1.8s · DOI 10.1038/s41586-026-10326-9
   ⬆ crawl4ai 0.7.4 → 0.9.0 (PyPI)
```

### Multi-paper posts

When a single Slack message carries multiple paper links (say, a "15 Papers That Changed AI" list in a thread), the bot resolves them all — in the order they appear — and renders them via one of three layouts set by `slack.multi_paper_layout`:

| Layout | What you get | Best for |
|---|---|---|
| **`chunked`** (default) | Full-card replies, 4 cards per threaded reply. 10 papers → 3 replies. | Normal channels — all info, minimal notifications. |
| **`compact`** | One threaded reply with a 1-line title + optional Code & Data line per paper; no abstract, no citation. | Link-dump posts you don't want to spam with. |
| **`per_paper`** | Equivalent to today's single-paper reply, once per URL. 10 papers → 10 replies. | Quiet channels; simplest mental model. |

Cap via `slack.max_papers_per_post` (default 10); anything beyond gets a `+N skipped` note naming the URLs so humans can post them individually for the full card.

## Supported publishers (out of the box)

| Publisher             | Path                          | Status |
|-----------------------|-------------------------------|--------|
| arXiv                 | `arxiv.org`                   | ✅ arXiv API |
| bioRxiv / medRxiv     | `biorxiv.org`, `medrxiv.org`, `doi.org/10.1101/*`, **`doi.org/10.64898/*`** (new registrar) | ✅ CrossRef + NCBI |
| Nature (all journals) | `nature.com/articles/...`     | ✅ CrossRef + NCBI (URL → DOI inferred, no HTTP) |
| Cell Press (all)      | `cell.com/<journal>/fulltext/S...-1` | ✅ PII → CrossRef `alternative-id` |
| Elsevier              | `sciencedirect.com/.../pii/S...` | ✅ PII → CrossRef `alternative-id` |
| Science (AAAS)        | `science.org/doi/10.1126/science.*` | ✅ URL → DOI, then CrossRef |
| Oxford                | `academic.oup.com/.../doi/10.1093/*/*` | ✅ URL → DOI |
| Anything else with a DOI | `doi.org/10.*`            | ✅ GenericDoiLocator → CrossRef |
| Anything with `citation_*` meta tags | anywhere | ✅ crawl4ai fallback (JsonCssExtractionStrategy, no LLM) |
| Anything else         | anywhere                      | ⚠️ crawl4ai + local LLM fallback |

Validated against the 7 real-world fyi-papers URLs (live integration test: `tests/integration/test_end_to_end.py` — all pass).

---

## Quick install

### 1. Clone and set up the venv with [uv](https://github.com/astral-sh/uv)

```bash
git clone https://github.com/DieStok/slack_paperbot_ridder_lab.git
cd slack_paperbot_ridder_lab

uv venv                          # creates .venv/ at repo root
uv pip install -e '.[dev]'       # core + test tooling
# For the Phase-2 crawl4ai + LLM fallback (optional; big dependency tree):
uv pip install -e '.[fallback]'
```

### 2. (Phase 2 only) Install the repo-local Playwright Chromium

```bash
# The browsers dir is gitignored; ~230 MB per install. Keeping it in the repo
# means the bot is fully self-contained — no reliance on system-wide browsers.
PLAYWRIGHT_BROWSERS_PATH="$(pwd)/browsers" uv run playwright install chromium --only-shell
```

The crawl4ai fallback automatically exports `PLAYWRIGHT_BROWSERS_PATH` to this location at runtime. If you prefer a different location, edit `fallback.crawl4ai.playwright_browsers_path` in `config/config.yaml` (absolute or repo-relative).

### 3. Slack app

Create a Slack app at <https://api.slack.com/apps> → **Create New App** → **From scratch**.

**OAuth scopes (Bot Token Scopes):**
- `channels:history` — read messages in the target channel
- `channels:read` — read channel info + permalinks
- `chat:write` — post threaded replies

Install the app to your workspace. Copy the Bot User OAuth Token (`xoxb-…`).

Right-click your target channel in Slack → **View channel details** → scroll to the bottom for the Channel ID (`C…`).

### 4. Environment secrets

```bash
cp config/.env.example config/.env
$EDITOR config/.env
```

Fill in at minimum:

```bash
SLACK_BOT_TOKEN=xoxb-...
SLACK_CHANNEL_ID=C01234567
# Optional — lifts NCBI rate limits 3→10 rps. Free from your NCBI account.
NCBI_API_KEY=...
```

Invite the bot to the channel in Slack: `/invite @addpaperdetails` (or whatever you named it).

### 5. First run — dry-run mode

Verify everything works without actually posting:

```bash
uv run run.py --dry-run --lookback-hours 48
```

Produces:

- A terse stdout table (one row per message: ts, preview, chain step, `POST?` flag)
- An HTML artifact at `dry_runs/<YYYY-MM-DD-HHMM>.html` — open in a browser to see exactly what would be posted for each message, complete with a `<details>` panel showing per-step timings and any available dependency upgrades

### 6. Go live

```bash
uv run run.py                    # normal run (skips messages >180d old)
uv run run.py --all-messages     # process every message regardless of age
```

### 7. Cron setup

A one-command installer is included:

```bash
./set_cron_job.sh --minutes 10                  # every 10 min
./set_cron_job.sh --hours 2                     # every 2 hours
./set_cron_job.sh --daily-at 08:30              # once a day at 08:30
./set_cron_job.sh --remove                      # remove the entry
./set_cron_job.sh --name my-bot --hours 4       # custom name (for parallel bots)
```

Entries are tagged with a trailing `# <name>` comment (default `slack-bot-de-ridder`) so the script can find and rewrite its own line without touching any unrelated crontab entries you already have.

Cron can express "every N minutes" cleanly only when N divides 60. The script rejects misaligned intervals (e.g. 1h15m = 75 min) with an actionable suggestion instead of silently firing at wrong times.

### 8. Deleting bot messages

Sometimes you want to undo recent posts — test iterations, a bad resolve, or a paper the bot shouldn't have annotated. `scripts/delete_bot_messages.py` wraps Slack's [`chat.delete`](https://docs.slack.dev/reference/methods/chat.delete) with three modes:

```bash
# Preview — lists targets as (bot-reply-ts, parent-ts, text-preview); deletes nothing
uv run scripts/delete_bot_messages.py --all --lookback-hours 48 --dry-run

# Delete every bot message in the last 48 h
uv run scripts/delete_bot_messages.py --all --lookback-hours 48

# Delete bot replies under specific parent (original-post) ts values
uv run scripts/delete_bot_messages.py --parent-ts 1776686397.003369 1776429796.436539

# Pass-through chat.delete on exact bot-reply ts values (no thread lookup)
uv run scripts/delete_bot_messages.py --reply-ts 1776846494.574979

# Bonus: --clear-state also forgets the parent ts in data/processed_messages.json
# so the next `run.py` will re-post fresh replies for those papers.
uv run scripts/delete_bot_messages.py --all --lookback-hours 48 --clear-state
```

Safety:
- **Only messages where `user == our_bot_user_id` are deleted.** Human messages and other bots' posts are never touched, even if you pass their ts explicitly.
- Rate-paced at 0.3 s between API calls (well under Slack's 50/min cap); re-tries once on `ratelimited` honoring the `Retry-After` header.
- `--dry-run` emits a preview table and exits without touching Slack.

Typical "re-test fresh" workflow:

```bash
uv run scripts/delete_bot_messages.py --all --lookback-hours 48 --clear-state
uv run run.py --lookback-hours 48       # re-posts with the latest formatter/code
```

---

## Phase 2 — the crawl4ai + LLM fallback

When **every** structured-API tier has missed a URL — CrossRef can't find the DOI, NCBI has no PMID, OpenAlex returns nothing, Europe PMC is quiet, and no legacy HTML extractor is enabled — the bot spins up a headless Chromium via [crawl4ai](https://docs.crawl4ai.com/) and hands the cleaned-up page to a local LLM.

### Model

Default: [`batiai/qwen3.6-35b:q6`](https://ollama.com/batiai/qwen3.6-35b) on [Ollama](https://ollama.com). This is a text-only repacking of `Qwen/Qwen3.6-35B-A3B` that works correctly with Ollama (the [unsloth/Qwen3.6-35B-A3B-GGUF](https://huggingface.co/unsloth/Qwen3.6-35B-A3B-GGUF) variant currently does **not** load in Ollama because the mmproj vision tower is split out). Documented backup model: `gemma4:26b-a4b-it-q8_0`.

Switch by editing `config/config.yaml`:

```yaml
fallback:
  llm:
    model: "batiai/qwen3.6-35b:q6"   # or "gemma4:26b-a4b-it-q8_0", or any Ollama tag
    context_length: 128000           # passed as `num_ctx` and OLLAMA_CONTEXT_LENGTH
    kv_cache_type: "q8_0"            # halves KV-cache VRAM at 128k
```

### How the GPU job gets started

The bot uses your project-local Ollama install at `/hpc/compgen/projects/ollama/ollama_run/analysis/dstoker` (`AGENTS.md` documents its shell helpers: `start_ollama.sh` auto-shuts the server down after 40 minutes idle).

On the first fallback invocation of a run:

1. `OllamaRunner.ensure_available()` pings the configured endpoint (from `data/ollama_endpoint.txt` if present).
2. If nothing is reachable, the runner submits a fresh sbatch:

   ```
   #SBATCH --partition=gpu --gpus-per-node=1 --mem=64G --cpus-per-task=8 --time=04:00:00
   export OLLAMA_KV_CACHE_TYPE=q8_0
   export OLLAMA_CONTEXT_LENGTH=128000
   export PLAYWRIGHT_BROWSERS_PATH=<repo>/browsers
   ./start_ollama.sh
   echo "http://$(hostname -s):11434" > <repo>/data/ollama_endpoint.txt
   ./bin/ollama pull batiai/qwen3.6-35b:q6           # ~27 GB once; then cached
   curl .../api/generate  # warmup, forces the model into VRAM
   ./bin/ollama ps | awk ... # fail-fast guard: context slot + 100% GPU
   wait
   ```

3. The bot polls the state file + `/api/tags` until the endpoint answers, then makes a native `/api/chat` call with `format=<JSON Schema>`, `think=False`, `options={num_ctx, num_predict, temperature}`.

Subsequent bot runs within the 40-minute idle window reuse the same GPU job.

### Why not the OpenAI-compat endpoint?

Ollama's OpenAI-compat `/v1/chat/completions` with `response_format={"type":"json_schema",...}` is only partially implemented ([ollama#10001](https://github.com/ollama/ollama/issues/10001)). The native `/api/chat` endpoint with `format=<schema>` constrains decoding against the schema grammar server-side — materially more reliable for Qwen3 variants.

### Qwen3 "thinking mode"

Qwen3.x is thinking-on by default and emits a `<think>…</think>` prefix that breaks schema-constrained decoding ([ollama#14617](https://github.com/ollama/ollama/issues/14617)). The client sets `think=False` per request AND defensively regex-strips any leaked `<think>` block before `json.loads`, because `think=False` is sometimes disregarded on certain Qwen3 builds.

---

## Configuration — `config/config.yaml`

Two sections you'll tweak most often:

```yaml
extractors:
  use_legacy_html:          # flag-gate the old BeautifulSoup extractors
    arxiv:   false
    biorxiv: false
    nature:  false
  contact_mailto: "you@example.org"   # polite-pool UA for CrossRef / NCBI
  ncbi:
    api_key: null                     # optional — lifts 3 → 10 rps. Also from env NCBI_API_KEY

fallback:
  crawl4ai:
    enabled: true
    playwright_browsers_path: "browsers"     # relative to repo root
    user_data_dir: "browser-profile"         # persistent profile for Cloudflare bypass
  llm:
    enabled: true
    model: "batiai/qwen3.6-35b:q6"
    context_length: 128000                   # 64000 on <48 GiB VRAM
    max_input_tokens: 96000
    sbatch:
      account: "compgen"
      partition: "gpu"
      gpus_per_node: 1
      mem: "64G"
      time: "04:00:00"

diagnostic_output: true                       # include Slack context-block footers + upgrade nudges
diagnostics:
  upgrade_checks:
    enabled: true
    packages: [crawl4ai, ollama, playwright]
    cache_ttl_seconds: 86400
```

Complete schema is commented inline in `config/config.yaml`.

---

## Diagnostics

With `diagnostic_output: true`, every live Slack post gets a small `context`-block footer:

```
:stopwatch: Resolved via crossref  ·  1.9s  ·  DOI 10.1038/s41586-026-10326-9
:arrow_up: crawl4ai 0.8.2 → 0.9.0 (PyPI)
```

The `:arrow_up:` line only appears when `UpgradeChecker` (in `src/upgrades/version_check.py`) discovers that one of the bot's dependencies has a newer release on PyPI or GitHub Releases. Results are cached for 24 h in `data/upgrade_cache/` so this never hammers upstream.

In dry-run mode, the HTML report includes a dedicated Upgrades panel at the top plus a per-card `<details>` block with the full chain trace (step-by-step timings, crawl4ai artifact paths, LLM token counts).

### Live-run audit log

Every **live** cron fire also writes a gitignored `data/post_logs/YYYY-MM-DD-HHMM.html` with the same template as the dry-run report — one row per paper, full ChainTrace, Code & Data section mirror. Open the file in a browser after the fact to spot posts that resolved but rendered poorly (missing links, wrong publisher, `(n.d.)` citation, ...).

Controlled via `config/config.yaml`:

```yaml
diagnostics:
  post_logs:
    enabled: true
    retention_days: 30          # auto-prune older files on each run
    output_dir: "data/post_logs"
```

Set `enabled: false` to turn it off entirely.

---

## Repository layout

```
slack-paper-bot/
├── config/
│   ├── config.yaml                 # see "Configuration" above
│   └── .env                        # SLACK_BOT_TOKEN, SLACK_CHANNEL_ID, (optional) NCBI_API_KEY
├── src/
│   ├── bot.py                      # run_bot() + main() + main_dry_run()
│   ├── slack_client.py             # Slack fetch/post; accepts ChainTrace
│   ├── url_processor.py            # text → first paper URL → extractors.resolve()
│   ├── state.py                    # processed-messages dedup
│   ├── diagnostics.py              # ChainTrace, StepTiming, UpgradeAvailable
│   ├── extractors/
│   │   ├── base_extractor.py       # Locator, Resolver, AbstractEnricher, DoiResolverExtractor
│   │   ├── locators/               # URL → identifier (Nature/Cell/SD/Science/OUP/bioRxiv/arXiv/generic)
│   │   ├── resolvers/              # identifier → PaperMetadata (CrossRef/NCBI/OpenAlex/EuropePMC/arXiv)
│   │   ├── arxiv_extractor.py      # legacy HTML (flag-gated)
│   │   ├── biorxiv_extractor.py    # legacy HTML (flag-gated)
│   │   └── nature_extractor.py     # legacy HTML (flag-gated)
│   ├── llm/                        # reusable: OllamaClient, OllamaRunner, schemas
│   ├── fallback/                   # Crawl4AiFallback + LlmMetadataExtractor
│   ├── formatters/
│   │   ├── slack_formatter.py      # Block Kit + diagnostics footer
│   │   ├── html_formatter.py       # dry-run renderer (Jinja-free, PaperMetadata → HTML)
│   │   └── citation_formatter.py
│   ├── models/paper_metadata.py
│   ├── dryrun/                     # report.py + Slack-free stdout + HTML artifact driver
│   ├── upgrades/version_check.py   # PyPI + GitHub Releases polling, diskcache TTL
│   └── utils/                      # config_loader, http_client, logger
├── tests/
│   ├── unit/                       # offline, 25 tests
│   ├── integration/                # @pytest.mark.live, 7 tests over the real URLs
│   └── cassettes/                  # pytest-recording VCR cassettes (built on demand)
├── docs/
│   ├── plans/                      # /ce:plan outputs (living design docs)
│   ├── research/                   # verbatim /ce:deepen-plan research reports
│   └── references/pubmed-eutils.md # E-utilities API reference
├── .claude/skills/crawl4ai/        # project-local skill (v0.7.4 SDK reference + examples)
├── notebooks/dry_run.ipynb         # interactive pre-/ce/ notebook (still works)
├── run.py                          # cron entry + --dry-run / --lookback-hours / --open flags
├── set_cron_job.sh                 # install/remove cron entry (supports --minutes, --hours, --daily-at, --name, --remove)
├── scripts/
│   └── delete_bot_messages.py      # chat.delete wrapper: --all | --parent-ts | --reply-ts, --dry-run, --clear-state
├── browsers/                       # repo-local Playwright chromium (gitignored)
├── browser-profile/                # managed-browser profile for Cloudflare bypass (gitignored)
├── data/                           # processed_messages.json, ollama_endpoint.txt, upgrade_cache/
├── dry_runs/                       # HTML artifacts (gitignored)
├── logs/                           # rotating paper_bot.log + per-job ollama_<jobid>.{out,err}
└── pyproject.toml                  # `uv pip install -e '.[dev,fallback]'`
```

---

## Testing

Unit suite (offline, fast):

```bash
uv run pytest                      # skips live/live_gpu per pyproject addopts
```

Live integration — hits CrossRef / NCBI / OpenAlex / Europe PMC / arXiv for real:

```bash
uv run pytest -m live
```

Full GPU-backed LLM path (requires the Ollama sbatch job to be up):

```bash
uv run pytest -m live_gpu
```

---

## Adding a new publisher

Nine times out of ten, the URL already carries the DOI — no extractor work needed. Add the domain to `config/config.yaml::publishers.supported` and either the `GenericDoiLocator` (for `doi.org/*` links) or the matching publisher-specific locator picks it up.

If a publisher uses a bespoke URL shape (like Cell's PII):

1. Create `src/extractors/locators/newpub_locator.py`:

    ```python
    from ..base_extractor import Locator, ResolvedIdentifier
    import re

    class NewPubLocator(Locator):
        publisher_name = "newpub"
        domain_patterns = ["newpub.com"]
        URL_RE = re.compile(r'/articles/(doi:10\.\d+/\S+)')

        def locate(self, url):
            m = self.URL_RE.search(url)
            if not m:
                return None
            return ResolvedIdentifier(kind='doi', value=m.group(1),
                                      source_url=url, publisher_hint='newpub')
    ```

2. Add an import + instance in `src/extractors/__init__.py::_build_extractor()`.

3. Add a URL + expected-DOI row to `tests/unit/test_locators.py` and a case to `tests/integration/test_end_to_end.py`.

No resolver changes needed — CrossRef, NCBI, OpenAlex, and Europe PMC already handle every registered DOI.

---

## Plan, research, and design history

- [`docs/plans/2026-04-22-feat-doi-first-extractor-chain-plan.md`](docs/plans/2026-04-22-feat-doi-first-extractor-chain-plan.md) — the living design document that drove this refactor. Walks through the chain, the rationale for each tier, and every decision made along the way.
- [`docs/research/2026-04-22-doi-first-extractor-deepen/`](docs/research/2026-04-22-doi-first-extractor-deepen/) — verbatim reports from the parallel research agents used in the deepen pass. Covers: CrossRef / NCBI best practices (2026), crawl4ai + Playwright on HPC, Ollama structured output with Qwen3, Python API fixture-testing patterns, Slack Block Kit diagnostics.
- [`docs/references/pubmed-eutils.md`](docs/references/pubmed-eutils.md) — E-utilities API reference (eSearch / eSummary / eFetch / eLink + PMC ID Converter + search-syntax tips).
- `.claude/skills/crawl4ai/SKILL.md` — the official crawl4ai skill package (SDK reference + example scripts + tests).

---

## Troubleshooting

**`not_in_channel` on startup.** The bot isn't a member of the target channel. In Slack: `/invite @<bot-name>`.

**CrossRef returns HTTP 406 for every DOI.** Your request is missing `Accept: application/json`. The resolver handles this automatically; if you see it during development, check any custom HTTP work you've added.

**Dry-run shows "no paper URL" for a message that clearly has one.** Either the URL is filtered by `publishers.code_platforms` / `publishers.blogs` in `config.yaml`, or no locator claims its domain. Check `src/extractors/locators/__init__.py` — adding one is usually <30 LOC.

**`ollama ps` shows CONTEXT < 128000 or PROCESSOR not 100% GPU.** Your GPU doesn't have enough VRAM for the configured context. Either lower `fallback.llm.context_length` to 64000 (the docs.ollama.com agent-minimum), or allocate a larger GPU via `fallback.llm.sbatch.gpus_per_node: N` or `--constraint=...` in the sbatch block.

**`unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q8_K_XL` won't load.** Known issue — Ollama can't handle the mmproj vision-tower split. Use `batiai/qwen3.6-35b:q6` (default) or `gemma4:26b-a4b-it-q8_0`.

**Cell / ScienceDirect / Science returns HTTP 403.** Doesn't matter for the happy path — the bot resolves those URLs via CrossRef `alternative-id` (Cell PII → DOI) and never touches the paywalled HTML. If crawl4ai ever needs to fetch one of these pages, bootstrap the persistent profile with:

```bash
.venv/bin/crwl profiles   # interactive; walks through creating `browser-profile/`
```

---

## License

MIT
