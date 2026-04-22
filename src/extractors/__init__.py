"""Extractors package — DOI-first chain entry point.

Public API:
    resolve(url, trace=None) -> Optional[PaperMetadata]     # new, primary
    extract_paper_metadata(url) -> Optional[PaperMetadata]  # legacy, kept for BC
    is_supported_url(url) -> bool                           # True if any locator matches

Internals: see base_extractor.DoiResolverExtractor.
"""

from __future__ import annotations

import os
from typing import Optional

from ..diagnostics import ChainTrace
from ..models.paper_metadata import PaperMetadata
from ..utils.config_loader import get_config
from ..utils.logger import get_logger
from .base_extractor import DoiResolverExtractor, Locator
from .locators import (
    ArxivLocator,
    BiorxivLocator,
    CellLocator,
    GenericDoiLocator,
    NatureLocator,
    OupLocator,
    ScienceDirectLocator,
    ScienceLocator,
)
from .resolvers import (
    ArxivResolver,
    CrossrefResolver,
    EuropePmcResolver,
    NcbiResolver,
    OpenAlexResolver,
)

# Legacy HTML extractors (kept for `use_legacy_html: <pub>: true`)
from .arxiv_extractor import ArxivExtractor
from .biorxiv_extractor import BiorxivExtractor
from .nature_extractor import NatureExtractor


_extractor_singleton: Optional[DoiResolverExtractor] = None


