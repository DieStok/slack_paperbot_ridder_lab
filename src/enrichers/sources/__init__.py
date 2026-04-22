"""Per-tier link sources.

Each source exposes `find(meta, trace) -> tuple[str | None, list[ClassifiedLink]]`
where the first element names the source that produced hits (`'europepmc'`,
`'arxiv_ar5iv'`, `'crawl4ai'`, or None when the tier found nothing).

Constructed by `src.extractors.__init__.build_code_data_enricher`.
"""

from ._base import LinkSource

__all__ = ['LinkSource']
