---
title: Full-text URL rewrite + local post logs + render bugfixes
type: fix
status: completed
date: 2026-04-22
origin: docs/brainstorms/2026-04-22-fulltext-url-rewrite-and-post-logs-brainstorm.md
---

# Full-text URL rewrite + local post logs + render bugfixes

## Overview

Four small, coupled fixes to close the gap between "paper posted" and "card is correct + auditable":

1. **bioRxiv/medRxiv `.full` URL rewrite** in the Code & Data enricher so crawl4ai scans the body (where `Data and code availability` sections live) instead of the landing-page abstract.
2. **Local post logs** — one HTML artifact per live cron fire under gitignored `data/post_logs/`, reusing `html_formatter`. Auto-prune at 30 days.
3. **`• Paper: View on` render bug** — suppress/repair the empty-`publisher` bullet in `build_links_section`.
4. **`(n.d.)` citation bug** — always populate `arxiv_id` for arXiv URLs (even when the arxiv API path failed and a fallback resolver produced the metadata), so `extract_year`'s existing yymm logic kicks in.

All four changes are scoped narrowly. No new deps. No behavior change for non-bioRxiv/medRxiv publishers.

## Problem Statement / Motivation

**(1) Full-text gap.** The Borzoi-GWAS bioRxiv post (`https://www.biorxiv.org/content/10.1101/2025.07.09.663936v1`) surfaced zero Code & Data links even though `https://www.biorxiv.org/content/10.1101/2025.07.09.663936v1.full#sec-25` lists four: `github.com/calico/baskerville`, `github.com/omerwe/polyfun`, `storage.googleapis.com/seqnn-share/sniff/borzoi_102_annotation_set`, and `console.cloud.google.com/storage/browser/seqnn-share/sniff/borzoi_veps`. Root cause: `Crawl4AiPageSource` uses `meta.url` verbatim; bioRxiv/medRxiv serve only the abstract at that URL.

**(2) No audit trail for live runs.** When a posted card is wrong or a link is missing, there's no local artifact to inspect — only the `logs/cron.log` stream. The existing `dry_runs/*.html` proves the template works; we just need to route the live path through it too.

**(3) `• Paper: View on`.** When the resolver chain couldn't identify a publisher, `metadata.publisher` is empty and `build_links_section` emits the broken bullet `*Paper:* <url|View on >`.

**(4) `(n.d.)` citations on arXiv.** User example: `arxiv.org/abs/2604.11307` (PaperScope) renders with `(n.d.)` even though `extract_year` already has an arXiv-ID yymm fallback. Hypothesis: when the arxiv API call fails and the fallback-LLM metadata path produces the `PaperMetadata`, `arxiv_id` is left empty — so `extract_year` has nothing to derive from.

## Proposed Solution

### (1) bioRxiv/medRxiv `.full` rewrite
Extend `src/enrichers/sources/crawl4ai_page.py::_normalize_url_for_fetch` with a second regex alongside the existing arXiv `/pdf/`→`/abs/` rule. Applies only in the Code & Data path (not metadata fallback — see brainstorm: decision `Rewrite applies to Code & Data fetch only`).

```python
# src/enrichers/sources/crawl4ai_page.py
_BIORXIV_FULL_RE = re.compile(
    r'^(https?://(?:www\.)?(?:biorxiv|medrxiv)\.org/content/10\.\d+/[^/?#]+?)(?:\.full)?(?:[?#].*)?$',
    re.I,
)

def _normalize_url_for_fetch(url: str) -> str:
    m = _ARXIV_PDF_RE.match(url)
    if m:
        return f'{m.group(1)}/abs/{m.group(2)}'
    m = _BIORXIV_FULL_RE.match(url)
    if m and not url.rstrip('/').endswith('.full'):
        return f'{m.group(1)}.full'
    return url
```

### (2) Local post logs
Add `src/post_log.py` (one module, ~80 LOC). Called at the end of `run_bot` in `src/bot.py` (after the message loop, before `state.set_last_run()`). It:

