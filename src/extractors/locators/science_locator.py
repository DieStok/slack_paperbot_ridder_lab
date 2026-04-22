"""Science (AAAS) — DOI is carried in the URL path.

Pattern: `https://www.science.org/doi/10.1126/science.XXXXXXX`
         `https://www.science.org/doi/full/10.1126/science.XXXXXXX`
"""

from __future__ import annotations

import re
from typing import Optional

from ..base_extractor import Locator, ResolvedIdentifier


_SCIENCE_URL_RE = re.compile(
    r'/doi/(?:full/|abs/|epdf/)?(10\.1126/[A-Za-z0-9.\-/_]+?)(?:[#?]|$)',
)


class ScienceLocator(Locator):
    publisher_name = "science"
    domain_patterns = ['science.org', 'sciencemag.org']

    def locate(self, url: str) -> Optional[ResolvedIdentifier]:
        m = _SCIENCE_URL_RE.search(url)
        if not m:
            return None
        return ResolvedIdentifier(
            kind='doi',
            value=m.group(1),
            source_url=url,
            publisher_hint='science',
        )
