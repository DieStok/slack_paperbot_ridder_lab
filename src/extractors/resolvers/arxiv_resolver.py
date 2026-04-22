"""arXiv API resolver — export.arxiv.org Atom response → PaperMetadata."""

from __future__ import annotations

from typing import List, Optional
import xml.etree.ElementTree as ET

from ...models.paper_metadata import PaperMetadata
from ...utils.logger import get_logger
from ..base_extractor import Resolver, ResolvedIdentifier
from ._http import request_text


_ATOM_NS = {
    'atom': 'http://www.w3.org/2005/Atom',
    'arxiv': 'http://arxiv.org/schemas/atom',
}


class ArxivResolver(Resolver):
    name = "arxiv_api"

    def __init__(
        self,
        *,
        base_url: str = "http://export.arxiv.org/api/query",
        timeout_s: int = 15,
    ):
        self._base = base_url
        self._timeout = timeout_s
        self._log = get_logger()

    def can_resolve(self, ident: ResolvedIdentifier) -> bool:
        return ident.kind == 'arxiv'

    def resolve(self, ident: ResolvedIdentifier) -> Optional[PaperMetadata]:
        xml_text = request_text(
            self._base,
            params={'id_list': ident.value, 'max_results': 1},
            timeout_s=self._timeout,
        )
        if not xml_text:
            return None
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            return None
        entry = root.find('atom:entry', _ATOM_NS)
        if entry is None:
            return None
        title = (entry.findtext('atom:title', default='', namespaces=_ATOM_NS) or '').strip()
        abstract = (entry.findtext('atom:summary', default='', namespaces=_ATOM_NS) or '').strip()
        published = (entry.findtext('atom:published', default='', namespaces=_ATOM_NS) or '').strip()
        authors: List[str] = []
        for a in entry.findall('atom:author', _ATOM_NS):
            name = a.findtext('atom:name', default='', namespaces=_ATOM_NS).strip()
            if name:
                authors.append(name)
        doi = entry.findtext('arxiv:doi', default=None, namespaces=_ATOM_NS)
        return PaperMetadata(
            title=_whitespace(title) or None,
            authors=authors,
            abstract=_whitespace(abstract) or None,
            doi=doi,
            url=ident.source_url,
            publisher='arxiv',
            publication_date=(published[:10] if published else None),
            arxiv_id=ident.value,
        )


def _whitespace(s: str) -> str:
    return ' '.join(s.split())
