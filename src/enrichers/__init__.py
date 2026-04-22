"""Post-resolution paper-metadata enrichers.

Currently registered:
  - `CodeDataEnricher` — scans full-text / publisher page for shared code
    and data URLs; surfaces them as `PaperMetadata.external_links` and in
    the new Slack Block Kit `🔧 Code & Data` section.

Construction is deferred to `src.extractors.__init__.build_code_data_enricher()`
so the enricher has access to the shared Ollama endpoint and crawl4ai
browser pool.
"""

from .code_data_enricher import CodeDataEnricher

__all__ = ['CodeDataEnricher']
