# Design decisions & rationale

Long-form explanations of *why* this bot is shaped the way it is. The main [README](README.md) stays action-oriented (install, run, operate); this file is the design diary you turn to when the behavior surprises you.

## Contents

- [Resolution chain: DOI-first, scraping last](#resolution-chain-doi-first-scraping-last)
- [sbatch-per-message architecture](#sbatch-per-message-architecture)
- [Local LLM fallback — crawl4ai + Ollama](#local-llm-fallback--crawl4ai--ollama)
  - [Model choice](#model-choice)
  - [How the GPU job gets started](#how-the-gpu-job-gets-started)
  - [Native `/api/chat` over OpenAI-compat](#native-apichat-over-openai-compat)
  - [Qwen3 "thinking mode" gotcha](#qwen3-thinking-mode-gotcha)
- [Slack output: Block Kit + multi-paper layouts](#slack-output-block-kit--multi-paper-layouts)
- [Code & Data enrichment](#code--data-enrichment)
- [Post logs & audit](#post-logs--audit)
- [State model & concurrency](#state-model--concurrency)
- [Full configuration schema](#full-configuration-schema)

---

## Resolution chain: DOI-first, scraping last

For every paper URL the bot runs a **Locator → Resolver(s) → Enricher(s)** pipeline before ever considering HTML scraping:

1. **Locator** (publisher-specific, small): pick the identifier out of the URL. Most publishers already expose the DOI in the path; Cell-family URLs encode a PII that CrossRef resolves via `alternative-id`.
2. **Resolver chain**: CrossRef → arXiv API → OpenAlex → Europe PMC → NCBI E-utilities. First-hit-wins per field, so an early resolver that lacks the abstract can still contribute title + authors while a later one fills the gap.
3. **Enrichers**: fill remaining holes (typically the abstract — CrossRef's JATS XML strips are noisy; NCBI/OpenAlex plain text is cleaner).
4. **Legacy HTML extractors** (flag-gated, default off): BeautifulSoup scrapers for arXiv/bioRxiv/Nature. Kept for paranoia but we've yet to need them.
5. **crawl4ai + LLM fallback**: last-resort. See below.

**Why this ordering.** Structured APIs give us stable fields, fast responses, and no Cloudflare theater. CrossRef alone covers ~90% of what we hit; NCBI + OpenAlex cover almost everything biomedical; Europe PMC catches PPR preprint DOIs. Scraping only happens when every structured tier has missed — and even then, the LLM extractor runs against crawl4ai's pruned Markdown rather than raw HTML.

**Architecture diagrams** live under [`docs/diagrams/`](docs/diagrams/) — start with [`01-system-overview.md`](docs/diagrams/01-system-overview.md) for the end-to-end flow and [`02-doi-first-chain.md`](docs/diagrams/02-doi-first-chain.md) for the resolver detail.

---

## sbatch-per-message architecture

The bot runs on shared HPC submit nodes where long-running chromium processes are bad citizenship. Since the 2026-04-22 refactor the cron entry point (`run.py`) runs in two modes:

- **Dispatcher** (submit node, default). Holds a `flock` on `data/dispatcher.lock`, fetches recent Slack messages, and submits one sbatch worker job per unprocessed parent message with paper URLs. Does zero crawling, LLM, or HTTP resolver work itself.
- **Worker** (`run.py --only-parent-ts TS`, compute node). Processes exactly that parent message end-to-end (resolve, post, audit log, mark done). One sbatch per Slack parent — not per paper (fan-out would be wasteful since posts within a parent are serialized by thread anyway) and not per cron fire (one slow paper would block the rest).

**Concurrency guarantees.**
- Single dispatcher at a time via `flock`; overlapping cron fires exit 0.
- Per-worker chromium profile under `$TMPDIR/paperbot-browser-profile-$SLURM_JOB_ID` so concurrent workers never share NFS state.
- Stale `in_flight` entries (worker crashed / OOM / SLURM-killed) are reclaimed by the next dispatcher after `slurm.worker.time_min + grace_extra_min` minutes, and their stale `job_id` is `scancel`'d as belt-and-suspenders.

**Full flow:** see [`docs/diagrams/07-dispatcher-worker.md`](docs/diagrams/07-dispatcher-worker.md). Design conversation: [`docs/brainstorms/2026-04-22-sbatch-per-message-worker-brainstorm.md`](docs/brainstorms/2026-04-22-sbatch-per-message-worker-brainstorm.md) + [`docs/plans/2026-04-22-feat-sbatch-per-message-worker-plan.md`](docs/plans/2026-04-22-feat-sbatch-per-message-worker-plan.md).

**Why sbatch-from-sbatch is OK here.** When the worker needs the LLM fallback it `sbatch`es an Ollama GPU job from inside its own compute-node job. That's a standard SLURM pattern (workflow engines like snakemake/nextflow rely on it). The restriction you sometimes hear about — "can't sbatch from srun" — applies to *interactive* `srun` allocations, not `sbatch` scripts.

---

## Local LLM fallback — crawl4ai + Ollama

When every structured-API tier misses, the worker spins up headless Chromium via [crawl4ai](https://docs.crawl4ai.com/), takes the `fit_markdown` result, and hands it to a local LLM on an HPC GPU node. First we try `JsonCssExtractionStrategy` on `citation_*` `<meta>` tags (free, no LLM). Only if *that* misses does the full LLM path run.

### Model choice

Default: [`batiai/qwen3.6-35b:q6`](https://ollama.com/batiai/qwen3.6-35b) on [Ollama](https://ollama.com). This is a text-only repacking of `Qwen/Qwen3.6-35B-A3B` that works correctly with Ollama.

**Why not [unsloth/Qwen3.6-35B-A3B-GGUF](https://huggingface.co/unsloth/Qwen3.6-35B-A3B-GGUF)?** That variant ships the mmproj vision tower as a separate file, which Ollama currently can't consume on the same model tag. Documented backup if `batiai` ever goes stale: `gemma4:26b-a4b-it-q8_0`.

Change via `config.yaml`:

```yaml
fallback:
  llm:
    model: "batiai/qwen3.6-35b:q6"
    context_length: 128000
    kv_cache_type: "q8_0"       # halves KV-cache VRAM at 128k
```

### How the GPU job gets started

Point the bot at your project-local Ollama install via `OLLAMA_SCRIPTS_DIR` in `config/.env` (or the `fallback.llm.ollama_scripts_dir` config key as a fallback). That directory should carry:

- `start_ollama.sh` (auto-shutdown after configurable idle window)
- `bin/ollama` (CLI)
- `models/` (gets populated on first `ollama pull`)

On the first fallback invocation of a run:

1. `OllamaRunner.ensure_available()` pings the cached endpoint (`data/ollama_endpoint.txt`).
2. If nothing is reachable, it submits a fresh sbatch whose script:
    - `SBATCH --partition=gpu --gpus-per-node=1 ...` (see `fallback.llm.sbatch` config)
    - exports `OLLAMA_KV_CACHE_TYPE=q8_0`, `OLLAMA_CONTEXT_LENGTH=128000`
    - runs `start_ollama.sh`
    - writes the compute-node URL to `data/ollama_endpoint.txt`
    - `ollama pull` the model (cached across runs)
    - warmup `/api/generate` call to force the model into VRAM
    - guards: `ollama ps` must show `100% GPU` and `CONTEXT ≥ configured`
3. Bot polls `/api/tags` until the endpoint answers, then issues `/api/chat` with `format=<JSON Schema>`, `think=False`, `options.num_ctx=<context_length>`.

Subsequent calls within the idle window reuse the same GPU job. Under the sbatch-per-message model multiple workers can share one Ollama instance via the same `data/ollama_endpoint.txt`.

### Native `/api/chat` over OpenAI-compat

Ollama's OpenAI-compat `/v1/chat/completions` with `response_format={"type":"json_schema",...}` is only partially implemented ([ollama#10001](https://github.com/ollama/ollama/issues/10001)). The native `/api/chat` endpoint with `format=<schema>` constrains decoding against the schema grammar *server-side* — materially more reliable for Qwen3 variants.

### Qwen3 "thinking mode" gotcha

Qwen3.x defaults to thinking-on and emits a `<think>…</think>` prefix that breaks schema-constrained decoding ([ollama#14617](https://github.com/ollama/ollama/issues/14617)). The client sets `think=False` per request AND defensively regex-strips any leaked `<think>` block before `json.loads`, because `think=False` is sometimes disregarded on certain Qwen3 builds. Belt-and-suspenders; don't remove the strip.

---

## Slack output: Block Kit + multi-paper layouts

The bot posts via Slack Block Kit, not plain text, so the reply renders richly on every client. A typical single-paper reply carries:

```
📄 Research Paper
   ────────────────────────────────────────
   *Title*
   👥  Authors (Year)
   📝  _Abstract…_
   🔗  • DOI: doi.org/... | • Paper: View on <publisher>
   🔧  *Code & Data*
       Code: • github.com/org/repo
       Data: • zenodo.org/... — <label>
   📚  Citation (APA 7th)
       ```Author, A. (Year). Title. Journal, vol, pp–pp.```
   ⏱ Resolved via crossref · 1.9s · DOI 10.1038/s...
   ⬆ crawl4ai 0.8.2 → 0.9.0 (PyPI)
```

### Multi-paper posts

When a Slack message carries multiple paper links (a "15 Papers That Changed AI" list, or a LinkedIn digest), the bot resolves them all in source order and renders via one of three layouts chosen by `slack.multi_paper_layout`:

| Layout | Shape | Best for |
|---|---|---|
| **`chunked`** (default) | Full cards, N per threaded reply. 10 papers @ 4/reply → 3 replies. | Normal channels — all info, few notifications. |
| **`compact`** | One reply; 1–2 lines per paper (title + optional Code & Data). | Link-dumps you don't want to spam. |
| **`per_paper`** | One full reply per paper. | Quiet channels. |

Cap via `slack.max_papers_per_post` (default 10). Overflow papers get a `+N skipped` note naming the URLs.

### Why abstract is never truncated

The bot previously cut abstracts at 500 chars + `…`. That surprised users when the rest of the abstract was load-bearing. We now render the full abstract in a single Slack section block. Slack may collapse very long abstracts behind "Show more"; users collapse/expand as needed. Splitting into sub-blocks was tried and reverted — it produced worse visual clutter in multi-paper threads without fully defeating the collapse.

---

## Code & Data enrichment

For every resolved paper, the `CodeDataEnricher` walks three source tiers looking for shared code/data URLs:

1. **Europe PMC fulltext** (XML) — biomedical PMCIDs only.
2. **arXiv ar5iv** (scoped to `<article class="ltx_document">` to skip ar5iv's own footer).
3. **crawl4ai page** — falls back to `meta.url`. For bioRxiv/medRxiv landing pages (which show only the abstract), the URL is rewritten from `/content/<doi>v1` to `/content/<doi>v1.full` because the Data-and-Code-Availability section lives in the full-text body. Same rewrite pattern handles `arxiv.org/pdf/<id>` → `/abs/<id>` (chromium can't render PDFs).

Discovered URLs are classified by platform (GitHub/GitLab/Bitbucket/Codeberg/HuggingFace/Zenodo/figshare/Dryad/OSF/Synapse), filtered by an infrastructure-repo blocklist (so `github.com/dginev/ar5iv`, `tensorflow/tensor2tensor`, and similar scholarly-chrome URLs never surface), HEAD-validated with a 30-day diskcache, and labeled heuristically first. Data links without a heuristic label get an LLM pass via the same Ollama endpoint used for metadata fallback.

See [`docs/diagrams/03-code-data-enricher.md`](docs/diagrams/03-code-data-enricher.md) for the pipeline.

---

## Post logs & audit

Dry-run mode has always produced an HTML report under `dry_runs/`. The same template now also writes a **live-run** artifact:

- Each worker writes `data/post_logs/<YYYY-MM-DD-HHMM>-<parent_ts>.html` (gitignored).
- Contents mirror the dry-run card: full paper render + ChainTrace + Code & Data mirror + diagnostics.
- Auto-pruned on every run after `diagnostics.post_logs.retention_days` (default 30 days).

Use it to audit what the bot actually posted — especially handy when a Slack message renders oddly (missing Code & Data, wrong publisher, `(n.d.)` citation) and you want to see the full chain trace without turning on debug logging.

---

## State model & concurrency

`data/processed_messages.json` (gitignored) tracks every parent Slack timestamp as:

```json
{
  "last_run": "...",
  "last_oldest_ts": "...",
  "messages": {
    "<ts>": {
      "state":  "in_flight | done",
      "since":  "ISO timestamp",
      "job_id": "SLURM id or null"
    }
  }
}
```

Pre-refactor state files (flat `processed_messages: [...]`) auto-migrate on first load — every prior entry is stamped `done` with `since=last_run`, conservatively preventing re-posts.

**Dispatcher is the only state writer from the submit node; each worker is the only writer for its own parent ts.** Concurrency is protected by:

- `flock(data/dispatcher.lock, LOCK_EX|LOCK_NB)` — one dispatcher at a time.
- `state.claim(ts)` returns False for entries already `in_flight` or `done`. It's always called before sbatch.
- Stale-reclaim: entries older than `time_min + grace_extra_min` are released (and their old job `scancel`'d) by the next dispatcher fire.

---

## Full configuration schema

Everything is in [`config/config.yaml`](config/config.yaml) with inline comments per knob. Top-level sections:

| Section | Covers |
|---|---|
| `slack` | channel, threading, lookback window, multi-paper layout + cap. |
| `publishers` | supported domains and filters for blogs/code-platforms we *don't* resolve. |
| `extractors` | CrossRef/NCBI/OpenAlex/EuropePMC timeouts + mailto; legacy-HTML flags; the Code & Data enricher sub-tree. |
| `fallback` | crawl4ai settings + Ollama model/context/sbatch. |
| `slurm` | worker resource budget (time/mem/cpus/grace). |
| `dispatcher` | flock path. |
| `dryrun` | output dir for preview HTML. |
| `diagnostic_output` + `diagnostics` | upgrade checks + post-log retention. |
| `logging` | rotating log file. |
| `state` | state-file path (default `data/processed_messages.json`). |

Secrets live in `config/.env` (gitignored). See `config/.env.example` for the shape; at minimum you need `SLACK_BOT_TOKEN` + `SLACK_CHANNEL_ID`. Env vars win over config values for: `CONTACT_MAILTO`, `NCBI_API_KEY`, `OLLAMA_SCRIPTS_DIR` — so the committed config stays free of personal info.

---

## Further reading

- [`docs/plans/`](docs/plans/) — dated, living design documents per feature.
- [`docs/brainstorms/`](docs/brainstorms/) — WHAT-to-build conversations that preceded the plans.
- [`docs/research/`](docs/research/) — verbatim deepen-plan research agent outputs.
- [`docs/references/pubmed-eutils.md`](docs/references/pubmed-eutils.md) — E-utilities API cheatsheet.
- [`docs/diagrams/`](docs/diagrams/) — mermaid renders of every architectural layer.
