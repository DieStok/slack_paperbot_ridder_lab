"""OpenAlex — fills fields CrossRef omits (especially Elsevier/Cell/Science abstracts).

OpenAlex stores abstracts as an *inverted index* (`abstract_inverted_index`),
which is a dict of word -> list[position]. We reconstruct the original text
by sorting positions. Details: https://docs.openalex.org/api-entities/works/work-object
"""

from __future__ import annotations

import urllib.parse
from typing import Dict, List, Optional

from ...models.paper_metadata import PaperMetadata
from ...utils.logger import get_logger
from ..base_extractor import AbstractEnricher, Resolver, ResolvedIdentifier
from ._http import request_json


def _inverted_index_to_text(idx: Optional[Dict[str, List[int]]]) -> Optional[str]:
    if not idx:
        return None
    pos_to_word: Dict[int, str] = {}
    for word, positions in idx.items():
        for p in positions:
            pos_to_word[p] = word
    if not pos_to_word:
        return None
    return ' '.join(pos_to_word[i] for i in sorted(pos_to_word.keys()))


class OpenAlexResolver(Resolver, AbstractEnricher):
    name = "openalex"

    def __init__(
        self,
        *,
        mailto: str = "noreply@example.invalid",
        base_url: str = "https://api.openalex.org",
        timeout_s: int = 15,
    ):
        self._mailto = mailto
        self._base = base_url.rstrip('/')
        self._timeout = timeout_s
        self._log = get_logger()

    def can_resolve(self, ident: ResolvedIdentifier) -> bool:
        return ident.kind == 'doi'

    def resolve(self, ident: ResolvedIdentifier) -> Optional[PaperMetadata]:
        work = self._fetch_work(ident.value)
        if not work:
            return None
        return _work_to_metadata(work, url=ident.source_url, doi=ident.value)

    def enrich(self, meta: PaperMetadata) -> bool:
        """Fill any still-empty fields from OpenAlex, especially `abstract`."""
        if not meta.doi:
            return False
        # Skip if every field we might fill is already set
        if all((meta.abstract, meta.title, meta.authors, meta.publication_date, meta.publisher)):
            return False
        work = self._fetch_work(meta.doi)
        if not work:
            return False
        changed = False
        if not meta.abstract:
            abs_txt = _inverted_index_to_text(work.get('abstract_inverted_index'))
            if abs_txt:
                meta.abstract = abs_txt
                changed = True
        if not meta.title and work.get('title'):
            meta.title = work['title']
            changed = True
        if not meta.authors:
            authors = []
            for a in work.get('authorships') or []:
                author = a.get('author') or {}
                name = (author.get('display_name') or '').strip()
                if name:
                    authors.append(name)
            if authors:
                meta.authors = authors
                changed = True
        if not meta.publication_date and work.get('publication_date'):
            meta.publication_date = work['publication_date']
            changed = True
        if not meta.publisher:
            journal = ((work.get('primary_location') or {}).get('source') or {}).get('display_name') or ''
            if journal:
                meta.publisher = journal.lower()
                changed = True
        return changed

    def _fetch_work(self, doi: str) -> Optional[dict]:
        url = f"{self._base}/works/doi:{urllib.parse.quote(doi, safe='/')}"
        body = request_json(
            url,
            params={'mailto': self._mailto},
            timeout_s=self._timeout,
        )
        return body


def _work_to_metadata(work: dict, *, url: str, doi: str) -> PaperMetadata:
    authors: List[str] = []
    for a in work.get('authorships') or []:
        author = a.get('author') or {}
        name = (author.get('display_name') or '').strip()
        if name:
            authors.append(name)
    journal = ((work.get('primary_location') or {}).get('source') or {}).get('display_name') or ''
    return PaperMetadata(
        title=work.get('title'),
        authors=authors,
        abstract=_inverted_index_to_text(work.get('abstract_inverted_index')),
        doi=(work.get('doi') or doi).replace('https://doi.org/', ''),
        url=url,
        publisher=journal.lower() if journal else '',
        publication_date=work.get('publication_date'),
    )
