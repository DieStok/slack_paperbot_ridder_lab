"""Slack formatter: 🔧 Code & Data section only appears when non-empty."""

from __future__ import annotations

from src.formatters.slack_formatter import format_as_blocks
from src.models.paper_metadata import ExternalLink, PaperMetadata


def _base_meta(**extra) -> PaperMetadata:
    return PaperMetadata(
        title="A Paper",
        authors=["Alice", "Bob"],
        abstract="Ok.",
        doi="10.1234/x",
        url="https://doi.org/10.1234/x",
        publisher="nature",
        publication_date="2026-03-15",
        **extra,
    )


def test_no_code_data_section_when_external_links_empty():
    blocks = format_as_blocks(_base_meta())
    texts = ' '.join(b.get('text', {}).get('text', '') for b in blocks)
    assert '🔧 *Code & Data*' not in texts
    assert '*Code:*' not in texts
    assert '*Data:*' not in texts


def test_code_data_section_renders_code_and_data_groups():
    meta = _base_meta(external_links=[
        ExternalLink(kind='code', platform='github',
                     url='https://github.com/org/repo', label=None),
        ExternalLink(kind='data', platform='zenodo',
                     url='https://doi.org/10.5281/zenodo.12345',
                     label='Expression matrix'),
        ExternalLink(kind='data', platform='huggingface',
                     url='https://huggingface.co/org/model',
                     label='Model weights'),
    ])
    blocks = format_as_blocks(meta)
    texts = ' '.join(b.get('text', {}).get('text', '') for b in blocks)
    assert '🔧 *Code & Data*' in texts
    assert '*Code:*' in texts
    assert '*Data:*' in texts
    assert 'github.com/org/repo' in texts
    assert 'Expression matrix' in texts
    assert 'Model weights' in texts


def test_code_data_omits_code_subsection_when_no_code_links():
    meta = _base_meta(external_links=[
        ExternalLink(kind='data', platform='zenodo',
                     url='https://doi.org/10.5281/zenodo.1', label='Data'),
    ])
    blocks = format_as_blocks(meta)
    texts = ' '.join(b.get('text', {}).get('text', '') for b in blocks)
    assert '🔧 *Code & Data*' in texts
    assert '*Data:*' in texts
    assert '*Code:*' not in texts
