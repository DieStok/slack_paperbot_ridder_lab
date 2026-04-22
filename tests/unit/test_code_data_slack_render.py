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


def test_compact_layout_no_header_or_dividers():
    """Regression: the old layout emitted '📄 Research Paper' header +
    divider + standalone authors block + another divider before citation.
    The stacked chrome plus multiple short blocks triggered Slack's
    message-level 'Show more' collapse. Compact layout drops all of it.
    """
    blocks = format_as_blocks(_base_meta())
    # No header blocks — title lives in a section.
    assert not any(b.get('type') == 'header' for b in blocks)
    # No dividers — structure comes from section content alone.
    assert not any(b.get('type') == 'divider' for b in blocks)


def test_compact_layout_section_sizes_under_threshold():
    """Empirical Slack UI threshold for per-section 'Show more' sits around
    700-800 chars in desktop, lower on mobile. Every block must stay under
    700 for the default abstract shape.
    """
    meta = _base_meta()
    meta.abstract = ("We present a method. " * 25).strip()   # ~525 chars
    blocks = format_as_blocks(meta)
    for b in blocks:
        if b.get('type') == 'section':
            text = b['text']['text']
            assert len(text) <= 700, f'block too long ({len(text)}): {text[:80]!r}'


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

    The splitter may reflow whitespace between chunks (paragraph break where
    there was a sentence space); what matters is that every word from the
    original survives — no `…` truncation suffix, no character loss.
    """
    long_abs = ("Lorem ipsum dolor sit amet. " * 60).strip()   # ~1650 chars
    meta = _base_meta()
    meta.abstract = long_abs
    blocks = format_as_blocks(meta)
    # Grab every section block that starts with the abstract-italic prefix.
    abstract_texts = [
        b['text']['text'] for b in blocks
        if b.get('type') == 'section' and b['text']['text'].lstrip().startswith(('📝 _', '_'))
        and 'Lorem' in b['text']['text']
    ]
    # Strip the display wrappers (📝 prefix, italic underscores); keep content.
    def _strip(t):
        return t.lstrip('📝').lstrip().strip('_').strip()
    rendered = ' '.join(_strip(t) for t in abstract_texts)
    # No truncation marker anywhere.
    assert '…' not in rendered and '...' not in rendered
    # Same word count as the original — proves nothing was dropped.
    assert rendered.split() == long_abs.split()


def test_long_abstract_is_split_across_multiple_blocks():
    """Avoid Slack's 'Show more' collapse by splitting long abstracts."""
    abstract = ("Paragraph one. " * 80).strip() + "\n\n" + ("Paragraph two. " * 80).strip()
    meta = _base_meta()
    meta.abstract = abstract
    blocks = format_as_blocks(meta)
    abstract_blocks = [
        b for b in blocks
        if b.get('type') == 'section' and '_' in b.get('text', {}).get('text', '')
        and ('Paragraph one' in b['text']['text'] or 'Paragraph two' in b['text']['text'])
    ]
    assert len(abstract_blocks) >= 2, (
        f"expected multiple abstract blocks for long text, got {len(abstract_blocks)}"
    )
    # Every block stays under the 3000-char Slack section limit
    for b in abstract_blocks:
        assert len(b['text']['text']) <= 3000


def test_short_abstract_stays_in_one_block():
    """Short abstracts don't need splitting."""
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
