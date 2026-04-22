"""Render a multi-paper batch into one-or-more Slack Block Kit messages.

Three layouts, selectable via `slack.multi_paper_layout` in config.yaml:
  - `chunked`     (default): full cards, batched ≤4 cards per threaded reply
  - `compact`                one reply with ~1-2 blocks per paper
  - `per_paper`              one reply per paper (equivalent to today's path)

All three preserve the input order; replies are posted serially by
`src/slack_client.post_paper_batch_response`.

Block Kit hard limit: 50 blocks per message. See plan
`docs/plans/2026-04-22-feat-code-data-link-enrichment-plan.md`
("Multi-paper posts") for rationale.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..diagnostics import ChainTrace
from ..models.paper_metadata import PaperMetadata
from .slack_formatter import (
    create_context,
    create_divider,
    create_section,
    format_as_blocks,
    get_fallback_text,
)


# -------------------------------------------------------------------------
# Types
# -------------------------------------------------------------------------

# One entry per resolved paper; Chain traces flow through even on failure.
PaperItem = Tuple[PaperMetadata, ChainTrace]

# One outgoing chat.postMessage call.
OutgoingMessage = Dict[str, Any]   # keys: "blocks", "text"


# -------------------------------------------------------------------------
# Public entry point
# -------------------------------------------------------------------------


def render_batch(
    items: Sequence[PaperItem],
    *,
    layout: str = 'chunked',
    skipped_urls: Optional[Sequence[str]] = None,
    chunked_cards_per_reply: int = 4,
) -> List[OutgoingMessage]:
    """Render a batch of resolved papers into N Slack messages.

    Returns an ordered list of `OutgoingMessage` dicts. The caller posts them
    in order (serially) via `chat.postMessage` using the same `thread_ts` so
    every reply lands in the source message's thread in the right sequence.

    `skipped_urls` are any URLs that were extracted but not resolved because
    the batch exceeded `slack.max_papers_per_post`. When non-empty, a
    "+N more skipped" note is added to the last message.
    """
    if not items:
        return []

    layout = (layout or 'chunked').lower()
    if layout == 'chunked':
        messages = _render_chunked(items, chunked_cards_per_reply)
    elif layout == 'compact':
        messages = _render_compact(items)
    elif layout == 'per_paper':
        messages = _render_per_paper(items)
    else:
        raise ValueError(
            f"unknown slack.multi_paper_layout={layout!r}; expected one of "
            "chunked|compact|per_paper"
        )

    if skipped_urls:
        _append_skipped_note(messages, skipped_urls)
    return messages


# -------------------------------------------------------------------------
# Layout: chunked (default)
# -------------------------------------------------------------------------


def _render_chunked(items: Sequence[PaperItem], cards_per_reply: int) -> List[OutgoingMessage]:
    """Full per-paper cards, batched `cards_per_reply` per outgoing message.

    Each message starts with a lightweight "Paper N of M" context block so
    the reader knows the reply is part of a batch.
    """
    total = len(items)
    out: List[OutgoingMessage] = []
    for start in range(0, total, cards_per_reply):
        chunk = items[start:start + cards_per_reply]
        blocks: List[Dict[str, Any]] = []
        blocks.append(create_context([
            f":clipboard: Papers {start + 1}\u2013{start + len(chunk)} of {total}",
        ]))
        for idx, (meta, trace) in enumerate(chunk, start=start + 1):
            blocks.append(create_divider())
            blocks.extend(_numbered_full_card(meta, trace, number=idx))
        fallback = _fallback_for_chunk(chunk, start_index=start + 1)
        out.append({"blocks": blocks, "text": fallback})
    return out


def _numbered_full_card(
    meta: PaperMetadata, trace: ChainTrace, *, number: int,
) -> List[Dict[str, Any]]:
    """Same structure as today's single-paper card, with an `N. ` prefix on the title."""
    blocks = format_as_blocks(meta, trace=trace)
    # Replace the first section (title) with a numbered variant, drop the
    # standalone "📄 Research Paper" header since each chunk already has an
    # intro context block.
    cleaned: List[Dict[str, Any]] = []
    header_seen = False
    title_rewritten = False
    for b in blocks:
        if not header_seen and b.get('type') == 'header':
            header_seen = True
            continue     # drop the "📄 Research Paper" header
        if (not title_rewritten
                and b.get('type') == 'section'
                and b.get('text', {}).get('text', '').startswith('*')):
            original = b['text']['text']
            b = create_section(f"*{number}.* {original.lstrip('*').rstrip('*')}" if original.startswith('*') and original.endswith('*') else f"*{number}.* {original}")
            title_rewritten = True
        cleaned.append(b)
    return cleaned


