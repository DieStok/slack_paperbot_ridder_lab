"""CrossRef — the primary DOI-based resolver.

- Polite pool: User-Agent `slack-paper-bot/<version> (mailto:<contact>)`.
- Primary: `GET api.crossref.org/works/{doi}` (JSON).
- Fallback for brand-new DOIs not yet in CrossRef's search index:
  DOI content negotiation against `doi.org` with
  `Accept: application/vnd.citationstyles.csl+json`.
- Also provides `search_alt_id(pii, issn)` used by the Cell / ScienceDirect
  locators to turn a PII into a DOI.
"""

from __future__ import annotations

import re
import urllib.parse
from typing import List, Optional

from ...models.paper_metadata import PaperMetadata
from ...utils.logger import get_logger
from ..base_extractor import AbstractEnricher, Resolver, ResolvedIdentifier
from ._http import polite_user_agent, request_json


_JATS_TAG_RE = re.compile(r'<[^>]+>')
_WS_RE = re.compile(r'\s+')


def _strip_jats(abstract: Optional[str]) -> Optional[str]:
    """CrossRef abstracts arrive wrapped in JATS XML (<jats:p>, <jats:sec> …).

    We strip tags and collapse whitespace. Not as clean as NCBI's plain text
    but a usable fallback when NCBI doesn't know the paper.
    """
    if not abstract:
        return None
    # Drop the leading "<jats:title>Abstract</jats:title>" if present
    text = _JATS_TAG_RE.sub(' ', abstract)
    text = _WS_RE.sub(' ', text).strip()
    # A common leftover after tag strip
    text = re.sub(r'^Abstract\s+', '', text)
    return text or None


def _author_name(a: dict) -> Optional[str]:
    """CrossRef authors may have `given`/`family` or just `name` (consortia)."""
    given = (a.get('given') or '').strip()
    family = (a.get('family') or '').strip()
    if family or given:
        return f"{given} {family}".strip()
    name = (a.get('name') or '').strip()
    return name or None


def _date_string(msg: dict) -> Optional[str]:
    """Prefer print date, then online, then `issued`. Emit ISO-ish string."""
    for key in ('published-print', 'published-online', 'issued'):
        d = msg.get(key) or {}
        parts = (d.get('date-parts') or [[]])[0]
        if parts:
            return '-'.join(f"{p:02d}" if isinstance(p, int) and p < 100 else str(p) for p in parts)
    return None


