"""URL normalization rules for Crawl4AiPageSource (Code & Data enricher)."""

from __future__ import annotations

import pytest

from src.enrichers.sources.crawl4ai_page import _normalize_url_for_fetch


class TestArxivPdfRewrite:
    def test_pdf_rewrites_to_abs(self):
        assert _normalize_url_for_fetch('https://arxiv.org/pdf/2604.19606') == \
            'https://arxiv.org/abs/2604.19606'

    def test_pdf_with_trailing_pdf_extension(self):
        assert _normalize_url_for_fetch('https://arxiv.org/pdf/2604.19606.pdf') == \
            'https://arxiv.org/abs/2604.19606'

    def test_pdf_with_version(self):
        assert _normalize_url_for_fetch('http://arxiv.org/pdf/2604.19606v2') == \
            'http://arxiv.org/abs/2604.19606v2'

    def test_abs_untouched(self):
        u = 'https://arxiv.org/abs/2604.19606'
        assert _normalize_url_for_fetch(u) == u


class TestBiorxivFullRewrite:
    def test_landing_rewrites_to_full(self):
        assert _normalize_url_for_fetch(
            'https://www.biorxiv.org/content/10.1101/2025.07.09.663936v1'
        ) == 'https://www.biorxiv.org/content/10.1101/2025.07.09.663936v1.full'

    def test_without_www(self):
        assert _normalize_url_for_fetch(
            'https://biorxiv.org/content/10.1101/2025.07.09.663936v1'
        ) == 'https://biorxiv.org/content/10.1101/2025.07.09.663936v1.full'

    def test_already_full_passes_through(self):
        u = 'https://www.biorxiv.org/content/10.1101/2025.07.09.663936v1.full'
        assert _normalize_url_for_fetch(u) == u

    def test_full_with_fragment_preserved(self):
        assert _normalize_url_for_fetch(
            'https://www.biorxiv.org/content/10.1101/2025.07.09.663936v1#sec-25'
        ) == 'https://www.biorxiv.org/content/10.1101/2025.07.09.663936v1.full#sec-25'

    def test_full_pdf_normalized_to_full(self):
        # .full.pdf is the PDF variant; we want the HTML one so chromium can parse it.
        assert _normalize_url_for_fetch(
            'https://www.biorxiv.org/content/10.1101/2025.07.09.663936v1.full.pdf'
        ) == 'https://www.biorxiv.org/content/10.1101/2025.07.09.663936v1.full'

    def test_medrxiv_same_rule(self):
        assert _normalize_url_for_fetch(
            'https://www.medrxiv.org/content/10.1101/2026.01.02.12345v2'
        ) == 'https://www.medrxiv.org/content/10.1101/2026.01.02.12345v2.full'

    def test_case_insensitive_scheme(self):
        # HTTP vs HTTPS and upper-case host should still match.
        assert _normalize_url_for_fetch(
            'HTTP://BioRxiv.org/content/10.1101/2025.07.09.663936v1'
        ).endswith('.full')


class TestPassthrough:
    @pytest.mark.parametrize("url", [
        'https://www.nature.com/articles/s41586-026-10326-9',
        'https://www.cell.com/cell-genomics/fulltext/S2666-979X(26)00123-4',
        'https://example.com/some/paper',
        '',
    ])
    def test_unrelated_urls_untouched(self, url):
        assert _normalize_url_for_fetch(url) == url
