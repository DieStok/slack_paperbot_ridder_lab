"""Oxford University Press (academic.oup.com) — DOI lives in the URL.

Pattern examples:
  /bioinformatics/advance-article/doi/10.1093/bioinformatics/btag109/8513493
  /bioinformatics/article/39/2/btad012/7008322
  /nar/article-abstract/52/5/2345/...
"""

from __future__ import annotations

import re
from typing import Optional

from ..base_extractor import Locator, ResolvedIdentifier


# Strict: /doi/<10.1093/.../...>/<optional numeric manuscript id>
# Captures the DOI; strips the trailing manuscript id if present.
_DOI_IN_PATH_RE = re.compile(r'/doi/(?:full/|abs/)?(10\.1093/[^/]+/[A-Za-z0-9._\-]+?)(?:/\d+)?/?(?:[#?]|$)')


class OupLocator(Locator):
    """Locator for Oxford University Press academic articles.

    Handles `/doi/` URL style deterministically. URLs that use
    `/article-abstract/<vol>/<issue>/<page>/<manuscript>` (no DOI in path) fall
    through and will be handled by the crawl4ai fallback in Phase 2.
    """

    publisher_name = "oup"
    domain_patterns = ['academic.oup.com']

    def locate(self, url: str) -> Optional[ResolvedIdentifier]:
        m = _DOI_IN_PATH_RE.search(url)
        if not m:
            return None
        doi = m.group(1).rstrip('.,;')
        return ResolvedIdentifier(
            kind='doi',
            value=doi,
            source_url=url,
            publisher_hint='oup',
        )
