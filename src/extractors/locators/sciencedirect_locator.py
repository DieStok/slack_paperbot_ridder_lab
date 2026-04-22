"""ScienceDirect (Elsevier non-Cell journals) — URL embeds a PII; resolve via CrossRef.

Pattern: `https://www.sciencedirect.com/science/article/pii/S2405471226000165`

The numeric PII already has no punctuation, so we only need the leading 4
digits to look up the journal's ISSN (e.g. `2405` + `4712` → Cell Systems
for a paper that also surfaces at `sciencedirect.com/.../pii/S24054712...`).
"""

from __future__ import annotations

import re
from typing import Optional

from ..base_extractor import Locator, ResolvedIdentifier
from .cell_locator import ISSN_FOR_JOURNAL


_PII_RE = re.compile(r'/pii/(S\d{4}\d{4}\d{2}\d{6})', re.I)


def _issn_from_pii(pii_norm: str) -> Optional[str]:
    """PIIs are constructed as S<ISSN_no_dash><yy><seq>. Split the ISSN off."""
    if len(pii_norm) < 9:
        return None
    issn_digits = pii_norm[1:9]     # 8 digits after leading 'S'
    if not issn_digits.isdigit():
        return None
    return f"{issn_digits[:4]}-{issn_digits[4:]}"


class ScienceDirectLocator(Locator):
    publisher_name = "sciencedirect"
    domain_patterns = ['sciencedirect.com']

    def __init__(self, crossref_resolver):
        self._cr = crossref_resolver

    def locate(self, url: str) -> Optional[ResolvedIdentifier]:
        m = _PII_RE.search(url)
        if not m:
            return None
        pii_norm = m.group(1)
        issn = _issn_from_pii(pii_norm)
        # If our known-journal map has this ISSN, prefer that text (with dash)
        known = next((v for v in ISSN_FOR_JOURNAL.values() if v == issn), issn)
        doi = self._cr.search_alt_id(pii_norm, issn=known)
        if not doi:
            # Retry unfiltered
            doi = self._cr.search_alt_id(pii_norm)
        if not doi:
            return None
        return ResolvedIdentifier(
            kind='doi',
            value=doi,
            source_url=url,
            publisher_hint='elsevier',
        )