- Accumulates `(parent_ts, meta, trace, posted: bool)` tuples during the loop.
- At end-of-run, renders an HTML page via `html_formatter.render_page(...)` (same call shape as `dryrun/report.py::run_dry_run`).
- Writes to `<project_root>/data/post_logs/<YYYY-MM-DD-HHMM>.html`.
- Prunes files in that directory older than `diagnostics.post_logs.retention_days` (default 30).

Config knob added under existing `diagnostics:` block in `config/config.yaml`:

```yaml
diagnostics:
  post_logs:
    enabled: true
    retention_days: 30
    output_dir: "data/post_logs"
```

`.gitignore` already has `data/*.json` + `data/upgrade_cache/` but not `data/post_logs/`. Add `data/post_logs/` explicitly.

### (3) Empty-publisher bullet
Edit `src/formatters/slack_formatter.py::build_links_section` (currently line 297):

```python
# before
if metadata.url and not metadata.arxiv_id:
    links.append(f"• *Paper:* <{metadata.url}|View on {metadata.publisher}>")

# after
if metadata.url and not metadata.arxiv_id:
    label = f"View on {metadata.publisher}" if metadata.publisher else _domain_of(metadata.url)
    if label:
        links.append(f"• *Paper:* <{metadata.url}|{label}>")
```

Add a tiny `_domain_of(url)` helper that returns the registrable domain (`biorxiv.org` from `https://www.biorxiv.org/content/...`). Fall-through safe: if the URL is unparseable, skip the bullet entirely.

### (4) Backstop `arxiv_id` population
Single-line safety net in `src/extractors/base_extractor.py::DoiResolverExtractor.extract`, right before returning: if `meta.arxiv_id is None` and the source URL matches `arxiv_locator._ARXIV_RE`, set `meta.arxiv_id` from the regex group. Ensures that even when a non-arxiv resolver (or the LLM fallback) produced the metadata, the arXiv ID is always populated, so `extract_year`'s yymm logic works.

Optionally also tighten `ArxivResolver.resolve` to log at WARN when `<published>` is missing, to make future debugging easier.

## Technical Considerations

- **No new dependencies.** All four fixes reuse existing infrastructure (re, pathlib, existing html_formatter, existing extract_year logic).
- **Performance.** `.full` bioRxiv pages are larger than the landing page (~300–700 KB vs ~30 KB); crawl4ai's chromium render adds ~1–2 s. Acceptable: fires only for bioRxiv/medRxiv papers that reached the `Crawl4AiPageSource` tier, which is after EuropePMC+ar5iv already tried.
- **Concurrency.** Cron fires every 10 min; a new run starting while a previous one is still writing its post log would collide only if the timestamp collides (mmHH-truncated). Use full ISO-compatible stamp `YYYY-MM-DD-HHMM` — sufficient granularity given 10-min cron cadence.
- **Config back-compat.** New `diagnostics.post_logs.*` keys are optional (`enabled: true` default). Existing configs continue to work.

## System-Wide Impact

- **Interaction graph.**
  `run_bot` → per-parent loop → `process_message` → `extractors.resolve` → (chain) → `post_paper_response` / `post_paper_batch_response` → after loop, **NEW** `post_log.write_run_html(runs_accumulator)` → **NEW** `post_log.prune_old()`.
- **Error propagation.** Post-log write is best-effort: any IOError is logged at WARN and does **not** abort the run (the replies are already posted). Rewrite regex misses fall through to the original URL unchanged — same behavior as today.
- **State lifecycle.** No state mutation. `data/processed_messages.json`, `data/link_cache/` untouched. The post log is a side-channel audit artifact.
- **API surface parity.** `Crawl4AiPageSource` is the only site that needs the `.full` rewrite; `Crawl4AiFallback._crawl` (metadata fallback) intentionally does not (decided in brainstorm).
- **Integration test scenarios.** (see Testing below.)

## Acceptance Criteria

### Code & Data — bioRxiv full-text
- [x] `_normalize_url_for_fetch('https://www.biorxiv.org/content/10.1101/2025.07.09.663936v1')` returns `…v1.full`.
- [x] Already-suffixed inputs (`…v1.full`) and unrelated URLs pass through unchanged.
- [x] medRxiv URL pattern handled identically.
- [ ] After rerunning the bot on the Borzoi post, its `🔧 Code & Data` section lists `github.com/calico/baskerville` and `github.com/omerwe/polyfun` and the two `storage.googleapis.com`/`console.cloud.google.com` data URLs.

