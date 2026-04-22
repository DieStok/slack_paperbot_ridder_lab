---
title: DOI-first extractor chain with crawl4ai+LLM fallback and dry-run mode
type: feat
status: active
date: 2026-04-22
---

# DOI-first extractor chain with crawl4ai+LLM fallback and dry-run mode

## Enhancement Summary

**Deepened on:** 2026-04-22

**Parallel research agents:** CrossRef/NCBI 2026 best-practices, crawl4ai+Playwright-on-HPC, Ollama structured output with Qwen3, Python API fixture testing (pytest-recording/VCR 8), Slack Block Kit diagnostics patterns. **New project-local skill installed:** `.claude/skills/crawl4ai/` (official v0.7.4 skill package from docs.crawl4ai.com) — use when implementing the fallback.

### Top-priority findings (must be addressed before implementation)

1. **P0 RESOLVED — use `batiai/qwen3.6-35b:q6`** (or `:iq4` on lower-VRAM GPUs). The original `unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q8_K_XL` does not work in Ollama because the GGUF ships with a separate `mmproj` vision file that Ollama doesn't wire up. **`batiai/qwen3.6-35b` is a text-only repacking** of the same upstream `Qwen/Qwen3.6-35B-A3B` (apr-15-2026 release), already published on the Ollama registry with a ChatML + tools Modelfile template, reporting `tools` and `thinking` capabilities, and documented `"think": false` support. Tags verified 2026-04-22: `:iq3` (13 GB), `:iq4` (18 GB), `:q6` (27 GB). Q8_0 is HF-only (35 GB) — if Q8 quality is required, pull via `huggingface-cli` and create a one-line Modelfile locally. **Documented backup: `gemma4:26b-a4b-it-q8_0`** — a text-only Q8 instruct quant of Google's Gemma 4 26B-A4B MoE (native 128K context, reports Tools + Thinking capabilities on Ollama). Both choices work through the same native `/api/chat` + `format=<schema>` + `think=False` call shape defined in the LLM module section. Model tag is a one-line `config.llm.model` change.
2. **Use Ollama's native `/api/chat` with `format=<JSON schema>`, not the OpenAI-compat `response_format`.** Tracking issue ollama#10001: OpenAI-compat `response_format={"type":"json_schema",...}` is ignored or partially translated depending on build. The native endpoint constrains decoding against the schema grammar and is materially more reliable for Qwen3 variants.
3. **Qwen3 thinking mode must be disabled AND defensively stripped.** Qwen3.x is thinking-on by default; emits `<think>…</think>` prefix that breaks schema-constrained JSON decoding. Set `think=False` per-request, and still regex-strip `^<think>.*?</think>\s*` from raw responses (ollama#14617, #12907, #12917 — `think=False` sometimes still leaks on Qwen3 builds).
4. **Add OpenAlex (and Europe PMC) as resolver tiers between NCBI and crawl4ai.** Both are free, unauthenticated, fast, and specifically good at the abstracts/fields CrossRef omits for Elsevier/Cell/Science. Expected effect: crawl4ai+LLM almost never fires in practice. The research agent flagged this as the single biggest-win change to the chain.
5. **Inside crawl4ai, try `JsonCssExtractionStrategy` on Google-Scholar `citation_*` meta tags BEFORE the LLM.** Every major scholarly publisher emits `meta[name=citation_title|citation_author|citation_doi|citation_abstract]`. This path is deterministic, LLM-free, free-of-cost, and covers the overwhelming majority of pages crawl4ai would reach.

### Secondary improvements incorporated

- **CrossRef:** abstract stripping via `lxml` `tostring(method="text")` (not regex). DOI content-negotiation (`Accept: application/vnd.citationstyles.csl+json` against `doi.org`) as a tier for brand-new DOIs not yet in CrossRef's search index.
- **NCBI:** obtain a free API key (3 rps → 10 rps); replace `esearch→efetch` two-step with single-call PMC ID converter (`pmc/utils/idconv/v1.0/?ids=<doi>&format=json`) for DOI→PMID.
- **Ollama memory:** enable `OLLAMA_KV_CACHE_TYPE=q8_0` (Unsloth reports lossless) to roughly halve KV-cache VRAM at 128k; cap `num_predict=2048` so generation can't run away.
- **crawl4ai install:** use `crawl4ai-setup` (wraps Playwright install). Skip `--with-deps` on HPC (needs sudo); install system libs via conda. Redirect browsers to shared storage via `PLAYWRIGHT_BROWSERS_PATH=/hpc/compgen/users/dstoker/playwright-browsers`. Add `--disable-dev-shm-usage --no-sandbox` to Chromium args for cluster compatibility.
- **crawl4ai Cloudflare:** use `BrowserConfig(use_managed_browser=True, user_data_dir=/hpc/compgen/users/dstoker/paperbot-profile)` with a one-time interactive profile bootstrap; consider `stealth=True` or Patchright-backed backend if vanilla still 403s.
- **Tests:** adopt `pytest-recording` + VCR.py 8.1 cassettes for offline unit tests (replaces hand-rolled JSON fixtures). Keep `@pytest.mark.live` suite for weekly integration. Default `addopts = "-m 'not live'"` in `pyproject.toml`.
- **Dry-run HTML:** render `PaperMetadata` directly via a Jinja template (new `src/formatters/html_formatter.py`) instead of re-parsing Block Kit JSON. Higher fidelity to intent, decoupled from Slack spec drift.
- **Diagnostics:** pragmatic middle ground — show `DOI + extraction path` in always-visible context footer; hide timing/tokens/artifact paths behind a "Details" button that triggers an ephemeral response via `response_url` (avoids channel noise for readers who don't care).

---

## Overview

Replace the per-publisher BeautifulSoup scrapers with a uniform **URL → identifier → authoritative API** chain. Identifiers are the DOI (for journals) or arXiv ID (for preprints). Bibliographic metadata comes from CrossRef; clean abstracts come from NCBI E-utilities (PubMed). When this chain fails, the bot falls through to legacy HTML extractors (optional, flag-gated), then to a headless-browser fetch via **crawl4ai**, and finally to a **local LLM running on an HPC GPU node via Ollama** that takes the page markdown and returns a structured `PaperMetadata`. The LLM module is built as a standalone package so it can be reused for future summarization work.

This plan also adds a **dry-run mode** (`run.py --dry-run`) that traverses the same pipeline but, instead of posting to Slack, prints a per-message table to stdout and writes a timestamped HTML artifact under `dry_runs/` that visually renders every would-be Block Kit reply next to a deeplink to its parent message.

## Problem statement

Current state (`src/extractors/{arxiv,biorxiv,nature}_extractor.py` + `src/extractors/__init__.py:21`):

- Each publisher gets a hand-written BeautifulSoup scraper (~200–350 LOC each) that reads meta tags and CSS selectors. When a publisher redesigns its page, extraction silently degrades until someone notices a missing field.
- Only arXiv/bioRxiv/medRxiv/Nature are supported. Cell, Science, Oxford are listed in `config/config.yaml:21-23` under `publishers.supported` but have no extractor registered (dead config).
- Cell (`cell.com`) and ScienceDirect (`sciencedirect.com`) return **HTTP 403 Cloudflare** against plain `requests` calls. URLs from those publishers carry a **PII** (e.g., `S0092-8674(26)00174-1`) but no DOI, so there is nothing to parse offline.
- The codebase has no LLM integration — this plan introduces one as a separate module so future features (e.g., paper summarization) can share it.
- There is no automated dry-run; reviewers rely on `notebooks/dry_run.ipynb`, which is not scriptable from cron or CI.

## Prototype validation — all 6 real fyi-papers URLs

Ran the DOI-first pipeline against the URLs you supplied, on 2026-04-22. All six resolve to correct structured metadata with zero HTML scraping:

| # | URL | Path taken | Identifier | Title | Authors | Abstract |
|---|---|---|---|---|---|---|
| 1 | `arxiv.org/abs/2604.01949` | `citation_arxiv_id` meta + URL regex → arXiv API | arXiv `2604.01949` | (to be fetched from `export.arxiv.org/api`) | — | arXiv API |
| 2 | `doi.org/10.64898/2026.04.04.715328` | DOI in URL path | `10.64898/2026.04.04.715328` | "Genetic background shapes AI-predicted variant effects" | 12 | NCBI 1161 chars (PMID 41993283). CrossRef returned a record despite the novel `10.64898` prefix (new preprint registrar). |
| 3 | `nature.com/articles/s41586-026-10326-9` | URL pattern `s41586-...` → `10.1038/...`, or `citation_doi` meta | `10.1038/s41586-026-10326-9` | "Multiomics and deep learning dissect regulatory syntax in human development" | 21 | NCBI 1571 chars (PMID 41951735) |
| 4 | `academic.oup.com/bioinformatics/.../btag109/8513493` | DOI in URL (strip trailing numeric manuscript id) | `10.1093/bioinformatics/btag109` | "Predicting antibody–antigen affinity with a dual-level representation model" | 9 | NCBI 1265 chars (PMID 41808445) |
| 5 | `cell.com/cell/fulltext/S0092-8674(26)00174-1` | **PII → CrossRef `alternative-id` filter** after punctuation strip (`S0092-8674(26)00174-1` → `S0092867426001741`) scoped by ISSN `0092-8674` | `10.1016/j.cell.2026.02.009` | "Bringing the genetically minimal cell to life on a computer in 4D" | (via CR) | NCBI (PMID 41806832) |
| 6 | `sciencedirect.com/science/article/pii/S2405471226000165` | PII → CrossRef alternative-id, ISSN `2405-4712` (Cell Systems) | `10.1016/j.cels.2026.101534` | "From modality-specific to compositional foundation models for cell biology" | (via CR) | Not in PubMed — strip JATS tags from CrossRef abstract |

**Key finding:** Cell and ScienceDirect are paywalled/Cloudflare-walled, but we never need to touch their HTML. The PII in the URL + CrossRef's `alternative-id` filter is sufficient. For the 6 URLs above, **crawl4ai + LLM fallback is never needed** — but it remains the safety net for unknown publishers and future edge cases.

## Proposed solution — fallback chain

```
┌──────────────────────────────────────────────────────────────────────────┐
│ url_processor.process_message(text)                                      │
│   │                                                                      │
│   └─► pick first non-code/blog URL, follow redirects                     │
│        │                                                                 │
│        ▼                                                                 │
│  [extractors.resolve(url)]        ←── new single entry point             │
│        │                                                                 │
│   1.  Identifier locator (publisher-specific, tiny):                     │
│       • parse URL pattern → DOI                                          │
│       • OR fetch page + read one meta tag → DOI                          │
│       • OR extract PII + call CrossRef alt-id search → DOI               │
│       • OR extract arXiv ID (preprint path)                              │
│        │                                                                 │
│   2a. CrossRef /works/{doi}       (title/authors/journal/date)           │
│        │   • on 404 for brand-new DOIs, try 2b first                     │
│        │                                                                 │
│   2b. DOI content negotiation  (fallback for too-new DOIs)               │
│        → GET https://doi.org/{doi}                                       │
│          Accept: application/vnd.citationstyles.csl+json                 │
│        │                                                                 │
│   3.  NCBI enrichment (PubMed):  DOI → PMID via PMC ID Converter         │
│        → efetch XML → clean `<AbstractText>` sections                    │
│        │                                                                 │
│   4.  OpenAlex  (api.openalex.org/works/doi:{doi})                       │
│        → fills any fields still missing; especially abstracts for        │
│          Elsevier / Cell / Science / Springer records where CrossRef     │
│          has no abstract field.  Free, no auth.                          │
│        │                                                                 │
│   5.  Europe PMC (biomedical-only)                                       │
│        → last structured tier; very strong abstract coverage.            │
│        │                                                                 │
│   6.  (optional) Legacy HTML extractor — only if `use_legacy_html=true`  │
│        for this publisher                                                │
│        │                                                                 │
│   7.  Crawl4AI fallback (headless Playwright via                         │
│        `.claude/skills/crawl4ai/` reference skill):                      │
│       • first: JsonCssExtractionStrategy on `meta[name^=citation_*]`     │
│         — deterministic, LLM-free, works on most scholarly pages         │
│       • else: markdown via PruningContentFilter → LLM                    │
│        │                                                                 │
│   8.  LLM enricher (src/llm):                                            │
│       → Ollama native /api/chat with `format=<schema>`,                  │
│         `think=false`, `num_ctx={context_length}`, `num_predict=2048`    │
│       → defensive strip of <think>…</think> before json.loads            │
│       → Pydantic validate against PaperMetadata                          │
│        │                                                                 │
│   └─► PaperMetadata  (unchanged dataclass shape, consumed by formatters) │
└──────────────────────────────────────────────────────────────────────────┘

For the 6 real fyi-papers URLs, the chain terminates at step 3 (CrossRef + NCBI)
for all of them. Steps 4-8 exist as a safety net — expected fire rate <1/week.
```

### Research Insights — fallback chain

- **OpenAlex (step 4) is the single highest-value addition** from research. It covers abstracts for Elsevier/Cell/Science papers where CrossRef's abstract field is empty — removing the biggest practical reason the chain would reach crawl4ai+LLM. Same DOI-as-key contract as CrossRef; no auth; single endpoint `api.openalex.org/works/doi:{doi}`.
- **DOI content negotiation (step 2b)** fills the "just published" gap: CrossRef's search index can lag DOI registration by hours. `doi.org` with `Accept: application/vnd.citationstyles.csl+json` hits the registration agency directly.
- **PMC ID Converter** (`pmc/utils/idconv/v1.0/?ids={doi}&format=json`) collapses NCBI's `esearch + efetch` into one call when going from DOI → PMID. See `docs/references/pubmed-eutils.md`.
- **JsonCssExtractionStrategy before LLM (step 7)** — every major publisher emits Google Scholar `citation_*` meta tags. When crawl4ai fires, try CSS extraction against those first; fall through to LLM only if insufficient.

## Architecture

### New module structure

```
src/
├── extractors/
│   ├── base_extractor.py              # UPDATED: add DoiResolverExtractor base class
│   ├── __init__.py                    # UPDATED: dispatch via resolve() + DOMAIN_MAP
│   ├── locators/                      # NEW: publisher-specific DOI/ID locators
│   │   ├── nature_locator.py          # NEW
│   │   ├── cell_locator.py            # NEW  (handles cell.com + linkinghub.elsevier.com)
│   │   ├── sciencedirect_locator.py   # NEW
│   │   ├── science_locator.py         # NEW  (science.org)
│   │   ├── oup_locator.py             # NEW  (Oxford academic.oup.com)
│   │   ├── biorxiv_locator.py         # NEW  (biorxiv.org + new 10.64898 prefix)
│   │   └── arxiv_locator.py           # NEW  (returns arxiv_id not DOI)
│   ├── resolvers/                     # NEW: identifier → metadata
│   │   ├── crossref_resolver.py       # NEW  (+ DOI content-negotiation fallback for brand-new DOIs)
│   │   ├── ncbi_resolver.py           # NEW  (uses PMC ID Converter to skip esearch)
│   │   ├── openalex_resolver.py       # NEW  (fills fields CrossRef omits, esp. Elsevier abstracts)
│   │   ├── europepmc_resolver.py      # NEW  (biomedical last-tier structured resolver)
│   │   └── arxiv_resolver.py          # NEW  (export.arxiv.org/api)
│   ├── arxiv_extractor.py             # KEPT (legacy, flag-gated)
│   ├── biorxiv_extractor.py           # KEPT (legacy, flag-gated)
│   └── nature_extractor.py            # KEPT (legacy, flag-gated)
├── fallback/                          # NEW
│   ├── __init__.py
│   ├── crawl4ai_fetcher.py            # NEW: headless fetch → markdown
│   └── llm_metadata_extractor.py      # NEW: markdown + schema → PaperMetadata
├── llm/                               # NEW, reusable across future features
│   ├── __init__.py
│   ├── ollama_client.py               # NEW: HTTP client for /v1/chat/completions
│   ├── ollama_runner.py               # NEW: check endpoint, sbatch start if needed
│   └── schemas.py                     # NEW: JSON schemas for structured output
├── dryrun/                            # NEW
│   ├── __init__.py
│   ├── html_renderer.py               # NEW: Block Kit → HTML preview (+ ChainTrace details)
│   └── report.py                      # NEW: stdout table + HTML artifact
├── diagnostics.py                     # NEW: ChainTrace, StepTiming — shared by live + dry-run
├── upgrades/                          # NEW: upgrade-available checks for crawl4ai, ollama, etc.
│   ├── __init__.py
│   └── version_check.py               # NEW: PyPI + GitHub Releases polling w/ 24h diskcache
├── bot.py                             # UPDATED: --dry-run wires to dryrun.report
├── url_processor.py                   # UPDATED: call extractors.resolve()
├── formatters/
│   ├── slack_formatter.py             # UPDATED: accepts ChainTrace, appends diagnostics context block
│   ├── html_formatter.py              # NEW: PaperMetadata + ChainTrace -> HTML via Jinja (dry-run renderer)
│   └── citation_formatter.py          # unchanged
└── utils/
    └── http_client.py                 # UPDATED: polite CrossRef/NCBI headers, NCBI api_key support
run.py                                 # UPDATED: --dry-run flag parsed

tests/                                 # NEW directory
├── conftest.py                        # vcr_config fixture (filter headers, scrub secrets)
├── cassettes/                         # pytest-recording / VCR.py cassettes (offline suite)
│   ├── test_end_to_end_nature/
│   ├── test_end_to_end_cell/
│   └── ...                            # one folder per test module
├── fixtures/
│   ├── crossref/                      # hand-curated JSON responses (locator/resolver unit tests)
│   ├── ncbi/
│   ├── openalex/                      # NEW: OpenAlex response fixtures
│   ├── europepmc/                     # NEW
│   ├── arxiv/
│   └── html/                          # saved HTML for locator unit tests
├── unit/
│   ├── test_locators.py               # URL → identifier per publisher
│   ├── test_resolvers.py              # identifier → PaperMetadata
│   ├── test_crossref_abstract.py      # JATS stripping, empty fields
│   ├── test_pii_normalization.py
│   └── test_dryrun_renderer.py
├── integration/                       # pytest -m live
│   ├── test_end_to_end_nature.py
│   ├── test_end_to_end_cell.py
│   ├── test_end_to_end_science.py
│   ├── test_end_to_end_sciencedirect.py
│   ├── test_end_to_end_arxiv.py
│   ├── test_end_to_end_oup.py
│   └── test_end_to_end_biorxiv_new_prefix.py  # 10.64898 smoke test
└── fallback/
    ├── test_crawl4ai_fetch.py         # marked `live` (requires Chromium)
    └── test_llm_metadata.py           # marked `live` (requires Ollama)

config/
├── config.yaml                        # UPDATED: new sections (below)
└── .env.example                       # NEW

docs/
└── plans/2026-04-22-feat-doi-first-extractor-chain-plan.md  # THIS FILE

dry_runs/                              # NEW (gitignored)
```

### BaseClass: `DoiResolverExtractor`

Pseudocode in `src/extractors/base_extractor.py` — this replaces the current `BaseExtractor.extract()` flow:

```python
# src/extractors/base_extractor.py
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional
from ..models.paper_metadata import PaperMetadata

@dataclass
class ResolvedIdentifier:
    kind: str                 # 'doi' | 'arxiv' | None
    value: Optional[str]
    source_url: str           # canonical URL after redirects

class Locator(ABC):
    """Publisher-specific. Only job: URL -> (DOI or arxiv_id)."""
    publisher_name: str
    domain_patterns: list[str]

    @abstractmethod
    def locate(self, url: str) -> Optional[ResolvedIdentifier]:
        ...

class Resolver(ABC):
    """Identifier-type-specific. (DOI | arxiv_id) -> PaperMetadata."""
    @abstractmethod
    def resolve(self, ident: ResolvedIdentifier) -> Optional[PaperMetadata]:
        ...

class DoiResolverExtractor:
    """Top-level orchestrator. Drives the full chain."""

    def __init__(self, locators, crossref, ncbi, arxiv_api,
                 legacy_fallbacks=None, crawl4ai_fallback=None,
                 llm_fallback=None):
        self._locators = locators              # list[Locator], tried by domain match
        self._crossref = crossref
        self._ncbi = ncbi
        self._arxiv_api = arxiv_api
        self._legacy = legacy_fallbacks or {}  # dict[publisher] -> BaseExtractor
        self._crawl4ai = crawl4ai_fallback
        self._llm = llm_fallback

    def extract(self, url: str) -> Optional[PaperMetadata]:
        ident = self._locate(url)               # step 1
        meta = None
        if ident and ident.kind == 'doi':
            meta = self._crossref.resolve(ident)        # step 2
            if meta:
                self._ncbi.enrich_abstract(meta)        # step 3 (mutates in place)
        elif ident and ident.kind == 'arxiv':
            meta = self._arxiv_api.resolve(ident)       # step 2'
        if meta and meta.is_valid():
            return meta
        # step 4: legacy HTML per publisher, only if flag on
        legacy = self._legacy.get(self._publisher_for(url))
        if legacy and config.use_legacy_html_for(self._publisher_for(url)):
            meta = legacy.extract(url)
            if meta and meta.is_valid():
                return meta
        # step 5+6: headless browser + LLM (expensive, rare)
        if self._crawl4ai and self._llm:
            page = self._crawl4ai.fetch(url)
            if page:
                return self._llm.extract_metadata(page, source_url=url)
        return None
```

**Why this shape:**

- **`Locator`** is the only per-publisher code in the new world — one file, usually <50 LOC per publisher, because it only needs to find the DOI. Publishers that register new URL formats rarely change their DOI scheme.
- **`Resolver`** code is per *identifier type* (DOI vs arXiv ID), not per publisher. Three of them, total, covering every CrossRef-registered journal on Earth.
- **`extract()`** is thin and pure orchestration. Each step is swappable for tests.

### Locator examples (spec)

```python
# src/extractors/locators/nature_locator.py
class NatureLocator(Locator):
    publisher_name = "nature"
    domain_patterns = ["nature.com"]

    # Nature article URLs: https://www.nature.com/articles/s41586-026-10326-9
    #                                              ^^^^^^^^^^^^^^^^^^^^^^^^
    URL_RE = re.compile(r'/articles/([a-z]\d{4,}-\d{3}-\d{5,}-\d+)')

    def locate(self, url):
        m = self.URL_RE.search(url)
        if m:
            return ResolvedIdentifier('doi', f'10.1038/{m.group(1)}', url)
        # fallback: fetch page + read citation_doi meta
        ...
```

```python
# src/extractors/locators/cell_locator.py
class CellLocator(Locator):
    publisher_name = "cell"
    domain_patterns = ["cell.com", "linkinghub.elsevier.com"]

    # cell.com URLs embed the PII:  /cell/fulltext/S0092-8674(26)00174-1
    PII_RE = re.compile(r'/fulltext/(S\d{4}-\d{4}\(\d{2}\)\d{5}-\d)')
    # journal → ISSN map (required by CrossRef alt-id filter)
    ISSN_FOR_PATH = {
        'cell': '0092-8674',
        'chem': '2451-9294',
        'neuron': '0896-6273',
        'immunity': '1074-7613',
        # ...
    }

    def locate(self, url):
        m = self.PII_RE.search(url)
        if not m:
            return None
        pii_raw = m.group(1)
        pii_norm = re.sub(r'[^A-Za-z0-9]', '', pii_raw)
        journal = url.split('cell.com/')[1].split('/')[0]
        issn = self.ISSN_FOR_PATH.get(journal)
        doi = crossref_alt_id_search(pii_norm, issn=issn)
        return ResolvedIdentifier('doi', doi, url) if doi else None
```

```python
# src/extractors/locators/arxiv_locator.py
class ArxivLocator(Locator):
    publisher_name = "arxiv"
    domain_patterns = ["arxiv.org"]
    ARXIV_RE = re.compile(r'/(?:abs|pdf)/(\d{4}\.\d{4,6})(?:v\d+)?')

    def locate(self, url):
        m = self.ARXIV_RE.search(url)
        return ResolvedIdentifier('arxiv', m.group(1), url) if m else None
```

(Similar 20–50 LOC files for `sciencedirect_locator.py`, `science_locator.py`, `oup_locator.py`, `biorxiv_locator.py`.)

### LLM module (standalone, reusable)

Everything about LLM invocation lives under `src/llm/`. Nothing in it is paper-bot-specific, so future features (paper summarization, daily digests, question-answering over papers) can `from src.llm import OllamaClient, OllamaRunner` without pulling extractor code.

**`src/llm/ollama_runner.py`** — start/reuse Ollama on HPC:

```python
class OllamaRunner:
    def __init__(self, config):
        self.endpoint = config.llm.ollama_endpoint         # e.g., http://n1234:11434/v1
        self.endpoint_state_file = config.llm.endpoint_state_file
        self.scripts_dir = config.llm.ollama_scripts_dir   # /hpc/compgen/projects/ollama/ollama_run/analysis/dstoker
        self.sbatch_params = config.llm.sbatch             # partition, gpus, mem, time
        self.model = config.llm.model                      # hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q8_K_XL

    def ensure_available(self, timeout_s=600) -> str:
        """Return a reachable v1 endpoint. Submit sbatch only if needed."""
        if url := self._load_cached_endpoint():
            if self._ping(url):
                return url
        # submit sbatch that runs start_ollama.sh + pulls model + waits for /api/tags
        jobid = self._submit_sbatch()
        url = self._wait_for_endpoint(jobid, timeout_s)    # polls state file
        self._cache_endpoint(url)
        return url
```

The sbatch script the runner writes (templated into `$TMPDIR`) will roughly be:

```bash
#!/bin/bash
#SBATCH --job-name=paperbot_ollama
#SBATCH --account=compgen
#SBATCH --partition=gpu
#SBATCH --gpus-per-node=1
#SBATCH --time=04:00:00
#SBATCH --mem=64G
#SBATCH --cpus-per-task=8
#SBATCH --output=logs/ollama_%j.out

cd /hpc/compgen/projects/ollama/ollama_run/analysis/dstoker

# CRITICAL: context length must be large enough for full-page markdown from crawl4ai.
# docs.ollama.com/context: default is 4k on <24GiB VRAM, 32k on 24-48GiB, 256k on >=48GiB;
# agent/web workloads should use at least 64000. We default to 128000 (see config).
# Exported BEFORE start_ollama.sh so the spawned `ollama serve` inherits it
# (propagates through the nohup in start_ollama.sh:157).
export OLLAMA_CONTEXT_LENGTH={llm.context_length}   # templated from config, default 128000

# KV-cache quantization: halves the VRAM cost of the KV cache at 128k context.
# Unsloth reports q8_0 as lossless for this model family. Without this, a 35B-A3B
# Q8 model + 128k context + activations can tip past 60 GB VRAM. See research:
# docs/research/2026-04-22-doi-first-extractor-deepen/ollama-qwen3-structured-output.md
export OLLAMA_KV_CACHE_TYPE=q8_0

./start_ollama.sh

# Publish endpoint URL so the paper-bot runner can read it
echo "http://$(hostname -s):11434/v1" > /path/from/config/ollama_endpoint.txt

# Pull model if missing, then block (idle timeout in start_ollama.sh handles shutdown)
./bin/ollama pull hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q8_K_XL

# Fire one warmup request to force the model to load into GPU memory NOW, so the
# context slot is actually allocated. Without this, `ollama ps` reports nothing
# (the model is lazy-loaded on first request) and the guard below false-negatives.
curl -s http://127.0.0.1:11434/api/generate \
  -d "{\"model\":\"hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q8_K_XL\",\"prompt\":\"hi\",\"stream\":false,\"options\":{\"num_ctx\":{llm.context_length},\"num_predict\":1}}" >/dev/null

# Verify the server actually loaded the model at the intended context length.
# `ollama ps` shows CONTEXT column; fail fast if it's wrong so we don't silently
# truncate crawl4ai markdown and hand the LLM a half-page. Also fail if model
# ended up on CPU (PROCESSOR column not '100% GPU') — a strong signal VRAM is
# insufficient for the requested context_length.
./bin/ollama ps | tee /dev/stderr | awk 'NR>1 {
    ctx = $(NF-1)+0
    if (ctx < {llm.context_length}) { print "FAIL: context " ctx " < {llm.context_length}"; exit 1 }
    if (index($0, "100% GPU") == 0) { print "FAIL: model offloaded to CPU — allocate more VRAM or reduce context_length"; exit 2 }
}'

wait
```

**Per-request override (defense in depth).** Even with `OLLAMA_CONTEXT_LENGTH` set server-side, `OllamaClient` also passes `"options": {"num_ctx": config.llm.context_length}` on each `/v1/chat/completions` request. This way, if someone restarts the server without the env var, individual requests still get the right context window (Ollama respects per-request `num_ctx`).

**`src/llm/ollama_client.py`** — HTTP client to Ollama's **native `/api/chat`** endpoint (not the OpenAI-compat `/v1/chat/completions`). Key reasons (see `docs/research/2026-04-22-doi-first-extractor-deepen/ollama-qwen3-structured-output.md`):

- The OpenAI-compat `response_format={"type":"json_schema",...}` is not fully supported by Ollama as of 2026 (tracking issue ollama#10001); it's either ignored or partially translated.
- The native endpoint's `format=<JSON schema>` field constrains decoding against the schema grammar server-side — materially more reliable for Qwen3 variants.
- Supports the `think` field needed to disable Qwen3 thinking mode.

Call shape (what the client actually sends):

```python
# src/llm/ollama_client.py
resp = ollama.Client(host=endpoint).chat(
    model=config.llm.model,
    messages=[{"role":"system","content":SYS}, {"role":"user","content":md}],
    format=PaperMetadata.model_json_schema(),
    think=False,                                   # disable Qwen3 thinking prefix
    options={
        "temperature": 0.0,
        "num_ctx": config.llm.context_length,      # per-request override; server-side env is the ceiling
        "num_predict": 2048,                       # hard cap — default 128 is too short, -1 runs away
    },
)
# Defensive: strip leaked <think>...</think> (ollama#14617, #12907, #12917)
raw = re.sub(r"^<think>.*?</think>\s*", "", resp.message.content, flags=re.S)
paper = PaperMetadata.model_validate_json(raw)
```

**`src/llm/schemas.py`** — houses the JSON schema for `PaperMetadata` so the fallback LLM call returns deterministic structured output:

```python
PAPER_METADATA_SCHEMA = {
  "type": "object",
  "required": ["title", "authors"],
  "properties": {
    "title":    {"type": "string"},
    "authors":  {"type": "array", "items": {"type": "string"}},
    "abstract": {"type": "string"},
    "doi":      {"type": ["string", "null"]},
    "publication_date": {"type": ["string", "null"]},
    "journal":  {"type": ["string", "null"]},
  },
}
```

### Research Insights — LLM module

- **P0 — model compatibility.** `unsloth/Qwen3.6-35B-A3B-GGUF` cannot currently be served by Ollama out-of-the-box (mmproj vision file split). Phase 2 starts with picking one of: (a) a text-only repackaging from the Ollama registry (e.g., `batiai/qwen3.6-35b:q6`), (b) serving Unsloth's GGUF via `llama-server` with `--mmproj` and pointing the client at its OpenAI-compat surface, or (c) swapping to a model with native Ollama support (`qwen3:32b`, `qwen2.5:32b-instruct-q8_0`). Make this a one-line config change so we can iterate.
- **Disable Qwen3 thinking mode AND strip defensively.** Qwen3.x emits `<think>…</think>` before the JSON body by default. Schema-constrained decoding only kicks in when JSON starts, so the think block leaks tokens (and occasionally inflates beyond `num_predict`). Set `think=False` per request AND regex-strip from responses (ollama#14617/#12907/#12917 — `think=False` is not fully reliable on all Qwen3 builds).
- **Paste the schema into the system prompt as text** alongside passing `format=<schema>`. Grammar constrains shape; the prompt grounds semantics ("doi matches `10\..+/.+`", "publication_date is ISO 8601", "use null if unknown — never fabricate"). Recommended by docs.ollama.com.
- **KV-cache quantization.** Enable `OLLAMA_KV_CACHE_TYPE=q8_0` in the sbatch env (~halves KV-cache VRAM at 128k; Unsloth calls it lossless). Without this, 128k context on a 35B-A3B Q8 model is ~60+ GB combined weights+KV+activations — tight even on 80 GB cards.
- **Silent truncation** is real: if input tokens exceed `num_ctx`, Ollama clips server-side with only a debug log. Count tokens in our client and raise a `LLMError` before sending, rather than trusting the server.
- **Temperature 0 is not bitwise deterministic** with Qwen3.6 on Ollama (MoE routing + non-deterministic CUDA reductions). It's still reproducible enough for QA. Use `0.0`, not `0.1`.
- **Retry loop on validation failure.** Attempt 1 at temp 0; on Pydantic `ValidationError`, attempt 2 at temp 0.2 and feed the validation error back as a user message ("previous response failed: {err}. Fix and return corrected JSON."); on second failure, truncate markdown to first 8k tokens and retry; on third failure, return whatever the legacy HTML extractor produced (if any) and log.

Verbatim research: `docs/research/2026-04-22-doi-first-extractor-deepen/ollama-qwen3-structured-output.md`.

### crawl4ai fallback (Phase 2 only)

**Reference:** the project-local skill at `.claude/skills/crawl4ai/` (installed 2026-04-22 from `docs.crawl4ai.com/assets/crawl4ai-skill.zip`) ships the current SDK reference and example scripts — the agent implementing Phase 2 should load this skill.

```python
# src/fallback/crawl4ai_fetcher.py — v0.8.x idiomatic shape
from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig, CacheMode
from crawl4ai.content_filter_strategy import PruningContentFilter
from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator
from crawl4ai.extraction_strategy import JsonCssExtractionStrategy

CITATION_META_SCHEMA = {
  "name": "citation_meta",
  "baseSelector": "head",
  "fields": [
    {"name":"title",    "selector":"meta[name=citation_title]",    "type":"attribute","attribute":"content"},
    {"name":"authors",  "selector":"meta[name=citation_author]",   "type":"attribute","attribute":"content","multiple":True},
    {"name":"doi",      "selector":"meta[name=citation_doi]",      "type":"attribute","attribute":"content"},
    {"name":"abstract", "selector":"meta[name=citation_abstract]", "type":"attribute","attribute":"content"},
    {"name":"journal",  "selector":"meta[name=citation_journal_title]", "type":"attribute","attribute":"content"},
    {"name":"date",     "selector":"meta[name=citation_publication_date]", "type":"attribute","attribute":"content"},
  ],
}

async def fetch_structured(url: str, cfg) -> tuple[Optional[dict], Optional[str]]:
    """Returns (parsed_citation_meta_dict | None, fit_markdown | None).
    Caller: try the citation_meta dict first; only invoke the LLM on fit_markdown if meta is insufficient.
    """
    browser_cfg = BrowserConfig(
        headless=True,
        use_managed_browser=True,                      # Cloudflare bypass with persistent profile
        user_data_dir=cfg.user_data_dir,               # /hpc/compgen/users/dstoker/paperbot-profile
        stealth=True,                                  # plus undetected_mode if needed
        extra_args=["--disable-dev-shm-usage", "--no-sandbox"],  # HPC /dev/shm + user-namespace sandbox
    )
    run_cfg = CrawlerRunConfig(
        cache_mode=CacheMode.BYPASS,
        extraction_strategy=JsonCssExtractionStrategy(CITATION_META_SCHEMA),
        markdown_generator=DefaultMarkdownGenerator(
            content_filter=PruningContentFilter(threshold=0.48, threshold_type="dynamic", min_word_threshold=5)
        ),
        page_timeout=cfg.timeout_s * 1000,
    )
    async with AsyncWebCrawler(config=browser_cfg) as crawler:
        r = await crawler.arun(url=url, config=run_cfg)
    if not r.success:
        return None, None
    meta = json.loads(r.extracted_content)[0] if r.extracted_content else None
    return meta, r.markdown.fit_markdown
```

### Research Insights — crawl4ai

- **HPC install (no sudo).** Skip `--with-deps`. Use `crawl4ai-setup` (wraps `playwright install`, v0.8.x preferred). Install system libs via conda (`nss`, `nspr`, `alsa-lib`, `at-spi2-atk`, `cups-libs`, `libxkbcommon`, `libxcomposite`, `libxdamage`, `libxrandr`, `mesa-libgbm`, `pango`, `libdrm`, `fontconfig`, `dejavu-fonts`). Redirect browser downloads to shared storage: `export PLAYWRIGHT_BROWSERS_PATH=/hpc/compgen/users/dstoker/playwright-browsers` both at install time and at runtime.
- **Cloudflare on Cell / ScienceDirect / Science.** Vanilla Playwright still 403s. The reliable unlock is `BrowserConfig(use_managed_browser=True, user_data_dir=...)` with a persistent profile — bootstrap once interactively via `crwl profiles`, commit the path into config (pointing inside `/hpc/compgen/users/dstoker/`, not `~/`). Add `stealth=True` and, if still blocked, swap the backend for Patchright.
- **JsonCssExtractionStrategy on `citation_*` meta tags first, LLM only on long tail.** Every major publisher (Nature, Cell, Science, PLOS, Frontiers, MDPI, OUP, Elsevier) emits Google Scholar citation meta. When it fills all required `PaperMetadata` fields, skip the LLM entirely. Saves GPU cost and latency.
- **`result.markdown.fit_markdown`** (from `PruningContentFilter`) drops 10-30k token raw pages to ~1-3k, perfectly scoped for the LLM prompt. Use `fit_markdown`, not `result.markdown`.
- **Ethical posture.** Cell / ScienceDirect TOS directs scrapers to Elsevier's TDM API (key required). DOI-registered bibliographic data is legitimately free via CrossRef / OpenAlex / Europe PMC; the fact that CrossRef+NCBI+OpenAlex+EuropePMC cover almost every paper means crawl4ai fires only for edge cases — this is the right posture.
- **API drift to know:** crawl4ai v0.8.x removed `css_selector` / `word_count_threshold` / `bypass_cache` as direct `arun()` kwargs; they live in `CrawlerRunConfig`. `CacheMode` replaces the old `bypass_cache` bool. `result.tables` replaced `result.media['tables']`. `file://` URLs rejected (LFI fix).
- **SLURM resources per call:** `--cpus-per-task=2 --mem=4G --time=00:10:00 --gres=tmpspace:5G`. Chromium cold-start dominates.

Verbatim research: `docs/research/2026-04-22-doi-first-extractor-deepen/crawl4ai-playwright-hpc.md`. Reference skill: `.claude/skills/crawl4ai/SKILL.md`.

### Dry-run mode (Phase 3)

**Trigger:** `python run.py --dry-run [--lookback-hours=24] [--open]`

- Calls a new `run_bot(mode='dryrun')` branch in `bot.py`.
- Fetches messages exactly like the live run, including dedup check against `processed_messages.json` (but **never updates** the state file in dry-run).
- For each message that would be posted: runs the full resolver chain and collects:
  - `channel_id`, `message_ts`, `message_permalink` (via `chat.getPermalink` API — new Slack scope NOT needed, already covered by `channels:history`)
  - Parent message text (truncated to 200 chars)
  - Resolved identifier + which step in the chain produced metadata (CrossRef / NCBI / legacy / crawl4ai+LLM / failed)
  - Would-post `PaperMetadata`
  - Rendered Block Kit JSON
- **Stdout output:** a compact table, one row per candidate:
  ```
  TS                 PARENT (first 60 chars)               CHAIN-STEP  POST?   PAPER
  1745299310.123    "great paper https://www.nature…"    crossref    YES     Multiomics and deep…
  1745301002.001    "hey check this out https://cell.…"  crossref    YES     Bringing the gene…
  1745307881.456    "weird link https://doi.org/10.48…"  llm         YES     (LLM-generated)
  1745310445.999    "lunch?"                              —           NO      (no paper URL)
  ```
- **HTML artifact:** `dry_runs/2026-04-22-1034.html` — a single-page bundle with:
  - Header: run time, lookback window, counts (messages/papers/posts)
  - For each candidate: an iframe-styled block containing a faithful CSS recreation of the Slack Block Kit reply (dark mode matching Slack), above a deeplink to the parent message and the exact text that triggered it
  - Expand/collapse for the raw Block Kit JSON and the chain-step trace
- `--open` flag: `webbrowser.open()` on the artifact path after writing it (no-op if `$DISPLAY` not set).
- HTML renderer lives in `src/dryrun/html_renderer.py` and uses a small Jinja template + plain CSS (no external JS). No new runtime deps — Slack Block Kit has limited constructs and a static HTML approximation is sufficient.

### Diagnostics (`diagnostic_output: true`)

A single `ChainTrace` object is threaded through the resolve pipeline and captures the provenance of every successful (or failed) metadata extraction. When `diagnostic_output: true`, this trace is attached to every reply (live and dry-run); when `false`, it is still logged at DEBUG but not surfaced to users.

**New module:** `src/diagnostics.py`

```python
@dataclass
class StepTiming:
    step: str                       # 'locator:nature' | 'crossref' | 'ncbi' | 'legacy_html:nature' |
                                    # 'crawl4ai' | 'llm' | 'ollama_sbatch_wait'
    start_ts: float
    end_ts: float
    outcome: str                    # 'hit' | 'miss' | 'error'
    detail: str = ""                # e.g., "HTTP 200", "PMID 41951735", "timeout"

@dataclass
class UpgradeAvailable:
    """One entry per dependency whose newer version could be pulled in."""
    package: str                # 'crawl4ai', 'ollama-server', 'ollama-python', 'playwright', ...
    installed_version: str
    latest_version: str
    upgrade_cmd: str            # e.g., "uv pip install -U 'crawl4ai>=0.9.0'"
    source: str                 # 'PyPI' | 'GitHub Releases' | 'Ollama API /api/version'

@dataclass
class ChainTrace:
    url: str
    identifier: Optional[ResolvedIdentifier]
    steps: list[StepTiming]
    producing_step: Optional[str]                  # which step finally produced metadata
    crawl4ai_artifacts: list[str] = field(default_factory=list)  # paths to saved .md/.html if crawl4ai ran
    llm_request_tokens: Optional[int] = None
    llm_response_tokens: Optional[int] = None
    ollama_cold_start_s: Optional[float] = None    # None if warm-reuse
    upgrades_available: list[UpgradeAvailable] = field(default_factory=list)  # populated from src/upgrades.version_check

    @property
    def total_s(self) -> float:
        return sum(s.end_ts - s.start_ts for s in self.steps)
```

### Upgrade-availability checks (`src/upgrades/version_check.py`)

A small module that runs once per bot invocation (cron runs ~7× / day, so effectively once per run) and caches results for 24h to avoid hammering upstream endpoints. Surfaces results in the diagnostics block when newer versions are available.

What it checks and how:

| Package | Installed version source | Latest version source | Cache TTL |
|---|---|---|---|
| `crawl4ai` | `importlib.metadata.version("crawl4ai")` | `GET https://pypi.org/pypi/crawl4ai/json` → `info.version` | 24h |
| `ollama` (Python client) | `importlib.metadata.version("ollama")` | `https://pypi.org/pypi/ollama/json` | 24h |
| `ollama` (server binary) | `GET http://<endpoint>/api/version` → `version` | `GET https://api.github.com/repos/ollama/ollama/releases/latest` → `tag_name.lstrip('v')` | 24h |
| `playwright` | `importlib.metadata.version("playwright")` | PyPI | 24h |
| `pytest-recording`, `vcrpy` | `importlib.metadata.version(...)` | PyPI | 24h (dev-only; checked only when pytest runs) |

Implementation sketch:

```python
# src/upgrades/version_check.py
import diskcache
from dataclasses import dataclass
from pathlib import Path
from packaging.version import Version
import requests, importlib.metadata as im

_CACHE = diskcache.Cache(Path("data/upgrade_cache"))
_TTL = 24 * 3600

def _latest_pypi(pkg: str) -> str | None:
    if v := _CACHE.get(f"pypi:{pkg}"):
        return v
    r = requests.get(f"https://pypi.org/pypi/{pkg}/json", timeout=5)
    if r.ok:
        v = r.json()["info"]["version"]
        _CACHE.set(f"pypi:{pkg}", v, expire=_TTL)
        return v
    return None

def _latest_github_release(repo: str) -> str | None:
    # repo like "ollama/ollama"
    if v := _CACHE.get(f"gh:{repo}"):
        return v
    r = requests.get(f"https://api.github.com/repos/{repo}/releases/latest", timeout=5)
    if r.ok:
        v = r.json().get("tag_name", "").lstrip("v")
        _CACHE.set(f"gh:{repo}", v, expire=_TTL)
        return v
    return None

def check_all(ollama_endpoint: str | None = None) -> list[UpgradeAvailable]:
    out = []
    for pkg in ("crawl4ai", "ollama", "playwright"):
        try:
            installed = im.version(pkg)
        except im.PackageNotFoundError:
            continue
        latest = _latest_pypi(pkg)
        if latest and Version(latest) > Version(installed):
            out.append(UpgradeAvailable(
                package=pkg,
                installed_version=installed,
                latest_version=latest,
                upgrade_cmd=f"uv pip install -U '{pkg}>={latest}'",
                source="PyPI",
            ))
    # Ollama server binary (separate from the Python client)
    if ollama_endpoint:
        try:
            installed = requests.get(f"{ollama_endpoint}/api/version", timeout=3).json()["version"]
            latest = _latest_github_release("ollama/ollama")
            if latest and Version(latest) > Version(installed):
                out.append(UpgradeAvailable(
                    package="ollama-server",
                    installed_version=installed,
                    latest_version=latest,
                    upgrade_cmd=(
                        "cd /hpc/compgen/projects/ollama/ollama_run/analysis/dstoker && "
                        f"./ollama_installer_for_deridder_hpc_folder.sh --version {latest}"
                    ),
                    source="GitHub Releases",
                ))
        except Exception:
            pass
    return out
```

How it surfaces:

- In Slack live posts (when `diagnostic_output: true`): if the visible context footer would otherwise read `Resolved via CrossRef+NCBI · 2.3s · DOI 10.1038/...`, append `· ⬆ crawl4ai 0.8.2 → 0.9.0` when there's an upgrade. Kept terse; the full upgrade command is surfaced in the ephemeral "Details" response (not the public footer).
- In dry-run HTML: a dedicated top-of-page "Environment" panel lists every outdated dependency with the `upgrade_cmd` inline and a one-click "copy" button.
- In logs: always logged at INFO once per day when new upgrades are detected, so cron output flags them even without `diagnostic_output`.

Config fields in `config/config.yaml`:

```yaml
diagnostics:
  upgrade_checks:
    enabled: true
    packages: [crawl4ai, ollama, playwright]
    check_ollama_server: true           # hits {endpoint}/api/version + github.com/ollama/ollama
    cache_ttl_seconds: 86400
    network_timeout_s: 5                # short: don't block the bot if PyPI/GitHub is slow
```

Failure modes:

- PyPI or GitHub unreachable → return empty upgrade list silently (network is not the bot's problem; we just skip the check for that run).
- Ollama endpoint unreachable — no entry added for the server (expected when no LLM job is running).

**What gets rendered in Slack (live mode)** — a compact `context` block appended to the main message blocks, readable but de-emphasized:

```
Resolved via CrossRef + NCBI · 2.3s · DOI 10.1038/s41586-026-10326-9
```

For paths that fired crawl4ai + LLM:

```
Resolved via crawl4ai → LLM (Qwen3.6-35B-A3B) · 47.1s (Ollama cold-start 38.2s)
Artifacts: dry_runs/crawl4ai/2026-04-22-1034-abc123.md · Tokens in/out: 12480/342
Chain: locator:nature(hit, 0.04s) → crossref(miss, 0.8s) → ncbi(miss, 1.1s) → crawl4ai(hit, 7.0s) → llm(hit, 38.2s)
```

**What gets rendered in the dry-run HTML** — a collapsible `<details>` block per row with the full step-by-step timeline and any crawl4ai artifact links. Artifact files under `dry_runs/crawl4ai/` are saved by the fetcher when `diagnostic_output: true` or when running in dry-run (always); gitignored.

**Privacy/noise considerations.** The context block is short one-liners by default. DOIs, PMIDs, and endpoint hostnames are fine to surface in-channel. LLM request/response tokens and file paths only appear on the LLM path (rare). If the chain fails entirely, the bot doesn't post at all (matches current behavior); diagnostic data still appears in the dry-run HTML and log.

**Where the trace is collected.** `DoiResolverExtractor.extract(url)` is refactored to take an optional `trace: ChainTrace` argument. Each inner call (locator, resolver, fallback) wraps itself in `with trace.time_step("..."):`. The orchestrator returns `(PaperMetadata, ChainTrace)` instead of just `PaperMetadata`. `bot.run_bot()` passes the trace to `slack_client.post_paper_response(..., trace=...)`, which appends the diagnostics context block when `config.diagnostic_output` is true.

**Slack formatter change.** `src/formatters/slack_formatter.py` gains `format_diagnostics(trace: ChainTrace) -> dict` returning a `context` block. `format_as_blocks(metadata, trace=None)` appends it when supplied.

### Research Insights — diagnostics

- **`context` block is the right choice** (confirmed). Up to 10 elements, 3000 chars each, rendered in smaller/muted gray — canonical Slack footer pattern.
- **Pragmatic middle-ground for channel noise (Recommendation):** put only `DOI + extraction path` in the always-visible context footer; hide timings, token counts, and file-path artifacts behind a `Details` button (block action) that triggers an **ephemeral response** via `response_url` — visible only to the requester. Public channels stay uncluttered; developers who want detail get it on demand. This is a small extension to the plan: add an `actions` block with a button, and register a simple interactivity handler that renders the full `ChainTrace` as an ephemeral message.
- **Token counts are cost-leaky** in public channels — always gate behind the button, even when `diagnostic_output: true`. DOIs and extraction paths are fine to surface.
- **Dry-run HTML renderer path.** Skip Block Kit JSON as an intermediate for the dry-run artifact — it adds fidelity risk (no library achieves pixel-perfect Slack rendering, actions/overflow render as disabled in `@slack-wrench/blocks-to-html`). Instead, render `PaperMetadata` + `ChainTrace` directly through a Jinja template (`src/formatters/html_formatter.py`). Higher fidelity to our intent; decoupled from Slack's evolving Block Kit spec.
- **Trade-off noted and accepted:** 1-3 line footers seem small but accumulate. Teams regret always-visible diagnostic footers when they dilute signal. The always-visible `DOI + path` keeps the good 80% of the transparency win without the noise.

Verbatim research: `docs/research/2026-04-22-doi-first-extractor-deepen/slack-block-kit-diagnostics.md`.

### Configuration changes — `config/config.yaml`

```yaml
# NEW sections (existing sections kept)
extractors:
  # Chain is: locator → crossref → ncbi_abstract → [legacy] → crawl4ai → llm
  use_legacy_html:
    arxiv: false
    biorxiv: false
    nature: false
  crossref:
    base_url: "https://api.crossref.org"
    mailto: "YOUR_EMAIL_HERE@PROVIDER.COM"     # polite-pool access
    timeout_s: 15
  ncbi:
    base_url: "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
    tool: "slack-paper-bot"
    email: "YOUR_EMAIL_HERE@PROVIDER.COM"
    timeout_s: 15
  arxiv_api:
    base_url: "http://export.arxiv.org/api"
    timeout_s: 15

fallback:
  crawl4ai:
    enabled: true
    timeout_s: 60
    browser: "chromium"
  llm:
    enabled: true
    ollama_endpoint: null                   # null -> auto-discover via runner
    endpoint_state_file: "data/ollama_endpoint.txt"
    ollama_scripts_dir: "/hpc/compgen/projects/ollama/ollama_run/analysis/dstoker"
    model: "hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q8_K_XL"
    # Ollama context length. Per docs.ollama.com/context, Ollama's default is
    # VRAM-dependent (4k / 32k / 256k depending on available VRAM) and agent/web-
    # style tasks should use at least 64k. We default to 128000 so that even
    # long Cell / Nature supplementary-heavy pages fit without truncation; this
    # is the key knob to tune for this bot. Configurable via this field —
    # threaded into OLLAMA_CONTEXT_LENGTH server-side AND per-request `num_ctx`.
    # NOTE: 128k on a 35B-A3B Q8 model needs >=48 GiB VRAM (per docs.ollama.com
    # table). If allocated GPU has less, Ollama will silently offload layers to
    # CPU and generation becomes very slow; the startup script guards against
    # this (see sbatch template below).
    context_length: 128000
    max_input_tokens: 96000                 # clip crawl4ai markdown before send (<context_length, leaves room for system prompt + JSON schema + response)
    temperature: 0.0
    request_timeout_s: 180
    sbatch:
      account: "compgen"
      partition: "gpu"
      gpus_per_node: 1
      cpus_per_task: 8
      mem: "64G"
      time: "04:00:00"

dryrun:
  output_dir: "dry_runs"
  html_template: "src/dryrun/templates/report.html.j2"
  include_raw_blocks: true

# Diagnostic output — when true, every live reply (and every dry-run HTML row)
# includes a compact diagnostics block describing how the metadata was produced.
# See "Diagnostics" section below for exact fields and Slack rendering.
diagnostic_output: true
```

### URL filter list — small but required updates

Add to `publishers.supported` in `config/config.yaml`:

```yaml
publishers:
  supported:
    - arxiv.org
    - biorxiv.org
    - medrxiv.org
    - nature.com
    - cell.com
    - linkinghub.elsevier.com
    - sciencedirect.com
    - science.org
    - academic.oup.com
    - doi.org                   # catches generic DOI links (e.g., 10.64898 prefix)
```

## Implementation Phases

### Phase 0 — Project environment (uv-managed venv)

1. Create a project-local virtualenv with `uv` (HPC-friendly, no sudo, lock-driven installs):
   ```bash
   cd /hpc/compgen/projects/slackbot_fyi_papers_info/slackbot_fyi_papers_info/slack-paper-bot
   uv venv                              # creates .venv/ at repo root, picks python matching pyproject "requires-python >=3.11"
   uv pip install -e .                  # install project in editable mode from pyproject.toml
   uv pip install -e '.[dev,fallback]'  # dev = pytest, ipython, pytest-recording, vcrpy; fallback = crawl4ai (Phase 2)
   ```
2. Commit `.python-version` (pin via `uv python pin 3.11`) and generate/commit `uv.lock` so CI and other developers get identical resolves. Add `.venv/` to `.gitignore` if not already.
3. Update `pyproject.toml` optional-dependencies:
   - `dev` adds `pytest-recording>=0.13.4`, `vcrpy>=8.1.0`, `responses>=0.25`, `pyyaml`, `jinja2` (for html_formatter)
   - `fallback` adds `crawl4ai>=0.8.0`, `ollama>=0.6`, `pydantic>=2.9`, `tenacity>=9.0`, `diskcache>=5.6`
4. Run `run.py` through uv so the right venv is always used:
   ```bash
   uv run run.py                 # live run
   uv run run.py --dry-run       # dry run
   uv run pytest                 # offline tests (skips @pytest.mark.live)
   uv run pytest -m live         # weekly integration
   ```
5. Update `README.md` install section from `source .venv/bin/activate && pip install -e .` to `uv venv && uv pip install -e .`. Keep the plain-pip path documented as a fallback for users who can't install uv.

This is a small but load-bearing step: everything downstream (cron entry, tests, dry-run renderer) assumes the venv lives at `.venv/` and dependencies come from `uv.lock`. Pinning via uv also eliminates the "it worked on my laptop" class of crawl4ai/Playwright breakage that comes from unpinned transitive deps in the Phase 2 fallback.

### Phase 1 — DOI-first chain + tests (~3 days)

1. Create `src/extractors/locators/`, `src/extractors/resolvers/`, `src/extractors/base_extractor.py` updates.
2. Implement `CrossrefResolver`, `NcbiResolver`, `ArxivResolver` against recorded fixtures.
3. Implement locators: Nature, Cell, ScienceDirect, Science, OUP, bioRxiv (+ generic `doi.org` passthrough), arXiv.
4. Wire `extractors.resolve(url)` via `DOMAIN_MAP` dispatch; keep legacy extractors registered under a flag.
5. Update `url_processor.process_message` to call `extractors.resolve`.
6. Write offline fixture tests (see Test Strategy).
7. Write live integration tests (`pytest -m live`) and verify against all 7 real URLs (6 from you + 1 Science pick).
8. Run `python run.py --dry-run` against the real channel and visually confirm the HTML report matches expectations.

**Ship gate:** All 7 live integration tests green; dry-run HTML matches live behavior for at least 20 recent messages.

### Phase 2 — crawl4ai + LLM fallback module (~3 days)

1. Add `crawl4ai` to `pyproject.toml` optional-deps `[fallback]`.
2. Implement `src/llm/ollama_client.py` + `src/llm/ollama_runner.py` + `src/llm/schemas.py`.
3. Write the sbatch template that runs `start_ollama.sh`, pulls the Qwen model (`hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q8_K_XL`), publishes the endpoint URL to `data/ollama_endpoint.txt`.
4. Implement `src/fallback/crawl4ai_fetcher.py` + `src/fallback/llm_metadata_extractor.py`.
5. Verify on a deliberately-broken URL (e.g., a Cell paper with a mangled PII) that the chain falls through cleanly to crawl4ai → LLM and still produces reasonable `PaperMetadata`.
6. Write `tests/fallback/test_llm_metadata.py` (live, behind `pytest -m live-gpu`).
7. Document ops runbook for "Ollama sbatch won't start" and "Qwen model pull failed" scenarios.

**Ship gate:** manual test where only the LLM fallback can possibly succeed returns valid metadata; GPU job reuse works across two back-to-back bot runs within the 40-min idle window.

### Phase 3 — Dry-run mode (~1.5 days)

1. Implement `src/dryrun/html_renderer.py` and `src/dryrun/report.py`.
2. Add `--dry-run`, `--lookback-hours`, `--open` flags to `run.py`.
3. Branch in `bot.run_bot()` to skip `chat.postMessage` and `state.mark_processed` in dry-run mode.
4. Add `dry_runs/` to `.gitignore`.
5. `tests/unit/test_dryrun_renderer.py` snapshot-tests the HTML output against a small fixture.

**Ship gate:** `python run.py --dry-run` on a dev channel produces a visually accurate HTML report showing all recent messages and what would be posted.

## Test Strategy

### Offline fixture tests (`pytest`, runs in CI without network)

Recorded-response tests under `tests/unit/`:

```python
# tests/unit/test_locators.py — per-publisher URL -> identifier
import pytest
from src.extractors.locators import (NatureLocator, CellLocator, ScienceDirectLocator,
                                     ScienceLocator, OupLocator, BiorxivLocator, ArxivLocator)

@pytest.mark.parametrize("url, expected_kind, expected_value", [
    # Nature — URL pattern infers DOI, no HTTP needed
    ("https://www.nature.com/articles/s41586-026-10326-9",
     "doi", "10.1038/s41586-026-10326-9"),
    # Cell — PII needs CrossRef alt-id lookup (mocked in unit test)
    ("https://www.cell.com/cell/fulltext/S0092-8674(26)00174-1",
     "doi", "10.1016/j.cell.2026.02.009"),
    # ScienceDirect — Cell Systems via PII
    ("https://www.sciencedirect.com/science/article/pii/S2405471226000165",
     "doi", "10.1016/j.cels.2026.101534"),
    # Science — tests/fixtures/html/science_doi_page.html used
    ("https://www.science.org/doi/10.1126/science.abj8754",
     "doi", "10.1126/science.abj8754"),
    # OUP — strip trailing manuscript id from URL path
    ("https://academic.oup.com/bioinformatics/advance-article/doi/10.1093/bioinformatics/btag109/8513493",
     "doi", "10.1093/bioinformatics/btag109"),
    # bioRxiv new prefix 10.64898
    ("https://doi.org/10.64898/2026.04.04.715328",
     "doi", "10.64898/2026.04.04.715328"),
    # arXiv — identifier path
    ("https://arxiv.org/abs/2604.01949", "arxiv", "2604.01949"),
    ("https://arxiv.org/pdf/2604.01949v2", "arxiv", "2604.01949"),
])
def test_locator_url_patterns(url, expected_kind, expected_value, crossref_mock):
    locator = pick_locator(url)
    ident = locator.locate(url)
    assert ident.kind == expected_kind
    assert ident.value == expected_value
```

```python
# tests/unit/test_resolvers.py — identifier -> PaperMetadata against fixture JSON
def test_crossref_resolver_nature(fixture_crossref_json):
    resp = fixture_crossref_json("nature_s41586-026-10326-9.json")
    meta = CrossrefResolver(http=MockHttp({...: resp})).resolve(
        ResolvedIdentifier('doi', '10.1038/s41586-026-10326-9',
                           'https://www.nature.com/articles/s41586-026-10326-9'))
    assert meta.title.startswith("Multiomics and deep learning")
    assert len(meta.authors) == 21
    assert meta.doi == '10.1038/s41586-026-10326-9'
    assert meta.publisher == 'nature'  # derived from journal name or URL

def test_crossref_resolver_cell(fixture_crossref_json):
    resp = fixture_crossref_json("cell_S0092867426001741.json")
    meta = CrossrefResolver(...).resolve(
        ResolvedIdentifier('doi', '10.1016/j.cell.2026.02.009', ...))
    assert meta.title == "Bringing the genetically minimal cell to life on a computer in 4D"
    assert 'Cell' in (meta.publisher or meta.journal or '')

def test_crossref_resolver_science(fixture_crossref_json):
    # Fixture: Baek et al 2021, RoseTTAFold
    resp = fixture_crossref_json("science_abj8754.json")
    meta = CrossrefResolver(...).resolve(
        ResolvedIdentifier('doi', '10.1126/science.abj8754', ...))
    assert "prediction of protein structures" in meta.title.lower()
    assert len(meta.authors) == 32

def test_ncbi_strips_jats_when_crossref_has_markup(fixture_crossref_json):
    # CrossRef returns "<jats:title>Abstract</jats:title><jats:p>foo</jats:p>"
    # after NCBI enrichment, abstract should be plain text or clean paragraphs
    ...

def test_pii_normalization():
    assert normalize_pii("S0092-8674(26)00174-1") == "S0092867426001741"
```

### Live integration tests (`pytest -m live`, weekly CI)

One file per real-world URL you gave me + the Science pick:

```python
# tests/integration/test_end_to_end_nature.py
@pytest.mark.live
def test_nature_alphacode_paper():
    url = "https://www.nature.com/articles/s41586-026-10326-9"
    meta = resolve(url)
    assert meta is not None and meta.is_valid()
    assert meta.title.lower().startswith("multiomics and deep learning")
    assert len(meta.authors) >= 15
    assert meta.doi == "10.1038/s41586-026-10326-9"
    assert meta.abstract and len(meta.abstract) > 500

@pytest.mark.live
def test_cell_bringing_minimal_cell():
    url = "https://www.cell.com/cell/fulltext/S0092-8674(26)00174-1"
    meta = resolve(url)
    assert meta.doi == "10.1016/j.cell.2026.02.009"
    assert "minimal cell" in meta.title.lower()

@pytest.mark.live
def test_science_rosettafold():
    url = "https://www.science.org/doi/10.1126/science.abj8754"
    meta = resolve(url)
    assert meta.doi == "10.1126/science.abj8754"
    assert "three-track neural network" in meta.title.lower()
    assert len(meta.authors) == 32

@pytest.mark.live
def test_sciencedirect_cell_systems():
    url = "https://www.sciencedirect.com/science/article/pii/S2405471226000165"
    meta = resolve(url)
    assert meta.doi == "10.1016/j.cels.2026.101534"

@pytest.mark.live
def test_arxiv_paper():
    url = "https://arxiv.org/abs/2604.01949"
    meta = resolve(url)
    assert meta.arxiv_id == "2604.01949"

@pytest.mark.live
def test_oup_bioinformatics():
    url = "https://academic.oup.com/bioinformatics/advance-article/doi/10.1093/bioinformatics/btag109/8513493"
    meta = resolve(url)
    assert meta.doi == "10.1093/bioinformatics/btag109"

@pytest.mark.live
def test_biorxiv_new_prefix_10_64898():
    url = "https://doi.org/10.64898/2026.04.04.715328"
    meta = resolve(url)
    assert meta.doi == "10.64898/2026.04.04.715328"
    assert meta.abstract  # confirmed to be in PubMed at prototype time
```

### LLM-path tests (`pytest -m live-gpu`, on-demand)

```python
# tests/fallback/test_llm_metadata.py
@pytest.mark.live_gpu
def test_llm_extracts_from_markdown(ollama_available):
    md = load_fixture("tests/fixtures/markdown/fake_publisher.md")
    meta = LlmMetadataExtractor(ollama_available).extract_metadata(md, source_url="…")
    assert meta.title
    assert len(meta.authors) >= 1
```

### Fixtures to record (one-time setup)

- `tests/fixtures/crossref/*.json` — one per live-test DOI, recorded with `curl -H 'Accept: application/json' ...` during Phase 1 implementation.
- `tests/fixtures/ncbi/*.xml` — efetch output for each PMID we hit.
- `tests/fixtures/arxiv/2604.01949.xml` — export.arxiv.org API response.
- `tests/fixtures/html/science_doi_page.html` — saved once to test `ScienceLocator`'s meta-tag fallback.
- `tests/fixtures/markdown/fake_publisher.md` — hand-crafted markdown that mimics what crawl4ai would hand the LLM for an unknown publisher.

Fixtures are regeneratable via `scripts/record_fixtures.py` (live API → disk), which runs under `pytest --record-fixtures` as well.

### Research Insights — testing

- **Prefer `pytest-recording` + VCR.py 8.1 cassettes over hand-rolled JSON fixtures** for the offline suite. VCR captures whole HTTP exchanges including headers and query-params, which is the right granularity for catching real API regressions. Cassette live under `tests/cassettes/` (not `tests/fixtures/`). Re-record with `pytest --record-mode=rewrite` when a schema changes intentionally.
- **Keep hand-crafted JSON fixtures** only for formatter / citation / locator unit tests that don't need a full HTTP roundtrip (e.g., Pydantic-resolver tests that take a CrossRef response dict as input).
- **Auto-scrub secrets** from cassettes via `vcr_config` fixture with `filter_headers=['authorization','api-key']` and `filter_query_parameters=['api_key','token']`.
- **Register custom VCR matcher** for query-param order to avoid replay mismatches (documented gotcha in vcrpy#299).
- **`pyproject.toml` config** — default `pytest` invocation skips live:
  ```toml
  [tool.pytest.ini_options]
  markers = ["live: hits real external APIs (deselected by default)", "live_gpu: live + requires GPU/Ollama"]
  addopts = "-m 'not live and not live_gpu'"
  ```
- **Weekly CI job** runs `pytest -m live --maxfail=3` on a schedule (e.g., Monday 09:00 UTC) to surface upstream schema drift early.
- **Rate-throttle live tests** — autouse fixture `time.sleep(0.1)` between calls; CrossRef ≤50 rps with mailto, NCBI 3 rps / 10 rps with API key. `pytest-xdist -n 1` to serialize.

Verbatim research: `docs/research/2026-04-22-doi-first-extractor-deepen/pytest-api-fixture-testing.md`.

## Acceptance Criteria

### Functional

- [ ] All 7 live integration tests (Nature, Cell, Science, ScienceDirect, arXiv, OUP, bioRxiv-10.64898) pass.
- [ ] `pytest` (no markers) passes offline (uses fixture JSON).
- [ ] Running `python run.py --dry-run` against a channel produces an HTML file under `dry_runs/` with one section per would-be-post message.
- [ ] The HTML shows parent message text, chain step used, and a faithful Block Kit render.
- [ ] Dry-run never posts to Slack and never updates `data/processed_messages.json`.
- [ ] A deliberately-broken URL (paywalled, no PII, unknown publisher) routes to the crawl4ai+LLM fallback and still yields a `PaperMetadata` with at least title + authors.
- [ ] Ollama sbatch: cold start + model pull + ready-to-serve in under 600 s; warm reuse <5 s.
- [ ] Two consecutive bot runs within 40 min share one GPU job.
- [ ] `ollama ps` on the running server shows the chosen LLM model with `CONTEXT == config.llm.context_length` (default 128000); startup script fails fast if context is smaller OR if PROCESSOR isn't `100% GPU`.
- [ ] Per-request `num_ctx` override is set on every native `/api/chat` call (not `/v1/chat/completions` — see LLM module section for rationale).
- [ ] `think=False` is set on every Qwen3 LLM request AND the response parser regex-strips any leaked `<think>…</think>` before Pydantic validation.
- [ ] `OLLAMA_KV_CACHE_TYPE=q8_0` is set in the Ollama sbatch script.
- [ ] Phase 2 kickoff decision on model tag is recorded in `config/config.yaml` comment (one of: text-only Qwen3.6 repack, `llama-server` + Unsloth GGUF, or alternative Ollama-native model) — this resolves the P0 model compatibility risk.
- [ ] OpenAlex resolver fires for at least one paper in the live integration suite (we need to verify the tier works end-to-end even though none of the 7 test URLs are expected to need it).
- [ ] With `diagnostic_output: true`, every live post carries a compact context-block footer naming the resolution path + wall time.
- [ ] With `diagnostic_output: true`, LLM-path posts also report Ollama cold-start time, crawl4ai artifact path, and token counts.
- [ ] With `diagnostic_output: false`, replies look identical to today's (no footer); traces still appear in log at DEBUG.
- [ ] Dry-run HTML always includes the full chain trace per row regardless of the `diagnostic_output` setting.

### Non-functional

- [ ] DOI-only path latency: <3 s per paper (CrossRef ~500 ms + NCBI ~800 ms + slack post).
- [ ] No new secrets; polite-pool access for CrossRef and NCBI documented in `README`.
- [ ] LLM module is importable standalone: `from src.llm import OllamaClient, OllamaRunner` works in a blank script without triggering extractor imports.

### Quality gates

- [ ] Line coverage on `src/extractors/` and `src/llm/` ≥80%.
- [ ] Each locator has both URL-pattern-only and (where applicable) PII/meta-tag test cases.
- [ ] A README section "How to regenerate test fixtures" exists.
- [ ] A docs/ops.md entry describes manual Ollama sbatch recovery.

## System-Wide Impact

### Interaction graph

`run.py --dry-run` → `bot.main()` → `bot.run_bot(mode='dryrun')` → `slack_client.fetch_recent_messages()` → per-message `url_processor.process_message()` → `extractors.resolve()` → (Locator → Resolver → abstract enricher → optional legacy → crawl4ai → LLM). In dry-run, output flows to `dryrun.report` instead of `slack_client.post_paper_response`. In live mode, same chain feeds `post_paper_response` and `state.mark_processed`.

### Error propagation

- Each chain step raises distinct exception classes (`LocatorError`, `ResolverError`, `FallbackError`). The orchestrator catches each, logs with the step name, then proceeds to the next step. Unknown exceptions bubble up unchanged.
- LLM timeouts: retry once with halved `max_input_tokens`; then give up and log.
- Network failures in crawl4ai (Chromium crash, Cloudflare WAF challenge) return `None`; orchestrator logs and proceeds to "no metadata, don't post".

### State lifecycle risks

- Live mode: `state.mark_processed(ts)` must be called exactly once per message, whether or not posting succeeded (matches current behavior). Dry-run **never** calls `mark_processed`.
- Ollama endpoint state file (`data/ollama_endpoint.txt`) can go stale if a GPU job is killed externally. Mitigation: `OllamaRunner._ping()` validates endpoint reachability before trusting the cache; ping failure triggers re-submission.
- `dry_runs/` is gitignored; no risk of committing artifacts.

### API surface parity

- `src/extractors/__init__.py` still exposes `extract_paper_metadata(url)` and `is_supported_url(url)` for backward compatibility, now implemented by `DoiResolverExtractor`. The notebook at `notebooks/dry_run.ipynb` keeps working.
- `PaperMetadata` dataclass shape is unchanged — formatters (`slack_formatter.py`, `citation_formatter.py`) need no update.

### Integration test scenarios (cross-layer)

1. Cron fires, no unprocessed messages → dry-run prints "0 candidates", empty HTML with header only.
2. Cron fires, 5 messages, 2 have paper URLs, 1 CrossRef 503 transient → bot posts 1, logs retry + success for the other, state advanced past all 5.
3. Slow CrossRef (10 s latency) during live run → `should_reply_in_thread` is still honored on eventual post; no partial post.
4. Ollama endpoint stale-cached to a dead node → runner detects via `_ping()`, resubmits sbatch, proceeds.
5. Dry-run against a 200-message channel → HTML artifact renders under 30 s, browser opens successfully.

## Alternative Approaches Considered

- **Keep per-publisher HTML scrapers (status quo).** Rejected: fundamental brittleness; was the motivation for this work.
- **Tavily `/extract` instead of CrossRef/NCBI.** Rejected as primary path: Tavily gives clean text, not structured fields — still need a second pass for title/authors/DOI. Cost + third-party dependency. Fine as an experiment later; not part of this plan.
- **agent-browser.dev managed remote browser.** Rejected: pay per run; overkill vs. local crawl4ai for our volume (~10 papers/day max).
- **Fully delete legacy HTML extractors in Phase 1.** Rejected per user direction — keep them behind `use_legacy_html` flag for one-off recovery if the new chain ever has a gap on a specific publisher. Zero default-path cost.
- **Run Ollama always-on.** Rejected: wastes GPU during idle windows. On-demand sbatch with reuse gives near-zero latency for sustained usage and zero waste at night.
- **Use CrossRef's abstract field directly (skip NCBI).** Rejected as default: CrossRef abstracts arrive in JATS XML and require tag stripping; ~30% of DOIs have no abstract field in CrossRef at all. NCBI is a stronger abstract source for biomedical papers and is free/unauth. Used as fallback when PubMed lacks the record.

## Risks & Mitigations

| Risk | Likelihood | Mitigation |
|---|---|---|
| CrossRef rate-limits our IP | Low | Use polite pool (mailto in UA); cache responses by DOI in-memory per run |
| Cell `ISSN_FOR_PATH` map goes out-of-date for new journals | Medium | Fallback: if `issn` is `None`, CrossRef `alternative-id` search without ISSN filter; add missing ISSNs as they arise |
| Qwen model pull takes >10 min on cold GPU | Medium | Pre-pull once during install; document in ops runbook |
| 128k context with 35B-A3B Q8 exceeds allocated VRAM on some GPU SKUs | Medium | Startup `awk` guard fails the sbatch if model offloads to CPU; `OLLAMA_KV_CACHE_TYPE=q8_0` halves KV-cache VRAM; ops runbook documents lowering `context_length` to 64000 (agent-minimum per docs.ollama.com) or requesting a larger GPU via `sbatch --gpus-per-node=1 --constraint=...` |
| **P0: `unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q8_K_XL` does not run in Ollama** (mmproj vision-tower issue, per Unsloth docs) | High | Phase 2 gating decision: (a) swap to a text-only repackaging like `batiai/qwen3.6-35b:q6` from Ollama registry, (b) serve Unsloth's GGUF via `llama-server` directly and keep our OpenAI-compat client interface, or (c) move to `qwen3:32b` / `qwen2.5:32b-instruct-q8_0`. Choice is a one-line `config.llm.model` change. Make the decision before committing any Phase 2 code. |
| Qwen3 thinking-mode leaks `<think>…</think>` despite `think=False` (ollama#14617/#12907/#12917) | Medium | Belt-and-braces: set `think=False` in every request; ALSO regex-strip `^<think>.*?</think>\s*` from raw responses before `json.loads` |
| Ollama silently truncates inputs longer than `num_ctx` | Medium | Client measures token count pre-send; raises `LLMInputTooLarge` rather than sending and trusting the server |
| OpenAI-compat `response_format=json_schema` ignored on Ollama (ollama#10001) | Medium — affects the obvious default choice | Use the native `/api/chat` endpoint with `format=<schema>` field. Documented in the LLM module section above. |
| crawl4ai install fails on HPC (no sudo, missing system libs) | Medium | Skip `--with-deps`; install libs via conda (see crawl4ai research doc); fallback to Patchright or vanilla Playwright; OpenAlex+Europe PMC tiers reduce crawl4ai invocation frequency to near-zero regardless |
| Cloudflare on Cell/ScienceDirect/Science still 403s vanilla Playwright | Medium | `BrowserConfig(use_managed_browser=True, user_data_dir=...)` with a one-time interactive profile bootstrap; OpenAlex covers these publishers' abstracts anyway, so crawl4ai should rarely need them |
| Playwright / Chromium fails on HPC submit node | Medium | Install under `/hpc/compgen/users/dstoker/playwright/`; run fallback only on the same GPU node that hosts Ollama |
| LLM hallucinates authors | Medium | JSON-schema structured output; post-extraction sanity check (reject if `len(authors) == 0` or title `== ""`); the fallback chain already requires prior steps to have failed |
| Nature "cookies_not_supported" redirect lands us on a shell page | Low | Fallback to URL-pattern DOI extraction — which works for all `/articles/sNNNNN-...` URLs without HTTP |
| bioRxiv `10.64898` prefix registrar breaks CrossRef resolution someday | Low | Second-tier fallback: NCBI search covers it (prototype confirmed) |
| Dry-run HTML renders differently from actual Slack | Medium | Accept ~90% fidelity; the goal is intent-preview not pixel-perfect. Document in README. |

## Resource Requirements

- **Developer time:** ~7.5 days (Phase 1 = 3, Phase 2 = 3, Phase 3 = 1.5).
- **Infrastructure:** 1 GPU node when crawl4ai+LLM fires (rare). No persistent resources.
- **External services:** CrossRef (free, unauth), NCBI E-utilities (free, unauth). No keys.
- **Disk:** Qwen3.6-35B-A3B Q8 quant ≈ 35 GB in `ollama_models/`; one-time.

## Future Considerations

- LLM module can back a `paper_bot:summarize-thread` slash command later (out of scope here, but the module shape is ready for it).
- CrossRef provides funder / license info — can enrich the Slack block with OA status for future UX.
- A second-tier resolver (OpenAlex) could replace CrossRef if rate limits bite; schema is similar.
- Publisher locator plugin system (entry points in `pyproject.toml`) so new publishers can be added without touching the main package — easy extension once Phase 1 proves the shape.

## Documentation Plan

- `README.md`: add "How it works" section describing the chain + links to CrossRef/NCBI docs.
- `docs/ops.md` (new): Ollama sbatch runbook, fixture regeneration, adding a new publisher locator.
- `docs/plans/2026-04-22-feat-doi-first-extractor-chain-plan.md`: this plan file.
- `CLAUDE.md`: add entry "Extractors" describing the new chain so future agents don't reinvent HTML scrapers.

## Sources & References

### Internal

- Current extractor flow: `src/extractors/base_extractor.py`, `src/extractors/__init__.py:21`
- Current Slack client: `src/slack_client.py:120` (`post_paper_response`)
- Current bot orchestration: `src/bot.py:25` (`run_bot`)
- Notebook dry-run (reference for HTML layout): `notebooks/dry_run.ipynb`
- HPC conda/SLURM conventions: `~/.claude/CLAUDE.md` (HPC Project Guidelines)
- Ollama scripts: `/hpc/compgen/projects/ollama/ollama_run/analysis/dstoker/{start_ollama.sh,stop_ollama.sh,ollama_config.yaml,AGENTS.md}`

### External

- CrossRef REST API: https://api.crossref.org (polite pool: include `mailto` in User-Agent)
- NCBI E-utilities: https://www.ncbi.nlm.nih.gov/books/NBK25501/
- arXiv API: https://info.arxiv.org/help/api/user-manual.html
- Ollama OpenAI-compat API: https://github.com/ollama/ollama/blob/main/docs/openai.md
- crawl4ai docs: https://docs.crawl4ai.com/
- Qwen3.6 Ollama tag: `hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q8_K_XL` (ref: https://huggingface.co/unsloth/Qwen3.6-35B-A3B-GGUF)
- Slack `chat.getPermalink`: https://api.slack.com/methods/chat.getPermalink
- CrossRef `alternative-id` filter (for Cell/SD PII → DOI): https://api.crossref.org/swagger-ui/index.html#/Works/get_works

### Prototype run artifacts

- `/tmp/prototype_test.py` (transient) — test harness used to validate all 6 URLs on 2026-04-22.
- Prototype outputs embedded in the "Prototype validation" table above.

### Deepen-pass research outputs (2026-04-22)

Verbatim reports from parallel research sub-agents. Read these when implementing each corresponding section.

- [`docs/research/2026-04-22-doi-first-extractor-deepen/crossref-ncbi-best-practices.md`](../research/2026-04-22-doi-first-extractor-deepen/crossref-ncbi-best-practices.md) — CrossRef polite pool, rate limits, PII alternative-id, abstract stripping; NCBI API key, PMC ID Converter, structured abstracts; retry patterns with `tenacity`; caching with `diskcache`.
- [`docs/research/2026-04-22-doi-first-extractor-deepen/crawl4ai-playwright-hpc.md`](../research/2026-04-22-doi-first-extractor-deepen/crawl4ai-playwright-hpc.md) — crawl4ai v0.8.x install on HPC (no-sudo path), Cloudflare realities, `JsonCssExtractionStrategy` + `PruningContentFilter` patterns, SLURM gotchas (`/dev/shm`, sandbox, fonts).
- [`docs/research/2026-04-22-doi-first-extractor-deepen/ollama-qwen3-structured-output.md`](../research/2026-04-22-doi-first-extractor-deepen/ollama-qwen3-structured-output.md) — P0 Qwen3.6+Ollama incompatibility, native `/api/chat` vs OpenAI-compat, `think=False` + defensive strip, KV-cache quantization, retry with validation-error feedback.
- [`docs/research/2026-04-22-doi-first-extractor-deepen/pytest-api-fixture-testing.md`](../research/2026-04-22-doi-first-extractor-deepen/pytest-api-fixture-testing.md) — `pytest-recording` + VCR.py 8.1 pattern, `@pytest.mark.live` configuration, secret scrubbing, query-param matcher gotcha.
- [`docs/research/2026-04-22-doi-first-extractor-deepen/slack-block-kit-diagnostics.md`](../research/2026-04-22-doi-first-extractor-deepen/slack-block-kit-diagnostics.md) — `context` block specifics, middle-ground diagnostic pattern (DOI+path visible, timing/tokens behind button), HTML renderer approach.
- [`docs/references/pubmed-eutils.md`](../references/pubmed-eutils.md) — E-utilities API reference (eSearch / eSummary / eFetch / eLink, field tags, rate limits, PMC ID Converter).

### New external references (2026-04-22 deepen pass)

- OpenAlex API — `https://api.openalex.org/works/doi:{doi}`
- Europe PMC REST — `https://europepmc.org/webservices/rest/search?query=DOI:{doi}&resultType=core&format=json`
- DOI content negotiation — `https://citation.crosscite.org/docs.html` (formats the registration agency serves)
- Ollama native chat API + `format` field — `https://docs.ollama.com/capabilities/structured-outputs`
- Ollama thinking mode — `https://docs.ollama.com/capabilities/thinking`
- pytest-recording — `https://github.com/kiwicom/pytest-recording`
- VCR.py 8.x — `https://vcrpy.readthedocs.io/`
- Patchright (Playwright stealth fork) — `https://github.com/Kaliiiiiiiiii-Vinyzu/patchright`
- crawl4ai docs index (captured locally in `.claude/skills/crawl4ai/`) — `https://docs.crawl4ai.com/`
