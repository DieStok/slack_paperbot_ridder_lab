"""Cell / Cell Press journals — URL embeds a PII; resolve PII → DOI via CrossRef.

Cell URLs look like: `https://www.cell.com/<journal>/fulltext/S0092-8674(26)00174-1`

CrossRef's `alternative-id` filter wants the PII with non-alphanumerics stripped
(e.g. `S0092867426001741`). Scoping by ISSN improves selectivity.
"""

from __future__ import annotations

import re
from typing import Optional

from ..base_extractor import Locator, ResolvedIdentifier


# Cell PII shape: `S<4 digits>-<4 ISSN-body chars>(<2-digit year>)<5-digit seq>-<check char>`
# The second group is `\w{4}` (not `\d{4}`) because some Cell-family ISSNs have a letter,
# e.g., Cell Genomics ISSN 2666-979X → PII `S2666-979X(26)00123-4`.
_PII_RE = re.compile(r'/(?:fulltext|abstract|pdfExtended|pii)/(S\d{4}-?\w{4}\(?\d{2}\)?\d{5}-?\w)', re.I)
_JOURNAL_PATH_RE = re.compile(r'cell\.com/([a-z\-]+)/', re.I)


# Map cell.com path segment → ISSN. Add entries as new journals appear in fyi-papers.
ISSN_FOR_JOURNAL = {
    'cell':                   '0092-8674',
    'cell-chemical-biology':  '2451-9456',
    'cell-genomics':          '2666-979X',
    'cell-host-microbe':      '1931-3128',
    'cell-metabolism':        '1550-4131',
    'cell-reports':           '2211-1247',
    'cell-reports-medicine':  '2666-3791',
    'cell-reports-methods':   '2667-2375',
    'cell-systems':           '2405-4712',
    'chem':                   '2451-9294',
    'current-biology':        '0960-9822',
    'developmental-cell':     '1534-5807',
    'immunity':               '1074-7613',
    'iscience':               '2589-0042',
    'joule':                  '2542-4351',
    'matter':                 '2590-2385',
    'med':                    '2666-6340',
    'molecular-cell':         '1097-2765',
    'neuron':                 '0896-6273',
    'one-earth':              '2590-3322',
    'patterns':               '2666-3899',
    'structure':              '0969-2126',
    'stem-cell-reports':      '2213-6711',
    'trends-in-biochemical-sciences': '0968-0004',
    'trends-in-cell-biology': '0962-8924',
    'trends-in-ecology-and-evolution': '0169-5347',
    'trends-in-genetics':     '0168-9525',
    'trends-in-immunology':   '1471-4906',
    'trends-in-microbiology': '0966-842X',
    'trends-in-neurosciences': '0166-2236',
    'trends-in-pharmacological-sciences': '0165-6147',
    'trends-in-plant-science': '1360-1385',
}


class CellLocator(Locator):
    publisher_name = "cell"
    domain_patterns = ['cell.com', 'linkinghub.elsevier.com']

    def __init__(self, crossref_resolver):
        """Requires an already-configured CrossrefResolver (for PII→DOI search)."""
        self._cr = crossref_resolver

    def locate(self, url: str) -> Optional[ResolvedIdentifier]:
        pii_m = _PII_RE.search(url)
        if not pii_m:
            return None
        pii_raw = pii_m.group(1)
        pii_norm = re.sub(r'[^A-Za-z0-9]', '', pii_raw)
        # Journal path → ISSN for a narrower CrossRef search when possible.
        j = _JOURNAL_PATH_RE.search(url)
        issn = ISSN_FOR_JOURNAL.get(j.group(1).lower()) if j else None
        # Try the ISSN-scoped search first (fewer false positives); if that
        # misses (CrossRef's alternative-id index is not always ISSN-tight for
        # Cell-family records), retry unscoped. Confirmed case that required
        # this retry: PII `S2666-979X(25)00386-6` → DOI `10.1016/j.xgen.2025.101130`.
        doi = self._cr.search_alt_id(pii_norm, issn=issn) if issn else None
        if not doi:
            doi = self._cr.search_alt_id(pii_norm)
        if not doi:
            return None
        return ResolvedIdentifier(
            kind='doi',
            value=doi,
            source_url=url,
            publisher_hint='cell',
        )
