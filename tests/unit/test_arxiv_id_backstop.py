"""DoiResolverExtractor._finalize: always populate arxiv_id for arXiv URLs.

Regression: APA citations were rendering `(n.d.)` for arXiv papers because
some resolver paths (notably the LLM fallback) produced PaperMetadata with
`arxiv_id=None`. `extract_year` has a yymm fallback that needs `arxiv_id`
set — this backstop guarantees it when the URL is an arXiv URL.
"""

from __future__ import annotations

from src.extractors.base_extractor import DoiResolverExtractor
from src.models.paper_metadata import PaperMetadata


def _empty_extractor() -> DoiResolverExtractor:
    # No locators/resolvers/enrichers — we're only testing _finalize behavior.
    return DoiResolverExtractor(
        locators=[], resolvers=[], enrichers=[],
    )


class TestArxivIdBackstop:
    def test_populates_arxiv_id_from_abs_url(self):
        meta = PaperMetadata(
            title='PaperScope', authors=['X'], abstract='ok',
            url='https://arxiv.org/abs/2604.11307',
        )
        assert meta.arxiv_id is None
        out = DoiResolverExtractor._finalize(meta, meta.url)
        assert out.arxiv_id == '2604.11307'

    def test_populates_from_pdf_url(self):
        meta = PaperMetadata(
            title='X', authors=['Y'], abstract='Z',
            url='https://arxiv.org/pdf/2604.11307',
        )
        out = DoiResolverExtractor._finalize(meta, meta.url)
        assert out.arxiv_id == '2604.11307'

    def test_populates_from_html_url(self):
        meta = PaperMetadata(
            title='X', authors=['Y'], abstract='Z',
            url='https://arxiv.org/html/2604.11307v2',
        )
        out = DoiResolverExtractor._finalize(meta, meta.url)
        assert out.arxiv_id == '2604.11307'

    def test_preserves_existing_arxiv_id(self):
        meta = PaperMetadata(
            title='X', authors=['Y'], abstract='Z',
            url='https://arxiv.org/abs/2604.11307',
            arxiv_id='already.set.id',
        )
        out = DoiResolverExtractor._finalize(meta, meta.url)
        assert out.arxiv_id == 'already.set.id'

    def test_non_arxiv_url_leaves_arxiv_id_none(self):
        meta = PaperMetadata(
            title='X', authors=['Y'], abstract='Z',
            url='https://www.nature.com/articles/s41586-026-10326-9',
        )
        out = DoiResolverExtractor._finalize(meta, meta.url)
        assert out.arxiv_id is None

    def test_missing_url_safe(self):
        meta = PaperMetadata(
            title='X', authors=['Y'], abstract='Z',
        )
        out = DoiResolverExtractor._finalize(meta, '')
        assert out.arxiv_id is None