def _build_extractor() -> DoiResolverExtractor:
    """Wire up the full chain from config.yaml. Called lazily."""
    cfg = get_config()
    ext = cfg.get('extractors') or {}
    # Env var wins over config.yaml so the committed placeholder
    # (`YOUR_EMAIL_HERE@PROVIDER.COM`) can be overridden locally without
    # touching the tracked config file. Populate CONTACT_MAILTO in config/.env.
    mailto = (
        os.getenv('CONTACT_MAILTO')
        or ext.get('contact_mailto')
        or 'noreply@example.invalid'
    )

    cr_cfg = ext.get('crossref') or {}
    ncbi_cfg = ext.get('ncbi') or {}
    oa_cfg = ext.get('openalex') or {}
    ep_cfg = ext.get('europepmc') or {}
    ax_cfg = ext.get('arxiv_api') or {}

    # Project version kept in sync with pyproject.toml. If the lookup fails
    # (e.g. editable install not yet registered), fall back to a sensible string.
    try:
        import importlib.metadata as _im
        version = _im.version('slack-paper-bot')
    except Exception:  # noqa: BLE001
        version = 'dev'

    crossref = CrossrefResolver(
        app_version=version,
        contact_mailto=mailto,
        base_url=cr_cfg.get('base_url', 'https://api.crossref.org'),
        timeout_s=cr_cfg.get('timeout_s', 15),
    )
    ncbi = NcbiResolver(
        tool=ncbi_cfg.get('tool', 'slack-paper-bot'),
        email=mailto,
        api_key=os.getenv('NCBI_API_KEY') or ncbi_cfg.get('api_key'),
        eutils_base=ncbi_cfg.get('base_url', 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils'),
        idconv_url=ncbi_cfg.get('idconv_url', 'https://www.ncbi.nlm.nih.gov/pmc/utils/idconv/v1.0/'),
        timeout_s=ncbi_cfg.get('timeout_s', 15),
    )
    openalex = OpenAlexResolver(
        mailto=mailto,
        base_url=oa_cfg.get('base_url', 'https://api.openalex.org'),
        timeout_s=oa_cfg.get('timeout_s', 15),
    )
    europepmc = EuropePmcResolver(
        base_url=ep_cfg.get('base_url', 'https://www.ebi.ac.uk/europepmc/webservices/rest'),
        timeout_s=ep_cfg.get('timeout_s', 15),
    )
    arxiv = ArxivResolver(
        base_url=ax_cfg.get('base_url', 'http://export.arxiv.org/api/query'),
        timeout_s=ax_cfg.get('timeout_s', 15),
    )

    locators: list[Locator] = [
        NatureLocator(),
        CellLocator(crossref),
        ScienceDirectLocator(crossref),
        ScienceLocator(),
        OupLocator(),
        BiorxivLocator(),
        ArxivLocator(),
        # Keep generic last so publisher-specific locators get first crack.
        GenericDoiLocator(),
    ]

    # Resolvers run in order. Each one that `can_resolve(ident)` is called,
    # and results are merged (first-hit-wins for any given field).
    resolvers = [crossref, arxiv, openalex, europepmc, ncbi]

    # Enrichers only fire after a resolver has produced a PaperMetadata. They
    # fill holes — primarily the abstract. Order = preference for abstract text.
    enrichers = [ncbi, europepmc, openalex, crossref]

    # Legacy HTML extractors registered under their publisher names (flag-gated).
    legacy = {
        'arxiv': ArxivExtractor(),
        'biorxiv': BiorxivExtractor(),
        'medrxiv': BiorxivExtractor(),
        'nature': NatureExtractor(),
    }
    legacy_flags = ext.get('use_legacy_html') or {}

    # Phase-2 fallback chain (crawl4ai + LLM). Imported lazily because crawl4ai
    # and ollama are optional extras installed via `.[fallback]`.
    fallback_chain = []
    fb_cfg = cfg.get('fallback') or {}
    try:
        from ..fallback import build_fallback_chain
        fallback_chain = build_fallback_chain(fb_cfg, crossref_resolver=crossref)
    except ImportError as e:
        get_logger().info(f"[extractors] fallback chain disabled: {e}")

    return DoiResolverExtractor(
        locators=locators,
        resolvers=resolvers,
        enrichers=enrichers,
        legacy_extractors=legacy,
        legacy_flags=legacy_flags,
        fallback_chain=fallback_chain,
    )


def get_extractor() -> DoiResolverExtractor:
    """Return (and lazily build) the singleton chain extractor."""
    global _extractor_singleton
    if _extractor_singleton is None:
        _extractor_singleton = _build_extractor()
    return _extractor_singleton


def reset_extractor() -> None:
    """Drop the singleton so tests can rebuild against monkeypatched config."""
    global _extractor_singleton
    _extractor_singleton = None


def resolve(url: str, trace: Optional[ChainTrace] = None) -> Optional[PaperMetadata]:
    """Primary API: URL → PaperMetadata via the full chain."""
    return get_extractor().extract(url, trace=trace)


def is_supported_url(url: str) -> bool:
    """True if any locator recognizes this URL's domain.

    Note: domain match ≠ resolution success. The chain may still fail if the
    identifier is bad or upstream APIs reject it.
    """
    ex = get_extractor()
    return any(loc.matches(url) for loc in ex._locators)   # noqa: SLF001 — internal read


# ------------------------------------------------------------------ #
# Legacy API surface (preserved for notebooks/dry_run.ipynb and external users)
# ------------------------------------------------------------------ #


def extract_paper_metadata(url: str) -> Optional[PaperMetadata]:
    """Legacy shim — delegate to the new chain.

    Pre-refactor callers used this name; keep it working. See `resolve()` for
    the trace-aware interface.
    """
    return resolve(url)


def identify_publisher(url: str) -> Optional[str]:
    """Return the publisher hint for the first matching locator, if any."""
    ex = get_extractor()
    for loc in ex._locators:   # noqa: SLF001
        if loc.matches(url):
            ident = loc.locate(url)
            if ident:
                return ident.publisher_hint or loc.publisher_name
    return None


def list_supported_publishers() -> dict:
    """Name of each locator class, keyed by publisher_name."""
    ex = get_extractor()
    return {loc.publisher_name: loc.__class__.__name__ for loc in ex._locators}  # noqa: SLF001


__all__ = [
    'resolve',
    'is_supported_url',
    'extract_paper_metadata',
    'identify_publisher',
    'list_supported_publishers',
    'get_extractor',
    'reset_extractor',
    'DoiResolverExtractor',
]