def _fallback_for_chunk(chunk: Sequence[PaperItem], *, start_index: int) -> str:
    first_meta = chunk[0][0]
    last_meta = chunk[-1][0]
    head = (first_meta.title or '')[:60]
    return f"Papers {start_index}\u2013{start_index + len(chunk) - 1}: {head} \u2026"


# -------------------------------------------------------------------------
# Layout: compact
# -------------------------------------------------------------------------


def _render_compact(items: Sequence[PaperItem]) -> List[OutgoingMessage]:
    """One message, 1-2 blocks per paper: title line (+ optional Code & Data line).

    Per plan design decision: no abstract, no APA citation in this mode.
    Readers follow the URL for full detail. The optional Code & Data line
    only appears when `meta.external_links` is non-empty.
    """
    total = len(items)
    blocks: List[Dict[str, Any]] = []
    blocks.append(create_context([
        f":clipboard: {total} paper{'s' if total != 1 else ''} found in this post",
    ]))
    blocks.append(create_divider())

    # Per-paper: title-line section + optional code/data bullet.
    for idx, (meta, _trace) in enumerate(items, start=1):
        blocks.append(create_section(_compact_title_line(meta, number=idx)))
        links_line = _compact_links_line(meta)
        if links_line:
            blocks.append(create_section(links_line))

    # One diagnostics context block for the whole batch (just a summary line).
    blocks.append(_compact_batch_footer(items))
    return [{"blocks": blocks, "text": _compact_fallback(items)}]


def _compact_title_line(meta: PaperMetadata, *, number: int) -> str:
    # "*1. Title*  ·  _Authors (Year)_  🔗 <url|label>"
    title = meta.title or '(unknown title)'
    authors = _compact_authors(meta)
    year = _year_str(meta)
    meta_bits = [f"_{authors}{' (' + year + ')' if year else ''}_"] if authors or year else []
    link_label = 'arXiv' if meta.arxiv_id else ('DOI' if meta.doi else 'Source')
    link_url = (
        f"https://arxiv.org/abs/{meta.arxiv_id}" if meta.arxiv_id
        else (f"https://doi.org/{meta.doi}" if meta.doi else (meta.url or ''))
    )
    link_bit = f":link: <{link_url}|{link_label}>" if link_url else ''
    parts = [f"*{number}.* *{title}*"] + meta_bits + ([link_bit] if link_bit else [])
    return '  \u00b7  '.join(parts)


def _compact_links_line(meta: PaperMetadata) -> Optional[str]:
    """One-liner summarizing ExternalLink entries, or None if there are none.

    Uses the same `ExternalLink` shape populated by `CodeDataEnricher` in
    Phase 1+ of the plan. Until that phase lands, `meta.external_links` is
    always empty and this returns None.
    """
    links = getattr(meta, 'external_links', []) or []
    if not links:
        return None
    code = [l for l in links if l.kind == 'code']
    data = [l for l in links if l.kind == 'data']
    parts: List[str] = []
    if code:
        # Cap to 3 in compact mode to keep the line tidy; full list lives in the
        # card when chunked/per_paper layouts are used.
        shown = code[:3]
        rest = len(code) - len(shown)
        code_urls = '  '.join(f"<{l.url}|{_short_url(l.url)}>" for l in shown)
        if rest > 0:
            code_urls += f"  \u2026 +{rest}"
        parts.append(f"\ud83d\udd27 Code: {code_urls}")
    if data:
        shown = data[:3]
        rest = len(data) - len(shown)
        data_bits = []
        for l in shown:
            bit = f"<{l.url}|{_short_url(l.url)}>"
            if l.label:
                bit += f" \u2014 {l.label}"
            data_bits.append(bit)
        data_join = '  \u00b7  '.join(data_bits)
        if rest > 0:
            data_join += f"  \u2026 +{rest}"
        parts.append(f"\ud83d\udcbe Data: {data_join}")
    return '    '.join(parts) if parts else None


