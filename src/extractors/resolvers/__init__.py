"""Identifier → PaperMetadata resolvers.

- CrossrefResolver: `/works/{doi}` + DOI content-negotiation fallback for brand-new DOIs.
- NcbiResolver: DOI → PMID via PMC ID Converter, then efetch for clean abstract.
- OpenAlexResolver: `/works/doi:{doi}` — fills fields CrossRef omits (esp. Elsevier abstracts).
- EuropePmcResolver: biomedical-only structured tier.
- ArxivResolver: export.arxiv.org/api/query for arXiv identifiers.
"""

from .crossref_resolver import CrossrefResolver
from .ncbi_resolver import NcbiResolver
from .openalex_resolver import OpenAlexResolver
from .europepmc_resolver import EuropePmcResolver
from .arxiv_resolver import ArxivResolver

__all__ = [
    'CrossrefResolver',
    'NcbiResolver',
    'OpenAlexResolver',
    'EuropePmcResolver',
    'ArxivResolver',
]
