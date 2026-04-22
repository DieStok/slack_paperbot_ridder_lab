"""Fallback locator for bare doi.org links and any URL with a 10.*/* pattern.

Runs LAST in the chain so publisher-specific locators get first crack. The
publisher_hint is left None (unknown); the resolvers fill it from CrossRef
or OpenAlex.
"""

from __future__ import annotations

import re
from typing import Optional

from ..base_extractor import Locator, ResolvedIdentifier


# A permissive DOI match; real-world DOIs can contain many allowed chars.
_DOI_IN_URL = re.compile(r'(10\.\d{4,}(?:\.\d+)?/[^\s"#?<>]+)', re.I)


class GenericDoiLocator(Locator):
    publisher_name = "generic_doi"
    domain_patterns = ['doi.org', 'dx.doi.org']

    def locate(self, url: str) -> Optional[ResolvedIdentifier]:
        m = _DOI_IN_URL.search(url)
        if not m:
            return None
        doi = m.group(1).rstrip('.,;)]')
        return ResolvedIdentifier(
            kind='doi',
            value=doi,
            source_url=url,
            publisher_hint=None,
        )
