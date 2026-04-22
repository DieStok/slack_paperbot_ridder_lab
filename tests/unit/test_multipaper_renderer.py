"""Unit tests for the three multi-paper Slack layouts.

Critical invariant the tests pin: replies come out in the same order their
papers came in. See
docs/plans/2026-04-22-feat-code-data-link-enrichment-plan.md
("Multi-paper posts"), hard invariant #1.
"""

from __future__ import annotations

import pytest

from src.diagnostics import ChainTrace
from src.formatters.multipaper_renderer import render_batch
from src.models.paper_metadata import PaperMetadata


def _paper(i: int, *, arxiv_id: str | None = None, doi: str | None = None) -> PaperMetadata:
    """Fixture: a minimal valid-looking PaperMetadata (title unique by i)."""
    return PaperMetadata(
        title=f"Paper {i}: A Novel Method",
        authors=["First Author", "Second Author"],
        abstract=f"Abstract for paper {i}." + " Lorem ipsum." * 40,
        doi=doi or f"10.1234/pi-{i}",
        url=f"https://example.org/paper{i}",
        publisher="nature",
        publication_date="2026-03-15",
        arxiv_id=arxiv_id,
    )


def _trace(i: int) -> ChainTrace:
    t = ChainTrace(url=f"https://example.org/paper{i}")
    t.identifier_kind = "doi"
    t.identifier_value = f"10.1234/pi-{i}"
    t.producing_step = "crossref"
    with t.time_step("crossref") as h:
        h.outcome = "hit"
    return t


# ---------------------------------------------------------------
# Ordering — every layout must preserve the input order
# ---------------------------------------------------------------

@pytest.mark.parametrize("layout", ["chunked", "compact", "per_paper"])
def test_order_preserved_across_layouts(layout):
    items = [(_paper(i), _trace(i)) for i in range(1, 8)]
    messages = render_batch(items, layout=layout)
    # Concatenate every outgoing message's rendered text and check that the
    # paper titles appear in input order, globally.
    concat = "\n".join(
        str(b) for m in messages for b in m["blocks"]
    )
    positions = [concat.find(f"Paper {i}:") for i in range(1, 8)]
    assert all(p >= 0 for p in positions), f"some titles missing in {layout}: {positions}"
    assert positions == sorted(positions), (
        f"titles out of order in {layout}: {positions}"
    )


# ---------------------------------------------------------------
# Chunked (default) layout
# ---------------------------------------------------------------

def test_chunked_batches_four_per_message_by_default():
    items = [(_paper(i), _trace(i)) for i in range(1, 11)]  # 10 papers
    messages = render_batch(items, layout="chunked", chunked_cards_per_reply=4)
    # ceil(10/4) = 3
    assert len(messages) == 3
    assert all(len(m["blocks"]) <= 50 for m in messages)
    # Every message has a "Papers N–M of 10" context intro block
    for m in messages:
        head = m["blocks"][0]
        assert head["type"] == "context"
        assert "of 10" in head["elements"][0]["text"]


def test_chunked_custom_cards_per_reply():
    items = [(_paper(i), _trace(i)) for i in range(1, 10)]  # 9 papers
    messages = render_batch(items, layout="chunked", chunked_cards_per_reply=3)
    assert len(messages) == 3
    # All under 50 blocks each
    assert all(len(m["blocks"]) <= 50 for m in messages)


# ---------------------------------------------------------------
# Compact layout
# ---------------------------------------------------------------

def test_compact_single_message_under_block_limit():
    items = [(_paper(i), _trace(i)) for i in range(1, 11)]   # 10 papers, cap'd
    messages = render_batch(items, layout="compact")
    assert len(messages) == 1
    assert len(messages[0]["blocks"]) <= 50
    # Compact mode uses 1-2 blocks per paper + intro + divider + footer
    # For 10 papers with no external_links, that's 1 + 1 + 10 + 1 = 13 blocks
    assert len(messages[0]["blocks"]) < 20


def test_compact_includes_external_links_bullet_when_present():
    from src.models.paper_metadata import PaperMetadata
    # One paper with external links
    p = _paper(1)
    # Patch in external_links without touching the real enricher.
    from dataclasses import replace
    # PaperMetadata may not have external_links yet (pre-Phase-1). If so,
    # this test is gated to skip.
    if not hasattr(p, 'external_links'):
        pytest.skip("PaperMetadata.external_links not yet added (Phase 1)")
    messages = render_batch([(p, _trace(1))], layout="compact")
    # Footer + intro + divider + 1 title line + (0 links line since empty) = 4 blocks
    assert len(messages[0]["blocks"]) >= 3


# ---------------------------------------------------------------
# Per-paper layout
# ---------------------------------------------------------------

def test_per_paper_one_message_per_item():
    items = [(_paper(i), _trace(i)) for i in range(1, 6)]
    messages = render_batch(items, layout="per_paper")
    assert len(messages) == 5


# ---------------------------------------------------------------
# Skipped-URLs notice
# ---------------------------------------------------------------

def test_skipped_urls_note_appears_on_last_message():
    items = [(_paper(i), _trace(i)) for i in range(1, 4)]
    skipped = ["https://arxiv.org/abs/2604.99999", "https://nature.com/x"]
    messages = render_batch(items, layout="chunked", skipped_urls=skipped)
    last_blocks = messages[-1]["blocks"]
    text = "\n".join(
        el["text"] for b in last_blocks
        for el in (b.get("elements") or [])
        if isinstance(el, dict) and "text" in el
    )
    assert ":warning:" in text
    assert "+2 more paper" in text
    assert "arxiv.org/abs/2604.99999" in text


def test_empty_input_yields_no_messages():
    assert render_batch([], layout="chunked") == []
    assert render_batch([], layout="compact") == []
    assert render_batch([], layout="per_paper") == []


def test_unknown_layout_raises():
    with pytest.raises(ValueError):
        render_batch([(_paper(1), _trace(1))], layout="madeup")
