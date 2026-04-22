"""Abstract base classes for the paper-extractor chain.

Two kinds of abstractions live here:

1. **DoiResolverExtractor chain** (new, primary):
   - `ResolvedIdentifier` — either a DOI or an arXiv ID
   - `Locator` — publisher-specific: URL → identifier
   - `Resolver` — identifier-type-specific: identifier → PaperMetadata
   - `DoiResolverExtractor` — orchestrates locator → resolver → fallbacks

2. **BaseExtractor** (legacy HTML-scraping path):
   - Kept for backwards compatibility, gated behind `use_legacy_html: true`
   - Implements the fetch-HTML → BeautifulSoup → publisher-specific selectors flow
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional, List, Dict
from bs4 import BeautifulSoup

from ..models.paper_metadata import PaperMetadata
from ..diagnostics import ChainTrace
from ..utils.http_client import fetch_url
from ..utils.logger import get_logger


# Mirrors src/extractors/locators/arxiv_locator.py::_ARXIV_RE. Kept local to
# avoid a circular import (locators import from this module).
_ARXIV_ID_IN_URL_RE = re.compile(
    r'arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,6})(?:v\d+)?',
    re.I,
)


# =============================================================================
# DOI-first chain abstractions
# =============================================================================

@dataclass
class ResolvedIdentifier:
    """The output of a `Locator` — a DOI or arXiv ID derived from a URL."""

    kind: str                  # 'doi' | 'arxiv'
    value: str
    source_url: str            # canonical URL after any redirects; useful for metadata.url
    publisher_hint: Optional[str] = None  # e.g. 'nature', 'cell'; used for legacy flag lookup


class Locator(ABC):
    """Publisher-specific. One job: URL -> ResolvedIdentifier.

    Implementations keep logic tiny. Most just regex-match the URL and return
    a DOI; the harder cases (Cell PIIs) call `CrossrefResolver.search_alt_id()`.
    """

    publisher_name: str = "unknown"
    domain_patterns: List[str] = []

    def matches(self, url: str) -> bool:
        """Return True if this locator can handle the URL's domain."""
        u = url.lower()
        return any(pat.lower() in u for pat in self.domain_patterns)

    @abstractmethod
    def locate(self, url: str) -> Optional[ResolvedIdentifier]:
        """Derive DOI or arXiv ID from the URL. Return None on failure."""
        raise NotImplementedError


class Resolver(ABC):
    """Identifier-type-specific. Turns an identifier into PaperMetadata."""

    name: str = "unknown"

    @abstractmethod
    def can_resolve(self, ident: ResolvedIdentifier) -> bool:
        """Return True if this resolver handles this identifier kind."""
        raise NotImplementedError

    @abstractmethod
    def resolve(self, ident: ResolvedIdentifier) -> Optional[PaperMetadata]:
        """Return a PaperMetadata populated with what this source knows.

        Partial results are allowed — the orchestrator will chain further
        resolvers (NCBI, OpenAlex, etc.) to enrich missing fields.
        """
        raise NotImplementedError


class AbstractEnricher(ABC):
    """Fills the `abstract` field on an existing PaperMetadata if empty/poor.

    Used by NcbiResolver and EuropePmcResolver which have higher-quality plain-
    text abstracts than CrossRef's JATS-wrapped field.
    """

    name: str = "unknown"

    @abstractmethod
    def enrich(self, meta: PaperMetadata) -> bool:
        """Mutate `meta.abstract` (and optionally related fields) in place.

        Return True if any field was enriched, False otherwise.
        """
        raise NotImplementedError


