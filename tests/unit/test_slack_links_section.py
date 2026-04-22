"""Regression: `• *Paper:* <url|View on >` (trailing space) when publisher empty.

Fix: fall back to URL's registrable domain, or omit the bullet.
"""

from __future__ import annotations

import pytest

from src.formatters.slack_formatter import build_links_section, _domain_of
from src.models.paper_metadata import PaperMetadata


class TestPaperBulletWithPublisher:
    def test_view_on_publisher_when_set(self):
        meta = PaperMetadata(
            title='t', authors=['a'], abstract='x',
            url='https://www.nature.com/articles/s41586-026-10326-9',
            publisher='nature',
        )
        text = build_links_section(meta)
        assert '• *Paper:* <https://www.nature.com/articles/s41586-026-10326-9|View on nature>' in text


class TestPaperBulletEmptyPublisher:
    def test_fallback_to_domain(self):
        meta = PaperMetadata(
            title='t', authors=['a'], abstract='x',
            url='https://www.biorxiv.org/content/10.1101/2025.07.09.663936v1',
        )
        text = build_links_section(meta)
        assert 'View on biorxiv.org' in text
        # Must NOT contain the broken variant.
        assert 'View on >' not in text
        assert 'View on  ' not in text

    def test_omitted_when_url_unparseable(self):
        meta = PaperMetadata(
            title='t', authors=['a'], abstract='x',
            url='not-a-url',
        )
        text = build_links_section(meta)
        assert 'View on' not in text

    def test_not_emitted_when_arxiv_id_present(self):
        # arxiv_id short-circuits the Paper bullet; publisher irrelevant.
        meta = PaperMetadata(
            title='t', authors=['a'], abstract='x',
            url='https://arxiv.org/abs/2604.11307',
            arxiv_id='2604.11307',
        )
        text = build_links_section(meta)
        assert 'View on' not in text
        assert 'arXiv' in text


class TestDomainOf:
    @pytest.mark.parametrize("url,expected", [
        ('https://www.biorxiv.org/content/x', 'biorxiv.org'),
        ('https://biorxiv.org/content/x', 'biorxiv.org'),
        ('https://www.nature.com/foo', 'nature.com'),
        ('HTTP://WWW.EXAMPLE.COM/', 'example.com'),
        ('', ''),
        ('not-a-url', ''),
    ])
    def test_cases(self, url, expected):
        assert _domain_of(url) == expected
