"""Nature (Springer Nature) — DOI is encoded in the URL path.

Pattern: https://www.nature.com/articles/<suffix>  →  DOI `10.1038/<suffix>`
"""

from __future__ import annotations

import re
from typing import Optional

from ..base_extractor import Locator, ResolvedIdentifier


_NATURE_URL_RE = re.compile(r'/articles/([a-z]\d{4,}-\d{3}-\d{5,}-\d+)', re.I)


class NatureLocator(Locator):
    publisher_name = "nature"
    domain_patterns = ['nature.com']

    def locate(self, url: str) -> Optional[ResolvedIdentifier]:
        m = _NATURE_URL_RE.search(url)
        if not m:
            return None
        suffix = m.group(1)
        return ResolvedIdentifier(
            kind='doi',
            value=f'10.1038/{suffix}',
            source_url=url,
            publisher_hint='nature',
        )