class CrossrefResolver(Resolver, AbstractEnricher):
    """Resolves a DOI to core bibliographic fields via CrossRef.

    Doubles as an `AbstractEnricher` (runs `_strip_jats` on existing metadata
    if abstract is still empty after NCBI).
    """

    name = "crossref"

    def __init__(
        self,
        *,
        app_name: str = "slack-paper-bot",
        app_version: str = "1.1.0",
        contact_mailto: str = "noreply@example.invalid",
        base_url: str = "https://api.crossref.org",
        timeout_s: int = 15,
    ):
        self._ua = polite_user_agent(app_name, app_version, contact_mailto)
        self._mailto = contact_mailto
        self._base = base_url.rstrip('/')
        self._timeout = timeout_s
        self._log = get_logger()

    # ------------------------------------------------------------------ #
    # Resolver interface
    # ------------------------------------------------------------------ #

    def can_resolve(self, ident: ResolvedIdentifier) -> bool:
        return ident.kind == 'doi'

    def resolve(self, ident: ResolvedIdentifier) -> Optional[PaperMetadata]:
        meta = self._fetch_works(ident.value)
        if meta is None:
            # Brand-new DOI fallback: content negotiation against doi.org
            meta = self._fetch_csl_json(ident.value)
        if meta is not None:
            meta.url = ident.source_url
            if ident.publisher_hint and not meta.publisher:
                meta.publisher = ident.publisher_hint
        return meta

    # ------------------------------------------------------------------ #
    # AbstractEnricher interface
    # ------------------------------------------------------------------ #

    def enrich(self, meta: PaperMetadata) -> bool:
        """If no abstract yet AND CrossRef has one, fill it (post-JATS-strip)."""
        if meta.abstract or not meta.doi:
            return False
        msg = self._get_works_message(meta.doi)
        if not msg:
            return False
        stripped = _strip_jats(msg.get('abstract'))
        if stripped:
            meta.abstract = stripped
            return True
        return False

    # ------------------------------------------------------------------ #
    # Helpers used by locators (e.g., Cell PII -> DOI)
    # ------------------------------------------------------------------ #

    def search_alt_id(self, pii: str, issn: Optional[str] = None) -> Optional[str]:
        """Resolve a publisher-item-id (PII) to a DOI via CrossRef filters.

        `pii` should already have non-alphanumerics stripped
        (`S0092-8674(26)00174-1` -> `S0092867426001741`).
        """
        filt = f"alternative-id:{pii}"
        if issn:
            filt += f",issn:{issn}"
        params = {
            "filter": filt,
            "rows": 1,
            "mailto": self._mailto,
        }
        url = f"{self._base}/works"
        body = request_json(
            url, params=params, headers={'User-Agent': self._ua},
            timeout_s=self._timeout,
        )
        if not body:
            return None
        items = (body.get('message') or {}).get('items') or []
        if not items:
            return None
        return items[0].get('DOI')

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    def _get_works_message(self, doi: str) -> Optional[dict]:
        url = f"{self._base}/works/{urllib.parse.quote(doi, safe='/')}"
        body = request_json(
            url,
            params={"mailto": self._mailto},
            headers={'User-Agent': self._ua},
            timeout_s=self._timeout,
        )
        if not body:
            return None
        return body.get('message')

    def _fetch_works(self, doi: str) -> Optional[PaperMetadata]:
        msg = self._get_works_message(doi)
        if not msg:
            return None
        return _message_to_metadata(msg, doi)

    def _fetch_csl_json(self, doi: str) -> Optional[PaperMetadata]:
        """DOI content negotiation against doi.org.

        Used when CrossRef's search index hasn't caught up with a new DOI yet
        (registration agency serves CSL JSON directly).
        """
        import requests as _r
        url = f"https://doi.org/{urllib.parse.quote(doi, safe='/')}"
        try:
            resp = _r.get(
                url,
                headers={
                    'Accept': 'application/vnd.citationstyles.csl+json',
                    'User-Agent': self._ua,
                },
                timeout=self._timeout,
                allow_redirects=True,
            )
        except _r.RequestException as e:
            self._log.info(f"[crossref] CSL fallback error for {doi}: {e}")
            return None
        if resp.status_code != 200:
            self._log.info(f"[crossref] CSL fallback HTTP {resp.status_code} for {doi}")
            return None
        try:
            csl = resp.json()
        except ValueError:
            return None
        # CSL uses slightly different keys than CrossRef. Normalize.
        return _csl_to_metadata(csl, doi)


def _message_to_metadata(msg: dict, doi: str) -> PaperMetadata:
    title = (msg.get('title') or [None])[0]
    authors: List[str] = []
    for a in msg.get('author') or []:
        n = _author_name(a)
        if n:
            authors.append(n)
    journal = (msg.get('container-title') or [None])[0]
    return PaperMetadata(
        title=title,
        authors=authors,
        abstract=_strip_jats(msg.get('abstract')),
        doi=msg.get('DOI') or doi,
        url=f"https://doi.org/{doi}",
        publisher=(journal or '').lower() if journal else '',
        publication_date=_date_string(msg),
    )


def _csl_to_metadata(csl: dict, doi: str) -> PaperMetadata:
    """Translate CSL JSON (from doi.org content negotiation) → PaperMetadata."""
    title = csl.get('title')
    if isinstance(title, list):
        title = title[0] if title else None
    authors: List[str] = []
    for a in csl.get('author') or []:
        n = _author_name(a)
        if n:
            authors.append(n)
    journal = csl.get('container-title')
    if isinstance(journal, list):
        journal = journal[0] if journal else ''
    date = None
    for key in ('issued', 'published-print', 'published-online'):
        d = csl.get(key)
        if d and d.get('date-parts'):
            parts = d['date-parts'][0]
            if parts:
                date = '-'.join(str(p) for p in parts)
                break
    return PaperMetadata(
        title=title,
        authors=authors,
        abstract=_strip_jats(csl.get('abstract')) if csl.get('abstract') else None,
        doi=csl.get('DOI') or doi,
        url=f"https://doi.org/{doi}",
        publisher=(journal or '').lower() if journal else '',
        publication_date=date,
    )
