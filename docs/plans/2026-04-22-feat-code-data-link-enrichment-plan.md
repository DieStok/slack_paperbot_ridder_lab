---
title: Code & Data link enrichment for Slack paper replies
type: feat
status: active
date: 2026-04-22
origin: docs/brainstorms/2026-04-22-code-data-link-extraction-brainstorm.md
---

# Code & Data link enrichment for Slack paper replies

## Overview

Add a post-resolution enrichment step that scans each resolved paper for shared **code** (GitHub / GitLab / Bitbucket / Codeberg) and **data** (Zenodo / HuggingFace / figshare / Dryad / OSF / Synapse) URLs, validates them, and surfaces them as a dedicated `🔧 Code & Data` Block Kit section in the Slack reply.

The chain is layered for cost: Europe PMC full-text (free, JSON, biomedical open-access) → arXiv ar5iv HTML (free, arXiv only) → crawl4ai page fetch (only when the two cheap tiers miss). Label derivation is hybrid — cheap heuristics first (catches stylized arXiv-style `GitHub: <url>; HuggingFace: <url>` patterns for free), LLM via the already-running Ollama endpoint only when heuristics miss.

Default **on**, gated by `extractors.code_data_links.enabled: true` in `config/config.yaml`. Every source and labeler wraps in try/except; any failure degrades gracefully to today's output. Hard errors surface in `ChainTrace.errors` so they're never silent (per the existing diagnostics contract).

_(see brainstorm: [docs/brainstorms/2026-04-22-code-data-link-extraction-brainstorm.md](../brainstorms/2026-04-22-code-data-link-extraction-brainstorm.md))_

## Related problem folded into this plan: multi-paper posts

A Slack post can carry many paper URLs (observed: a 15-paper "Papers That Changed AI" list in `#fyi-papers`, message ts `1776104833.618829`). Today's `url_processor.get_first_paper_url` returns only the **first** supported URL and the bot silently drops the remaining 14. The 450-hour dry-run table hides this: the message shows as `YES` with title "Attention Is All You Need" and no hint that 14 other papers were in the same post.

Because multi-paper handling touches the same Slack-formatter path that the new Code & Data section is changing, we fold it into this plan rather than fragment across two PRs. See "Technical approach → Multi-paper posts" below.

## Problem Statement

The DOI-first chain we just shipped gives us authoritative **bibliographic** metadata (title, authors, abstract, DOI, journal, date) via CrossRef / NCBI / OpenAlex / Europe PMC. It intentionally does NOT fetch paper HTML in the happy path — that's what keeps the typical resolution sub-2s and paywall-independent.

But code and data URLs virtually never appear in abstracts. They live in **Data Availability** and **Code Availability** sections, in the paper's backmatter, or in the figure/table captions. Slack readers currently see a rich bibliographic card and then have to click through to the paper to find the repo — which often means fighting a paywall or the publisher's UX.

Observed on 2026-04-22 in a 450-hour (`run.py --dry-run --lookback-hours 450`) sweep of `#fyi-papers`:
- 16 messages scanned · 13 paper candidates · 11 would-post.
- Of the 11 papers, spot-checking the arXiv posts alone (7 of 11), every single one has at least one GitHub / HuggingFace URL we're currently not surfacing.

## Proposed Solution

One new top-level module (`src/enrichers/`) that plugs into the existing `AbstractEnricher` seam in `src/extractors/base_extractor.py:84`. The orchestrator runs after the resolver/enricher pass and before the fallback chain. If any source tier finds candidate URLs, it validates them, optionally labels them, and appends them to `PaperMetadata.external_links`. The Slack formatter renders a new section block when that list is non-empty.

### Chain of sources (layered, cheapest first)

1. **Europe PMC full-text** (`EuropePmcFulltextSource`) — if the paper has a PMCID, fetch `/webservices/rest/article/<PMCID>/fullTextXML` and scan for URLs. Covers ~6M biomedical open-access articles. Free, no key. `EuropePmcResolver` already hits this service for abstracts, so we reuse the same HTTP helpers.
2. **arXiv ar5iv HTML** (`ArxivAr5ivSource`) — for papers with an arXiv ID, fetch `https://ar5iv.labs.arxiv.org/html/<id>` and scan. arXiv-native, fast, covers abstract → backmatter.
3. **crawl4ai page fetch** (`Crawl4AiPageSource`) — only when the two cheap tiers return nothing AND `fallback.crawl4ai.enabled: true`. Reuses the exact same browser pool, user-data-dir, and artifact trail as the LLM-metadata fallback so we don't double-install Chromium. If the paper already hit the LLM metadata path, we reuse the `ChainTrace.crawl4ai_artifacts` from that step rather than fetching again.

### Labeling (hybrid)

After each source tier extracts candidate URLs, we derive a short human-readable label for each (especially the data ones, where "Zenodo 10.5281/zenodo.12345" alone is not useful).

- **Heuristic labeler** (`heuristic_labeler.py`) — cheap rule set:
  - **Tag-prefix rule**: `^<Label>:\s*<URL>$` where `<Label>` ∈ {`Code`, `Data`, `Dataset`, `Model`, `Weights`, `Repo`, `Repository`, `Website`, `Project page`, `HuggingFace`, `GitHub`, `Zenodo`, …} (configurable). Matches the stylized footer common in arXiv preprints — many papers get labeled for free.
  - **Sentence-window rule**: parse 200 chars before the URL; look for trigger phrases ("Data are available at", "Code available at", "Repository:", "Trained model released at"). Use the trigger as the label. Falls back to `None` if nothing fires.
