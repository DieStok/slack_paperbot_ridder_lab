"""Headless-browser fallback for URLs that all the API resolvers missed.

Two-stage strategy per research:
  1. Fetch the page with a managed-browser profile for Cloudflare bypass.
  2. First try `JsonCssExtractionStrategy` on Google-Scholar `citation_*` meta
     tags — deterministic, LLM-free, covers most scholarly pages.
  3. If meta-scrape is insufficient, hand the pruned markdown to the LLM.

Only imported when `.[fallback]` extras are installed (crawl4ai + ollama +
pydantic).
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from ..diagnostics import ChainTrace
from ..models.paper_metadata import PaperMetadata
from ..utils.logger import get_logger


class Crawl4AiFallback:
    """Fallback entry registered with `DoiResolverExtractor`.

    Exposes `fetch_and_extract(url, trace)` which returns PaperMetadata or None.
    """

    name = 'crawl4ai'

    def __init__(self, fb_cfg: Dict[str, Any], *, project_root: Path):
        self._cfg = fb_cfg
        self._project_root = project_root
        self._log = get_logger()
        self._llm_extractor = None  # lazily built on first LLM path

        # Point Playwright at the configured (repo-local) browsers dir so this
        # bot is self-contained — independent of any globally-installed browsers.
        browsers_cfg = ((fb_cfg.get('crawl4ai') or {}).get('playwright_browsers_path')
                        or 'browsers')
        browsers_path = _resolve_to_project(browsers_cfg, project_root)
        import os as _os
        _os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH', str(browsers_path))

    def fetch_and_extract(self, url: str, trace: ChainTrace) -> Optional[PaperMetadata]:
        meta_from_css, fit_md = self._crawl(url, trace)

        if meta_from_css and meta_from_css.is_valid():
            self._log.info(f'[crawl4ai] citation_* meta sufficient for {url}')
            return meta_from_css

        if fit_md is None:
            self._log.info(f'[crawl4ai] no content fetched for {url}')
            return None

        # Fallback-of-fallback: LLM on the pruned markdown.
        return self._extract_via_llm(url, fit_md, trace)

    # ------------------------------------------------------------------ #

    def _crawl(self, url: str, trace: ChainTrace) -> Tuple[Optional[PaperMetadata], Optional[str]]:
        """Run crawl4ai once. Returns (meta_from_citation_meta, fit_markdown)."""
        cfg = self._cfg.get('crawl4ai') or {}
        artifact_dir = self._project_root / 'dry_runs' / 'crawl4ai'
        artifact_dir.mkdir(parents=True, exist_ok=True)

        try:
            return asyncio.run(self._crawl_async(url, cfg, artifact_dir, trace))
        except Exception as e:                # noqa: BLE001
            self._log.warning(f'[crawl4ai] fetch failed for {url}: {e}')
            return None, None

    async def _crawl_async(
        self,
        url: str,
        cfg: Dict[str, Any],
        artifact_dir: Path,
        trace: ChainTrace,
    ) -> Tuple[Optional[PaperMetadata], Optional[str]]:
        # Imported inside async context so the package initializes lazily.
        from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig
        from crawl4ai.content_filter_strategy import PruningContentFilter
        from crawl4ai.extraction_strategy import JsonCssExtractionStrategy
        from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator
        import os as _os
        from pathlib import Path as _Path

        browser_args = ["--disable-dev-shm-usage", "--no-sandbox"]
        browser_cfg_kwargs: Dict[str, Any] = dict(
            headless=True,
            extra_args=browser_args,
        )
        # Per-worker browser profile: when the SLURM worker sbatch exports
        # PAPERBOT_BROWSER_PROFILE_DIR (pointing at $TMPDIR/...), honor it
        # and skip the shared NFS-backed config value. Keeps concurrent
        # compute-node workers from corrupting a shared profile.
        env_profile = _os.environ.get('PAPERBOT_BROWSER_PROFILE_DIR')
        user_data_dir_cfg = env_profile or cfg.get('user_data_dir')
        if user_data_dir_cfg:
            if env_profile:
                udd = _Path(env_profile)          # absolute path from SLURM
            else:
                udd = _resolve_to_project(user_data_dir_cfg, self._project_root)
            udd.mkdir(parents=True, exist_ok=True)
            browser_cfg_kwargs['use_managed_browser'] = True
            browser_cfg_kwargs['user_data_dir'] = str(udd)
        browser_cfg = BrowserConfig(**browser_cfg_kwargs)

        schema = {
            "name": "citation_meta",
            "baseSelector": "head",
            "fields": [
                {"name": "title",    "selector": "meta[name=citation_title]",    "type": "attribute", "attribute": "content"},
                {"name": "authors",  "selector": "meta[name=citation_author]",   "type": "attribute", "attribute": "content"},
                {"name": "doi",      "selector": "meta[name=citation_doi]",      "type": "attribute", "attribute": "content"},
                {"name": "abstract", "selector": "meta[name=citation_abstract]", "type": "attribute", "attribute": "content"},
                {"name": "journal",  "selector": "meta[name=citation_journal_title]", "type": "attribute", "attribute": "content"},
                {"name": "date",     "selector": "meta[name=citation_publication_date]", "type": "attribute", "attribute": "content"},
            ],
        }

        run_cfg = CrawlerRunConfig(
            cache_mode=CacheMode.BYPASS,
            extraction_strategy=JsonCssExtractionStrategy(schema),
            markdown_generator=DefaultMarkdownGenerator(
                content_filter=PruningContentFilter(
                    threshold=0.48, threshold_type="dynamic", min_word_threshold=5,
                )
            ),
            page_timeout=int(cfg.get('timeout_s', 60)) * 1000,
        )

        async with AsyncWebCrawler(config=browser_cfg) as crawler:
            result = await crawler.arun(url=url, config=run_cfg)

        if not result.success:
            self._log.info(f'[crawl4ai] crawl4ai returned success=False for {url}')
            return None, None

        # Save the fit_markdown to an artifact so diagnostics can reference it.
        stamp = datetime.now().strftime('%Y-%m-%d-%H%M%S')
        safe_host = url.split('//', 1)[-1].split('/', 1)[0].replace(':', '_')
        artifact = artifact_dir / f'{stamp}-{safe_host}.md'
        try:
            fit_md = _fit_md_or_raw(result)
            if fit_md:
                artifact.write_text(fit_md, encoding='utf-8')
                trace.crawl4ai_artifacts.append(str(artifact))
        except Exception:                     # noqa: BLE001
            fit_md = None

        # Parse JsonCssExtractionStrategy output.
        meta_from_css: Optional[PaperMetadata] = None
        if result.extracted_content:
            try:
                extracted = json.loads(result.extracted_content)
            except ValueError:
                extracted = None
            if extracted and isinstance(extracted, list) and extracted:
                row = extracted[0]
                meta_from_css = _citation_meta_to_paper(row, url=url)

        return meta_from_css, fit_md

    # ------------------------------------------------------------------ #

    def _extract_via_llm(self, url: str, fit_md: str, trace: ChainTrace) -> Optional[PaperMetadata]:
        """Invoke LLM on the pruned markdown."""
        if self._llm_extractor is None:
            from .llm_metadata_extractor import LlmMetadataExtractor
            self._llm_extractor = LlmMetadataExtractor(self._cfg, project_root=self._project_root)
        t0 = time.time()
        meta = self._llm_extractor.extract(fit_md, source_url=url, trace=trace)
        trace.steps.append(_one_off_step('llm', t0, 'hit' if (meta and meta.is_valid()) else 'miss'))
        return meta


def _resolve_to_project(value: str, project_root: Path) -> Path:
    """Resolve a config path: absolute paths kept; relative resolved to project."""
    p = Path(value)
    if p.is_absolute():
        return p
    return (project_root / p).resolve()


def _fit_md_or_raw(result) -> Optional[str]:
    """`result.markdown` is a MarkdownGenerationResult on newer crawl4ai; older
    builds may return a plain str. Prefer `.fit_markdown` when available."""
    md = getattr(result, 'markdown', None)
    if md is None:
        return None
    fit = getattr(md, 'fit_markdown', None)
    if fit:
        return fit
    raw = getattr(md, 'raw_markdown', None)
    if raw:
        return raw
    if isinstance(md, str):
        return md
    return None


def _one_off_step(step: str, start_ts: float, outcome: str):
    """Manual StepTiming for sub-steps inside a fallback."""
    from ..diagnostics import StepTiming
    return StepTiming(
        step=step, start_ts=start_ts, end_ts=time.time(), outcome=outcome,
    )


def _citation_meta_to_paper(row: Dict[str, Any], *, url: str) -> Optional[PaperMetadata]:
    """Turn a citation_*-meta dict into PaperMetadata. None if too sparse."""
    title = (row.get('title') or '').strip() or None
    # When there are multiple authors, crawl4ai's `multiple=False` default returns
    # the first only. Handle both shapes defensively.
    raw_authors = row.get('authors')
    if isinstance(raw_authors, str):
        authors = [raw_authors.strip()] if raw_authors.strip() else []
    elif isinstance(raw_authors, list):
        authors = [a.strip() for a in raw_authors if isinstance(a, str) and a.strip()]
    else:
        authors = []
    abstract = (row.get('abstract') or '').strip() or None
    doi = (row.get('doi') or '').strip() or None
    journal = (row.get('journal') or '').strip() or None
    date = (row.get('date') or '').strip() or None

    if not title or not authors:
        return None
    return PaperMetadata(
        title=title,
        authors=authors,
        abstract=abstract,
        doi=doi,
        url=url,
        publisher=(journal or '').lower() if journal else '',
        publication_date=date,
    )