class DoiResolverExtractor:
    """Orchestrator that runs the full chain for one URL.

    Chain order (see plan `docs/plans/2026-04-22-feat-doi-first-extractor-chain-plan.md`):
      1. Locator (URL -> identifier)
      2. CrossrefResolver (+ DOI content-negotiation fallback for brand-new DOIs)
      3. NcbiResolver  (for clean plain-text abstract; also a resolver when PMID known)
      4. OpenAlexResolver (fills fields CrossRef/NCBI miss)
      5. EuropePmcResolver (biomedical last-tier structured)
      6. Legacy HTML extractor (flag-gated, skipped by default)
      7. Crawl4AiFallback (Playwright + citation_* meta + LLM)
      8. LLM fallback on crawl4ai markdown

    The instance is built by `src/extractors/__init__.py` and injected with
    concrete locators, resolvers, and fallbacks.
    """

    def __init__(
        self,
        *,
        locators: List[Locator],
        resolvers: List[Resolver],
        enrichers: List[AbstractEnricher],
        legacy_extractors: Optional[Dict[str, "BaseExtractor"]] = None,
        legacy_flags: Optional[Dict[str, bool]] = None,
        fallback_chain=None,   # list of objects with .fetch_and_extract(url, trace) -> Optional[PaperMetadata]
    ):
        self._locators = locators
        self._resolvers = resolvers
        self._enrichers = enrichers
        self._legacy = legacy_extractors or {}
        self._legacy_flags = legacy_flags or {}
        self._fallback = fallback_chain or []
        self._log = get_logger()

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    def extract(
        self,
        url: str,
        trace: Optional[ChainTrace] = None,
    ) -> Optional[PaperMetadata]:
        """Run the chain. Returns PaperMetadata on success, None on full failure.

        If `trace` is supplied, it is mutated with per-step timings and
        `producing_step` is set to the step that yielded the final result.
        """
        if trace is None:
            trace = ChainTrace(url=url)

        # --- Step 1: locate identifier ---
        ident = self._locate(url, trace)
        trace.identifier_kind = ident.kind if ident else None
        trace.identifier_value = ident.value if ident else None

        meta: Optional[PaperMetadata] = None

        if ident:
            # --- Step 2-5: resolvers ---
            for resolver in self._resolvers:
                if not resolver.can_resolve(ident):
                    continue
                with trace.time_step(resolver.name) as h:
                    try:
                        candidate = resolver.resolve(ident)
                    except Exception as e:     # noqa: BLE001 — resolvers must not crash the pipeline
                        self._log.warning(f"[{resolver.name}] error: {e}")
                        h.outcome = 'error'
                        h.detail = str(e)[:120]
                        trace.errors.append(f"{resolver.name}: {str(e)[:160]}")
                        continue
                    if candidate is None:
                        h.outcome = 'miss'
                        continue
                    h.outcome = 'hit'
                    h.detail = candidate.title[:80] if candidate.title else ''
                    meta = self._merge(meta, candidate)
                    if trace.producing_step is None:
                        trace.producing_step = resolver.name

            # --- Enrich: fill abstract (and other holes) from secondary sources ---
            for enricher in self._enrichers:
                if meta is None:
                    break
                # Some enrichers (notably CodeDataEnricher) want per-tier
                # timings in the trace. AbstractEnricher's public signature
                # only takes `meta`, so we stash the trace on the metadata
                # object for the call and strip it after.
                setattr(meta, '_code_data_trace', trace)
                with trace.time_step(f"enrich:{enricher.name}") as h:
                    try:
                        changed = enricher.enrich(meta)
                    except Exception as e:     # noqa: BLE001
                        self._log.warning(f"[enrich:{enricher.name}] error: {e}")
                        h.outcome = 'error'
                        h.detail = str(e)[:120]
                        trace.errors.append(f"enrich:{enricher.name}: {str(e)[:160]}")
                        continue
                    h.outcome = 'hit' if changed else 'skip'
                # Don't leak the trace attr onto the PaperMetadata we return.
                try:
                    delattr(meta, '_code_data_trace')
                except AttributeError:
                    pass

        if meta and meta.is_valid():
            return self._finalize(meta, url)

        # --- Step 6: legacy HTML (flag-gated) ---
        legacy_pub = self._pick_legacy_publisher(url)
        if legacy_pub and self._legacy_flags.get(legacy_pub, False):
            legacy = self._legacy.get(legacy_pub)
            if legacy is not None:
                with trace.time_step(f"legacy_html:{legacy_pub}") as h:
                    try:
                        candidate = legacy.extract(url)
                    except Exception as e:     # noqa: BLE001
                        self._log.warning(f"[legacy:{legacy_pub}] error: {e}")
                        h.outcome = 'error'
                        h.detail = str(e)[:120]
                        candidate = None
                    if candidate and candidate.is_valid():
                        h.outcome = 'hit'
                        h.detail = candidate.title[:80]
                        trace.producing_step = f"legacy_html:{legacy_pub}"
                        return self._finalize(candidate, url)
                    h.outcome = 'miss'

        # --- Step 7-8: crawl4ai + LLM fallback chain ---
        for fb in self._fallback:
            name = getattr(fb, 'name', fb.__class__.__name__)
            with trace.time_step(name) as h:
                try:
                    candidate = fb.fetch_and_extract(url, trace)
                except Exception as e:         # noqa: BLE001
                    self._log.warning(f"[{name}] error: {e}")
                    h.outcome = 'error'
                    h.detail = str(e)[:120]
                    trace.errors.append(f"{name}: {str(e)[:160]}")
                    continue
                if candidate and candidate.is_valid():
                    h.outcome = 'hit'
                    h.detail = candidate.title[:80]
                    if trace.producing_step is None:
                        trace.producing_step = name
                    return self._finalize(candidate, url)
                h.outcome = 'miss'

        if meta and meta.is_valid():
            return self._finalize(meta, url)
        return None

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    def _locate(self, url: str, trace: ChainTrace) -> Optional[ResolvedIdentifier]:
        for loc in self._locators:
            if not loc.matches(url):
                continue
            with trace.time_step(f"locator:{loc.publisher_name}") as h:
                try:
                    ident = loc.locate(url)
                except Exception as e:         # noqa: BLE001
                    self._log.warning(f"[locator:{loc.publisher_name}] error: {e}")
                    h.outcome = 'error'
                    h.detail = str(e)[:120]
                    continue
                if ident is not None:
                    h.outcome = 'hit'
                    h.detail = f"{ident.kind}={ident.value}"
                    return ident
                h.outcome = 'miss'
        return None

    @staticmethod
    def _finalize(meta: PaperMetadata, source_url: str) -> PaperMetadata:
        """Last-pass guarantees applied to every resolved PaperMetadata.

        Currently: backstop ``arxiv_id`` from the source URL when a resolver
        produced metadata without it (e.g. the LLM fallback path, or a future
        resolver that doesn't know arXiv). Lets ``extract_year`` derive the
        citation year from the arXiv ID's yymm prefix, fixing ``(n.d.)``
        citations on arXiv papers.
        """
        if not meta.arxiv_id and source_url:
            m = _ARXIV_ID_IN_URL_RE.search(source_url)
            if m:
                meta.arxiv_id = m.group(1)
        return meta

    def _pick_legacy_publisher(self, url: str) -> Optional[str]:
        """Map URL to the publisher name we'd use for the legacy fallback dict."""
        u = url.lower()
        for name in ('arxiv', 'biorxiv', 'medrxiv', 'nature'):
            if name in u:
                return name
        return None

    @staticmethod
    def _merge(base: Optional[PaperMetadata], addition: PaperMetadata) -> PaperMetadata:
        """Prefer base's non-empty fields; fill holes from addition."""
        if base is None:
            return addition
        for attr in ('title', 'abstract', 'doi', 'url', 'publisher',
                     'publication_date', 'arxiv_id'):
            if not getattr(base, attr):
                setattr(base, attr, getattr(addition, attr))
        if not base.authors and addition.authors:
            base.authors = list(addition.authors)
        return base


