"""crawl4ai-page source.

When Europe PMC has nothing (non-biomedical / closed-access) and the paper
isn't an arXiv preprint, the enricher can ask crawl4ai to fetch the
publisher page and scan the rendered markdown for URLs.

Two code paths:
  1. The metadata LLM-fallback already ran for this paper — we reuse its
     `fit_markdown` by reading the artifact path from `ChainTrace.crawl4ai_artifacts`.
     No extra HTTP fetch; basically free.
  2. The LLM-fallback didn't run — we trigger crawl4ai ourselves, using the
     same repo-local browser + user-data-dir config as the metadata fallback
     (so all cloudflare bypass tuning applies here too).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ...diagnostics import ChainTrace
from ...models.paper_metadata import PaperMetadata
from ...utils.config_loader import get_project_root
from ...utils.logger import get_logger
from ..patterns import ClassifiedLink, extract_from_text
from ._base import LinkSource


_ARXIV_PDF_RE = re.compile(r'^(https?://arxiv\.org)/pdf/([^/?#]+?)(?:\.pdf)?(?:[?#].*)?$', re.I)


def _normalize_url_for_fetch(url: str) -> str:
    """arxiv.org/pdf/<id> points at a PDF that chromium can't render; rewrite
    to the abs page so crawl4ai gets actual HTML to scan."""
    m = _ARXIV_PDF_RE.match(url)
    if not m:
        return url
    return f'{m.group(1)}/abs/{m.group(2)}'


class Crawl4AiPageSource(LinkSource):
    name = 'crawl4ai'

    def __init__(self, *, fb_cfg: Dict[str, Any]):
        self._cfg = fb_cfg
        self._log = get_logger()

    def find(
        self,
        meta: PaperMetadata,
        trace: ChainTrace,
    ) -> Tuple[Optional[str], List[Tuple[ClassifiedLink, str]]]:
        # 1) Reuse: if the metadata fallback already fetched this page, scan
        #    that artifact instead of re-fetching.
        for artifact_path in trace.crawl4ai_artifacts:
            try:
                text = Path(artifact_path).read_text(encoding='utf-8', errors='replace')
            except OSError:
                continue
            if not text.strip():
                continue
            links = extract_from_text(text)
            if links:
                return self.name, [(l, text) for l in links]

        # 2) Fresh fetch. Only triggered when the metadata fallback didn't
        #    run OR it ran but kept no artifact (rare).
        if not meta.url:
            return None, []
        try:
            from ...fallback.crawl4ai_fetcher import Crawl4AiFallback
        except ImportError as e:
            self._log.info(f'[crawl4ai_page] crawl4ai extra not installed: {e}')
            return None, []

        fetch_url = _normalize_url_for_fetch(meta.url)
        try:
            fallback = Crawl4AiFallback(self._cfg, project_root=get_project_root())
            # `_crawl` is synchronous and internally drives its own asyncio.run.
            # We call it directly — any outer async context would lead to a
            # nested asyncio.run error, which we surface as an INFO and skip.
            _, markdown = fallback._crawl(fetch_url, trace)  # noqa: SLF001 — deliberate reuse
        except Exception as e:              # noqa: BLE001
            self._log.info(f'[crawl4ai_page] fetch error: {e}')
            return None, []

        if not markdown:
            return None, []
        links = extract_from_text(markdown)
        if not links:
            return None, []
        return self.name, [(l, markdown) for l in links]
