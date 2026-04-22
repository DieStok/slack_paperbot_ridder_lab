"""Europe PMC — biomedical-only last-tier structured resolver.

Primarily a strong source for abstracts when CrossRef/NCBI/OpenAlex all miss.
"""

from __future__ import annotations

from typing import Optional

from ...models.paper_metadata import PaperMetadata
from ...utils.logger import get_logger
from ..base_extractor import AbstractEnricher, Resolver, ResolvedIdentifier
from ._http import request_json


class EuropePmcResolver(Resolver, AbstractEnricher):
    name = "europepmc"

    def __init__(
        self,
        *,
        base_url: str = "https://www.ebi.ac.uk/europepmc/webservices/rest",
        timeout_s: int = 15,
    ):
        self._base = base_url.rstrip('/')
        self._timeout = timeout_s
        self._log = get_logger()

    def can_resolve(self, ident: ResolvedIdentifier) -> bool:
        return ident.kind == 'doi'

    def resolve(self, ident: ResolvedIdentifier) -> Optional[PaperMetadata]:
        hit = self._search_by_doi(ident.value)
        if not hit:
            return None
        return _hit_to_metadata(hit, url=ident.source_url, doi=ident.value)

    def enrich(self, meta: PaperMetadata) -> bool:
        if meta.abstract or not meta.doi:
            return False
        hit = self._search_by_doi(meta.doi)
        if not hit:
            return False
        abs_txt = (hit.get('abstractText') or '').strip()
        if abs_txt:
            meta.abstract = abs_txt
            return True
        return False

    def _search_by_doi(self, doi: str) -> Optional[dict]:
        url = f"{self._base}/search"
        params = {
            'query': f'DOI:{doi}',
            'resultType': 'core',
            'format': 'json',
            'pageSize': 1,
        }
        body = request_json(url, params=params, timeout_s=self._timeout)
        if not body:
            return None
        results = (body.get('resultList') or {}).get('result') or []
        return results[0] if results else None


def _hit_to_metadata(hit: dict, *, url: str, doi: str) -> PaperMetadata:
    authors = []
    author_list = (hit.get('authorList') or {}).get('author') or []
    for a in author_list:
        name = (a.get('fullName') or a.get('lastName') or '').strip()
        if name:
            authors.append(name)
    journal = ((hit.get('journalInfo') or {}).get('journal') or {}).get('title') or ''
    return PaperMetadata(
        title=hit.get('title'),
        authors=authors,
        abstract=(hit.get('abstractText') or '').strip() or None,
        doi=hit.get('doi') or doi,
        url=url,
        publisher=(journal or '').lower() if journal else '',
        publication_date=hit.get('firstPublicationDate') or hit.get('pubYear'),
    )
