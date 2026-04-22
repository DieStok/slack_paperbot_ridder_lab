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


def test_abstract_is_never_truncated():
    """Regression: abstracts used to be cut at 500 chars + '…'. Never again.

    The abstract now renders in a single section block with the full text —
    Slack may show "Show more" for long ones, but nothing is dropped.
    """
    long_abs = ("Lorem ipsum dolor sit amet. " * 60).strip()   # ~1650 chars
    meta = _base_meta()
    meta.abstract = long_abs
    blocks = format_as_blocks(meta)
    abstract_blocks = [
        b for b in blocks
        if b.get('type') == 'section' and b['text']['text'].startswith('📝 _')
    ]
    assert len(abstract_blocks) == 1
    text = abstract_blocks[0]['text']['text']
    # No truncation marker anywhere.
    assert '…' not in text and '...' not in text
    # Full abstract survives verbatim (wrapped in '📝 _…_').
    assert long_abs in text


def test_abstract_renders_as_single_section():
    """Old multi-block splitter is gone — abstract is one block, full text."""
    meta = _base_meta()
    meta.abstract = "Short and sweet. We did a thing."
    blocks = format_as_blocks(meta)
    abstract_blocks = [
        b for b in blocks
        if b.get('type') == 'section' and b['text']['text'].startswith('📝 _')
    ]
    assert len(abstract_blocks) == 1
    assert 'Short and sweet' in abstract_blocks[0]['text']['text']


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
