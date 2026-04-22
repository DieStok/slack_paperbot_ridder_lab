---
title: Full-text URL rewrite + local post logs + render bugfixes
date: 2026-04-22
type: brainstorm
status: active
---

# Full-text URL rewrite + local post logs + render bugfixes

## What We're Building

Four small, coupled fixes that collectively close the gap between "paper posted" and "paper card is correct and auditable":

1. **Full-text URL rewrite (bioRxiv/medRxiv)** — when the Code & Data enricher's `Crawl4AiPageSource` falls back to fetching the publisher page, rewrite bioRxiv/medRxiv landing URLs from `/content/<doi>v1` to `/content/<doi>v1.full` before handing to chromium. Mirrors the arXiv `/pdf/` → `/abs/` fix already in place.

2. **Local post logs** — for every live run, write a gitignored HTML artifact under `data/post_logs/` (same renderer as `dry_runs/`), showing each posted paper's card + ChainTrace + discovered external links. Auto-prune entries older than 30 days.

3. **"Paper: View on" bug** — `build_links_section` emits `*Paper:* <url|View on {metadata.publisher}>` even when `publisher` is empty, producing the broken "View on" tail. Either skip the bullet when publisher is falsy or fall back to the URL's domain.

4. **"n.d." citation bug** — APA citations fall back to `(n.d.)` when `publication_date` is missing. Seen on arXiv papers that do have a submission date on the abs page (e.g. `arxiv.org/abs/2604.11307` shows "13 April [2026]"). The arXiv resolver either isn't populating `publication_date`, or we're not using the arXiv ID's yymm encoding as a last-resort year source.

## Why This Approach

**The URL gap is real and narrow.** Example: the Borzoi paper's "Data and code availability" section lists `github.com/calico/baskerville`, `github.com/omerwe/polyfun`, a `storage.googleapis.com` model bucket, and a `console.cloud.google.com` VEP release — all of which live at `https://www.biorxiv.org/content/10.1101/2025.07.09.663936v1.full#sec-25`. The landing page (`…v1`) carries only the abstract, so crawl4ai returns a markdown blob that never mentions those URLs. One regex rewrite fixes the whole class.

**YAGNI — other publishers already work.** Nature/Science/Cell/OUP serve the body on the canonical URL (or hide it behind a paywall we can't bypass anyway). PMC and arXiv are covered by `EuropePmcFulltextSource` and `ArxivAr5ivSource`, which already pull real full text. Generalizing the rewrite risks breakage without proportional upside.

**Post logs unblock auditing without adding a service.** The existing `html_formatter` already renders one nice HTML table per dry-run; wiring it to the live path under a different output directory is a ~20-LOC change. The user can open the file, scan diagnostics, and spot missing links with no new tooling.

## Key Decisions

- **Scope of rewrite:** bioRxiv + medRxiv only. Targeted, low-risk, high-value. Hook lives in `Crawl4AiPageSource._normalize_url_for_fetch` next to the arXiv rule.
- **Rewrite applies to Code & Data fetch only.** The metadata-fallback crawl4ai path (DOI chain failure → title/authors/abstract) keeps using the abstract URL — it's faster and carries enough signal.
- **Post log format:** HTML per run, reusing `html_formatter.render_report` (same shape as `dry_runs/*.html`).
- **Post log location:** `data/post_logs/` — already under the gitignored `data/` tree (next to `link_cache/` and `processed_messages.json`).
- **Retention:** auto-prune files older than 30 days on each cron fire. Matches the 30-day link-cache TTL for consistency.
- **Write-path hook:** emit the HTML at the end of `run_bot` after all parents are processed, using the traces collected during the run. No per-paper extra I/O during posting.
- **Index filename pattern:** `post_logs/YYYY-MM-DD-HHMM.html` to align with the existing dry-run naming.
- **"View on {publisher}" fix:** if `metadata.publisher` is empty, skip the `*Paper:* …` bullet entirely when a DOI or arXiv link already covers the paper; otherwise fall back to the URL's registrable domain (e.g. `biorxiv.org`).
- **"n.d." fix:** teach the arXiv resolver to populate `publication_date` from the arXiv API's `<published>` element; add a last-resort year derivation from the arXiv ID's yymm prefix (`2604.11307` → 2026). Update `extract_year()` to consult `arxiv_id` when `publication_date` is absent.

## Resolved Questions

- *How broad should the URL rewrite be?* → bioRxiv + medRxiv only.
- *What form should logs take?* → HTML per run, reusing `html_formatter`.
- *Retention?* → Auto-prune older than 30 days (config knob: `post_logs.retention_days`).
- *Apply rewrite to metadata fallback too?* → No. Code & Data enricher only.

## Open Questions

None — all design choices resolved. Ready to move to planning/implementation.

## Success Criteria

- The Borzoi-GWAS bioRxiv paper, after rebuild, surfaces `github.com/calico/baskerville`, `github.com/omerwe/polyfun`, and the two `storage.googleapis.com` / `console.cloud.google.com` data links in its `🔧 Code & Data` section.
- After a cron run, `data/post_logs/YYYY-MM-DD-HHMM.html` exists and shows every paper that was posted with its full card + trace.
- Files older than 30 days in `data/post_logs/` are pruned automatically on run start.
- No change to the observable Slack output for non-bioRxiv/medRxiv publishers.
- `PaperScope` (arXiv 2604.11307) and other arXiv papers no longer show `(n.d.)` in the citation — year derives from `publication_date` or the arXiv ID yymm.
- No stray `• Paper: View on` bullet when `publisher` is empty; the bullet is either omitted (if DOI/arXiv already link it) or shows the URL's domain.
- Existing unit tests still pass; new tests lock in the bioRxiv rewrite, arXiv-year fallback, and empty-publisher bullet omission.

## Scope Boundaries (out of scope)

- Generalized abstract→fulltext routing for Cell/OUP/Science.
- Paywall bypass or cookie injection.
- JSON sidecars for posts (HTML-only for now; easy to add later if needed).
- Live-run retry loop if `.full` 404s — if the rewrite URL doesn't exist, we'll fall back to the original landing page (same behavior as today).

## Sources

- Referenced paper: https://www.biorxiv.org/content/10.1101/2025.07.09.663936v1.full#sec-25 — "Data and code availability" shows the pattern.
- Existing rewrite pattern: `src/enrichers/sources/crawl4ai_page.py::_normalize_url_for_fetch` (arXiv `/pdf/` → `/abs/`).
- Existing HTML renderer: `src/formatters/html_formatter.py` + `src/dryrun/report.py`.
- Architecture diagrams: `docs/diagrams/03-code-data-enricher.md`.