def _compact_batch_footer(items: Sequence[PaperItem]) -> Dict[str, Any]:
    total_s = sum(t.total_s for _, t in items if t is not None)
    paths: Dict[str, int] = {}
    for _, t in items:
        key = t.producing_step or 'unresolved'
        paths[key] = paths.get(key, 0) + 1
    breakdown = '  \u00b7  '.join(f"{k} \u00d7{v}" for k, v in sorted(paths.items()))
    return create_context([
        f":stopwatch: resolved {len(items)} paper{'s' if len(items) != 1 else ''} \u00b7 "
        f"{total_s:.1f}s \u00b7 {breakdown}"
    ])


def _compact_fallback(items: Sequence[PaperItem]) -> str:
    titles = [(m.title or '(untitled)')[:40] for m, _ in items[:3]]
    head = ' | '.join(titles)
    more = f" \u2026 +{len(items) - 3} more" if len(items) > 3 else ''
    return f"{len(items)} papers: {head}{more}"


# -------------------------------------------------------------------------
# Layout: per_paper
# -------------------------------------------------------------------------


def _render_per_paper(items: Sequence[PaperItem]) -> List[OutgoingMessage]:
    """One outgoing message per resolved paper — identical to today's
    single-paper card."""
    out: List[OutgoingMessage] = []
    for meta, trace in items:
        blocks = format_as_blocks(meta, trace=trace)
        out.append({
            "blocks": blocks,
            "text": get_fallback_text(meta),
        })
    return out


# -------------------------------------------------------------------------
# Skipped-URLs notice (applies to every layout)
# -------------------------------------------------------------------------


def _append_skipped_note(
    messages: List[OutgoingMessage], skipped_urls: Sequence[str],
) -> None:
    """Add a short '+N skipped' note to the last outgoing message.

    The note lists the skipped URLs so humans can copy-paste them into
    separate posts for full cards.
    """
    if not messages or not skipped_urls:
        return
    lines = [f":warning: +{len(skipped_urls)} more paper link"
             f"{'s' if len(skipped_urls) != 1 else ''} skipped "
             f"(cap reached). Post individually for the full card:"]
    for u in skipped_urls:
        lines.append(f"  \u2022 <{u}>")
    messages[-1]["blocks"].append(create_context([l for l in lines]))


# -------------------------------------------------------------------------
# Small helpers
# -------------------------------------------------------------------------


def _compact_authors(meta: PaperMetadata) -> str:
    """'First Author et al.' or 'A & B' depending on count."""
    n = len(meta.authors)
    if n == 0:
        return ''
    if n == 1:
        return meta.authors[0]
    if n == 2:
        return f"{meta.authors[0]} & {meta.authors[1]}"
    return f"{meta.authors[0]} et al."


def _year_str(meta: PaperMetadata) -> str:
    d = (meta.publication_date or '').strip()
    if not d:
        return ''
    return d[:4] if d[:4].isdigit() else d


def _short_url(url: str) -> str:
    """Strip scheme + www. for tidy inline display."""
    u = url.split('://', 1)[-1]
    if u.startswith('www.'):
        u = u[4:]
    if len(u) > 42:
        u = u[:39] + '\u2026'
    return u


# re-export so callers don't also need to import from slack_formatter
__all__ = [
    'render_batch',
    'PaperItem',
    'OutgoingMessage',
]
