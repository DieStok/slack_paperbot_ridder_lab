"""NCBI E-utilities resolver — DOI → PMID → plain-text abstract.

- Uses the PMC ID Converter to do DOI→PMID in a single call (skipping `esearch`).
- Uses `efetch` for the full record, reading structured `<AbstractText Label=…>`
  sections.
- Acts as both a `Resolver` (for papers with only a PMID known) and an
  `AbstractEnricher` (typical path — CrossRef gives us the shell, NCBI
  supplies the clean abstract).
- Honors `tool`/`email`/optional `api_key` params. With `api_key`, NCBI lifts
  the rate limit from 3 → 10 rps.

Reference: `docs/references/pubmed-eutils.md`.
"""

from __future__ import annotations

import urllib.parse
from typing import List, Optional
import xml.etree.ElementTree as ET

from ...models.paper_metadata import PaperMetadata
from ...utils.logger import get_logger
from ..base_extractor import AbstractEnricher, Resolver, ResolvedIdentifier
from ._http import request_json, request_text


class NcbiResolver(Resolver, AbstractEnricher):
    name = "ncbi"

    def __init__(
        self,
        *,
        tool: str = "slack-paper-bot",
        email: str = "noreply@example.invalid",
        api_key: Optional[str] = None,
        eutils_base: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils",
        idconv_url: str = "https://www.ncbi.nlm.nih.gov/pmc/utils/idconv/v1.0/",
        timeout_s: int = 15,
    ):
        self._tool = tool
        self._email = email
        self._api_key = api_key
        self._eutils = eutils_base.rstrip('/')
        self._idconv = idconv_url
        self._timeout = timeout_s
        self._log = get_logger()

    # ------------------------------------------------------------------ #
    # Resolver — rarely the primary path; present for future PMID routing
    # ------------------------------------------------------------------ #

    def can_resolve(self, ident: ResolvedIdentifier) -> bool:
        return ident.kind == 'doi'

    def resolve(self, ident: ResolvedIdentifier) -> Optional[PaperMetadata]:
        pmid = self._doi_to_pmid(ident.value)
        if not pmid:
            return None
        return self._fetch_pubmed_record(pmid, url=ident.source_url, doi=ident.value)

    # ------------------------------------------------------------------ #
    # AbstractEnricher — typical usage
    # ------------------------------------------------------------------ #

    def enrich(self, meta: PaperMetadata) -> bool:
        if meta.abstract or not meta.doi:
            return False
        pmid = self._doi_to_pmid(meta.doi)
        if not pmid:
            return False
        text = self._fetch_abstract(pmid)
        if text:
            meta.abstract = text
            return True
        return False

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    def _common_params(self) -> dict:
        p = {'tool': self._tool, 'email': self._email}
        if self._api_key:
            p['api_key'] = self._api_key
        return p

    def _doi_to_pmid(self, doi: str) -> Optional[str]:
        """Single-call DOI→PMID via PMC ID Converter (avoids esearch rate bucket)."""
        params = {'ids': doi, 'format': 'json', **self._common_params()}
        body = request_json(self._idconv, params=params, timeout_s=self._timeout)
        if not body:
            return None
        records = body.get('records') or []
        if not records:
            return None
        return records[0].get('pmid')

    def _fetch_abstract(self, pmid: str) -> Optional[str]:
        url = f"{self._eutils}/efetch.fcgi"
        params = {'db': 'pubmed', 'id': pmid, 'retmode': 'xml', **self._common_params()}
        xml_text = request_text(url, params=params, timeout_s=self._timeout)
        if not xml_text:
            return None
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as e:
            self._log.warning(f"[ncbi] efetch XML parse error: {e}")
            return None
        return _extract_abstract(root)

    def _fetch_pubmed_record(
        self, pmid: str, *, url: str, doi: str,
    ) -> Optional[PaperMetadata]:
        efetch_url = f"{self._eutils}/efetch.fcgi"
        params = {'db': 'pubmed', 'id': pmid, 'retmode': 'xml', **self._common_params()}
        xml_text = request_text(efetch_url, params=params, timeout_s=self._timeout)
        if not xml_text:
            return None
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            return None
        return _record_to_metadata(root, url=url, doi=doi)


def _extract_abstract(root: ET.Element) -> Optional[str]:
    parts: List[str] = []
    for node in root.findall('.//Abstract/AbstractText'):
        label = node.get('Label')
        text = ''.join(node.itertext()).strip()
        if not text:
            continue
        parts.append(f"{label}: {text}" if label else text)
    joined = '\n\n'.join(parts).strip()
    return joined or None


def _record_to_metadata(root: ET.Element, *, url: str, doi: str) -> Optional[PaperMetadata]:
    article = root.find('.//Article')
    if article is None:
        return None
    title = (article.findtext('ArticleTitle') or '').strip() or None
    journal = (article.findtext('Journal/Title') or '').strip() or None
    authors: List[str] = []
    for au in article.findall('.//AuthorList/Author'):
        fn, ln = au.findtext('ForeName'), au.findtext('LastName')
        if fn and ln:
            authors.append(f"{fn} {ln}")
        elif ln:
            authors.append(ln)
    # Date: PubDate > Year; fall back to ArticleDate
    year = (article.findtext('Journal/JournalIssue/PubDate/Year') or '').strip()
    date = year or (article.findtext('.//ArticleDate/Year') or '').strip()
    return PaperMetadata(
        title=title,
        authors=authors,
        abstract=_extract_abstract(root),
        doi=doi,
        url=url,
        publisher=(journal or '').lower() if journal else '',
        publication_date=date or None,
    )
