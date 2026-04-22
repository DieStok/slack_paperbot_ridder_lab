"""arXiv — emits an arXiv identifier (not a DOI); resolved by ArxivResolver.

Pattern: `arxiv.org/abs/2604.01949` or `.../pdf/2604.01949v2`.
"""

from __future__ import annotations

import re
from typing import Optional

from ..base_extractor import Locator, ResolvedIdentifier


_ARXIV_RE = re.compile(r'arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,6})(?:v\d+)?', re.I)


class ArxivLocator(Locator):
    publisher_name = "arxiv"
    domain_patterns = ['arxiv.org']

    def locate(self, url: str) -> Optional[ResolvedIdentifier]:
        m = _ARXIV_RE.search(url)
        if not m:
            return None
        return ResolvedIdentifier(
            kind='arxiv',
            value=m.group(1),
            source_url=url,
            publisher_hint='arxiv',
        )
