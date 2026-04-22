"""Phase-2 fallback chain — crawl4ai headless fetch → local LLM.

Built only when `.[fallback]` extras are installed; otherwise
`src/extractors/__init__.py` catches the ImportError and continues without.
"""

from __future__ import annotations

from typing import Any, Dict, List

from ..utils.config_loader import get_project_root
from ..utils.logger import get_logger


def build_fallback_chain(fb_cfg: Dict[str, Any], *, crossref_resolver=None) -> List:
    """Return a list of Fallback objects in priority order.

    Current chain:  Crawl4AiFallback  (uses LLM when citation_* meta insufficient)
    """
    log = get_logger()
    chain: list = []

    if fb_cfg.get('crawl4ai', {}).get('enabled', True):
        try:
            from .crawl4ai_fetcher import Crawl4AiFallback
        except ImportError as e:
            log.info(f'[fallback] crawl4ai disabled: {e}')
            return chain
        chain.append(Crawl4AiFallback(fb_cfg, project_root=get_project_root()))
    return chain