### Post logs
- [x] On each live `run.py` run with ≥1 post, `data/post_logs/YYYY-MM-DD-HHMM.html` is created.
- [x] The HTML file opens cleanly in a browser and renders every posted paper's card + ChainTrace + external links.
- [x] Files in `data/post_logs/` older than `retention_days` (default 30) are pruned on each run.
- [x] `.gitignore` excludes `data/post_logs/`.
- [x] `diagnostics.post_logs.enabled: false` short-circuits the writer (no file created, no prune).

### Render bugs
- [x] When `metadata.publisher` is empty, the `• *Paper:* …` bullet either shows the URL's domain or is omitted — never `View on ` with a trailing space.
- [x] The APA citation for `arxiv.org/abs/2604.11307` renders `(2026).`, never `(n.d.).`, regardless of which resolver path populated the metadata.
- [x] `meta.arxiv_id` is populated whenever `meta.url` matches the arXiv locator regex, even when the arxiv API path failed.

### Tests
- [ ] New unit test `tests/unit/test_url_normalize.py` covering bioRxiv + medRxiv + arXiv + pass-through cases.
- [ ] New unit test `tests/unit/test_post_log.py` covering (a) empty run → no file, (b) non-empty run → file exists with expected title/cards, (c) pruning with a pre-seeded old file.
- [ ] New unit test `tests/unit/test_slack_links_section.py` covering empty `publisher` path (domain fallback + omission).
- [ ] New unit test in `tests/unit/test_citation_formatter.py` (or amend existing) verifying `extract_year` yields `'2026'` for a `PaperMetadata(arxiv_id='2604.11307', publication_date=None)`.
- [ ] New unit test for the `DoiResolverExtractor` backstop: URL is an arXiv abs link but input `PaperMetadata` has `arxiv_id=None` → extractor populates it.
- [ ] All existing unit tests pass.

## Success Metrics

- 0 Slack posts with `• Paper: View on` (trailing space) in the next 20 days.
- 0 `(n.d.)` citations on arXiv papers for whom we can derive a year from `arxiv_id`.
- On the next cron run that processes the Borzoi post, the `🔧 Code & Data` section is non-empty with ≥2 of the 4 known links.
- `data/post_logs/` contains one HTML file per cron run that had ≥1 paper, never exceeds 30 days of history.

## Dependencies & Risks

- **Risk: bioRxiv `.full` URL 404s on some preprints.** Mitigation: if the `.full` fetch returns empty markdown, `Crawl4AiPageSource` already returns `(None, [])` and the overall enricher simply finds no code/data links (same as today). No crash.
- **Risk: prune deletes files while a concurrent run is writing.** Mitigation: prune runs after the write, on the same process. No concurrent writer on the 10-min cron (each fire takes <2 min).
- **Risk: post-log HTML pushes `data/` over a disk quota.** Mitigation: 30-day retention + HTML is ~50 KB per paper. At 50 papers/day for 30 days that's ~75 MB — negligible on this HPC.
- **Risk: the arxiv_id backstop regex matches a non-arxiv URL.** Mitigation: reuse the exact regex from `ArxivLocator` (`_ARXIV_RE`) — already battle-tested.

## Implementation Plan

One pass, ordered by dependency. No phases needed.

### Step 1 — URL rewrite (bioRxiv/medRxiv)
- Edit `src/enrichers/sources/crawl4ai_page.py`: add `_BIORXIV_FULL_RE` + extend `_normalize_url_for_fetch`.
- Add `tests/unit/test_url_normalize.py` — covers arxiv + biorxiv + medrxiv + already-normalized + pass-through.

### Step 2 — `arxiv_id` backstop
- Edit `src/extractors/base_extractor.py::DoiResolverExtractor.extract` to populate `meta.arxiv_id` from `source_url` when unset.
- Add test in `tests/unit/test_extractors_chain.py` (or new file) — covers arXiv URL + metadata-without-arxiv_id input → arxiv_id set after extract.

