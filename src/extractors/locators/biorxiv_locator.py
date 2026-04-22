"""bioRxiv / medRxiv — DOI is in the URL for both the classic 10.1101 prefix
AND the new preprint-registrar prefix 10.64898.

Classic: https://www.biorxiv.org/content/10.1101/2024.01.02.573745v1
New:     https://doi.org/10.64898/2026.04.04.715328
"""

from __future__ import annotations

import re
from typing import Optional

from ..base_extractor import Locator, ResolvedIdentifier


# Match either:  /content/10.1101/YYYY.MM.DD.NNNNNN
# Or:            /10.64898/YYYY.MM.DD.NNNNNN   (after doi.org/)
# Or just a bare 10.1101/... / 10.64898/... token in the URL.
_BIORXIV_URL_RE = re.compile(
    r'(?:/(?:content/)?|doi\.org/)?(10\.(?:1101|64898)/\d{4}\.\d{2}\.\d{2}\.\d{3,6})(?:v\d+)?',
    re.I,
)


class BiorxivLocator(Locator):
    publisher_name = "biorxiv"
    domain_patterns = ['biorxiv.org', 'medrxiv.org']

    def locate(self, url: str) -> Optional[ResolvedIdentifier]:
        m = _BIORXIV_URL_RE.search(url)
        if not m:
            return None
        doi = m.group(1)
        # Infer publisher hint: medRxiv lives under medrxiv.org but shares prefix
        hint = 'medrxiv' if 'medrxiv.org' in url.lower() else 'biorxiv'
        return ResolvedIdentifier(
            kind='doi',
            value=doi,
            source_url=url,
            publisher_hint=hint,
        )