# =============================================================================
# Legacy HTML-scraping BaseExtractor (kept for flag-gated fallback use)
# =============================================================================

class BaseExtractor(ABC):
    """Legacy base class — kept for `use_legacy_html: true` fallback.

    Subclasses implement `_extract_from_soup(soup, url)`. See
    `arxiv_extractor.py`, `biorxiv_extractor.py`, `nature_extractor.py`.

    New publisher support should prefer the Locator + Resolver chain above.
    """

    publisher_name: str = "unknown"

    def extract(self, url: str) -> Optional[PaperMetadata]:
        """Main extraction method. Fetches page and extracts metadata."""
        logger = get_logger()

        html = fetch_url(url)
        if not html:
            logger.warning(f"Failed to fetch URL: {url}")
            return None

        soup = BeautifulSoup(html, 'lxml')

        try:
            metadata = self._extract_from_soup(soup, url)
            if metadata and metadata.is_valid():
                logger.debug(f"Successfully extracted: {metadata.title[:50]}...")
                return metadata
            logger.warning(f"Incomplete extraction from {url}")
            return None
        except Exception as e:                 # noqa: BLE001
            logger.error(f"Error extracting from {url}: {e}")
            return None

    @abstractmethod
    def _extract_from_soup(
        self,
        soup: BeautifulSoup,
        url: str,
    ) -> Optional[PaperMetadata]:
        """Extract metadata from parsed HTML. Subclass-specific."""

    @staticmethod
    def _clean_text(text: Optional[str]) -> Optional[str]:
        if not text:
            return None
        cleaned = ' '.join(text.split()).strip()
        return cleaned if cleaned else None

    def _extract_meta_content(
        self,
        soup: BeautifulSoup,
        name: Optional[str] = None,
        property: Optional[str] = None,   # noqa: A002 — mirrors HTML attr naming
    ) -> Optional[str]:
        tag = None
        if name:
            tag = soup.find('meta', attrs={'name': name})
        elif property:
            tag = soup.find('meta', attrs={'property': property})
        if tag and tag.get('content'):
            return self._clean_text(tag['content'])
        return None