### Step 3 — `• Paper: View on` fix
- Edit `src/formatters/slack_formatter.py::build_links_section`: add `_domain_of(url)` helper, branch on empty publisher.
- Add `tests/unit/test_slack_links_section.py` — asserts domain fallback + no-publisher omission.

### Step 4 — Post logs module
- Create `src/post_log.py` with `accumulate(parent_ts, meta, trace, posted)`, `write_run_html(project_root, cfg)`, `prune_old(project_root, cfg)`.
- Edit `src/bot.py::run_bot`: (a) instantiate a `PostLog` accumulator, (b) call `.accumulate(...)` from inside the loop after each successful `post_paper_response`/`post_paper_batch_response`, (c) call `.write_run_html()` and `.prune_old()` before returning.
- Add `diagnostics.post_logs` block to `config/config.yaml` with inline comments.
- Add `data/post_logs/` to `.gitignore`.
- Add `tests/unit/test_post_log.py` — empty run, populated run, retention prune.

### Step 5 — Docs
- Extend `CLAUDE.md` Key Files table with `src/post_log.py`.
- Extend `README.md` ops section with "where to find live-run logs".

### Step 6 — Live verification
- `uv run pytest` — all tests green.
- Delete the current Borzoi bot reply (`scripts/delete_bot_messages.py --parent-ts <ts>`).
- `uv run run.py --dry-run --lookback-hours 24 --open` — confirm Borzoi card now lists the 4 code/data URLs.
- One real `uv run run.py` pass. Verify `data/post_logs/<stamp>.html` opens.

## Alternative Approaches Considered

- **Generic `.full`/`/fulltext` heuristic** across all publishers. Rejected (see brainstorm): too many publisher quirks, fragile, most publishers already work.
- **Apply rewrite to the metadata-fallback crawl4ai path too.** Rejected: the abstract page is faster and sufficient for title/authors/abstract extraction.
- **JSON-per-paper audit logs** instead of HTML. Rejected: the HTML template already exists; no new renderer to write; humans scan HTML faster than JSON.
- **Rolling-by-count retention** instead of days. Rejected: less intuitive for "can I see last month's posts?" queries.
- **Use Slack's own `chat.getPermalink` as the audit source.** Rejected: doesn't capture ChainTrace (timings, which sources fired, LLM usage).

## Sources & References

### Origin
- **Brainstorm:** [docs/brainstorms/2026-04-22-fulltext-url-rewrite-and-post-logs-brainstorm.md](../brainstorms/2026-04-22-fulltext-url-rewrite-and-post-logs-brainstorm.md). Carried-forward decisions: bioRxiv/medRxiv-only rewrite scope, Code-&-Data-only rewrite application, HTML-reusing-html_formatter log format, 30-day auto-prune retention, empty-publisher bullet fix, arxiv-id backstop for `(n.d.)`.

### Internal references
- URL-rewrite precedent: `src/enrichers/sources/crawl4ai_page.py:30–41` (arXiv `/pdf/`→`/abs/`).
- Bullet bug site: `src/formatters/slack_formatter.py:297`.
- Year derivation: `src/formatters/citation_formatter.py:135–170` (already has yymm fallback — just needs `arxiv_id` to be non-null).
- ArxivLocator regex to reuse: `src/extractors/locators/arxiv_locator.py:14`.
- HTML renderer to reuse: `src/formatters/html_formatter.py` (`render_page`, `render_card`, `render_upgrades`).
- Dry-run reference implementation: `src/dryrun/report.py:162–182` (same `render_page` call shape to mirror).
- Extractor orchestrator: `src/extractors/base_extractor.py::DoiResolverExtractor.extract`.
- Run loop hook point: `src/bot.py::run_bot` around line 163 (`state.mark_processed`).
- Config conventions: `config/config.yaml` `diagnostics:` block.

### Borzoi paper (test subject)
- https://www.biorxiv.org/content/10.1101/2025.07.09.663936v1.full#sec-25 — "Data and code availability".

### Related prior plans
- `docs/plans/2026-04-22-feat-code-data-link-enrichment-plan.md` — shipped; defines the enricher pipeline this plan patches.
- `docs/plans/2026-04-22-feat-doi-first-extractor-chain-plan.md` — shipped; defines the resolver chain this plan adds a backstop to.