- **LLM labeler** (`llm_labeler.py`) — reuses `src/llm/OllamaClient`. Batch-labels a list of `(url, kind)` pairs against a Pydantic schema `{url, kind, short_label}`. Fires **only** when:
  - at least one data link was returned AND no heuristic label was found for it, OR
  - user explicitly enables `extractors.code_data_links.labeler.llm.always: true`.

  The LLM call is skipped entirely when all code links are unlabeled (GitHub/GitLab need no label — the URL is self-describing).

### Validation

Every candidate URL goes through `validator.py`:
- **Code platforms** (GitHub / GitLab / Bitbucket / Codeberg / HuggingFace) — fire a HEAD request, timeout 3s. Drop 404 / 410 / timeout / connection-refused. Retry once on 429 / 5xx with 1s backoff. Cache result in `data/link_cache/` (diskcache) for 30 days.
- **DOI-based platforms** (Zenodo / figshare / Dryad / OSF) — skip validation (DOIs are permanent by registration contract).
- **Synapse, custom** — skip by default; add to the validation list as their rot rate becomes clear.

## Technical Approach

### Multi-paper posts

When a single Slack message carries ≥2 supported paper URLs, the bot resolves all of them (up to a configurable cap) and renders the replies in **one of three layouts**, selectable via `slack.multi_paper_layout`:

