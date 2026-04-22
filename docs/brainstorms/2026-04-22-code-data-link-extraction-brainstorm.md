---
title: Extract code + data links from papers and surface them in Slack
type: feat
status: brainstorm
date: 2026-04-22
---

# Extract code + data links from papers and surface them in Slack

## What We're Building

A **configurable** post-resolution enrichment step that scans each resolved paper for shared code (GitHub / GitLab / Bitbucket / Codeberg) and data (Zenodo / HuggingFace / figshare / Dryad / OSF / Synapse) URLs, validates them, and adds a **Code & Data** section to the Slack reply. Default-on; gracefully degrades to today's output when any part of the lookup fails.

Example output section appended to the existing Block Kit reply:

```
🔧  Code & Data
   • Code:  github.com/org/paper-repo
           gitlab.com/user/analysis-scripts
   • Data:  Zenodo 10.5281/zenodo.12345  — “Single-cell expression matrix (100k cells)”
           HuggingFace foo/bar-model     — “Pretrained checkpoints”
```

When nothing is found: a single small "no code/data links found" note, so it's never invisible.

## Why This Approach

The existing DOI-first chain gives us authoritative bibliographic data (CrossRef / NCBI / OpenAlex / Europe PMC) but intentionally *doesn't* fetch full paper text — that's what keeps the happy path sub-2s with no HTML scraping. Code/data URLs almost never live in abstracts; they live in **Data Availability** and **Code Availability** sections at the end of the manuscript.

So we add a **second enrichment tier** that pulls just enough full text to find the URLs, staying cheap on the common case:

1. **Europe PMC full text** — free, structured, covers ~6M biomedical open-access articles. No new dependencies; plain HTTP.
2. **arXiv ar5iv HTML** — arxiv-vanity-style rendered HTML for arXiv papers. No auth, fast.
3. **crawl4ai fetch of the publisher page** — only when 1+2 missed. Reuses the Phase-2 browser we already have. Adds ~5-10 s.

The link-discovery step itself is a **hybrid**:
- **Heuristic pattern pass first** — many papers (especially arXiv) list links in a stylized way (`GitHub: <url>; HuggingFace: <url>; Website: <url>`). A few regex + keyword rules handle 60-80% of cases without any LLM call.
- **LLM pass as fallback** — when heuristics find nothing or when we need high-quality labels for data links (e.g. "Single-cell expression matrix (100k cells)"). We already pay for the LLM when the metadata chain falls through to it; reusing it here is ~free.

Every discovered URL is **HEAD-checked** (2-3 s timeout, cached 30 d in diskcache) to drop dead links before they reach Slack. Zenodo / figshare / Dryad / OSF DOIs skip validation (DOIs don't rot).

The whole feature lives behind `extractors.code_data_links.enabled: true` (default on). Any sub-tier can be flag-disabled (e.g. disable crawl4ai for this feature on low-VRAM setups) without breaking metadata resolution.

## Key Decisions

- **Sources (layered):**
  1. Europe PMC full-text JSON — biomedical open-access
  2. arXiv ar5iv HTML — arXiv preprints
  3. crawl4ai fetch of publisher page — closed-access journals, only when 1+2 empty
  *(Abstract-only scanning rejected — <10% hit rate, not worth the code.)*

- **Scope — platforms we extract (extensible by design):**
  - **Code:** GitHub, GitLab, Bitbucket, Codeberg
  - **Data:** Zenodo (by DOI + zenodo.org/record/), HuggingFace (datasets + models), figshare, Dryad, OSF, Synapse
  - Implementation: each platform is a small `LinkPattern` dataclass (domain, URL regex, kind, normalize_fn) so adding one is a ~10-line file.

- **Rendering:** dedicated Block Kit section `🔧 Code & Data` **after the abstract, before the APA citation**. Inside: two sub-lists — `Code:` (unlabeled, just the repo root) and `Data:` (URL + short label when we have one).

- **Label derivation (hybrid):**
  - **Heuristic:** parse the sentence around each URL; when the paper uses a stylized tag-like format (`HuggingFace: <url>`, `Data: <url>`, `Code available at <url>`), use the tag as the label. Cheap, no LLM, config-pluggable rule list.
  - **LLM:** when heuristics don't find a confident label for a data URL, hand the page markdown + the candidate URL list to Qwen3.6 with a small `{url, kind, short_label}` schema. Reuse the already-running Ollama endpoint.

- **Validation:**
  - HEAD-check GitHub / GitLab / Bitbucket / Codeberg / HuggingFace (2–3 s timeout).
  - Skip validation for Zenodo / figshare / Dryad / OSF DOIs (permanent by design).
  - Cache HEAD results for 30 d in `data/link_cache/` (diskcache).

- **Empty case:** one small note in the reply ("🔧 No code/data links found"). User sees the bot looked; no silent failure. Diagnostic trace captures *which* tiers fired and what each returned.

- **Trigger:** always-on, config-gated. Runs for every successfully-resolved paper. Cheapest tiers first; most papers never escalate to crawl4ai.

- **Fault tolerance:** every tier wrapped in try/except; one failure never aborts the extraction. `ChainTrace.errors` carries the exception line for observability.

## Implementation Sketch (for the plan to flesh out)

```
src/enrichers/
├── __init__.py               # builds the CodeDataEnricher in extractors.__init__
├── code_data_enricher.py     # orchestrator: source-tiered fetch + merge
├── sources/
│   ├── europepmc_fulltext.py # fetch /europepmc/webservices/rest/article/PMC... /fullTextXML
│   ├── arxiv_ar5iv.py        # fetch ar5iv.labs.arxiv.org/html/<arxiv_id>
│   └── crawl4ai_page.py      # reuses src/fallback/crawl4ai_fetcher
├── patterns.py               # LinkPattern registry (GitHub, Zenodo, HF, …)
├── heuristic_labeler.py      # cheap sentence-window + tag-prefix parser
├── llm_labeler.py            # schema + prompt for Qwen3.6 label pass
└── validator.py              # HEAD-check with diskcache TTL
```

`PaperMetadata` gains:

```python
@dataclass
class ExternalLink:
    kind: str          # 'code' | 'data'
    platform: str      # 'github' | 'zenodo' | 'huggingface' | ...
    url: str
    label: Optional[str] = None

@dataclass
class PaperMetadata:
    ...                # existing fields unchanged
    external_links: List[ExternalLink] = field(default_factory=list)
```

Slack formatter appends a section block when `external_links` is non-empty.

`ChainTrace` gains `external_link_source` (which tier produced the links) so diagnostics can show it.

## Open Questions

None blocking. Plan-time questions (not brainstorm-level):

1. How many links per category before we truncate with "… and N more"? Suggest 5.
2. Do we want a link-dedup rule beyond domain equality (e.g. `github.com/x/y` vs `github.com/x/y/tree/main`)? Suggest normalize-on-insert.
3. Do we render the label as italics or plain? Plan can decide based on Block Kit constraints.

## Sources & References

- Europe PMC full-text API — `https://www.ebi.ac.uk/europepmc/webservices/rest/article/<PMCID>/fullTextXML`
- ar5iv (arXiv HTML) — `https://ar5iv.labs.arxiv.org/html/<arxiv_id>`
- Dry-run output 2026-04-22 that kicked this brainstorm: `dry_runs/2026-04-22-0846.html` — the Nature paper `d41586-026-00911-3` and the bioRxiv preprint `10.64898/2026.03.24.713040` both have implicit code/data URLs that the current bot isn't surfacing.
- Live-tested LLM extractor infra we'd reuse: `src/llm/` (Ollama + native `/api/chat` + Pydantic-schema output).