| Key | Name | What it looks like |
|---|---|---|
| `chunked` (**default**) | Option B | Full-card replies (same shape as today's single-paper card), batched ≤4 cards per threaded reply. 10 papers → 3 threaded replies. Zero info loss. |
| `compact` | Option A | Single threaded reply with one short block per paper. Sample per-paper block: `*1. <Title>*  _<Authors> (<Year>)_  🔗 <URL>` + optional `🔧 Code: …  ·  Data: …` bullet when the Code & Data enricher returned anything. No abstract, no APA citation in compact mode (per design; readers follow the URL). |
| `per_paper` | Option C | One threaded reply per paper — equivalent to the current single-paper path applied N times. Simplest; most notifications. |

**Hard invariants (apply to all three layouts):**

1. **Order preservation.** Replies are always posted in the order the URLs appeared in the parent message. `url_processor.get_all_paper_urls(text)` returns a list in source-text order; every downstream stage (resolver batch, renderer, `chat.postMessage` loop) preserves that order; no sort-by-resolution-time. In per-paper and chunked layouts this means the second threaded reply always follows the first in channel sequence (Slack's `chat.postMessage` guarantees this when we await each call and post them serially).
2. **Cap.** `slack.max_papers_per_post` (default **10**) bounds how many URLs we resolve per parent message. Any beyond the cap appear in an always-appended `+N more skipped — post them individually for the full card` note inside the final threaded reply. The note names the skipped URLs so humans can copy-paste them into separate posts.
3. **Uniform Code & Data treatment.** The link enricher runs identically on paper 1 and paper 10. No "first-paper-only" shortcut in multi-paper mode.
4. **Slack block budget.** Every assembled message stays under 50 Block Kit blocks (Slack hard limit). The `chunked` layout uses up to 4 cards × ~10 blocks ≈ 40 blocks per reply. The `compact` layout can hold 10 papers × ~2 blocks ≈ 20 blocks easily in one reply.

**Config additions:**

```yaml
slack:
  # ... existing keys ...
  multi_paper_layout: chunked        # chunked | compact | per_paper
  max_papers_per_post: 10
  chunked_cards_per_reply: 4         # only used when layout=chunked
```

**New orchestration code:**

- `src/url_processor.py` gains `get_all_paper_urls(text: str, *, follow_redirects: bool = True) -> list[str]`, which preserves source-text order and de-duplicates by final URL. The existing `get_first_paper_url` is kept as a thin wrapper returning `get_all_paper_urls(...)[0]` so the notebook and any external callers keep working.
- `src/url_processor.process_message_with_trace` becomes `process_message(text) -> list[tuple[PaperMetadata | None, ChainTrace]]`, iterating through each URL in order. Each item gets its own trace. Nothing is reordered.
- `src/bot.run_bot`: iterates the returned list, enforces `max_papers_per_post`, dispatches to a new `post_paper_batch_response(channel, thread_ts, items, layout)` in `slack_client`.
- `src/formatters/multipaper_renderer.py` (new): three functions — `render_chunked(items) -> list[list[Block]]` (one inner list per outgoing message), `render_compact(items) -> list[Block]` (one message), `render_per_paper(items) -> list[list[Block]]` (N messages, one per paper).

**Dry-run HTML:**

In dry-run mode, a parent post with multiple papers is rendered as **one "group card"** with N sub-cards inside. The card header shows the parent-message text + the chosen layout + the papers-resolved/papers-skipped count. Each sub-card uses the existing `render_card` format. This gives reviewers the full picture in one scroll.

### Architecture

```
                    PaperMetadata (populated by existing chain)
                            │
                            ▼
              ┌──────────────────────────────┐
              │  CodeDataEnricher            │   (AbstractEnricher subclass; runs AFTER existing enrichers)
              └──────────────────────────────┘
                            │
     ┌──────────────────────┼──────────────────────┐
     ▼                      ▼                      ▼
┌──────────┐         ┌────────────┐       ┌───────────────────┐
│ EuropePMC │         │ arXiv ar5iv │       │  crawl4ai page    │   (only if first two empty
│ fulltext  │         │   HTML     │       │  (reuses browser) │    AND crawl4ai enabled)
└──────────┘         └────────────┘       └───────────────────┘
     └──────────────────────┼──────────────────────┘
                            ▼
                 ┌──────────────────┐
                 │  LinkPattern     │   (URL → kind/platform/normalized)
                 │  registry        │
                 └──────────────────┘
                            │
                            ▼
                 ┌──────────────────┐
                 │  validator       │   HEAD + 30-day diskcache
                 └──────────────────┘
                            │
           ┌────────────────┼───────────────┐
           ▼                ▼               ▼
   Code links: unlabeled  Data links        (trace records
   (URL is label)         → heuristic       which source fired,
                            → LLM if miss    how many links, etc.)
                            ↓
                 PaperMetadata.external_links: List[ExternalLink]
                            │
                            ▼
          Slack formatter: inserts `🔧 Code & Data` section
          HTML formatter: mirrors the section in dry-run cards
```

### Module layout

```
src/formatters/multipaper_renderer.py  # NEW: render_chunked/render_compact/render_per_paper

src/enrichers/
├── __init__.py               # builds CodeDataEnricher; exported to extractors/__init__.py
├── code_data_enricher.py     # AbstractEnricher subclass; orchestrator
├── patterns.py               # LinkPattern registry (+ normalize fns) — extensible
├── heuristic_labeler.py      # tag-prefix + sentence-window rules
├── llm_labeler.py            # {url, kind, short_label} Pydantic schema + Ollama call
├── validator.py              # HEAD probe + diskcache(30d)
└── sources/
    ├── __init__.py
    ├── _base.py              # LinkSource ABC — .find(meta, trace) -> list[RawLink]
    ├── europepmc_fulltext.py # PMCID → fulltext XML → URL scan
    ├── arxiv_ar5iv.py        # arXiv ID → ar5iv HTML → URL scan
    └── crawl4ai_page.py      # page URL → (reuse or fire) crawl4ai fetch → URL scan

src/models/paper_metadata.py  # UPDATED: adds ExternalLink + field
src/formatters/slack_formatter.py   # UPDATED: inserts Code & Data section
src/formatters/html_formatter.py    # UPDATED: mirror section
src/extractors/__init__.py    # UPDATED: registers CodeDataEnricher
config/config.yaml            # UPDATED: extractors.code_data_links block

tests/unit/
├── test_patterns.py
├── test_heuristic_labeler.py
├── test_validator_cache.py
├── test_code_data_enricher.py
└── test_slack_formatter_code_data.py

tests/integration/
├── test_code_data_europepmc.py     # @pytest.mark.live
├── test_code_data_arxiv_ar5iv.py   # @pytest.mark.live
└── test_code_data_end_to_end.py    # @pytest.mark.live — full chain w/ real URLs
```

### Data structures

```python
# src/models/paper_metadata.py

@dataclass
class ExternalLink:
    """One code or data URL found in a paper's full-text / page."""
    kind: str                        # 'code' | 'data'
    platform: str                    # 'github' | 'gitlab' | 'bitbucket' | 'codeberg' |
                                     # 'zenodo' | 'huggingface' | 'figshare' | 'dryad' |
                                     # 'osf' | 'synapse'
    url: str                         # normalized (stripped of /tree/<sha>, /blob/…, etc.)
    label: Optional[str] = None      # e.g. "Pretrained checkpoints" or None for code repos

@dataclass
class PaperMetadata:
    ...                              # existing fields unchanged
    external_links: List[ExternalLink] = field(default_factory=list)
```

`ChainTrace` gains one field (`code_data_source: Optional[str]`) so diagnostics can show which tier produced the links (`'europepmc'` / `'arxiv_ar5iv'` / `'crawl4ai'` / None).

### LinkPattern registry (`patterns.py`)

```python
@dataclass(frozen=True)
class LinkPattern:
    platform: str                    # 'github' etc
    kind: str                        # 'code' | 'data'
    domains: tuple[str, ...]         # lowercase hostnames
    url_re: re.Pattern               # full-URL match
    normalize: Callable[[str], str]  # canonical form (repo root, doi-normalized, etc.)
    validate: bool = True            # False for DOI-based platforms

# ordered list — first match wins during URL classification
REGISTRY: list[LinkPattern] = [
    LinkPattern('github', 'code', ('github.com',),
                re.compile(r'https?://github\.com/[^/\s]+/[^/\s#?]+'),
                _normalize_github, True),
    LinkPattern('gitlab', 'code', ('gitlab.com',),
                re.compile(r'https?://gitlab\.com/[^/\s]+(/[^/\s]+)+'),
                _normalize_gitlab, True),
    LinkPattern('bitbucket', 'code', ('bitbucket.org',), ...),
    LinkPattern('codeberg', 'code', ('codeberg.org',), ...),
    LinkPattern('huggingface', 'data', ('huggingface.co', 'hf.co'),
                re.compile(r'https?://(?:huggingface\.co|hf\.co)/[^/\s]+/[^/\s#?]+'),
                _normalize_hf, True),
    LinkPattern('zenodo', 'data', ('zenodo.org',),
                re.compile(r'https?://zenodo\.org/record/\d+|doi\.org/10\.5281/zenodo\.\d+'),
                _normalize_zenodo, False),    # DOI-based, skip validation
    LinkPattern('figshare', 'data', ('figshare.com',), ..., validate=False),
    LinkPattern('dryad', 'data', ('datadryad.org',), ..., validate=False),
    LinkPattern('osf', 'data', ('osf.io',), ..., validate=False),
    LinkPattern('synapse', 'data', ('synapse.org',), ..., validate=False),
]
```

Normalization examples (drop-ins):
- GitHub: `https://github.com/org/repo/tree/main/src` → `https://github.com/org/repo`
- HuggingFace: `https://huggingface.co/org/model/tree/main` → `https://huggingface.co/org/model`
- Zenodo: `https://doi.org/10.5281/zenodo.12345` ↔ `https://zenodo.org/record/12345` → canonical DOI form.

Config gates each platform (`extractors.code_data_links.platforms.<name>: true`) so the user can disable individual platforms without code changes.

### Heuristic labeler

```python
# Tag-prefix rule: match a label-colon-URL line anywhere in the fulltext.
_TAG_RE = re.compile(
    r'\b(?P<label>Code|Data(?:set)?|Model|Weights?|Repo(?:sitory)?|Website|Project\s*page'
    r'|HuggingFace|GitHub|GitLab|Bitbucket|Codeberg|Zenodo)\s*[:\-–]\s*(?P<url>https?://\S+)',
    re.I,
)

# Sentence-window rule: search the 200 chars BEFORE a URL for trigger phrases.
_TRIGGERS = [
    ('Data are available at',          'Data'),
    ('Data availability',               'Data'),
    ('Code is available at',            'Code'),
    ('Code availability',               'Code'),
    ('Source code at',                  'Code'),
    ('Trained model',                   'Model'),
    ('Pretrained weights',              'Weights'),
    ...
]
```

Labeler returns `dict[url] -> Optional[str]`. Unlabeled code links fall through as `None` (and are rendered without a label in Slack). Unlabeled **data** links are the trigger that promotes to the LLM labeler.

### LLM labeler (reuses `src/llm/OllamaClient`)

```python
# src/enrichers/llm_labeler.py
class LinkLabel(BaseModel):
    url: str
    kind: str                         # 'code' | 'data'
    short_label: Optional[str] = None # <= 80 chars

class LabelBatch(BaseModel):
    links: list[LinkLabel]

SYSTEM_PROMPT = """You label external links found in a scientific paper.

For each (url, kind) in the input, produce a short descriptive label (<=80
chars) describing what the link contains IN THE CONTEXT OF THIS PAPER.

Rules:
- For code URLs (GitHub/GitLab/...), label may be None — the URL is
  self-describing; only label if the paper explicitly names the repo
  ("training code", "analysis scripts", etc.).
- For data URLs, try to produce a label like "Single-cell expression matrix"
  or "Pretrained model checkpoints" or "Raw sequencing reads". Use null
  if the paper gives no context.
- Return ONLY JSON matching the schema. No explanations.
"""
```

Call shape is identical to the existing LLM-metadata fallback: native `/api/chat`, `format=<schema>`, `think=False`, defensive `<think>…</think>` strip. Timeout + error handling + retry already handled by `OllamaClient`. Failures append to `ChainTrace.errors` and degrade to heuristic-only labels.

### Validation

```python
class LinkValidator:
    def __init__(self, cache_dir: Path, ttl_days: int = 30, timeout_s: float = 3.0):
        self._cache = diskcache.Cache(str(cache_dir))
        self._ttl = ttl_days * 86400
        self._timeout = timeout_s

    def is_alive(self, url: str, pattern: LinkPattern) -> bool:
        if not pattern.validate:
            return True
        key = f'link:{url}'
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        alive = self._probe(url)
        self._cache.set(key, alive, expire=self._ttl)
        return alive

    def _probe(self, url: str) -> bool:
        try:
            r = requests.head(url, timeout=self._timeout, allow_redirects=True)
            return r.status_code < 400
        except requests.RequestException:
            return False
```

### Slack rendering

New section block inserted between the existing "Links" section and the citation divider in `slack_formatter.format_as_blocks`:

```
🔧 Code & Data
• Code:  github.com/org/paper-repo
         gitlab.com/user/analysis-scripts
• Data:  Zenodo 10.5281/zenodo.12345  — Single-cell expression matrix (100k cells)
         HuggingFace org/model        — Pretrained checkpoints
```

Rules:
- Groups Code links first, then Data links.
- `Code:` group shows one bullet per URL; no labels.
- `Data:` group shows URL + em-dash + label (when label is set).
- Per-category cap **5 by default**, configurable via `extractors.code_data_links.max_links_per_category`.
- Overflow → append `…and N more` line; full list still present in dry-run HTML.
- Empty case → single small line: `🔧 No code/data links found` (so readers know the bot looked; configurable via `show_empty_note: true`).

### Config changes

```yaml
extractors:
  code_data_links:
    enabled: true                      # master toggle; default on
    max_links_per_category: 5
    show_empty_note: true

    sources:
      europepmc: true
      arxiv_ar5iv: true
      crawl4ai: true                   # only fires as last tier

    validation:
      enabled: true
      timeout_s: 3
      cache_ttl_days: 30
      cache_dir: "data/link_cache"

    labeler:
      heuristic:
        enabled: true
        label_keywords:
          - Code
          - Data
          - Dataset
          - Model
          - Weights
          - Repo
          - Repository
          - Website
          - Project page
          - HuggingFace
          - GitHub
          - Zenodo
      llm:
        enabled: true                  # reuses src/llm/ OllamaClient
        always: false                  # if true, label every data link regardless
        max_links_per_call: 20

    platforms:                         # per-platform kill switch; all default on
      github: true
      gitlab: true
      bitbucket: true
      codeberg: true
      zenodo: true
      huggingface: true
      figshare: true
      dryad: true
      osf: true
      synapse: true
```

### Implementation Phases

#### Phase 0 — Multi-paper orchestration (~1 day; independent of link enrichment)

- [ ] `src/url_processor.py`: add `get_all_paper_urls(text) -> list[str]` (order-preserving, de-duplicated). Keep `get_first_paper_url` as a wrapper.
- [ ] `src/url_processor.py`: `process_message(text) -> list[tuple[Optional[PaperMetadata], ChainTrace]]` — iterate, preserve order.
- [ ] `src/formatters/multipaper_renderer.py`: three renderers (`render_chunked`, `render_compact`, `render_per_paper`).
- [ ] `src/slack_client.py`: new `post_paper_batch_response(channel, thread_ts, items, layout)` that awaits `chat.postMessage` sequentially to preserve ordering in Slack.
- [ ] `src/bot.py::run_bot`: iterate `process_message(text)`, apply `slack.max_papers_per_post` cap, dispatch to the selected layout.
- [ ] `src/dryrun/report.py`: group-card rendering for multi-paper parent messages.
- [ ] Unit tests for the three renderers + ordering invariant (mock `chat.postMessage`, assert call-order matches input).
- [ ] Live test: `tests/integration/test_multi_paper_post.py` exercising the real ts-`1776104833` "Papers That Changed AI" post via the Slack fetch (marked `@pytest.mark.live`).

**Ship gate:** 15-paper post in the fyi-papers channel produces (a) 10 correctly-ordered full-card replies in `chunked` default, (b) the `+5 skipped` note, and (c) no missing URLs.

#### Phase 1 — Foundation (~2 days)

- [ ] `src/models/paper_metadata.py`: add `ExternalLink` dataclass + `external_links` field.
- [ ] `src/enrichers/patterns.py`: `LinkPattern` + registry with all 10 platforms + normalize fns.
- [ ] `src/enrichers/heuristic_labeler.py`: tag-prefix + sentence-window rules; unit tests.
- [ ] `src/enrichers/validator.py`: HEAD + diskcache; unit tests.
- [ ] `src/enrichers/code_data_enricher.py`: skeleton `CodeDataEnricher(AbstractEnricher)` with no sources wired yet. Registered in `src/extractors/__init__.py` behind the config flag.
- [ ] `src/formatters/slack_formatter.py`: new section-block renderer; unit tests against fake `PaperMetadata.external_links`.
- [ ] `src/formatters/html_formatter.py`: mirror the section in dry-run cards.
- [ ] `config/config.yaml`: new `extractors.code_data_links` block (defaults above).

**Ship gate:** unit tests green; manually set `external_links` on a PaperMetadata in a REPL → see it rendered in both Slack (dry-run) and HTML.

#### Phase 2 — Cheap sources (~2 days)

- [ ] `src/enrichers/sources/_base.py`: `LinkSource` ABC — `find(meta, trace) -> list[RawLink]`.
- [ ] `src/enrichers/sources/europepmc_fulltext.py`: given a `PaperMetadata` with a DOI, query Europe PMC for the PMCID, then fetch `fullTextXML`. Parse `<ext-link>` + free-text URLs. Wire into the enricher.
- [ ] `src/enrichers/sources/arxiv_ar5iv.py`: given `PaperMetadata.arxiv_id`, fetch `ar5iv.labs.arxiv.org/html/<id>`, parse `<a href>` elements whose domain matches our registry.
- [ ] Live integration tests for each source against one real paper with known links. Candidates (from the 450-h dry-run):
  - arXiv `2604.01949` (annbatch) — expect GitHub.
  - bioRxiv `10.1101/2024.01.02.573745v2` or similar — expect Zenodo / GitHub.

**Ship gate:** at least 3 papers in the live suite return non-empty `external_links` via Europe PMC or ar5iv.

#### Phase 3 — crawl4ai source + LLM labeler (~1.5 days)

- [ ] `src/enrichers/sources/crawl4ai_page.py`: reuse `Crawl4AiFallback` infrastructure. If the LLM metadata path already ran, pull the `fit_markdown` from `trace.crawl4ai_artifacts` instead of re-fetching. Only invoke crawl4ai directly when no artifact exists AND both cheap tiers returned empty.
- [ ] `src/enrichers/llm_labeler.py`: Pydantic `LabelBatch` schema; call `OllamaClient.chat_json`; handle token budget with batching if `len(data_links) > max_links_per_call`.
- [ ] Enricher logic: heuristic pass → LLM pass if any data link remains unlabeled AND `labeler.llm.enabled`.
- [ ] Live `@pytest.mark.live_gpu` test exercising the LLM labeler on a single synthetic link list.

**Ship gate:** a paper that escapes Europe PMC + ar5iv (e.g., Cell article) returns at least one Code or Data link via crawl4ai + (optional) LLM label; degrades gracefully when Ollama endpoint is cold/absent.

#### Phase 4 — Polish + docs (~0.5 day)

- [ ] Dry-run HTML: show `external_links` in each card; show `code_data_source` pill ("via Europe PMC" / "via ar5iv" / "via crawl4ai").
- [ ] README: new "Code & Data links" section with example Slack screenshot.
- [ ] `docs/references/`: add one-pager "How the link-enrichment chain fires" for future maintainers.
- [ ] Extend `ChainTrace.errors` surfacing in the Slack footer to include code-data errors (already generic; just verify wiring).

## Alternative Approaches Considered

| Alternative | Why rejected |
|---|---|
| **Abstract-only scan** (no new fetch) | <10% hit rate — GitHub/Zenodo URLs almost never sit in abstracts. Would ship a feature that's invisible for most papers. |
| **Always use the LLM** for extraction AND labeling | Wasteful on arXiv papers where a 3-line regex handles it. Would add LLM cost to every resolve — currently we only pay the LLM when metadata resolution escalates. |
| **Scrape the publisher page for every paper** (no DOI-first API tier) | Breaks the existing <2 s happy path. Cloudflare/WAF on Cell/Science. Defeats the DOI-first design. |
| **No validation** | 30% of GitHub URLs in biomedical papers >2y old are dead. Posting broken links in public channel looks bad. |
| **Slack interactive overflow menu** ("show links on demand") | Adds Events API / Interactivity complexity (webhooks); most readers don't know the menu exists. Worse UX than an always-visible section. |
| **Separate diagnostic channel** for link stats | Overkill. `ChainTrace` + diagnostic footer already carry source + error info. |

## System-Wide Impact

### Interaction graph

`bot.run_bot()` → `process_message_with_trace(text)` → `extractors.resolve(url, trace)` → `DoiResolverExtractor.extract()`:

1. Locators → `ResolvedIdentifier`.
2. Resolvers → `PaperMetadata` (unchanged).
3. Enrichers (abstract) → fill missing abstract (unchanged).
4. **`CodeDataEnricher.enrich(meta, trace)`** (NEW; runs here):
   - `EuropePmcFulltextSource.find(meta, trace)` → urls (may be [])
   - `ArxivAr5ivSource.find(meta, trace)` → urls (may be [])
   - if both empty AND crawl4ai enabled: `Crawl4AiPageSource.find(meta, trace)`
   - Classify each URL via `patterns.REGISTRY`.
   - `validator.is_alive(url, pattern)` — drop dead links.
   - `heuristic_labeler.label(raw_text, links)` → labeled links.
   - For any still-unlabeled data link: batch through `llm_labeler.label_batch(...)`.
   - Sort + cap; assign to `meta.external_links`; set `trace.code_data_source`.
5. (Existing) Legacy HTML and crawl4ai metadata fallback — unchanged.
6. `slack_client.post_paper_response(..., metadata, trace)` → `format_as_blocks(metadata, trace)`:
   - Existing blocks + **new `🔧 Code & Data` section** (when `external_links` non-empty) + existing citation + diagnostics footer.

### Error & failure propagation

Every source / labeler / validator is wrapped in try/except; an exception anywhere in the enricher:
- is logged at WARNING,
- appended to `trace.errors` (user-visible in diagnostics footer),
- never bubbles up to abort the extraction.

Specific failure classes:
- `EuropePMC HTTP 5xx` → `tenacity`-retry (same pattern as resolvers). Exhausted retries → log + empty list.
- `ar5iv 404 / timeout` → log + empty list (some arXiv papers don't have ar5iv versions).
- `crawl4ai failure` → already handled by its own try/except; enricher sees `None` back and moves on.
- `Ollama endpoint unreachable` during label pass → return heuristic-only labels; log warning.
- `HEAD request hangs` → 3 s timeout kills it; URL dropped.

### State lifecycle risks

- **Validator cache staleness**: a URL alive 30 d ago may be dead today. Mitigation: 30-day TTL means at most 30 d of stale positives in channel. Acceptable given how rarely GitHub repos disappear.
- **Crawl4ai artifact reuse**: if the metadata fallback produced a `fit_markdown`, we reuse it for link scan. Race condition: metadata extract appends to `trace.crawl4ai_artifacts`; link enricher reads it after. Since both run in the same `extract()` call, there's no concurrency risk.
- **Partial list on failure**: if heuristic returns 3 labels for 5 data links and the LLM call for the remaining 2 fails, we post the 3 labeled + 2 unlabeled. No abort on partial success.

### API surface parity

- `extractors.resolve(url)` API unchanged — still returns `Optional[PaperMetadata]`.
- `PaperMetadata` gains a field with a default; all existing callers keep compiling.
- Slack formatter: `format_as_blocks(metadata, trace=None)` signature unchanged; new section is appended conditionally.
- Dry-run HTML: `html_formatter.render_card` mirrors the Slack logic.

### Integration test scenarios

- **Cross-layer**: arXiv URL posted → chain resolves via `ArxivResolver` → `CodeDataEnricher` fires ar5iv source → finds GitHub + HuggingFace → validator confirms both alive → heuristic labels HF as "Model" from tag-prefix → Slack section renders with both bullets.
- **Failure-tolerant**: Europe PMC returns 503 → enricher logs + falls through to ar5iv → ar5iv works → post succeeds; `trace.errors` carries the EPMC warning which surfaces as `:warning:` in the Slack footer.
- **Validation kill**: a GitHub URL in an older arXiv paper 404s → validator drops it; the Code bullet shows only the surviving GitLab link; `trace.steps` records `validator:github:dead` for observability.
- **LLM-path interaction**: Cell paper that had to go through the LLM metadata fallback → `trace.crawl4ai_artifacts` has a markdown file → enricher reuses it → heuristic finds no label for a Zenodo URL → LLM labeler batches a single URL → returns "RNA-seq counts matrix" → Slack renders it.
- **Everything off**: `extractors.code_data_links.enabled: false` → enricher is not constructed → no behavior change from today's main.

## Acceptance Criteria

### Functional requirements

- [ ] `PaperMetadata.external_links` populated for at least 3 of the 7 live integration URLs (Nature, bioRxiv, arXiv, etc.).
- [ ] ArXiv paper `2604.01949` (annbatch) produces at least one GitHub code link.
- [ ] A known Zenodo-citing paper in the live suite produces a `Data:` bullet with a label.
- [ ] A paper with 6+ links per category shows exactly 5 followed by a `…and N more` line.
- [ ] Paper with zero found links shows the single-line "🔧 No code/data links found" note (toggleable).
- [ ] Every link in a Slack reply either has its DOI (non-validated platforms) or a HEAD 2xx response (validated platforms).
- [ ] `extractors.code_data_links.enabled: false` → no code-data section; no enricher calls; bot behaves exactly like today.

**Multi-paper posts (Phase 0):**

- [ ] The ts-`1776104833` "Papers That Changed AI" 15-paper post resolves 10 papers (capped) and produces the `+5 skipped` note in `chunked` default layout.
- [ ] Switching `slack.multi_paper_layout: compact` produces one reply with 10 paper blocks in source-text order.
- [ ] Switching `slack.multi_paper_layout: per_paper` produces exactly 10 threaded replies, one per paper, in source-text order.
- [ ] Replies appear in Slack in the order the URLs appeared in the parent message (assert via `conversations.replies` after post; tolerant of Slack's ±1ms jitter).
- [ ] A single-paper post behaves identically to today (`max_papers_per_post` does not affect single-URL posts).
- [ ] Code & Data enricher runs for every paper in the batch — no "first-paper-only" shortcut.

### Non-functional requirements

- [ ] **Latency**: p95 added overhead ≤2 s when the cheap tiers hit; ≤15 s when crawl4ai + LLM labeler both fire. Instrument via `StepTiming` and assert in tests.
- [ ] **Cost**: for papers that don't need the LLM labeler (most arXiv), zero LLM-token cost.
- [ ] **Idempotence**: same URL, same day → same output (validator cache + label determinism at temperature 0).
- [ ] **Privacy**: no personal data leaked into the diagnostics footer (links only; labels are short and don't contain author names).
- [ ] **Graceful degradation**: Europe PMC 503 → `trace.errors` holds the warning; Slack reply still posts with whatever we have.

### Quality gates

- [ ] Unit-test coverage on `src/enrichers/` ≥ 85%.
- [ ] One `@pytest.mark.live` test per source tier + one end-to-end live test per platform we claim to support.
- [ ] README updated with the Code & Data section (mini-example).
- [ ] Dry-run HTML artifact visually inspected (I'll generate one against the fyi-papers channel for the reviewer).

## Success Metrics

- In a 7-day dry-run window, ≥60% of papers that *have* shared code or data (per manual audit on 10 random papers) surface at least one correctly-labeled link.
- Zero false positives: no dead links posted to the channel in 30 days post-launch.
- User feedback: the bot's replies are "more useful" per a quick poll after 2 weeks.

## Dependencies & Prerequisites

- Already installed: `diskcache`, `requests`, `beautifulsoup4`, `lxml`, `ollama`, `pydantic`, `tenacity`. No new top-level deps.
- The existing `src/llm/OllamaClient` stays frontend-compatible — this plan doesn't change its API.
- The existing `Crawl4AiFallback` must remain reusable from outside its current call site; minor refactor to expose a `fetch_page_markdown(url, trace) -> Optional[str]` helper without triggering the LLM metadata extraction.
- `config/.env.example` gets `CONTACT_MAILTO` referenced in the Europe PMC calls (already committed in prior fix).

## Risk Analysis & Mitigation

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Europe PMC fulltext schema drifts | Low | Medium | Dedicated live integration test catches; JATS parsing is tolerant. |
| ar5iv.labs.arxiv.org goes away | Low | Low | Fall through to crawl4ai path for arXiv; PRD notes the dependency. |
| GitHub rate-limits our HEAD probes (60/hr unauth) | Medium | Low | 30-day cache absorbs most traffic; optional `GITHUB_TOKEN` env for 5k/hr lift (documented in README). |
| LLM hallucinates a label | Medium | Low | Schema forces `<=80 chars`; label is advisory — the URL is the load-bearing field. User can disable LLM labeler via config. |
| Paper has a huge backmatter with 50+ URLs | Low | Medium | Per-category cap (default 5) prevents visual overflow; caps are configurable. |
| Crawl4ai-page source double-fetches | Medium | Low | Reuse `ChainTrace.crawl4ai_artifacts` when present; emit single HTTP fetch regardless of how many link sources want it. |

## Future Considerations

- **Interactive "show all links" button** — Slack Block Kit `actions` block + response_url → ephemeral message with full un-capped list. Skip until someone asks.
- **Paper summarization via the LLM labeler path** — the Ollama endpoint is already warm; a "summarize this paper" reaction emoji is one slash command away.
- **License / CC-BY badges on data links** — augment `ExternalLink` with `license` after the DOI resolver; render in the bullet.
- **Per-channel config profiles** — some channels care about code only; others want data emphasized. Can live under `slack.channels.<id>.code_data_links.*`.

## Documentation Plan

- `README.md` — add a "Code & Data links" section with a sample Slack screenshot + config knobs.
- `docs/references/code-data-link-enrichment.md` — ops reference: how each source fires, how the validator cache is inspected, how to add a new platform.
- In-code docstrings on every new module (already budgeted into Phase 1).

## Sources & References

### Origin

- **Brainstorm document:** [docs/brainstorms/2026-04-22-code-data-link-extraction-brainstorm.md](../brainstorms/2026-04-22-code-data-link-extraction-brainstorm.md) — key decisions carried forward verbatim:
  - Layered source chain (Europe PMC → ar5iv → crawl4ai) _(see brainstorm §"Why This Approach")_
  - Hybrid labeling (heuristic + LLM) _(see brainstorm §"Key Decisions")_
  - HEAD validation + 30-day cache; skip Zenodo/Dryad/figshare/OSF _(see brainstorm §"Key Decisions")_
  - Dedicated Block Kit section `🔧 Code & Data` between abstract and citation _(see brainstorm §"What We're Building")_
  - Extensible `LinkPattern` registry with platform kill-switches _(see brainstorm §"Module Sketch")_

### Internal references

- `AbstractEnricher` seam & orchestration: `src/extractors/base_extractor.py:84` (`AbstractEnricher`), `src/extractors/base_extractor.py:185` (enricher loop in `DoiResolverExtractor.extract`).
- Europe PMC client helpers to reuse: `src/extractors/resolvers/europepmc_resolver.py`.
- Reusable crawl4ai fetch infrastructure: `src/fallback/crawl4ai_fetcher.py:21` (`Crawl4AiFallback`), `src/fallback/crawl4ai_fetcher.py:95` (`_crawl_async`).
- Reusable LLM call shape: `src/llm/ollama_client.py:60` (`OllamaClient.chat_json`).
- Diskcache pattern precedent: `src/upgrades/version_check.py:164` (`_make_diskcache`).
- Slack Block Kit section builders: `src/formatters/slack_formatter.py:104-172` (`create_section`, `create_context`, etc.).
- Previous plan (whose chain we're extending): [docs/plans/2026-04-22-feat-doi-first-extractor-chain-plan.md](2026-04-22-feat-doi-first-extractor-chain-plan.md).

### External references

- Europe PMC REST API: https://europepmc.org/RestfulWebService
- Europe PMC fulltext endpoint: `https://www.ebi.ac.uk/europepmc/webservices/rest/article/{PMCID}/fullTextXML`
- ar5iv (arXiv HTML rendering): https://ar5iv.labs.arxiv.org/
- GitHub REST API (optional HEAD auth): https://docs.github.com/en/rest/authentication/authenticating-to-the-rest-api
- Slack Block Kit `section` limits: https://api.slack.com/reference/block-kit/blocks#section

### Related work

- ChromBERT Cell Genomics fix (shipped in commit `7b6ef2c`) — the Cell-family PII locator robustness is the direct precursor for this enricher; same ISSN-letter class of bug would also break any label regex built on `\d{4}` patterns.

## AI-Era Notes

- This plan was deepened against a 450-hour dry-run of the live `#fyi-papers` channel — every "what if" in the design is grounded in a real Slack message, not a hypothetical.
- Qwen3.6-35B-A3B on the repo-local Ollama endpoint is the LLM for the labeler; sampling from the `docs/research/2026-04-22-doi-first-extractor-deepen/ollama-qwen3-structured-output.md` report, we know: use native `/api/chat`, `think=False`, defensive `<think>` strip, temperature 0.
- Human review required before merge: (a) the LLM-labeler prompt (easy to hallucinate wrong labels), (b) the HEAD-validation policy (false drops hurt user trust), (c) the 5-link-per-category cap (might be too strict for some workflows — treat as config default).
