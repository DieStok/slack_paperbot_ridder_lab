"""Format paper metadata as Slack Block Kit messages.

When `diagnostic_output: true` in config, the Block Kit output also carries a
compact `context` block footer naming the resolution path (e.g.
"Resolved via crossref+ncbi · 1.9s · DOI 10.1038/s41586-026-10326-9") and,
when relevant, upgrade hints for the bot's dependencies. See
`src/diagnostics.py::ChainTrace.short_summary()` for the line shape.
"""

from typing import Dict, List, Any, Optional

from ..diagnostics import ChainTrace
from ..models.paper_metadata import PaperMetadata
from .citation_formatter import format_apa_citation, format_authors_short, extract_year


def format_as_blocks(
    metadata: PaperMetadata,
    trace: Optional[ChainTrace] = None,
) -> List[Dict[str, Any]]:
    """
    Format paper metadata as Slack Block Kit blocks.
    
    Only includes fields that are present (non-None).
    
    Args:
        metadata: Paper metadata
        
    Returns:
        List of Slack Block Kit block dicts
    """
    # Compact layout: fewer blocks + shorter per-section text so Slack doesn't
    # hide anything behind "Show more". Structure:
    #   [section]  "📄 *Title*  ·  _Authors (Year)_"
    #   [section]  "📝 _abstract_"         (split into N blocks if long)
    #   [section]  "🔗 Links: • DOI • arXiv • Source"
    #   [section]  "🔧 Code & Data …"        (only when non-empty; may be 2 blocks)
    #   [section]  "*📚 Citation (APA 7th)* ```…```"
    #   [context]  ":stopwatch: Resolved via …"   (diagnostic_output: true only)
    blocks = []

    # Title + authors on ONE line — removes the old "📄 Research Paper" header
    # + divider + standalone authors block (three blocks of chrome, nothing
    # else). Mirrors the multipaper `compact` renderer's title-line style.
    head_parts = []
    if metadata.title:
        head_parts.append(f"📄  *{metadata.title}*")
    if metadata.authors:
        authors_text = format_authors_short(metadata.authors, max_display=4)
        year = extract_year(metadata)
        if year:
            authors_text = f"{authors_text} ({year})"
        head_parts.append(f"_{authors_text}_")
    if head_parts:
        blocks.append(create_section('  ·  '.join(head_parts)))

    # Abstract — never truncate. Split long abstracts across multiple section
    # blocks so Slack doesn't collapse any single one behind "Show more". Each
    # chunk caps at ~500 chars (tight enough for every Slack client we've
    # seen to render in full).
    if metadata.abstract:
        blocks.extend(_format_abstract_blocks(metadata.abstract))

    # Links — one section, inline bullets.
    links = build_links_section(metadata)
    if links:
        blocks.append(create_section(links))

    # Code & Data section (only when the enricher found links).
    code_data_blocks = _format_code_data_section(metadata)
    if code_data_blocks:
        blocks.extend(code_data_blocks)

    # Citation — fold the label into the same section as the code block so
    # Slack treats them as one visual unit. One block instead of two.
    citation = format_apa_citation(metadata)
    if citation:
        blocks.append(create_section(f"*📚 Citation (APA 7th)*\n```{citation}```"))

    # Diagnostics footer (opt-in via config.diagnostic_output)
    diag_elems = _diagnostics_elements(trace)
    if diag_elems:
        blocks.append(create_context(diag_elems))

    return blocks


def _format_abstract_blocks(abstract: str) -> List[Dict[str, Any]]:
    """Split an abstract into one-or-more section blocks, each short enough
    that Slack renders it in full (no "Show more" disclosure).

    First block carries the 📝 emoji; continuation blocks don't. Content is
    wrapped in mrkdwn italics (`_ … _`). Chunks are cut on paragraph breaks
    first, then sentence boundaries, never mid-word.

    Slack's section-text hard limit is 3000 chars. The soft "Show more"
    threshold is lower and UI-dependent; staying under ~900 chars per chunk
    empirically avoids the collapse.
    """
    # Empirical Slack thresholds: long sections show "Show more" around
    # ~700-800 chars in the desktop client, lower on mobile. 500 chars soft
    # keeps every client happy and still fits typical abstracts in ≤4 blocks.
    CHUNK_SOFT = 500
    CHUNK_HARD = 2900         # never exceed this per block (Slack limit 3000)

    text = abstract.strip()
    if not text:
        return []

    chunks = _chunk_for_slack(text, CHUNK_SOFT, CHUNK_HARD)
    out: List[Dict[str, Any]] = []
    for i, chunk in enumerate(chunks):
        prefix = "📝 _" if i == 0 else "_"
        out.append(create_section(f"{prefix}{chunk}_"))
    return out


def _chunk_for_slack(text: str, soft: int, hard: int) -> List[str]:
    """Break `text` into chunks each <= `hard` chars, preferring boundaries
    in this priority: paragraph (double newline) → sentence → word."""
    if len(text) <= soft:
        return [text]

    # Try paragraph splits first.
    paragraphs = [p.strip() for p in text.split('\n\n') if p.strip()]
    if len(paragraphs) > 1:
        out: List[str] = []
        buf = ''
        for p in paragraphs:
            candidate = (buf + '\n\n' + p).strip() if buf else p
            if len(candidate) <= soft:
                buf = candidate
            else:
                if buf:
                    out.append(buf)
                # If a single paragraph is still too long, sentence-split it.
                if len(p) > hard:
                    out.extend(_sentence_chunks(p, soft, hard))
                    buf = ''
                else:
                    buf = p
        if buf:
            out.append(buf)
        return out

    # One-paragraph path: sentence-split.
    return _sentence_chunks(text, soft, hard)


def _sentence_chunks(text: str, soft: int, hard: int) -> List[str]:
    import re as _re
    sentences = _re.split(r'(?<=[\.\!\?])\s+', text)
    out: List[str] = []
    buf = ''
    for s in sentences:
        candidate = (buf + ' ' + s).strip() if buf else s
        if len(candidate) <= soft:
            buf = candidate
        else:
            if buf:
                out.append(buf)
            if len(s) > hard:
                # Extreme case: sentence > hard limit. Fall back to word-split.
                words = s.split()
                buf = ''
                for w in words:
                    candidate = (buf + ' ' + w).strip() if buf else w
                    if len(candidate) <= soft:
                        buf = candidate
                    else:
                        if buf:
                            out.append(buf)
                        buf = w
                if buf:
                    out.append(buf)
                    buf = ''
            else:
                buf = s
    if buf:
        out.append(buf)
    return out


def _format_code_data_section(metadata: PaperMetadata) -> List[Dict[str, Any]]:
    """Render `🔧 Code & Data` blocks, or [] when metadata has no external_links.

    Structure:
      [section]  "🔧 *Code & Data*"
      [section]  "*Code:* • <url1> • <url2>"         (when code links exist)
      [section]  "*Data:* • <url> — label • <url>"    (when data links exist)
    """
    links = getattr(metadata, 'external_links', []) or []
    if not links:
        return []
    code = [l for l in links if l.kind == 'code']
    data = [l for l in links if l.kind == 'data']
    blocks: List[Dict[str, Any]] = [create_section("🔧 *Code & Data*")]
    if code:
        bullets = '\n'.join(f"\u2022 <{l.url}|{_short_url(l.url)}>" for l in code)
        blocks.append(create_section(f"*Code:*\n{bullets}"))
    if data:
        bullets = '\n'.join(_format_data_bullet(l) for l in data)
        blocks.append(create_section(f"*Data:*\n{bullets}"))
    return blocks


def _format_data_bullet(link) -> str:
    """`• <url|short> — label` when label is present; otherwise `• <url|short>`."""
    head = f"\u2022 <{link.url}|{_short_url(link.url)}>"
    return f"{head} \u2014 {link.label}" if link.label else head


def _short_url(url: str) -> str:
    """Trim scheme + leading www for compact bullets."""
    u = url.split('://', 1)[-1]
    if u.startswith('www.'):
        u = u[4:]
    if len(u) > 56:
        u = u[:53] + '\u2026'
    return u


def _diagnostics_elements(trace: Optional[ChainTrace]) -> List[str]:
    """Build the small-text footer strings for a ChainTrace, or [] to skip.

    Honors `diagnostic_output` in config.yaml.
    """
    if trace is None:
        return []
    # Lazy import to avoid circular module-load at package import time
    from ..utils.config_loader import get_config
    cfg = get_config()
    if not cfg.get('diagnostic_output', False):
        return []

    lines: List[str] = []
    summary = trace.short_summary()
    if summary:
        # Prefix with a small emoji to match visual weight of the paper blocks
        lines.append(f":stopwatch: {summary}")
    # Second line: LLM-path details (model, GPU, token counts, VRAM stats) only
    # when the LLM actually fired.
    llm_line = trace.llm_line()
    if llm_line:
        lines.append(f":robot_face: {llm_line}")
    # Third: any hard errors collected during extraction — never make a
    # broken run silent.
    for err in trace.error_lines():
        lines.append(f":warning: {err}")
    # Finally: upgrade nudges
    for u in trace.upgrades_available:
        lines.append(
            f":arrow_up: `{u.package}` {u.installed_version} → {u.latest_version} "
            f"({u.source})"
        )
    return lines


def format_as_blocks_compact(metadata: PaperMetadata) -> List[Dict[str, Any]]:
    """
    Format as a more compact Block Kit message.
    
    Args:
        metadata: Paper metadata
        
    Returns:
        List of Slack Block Kit blocks
    """
    blocks = []
    
    # Title as header
    if metadata.title:
        title_text = truncate_text(metadata.title, 100)
        blocks.append(create_header(f"📄 {title_text}"))
    
    # Combined info section
    info_parts = []
    
    if metadata.authors:
        authors = format_authors_short(metadata.authors, max_display=3)
        info_parts.append(f"*Authors:* {authors}")
    
    if metadata.doi:
        info_parts.append(f"*DOI:* <https://doi.org/{metadata.doi}|{metadata.doi}>")
    elif metadata.url:
        info_parts.append(f"*Link:* <{metadata.url}|View Paper>")
    
    if info_parts:
        blocks.append(create_section("\n".join(info_parts)))
    
    # Abstract (shorter)
    if metadata.abstract:
        abstract = truncate_text(metadata.abstract, max_length=300)
        blocks.append(create_section(f"_{abstract}_"))
    
    return blocks


# =============================================================================
# Block Creation Helpers
# =============================================================================

def create_header(text: str) -> Dict[str, Any]:
    """
    Create a header block.
    
    Args:
        text: Header text (plain text, no markdown)
        
    Returns:
        Header block dict
    """
    return {
        "type": "header",
        "text": {
            "type": "plain_text",
            "text": text[:150],  # Slack limit
            "emoji": True
        }
    }


def create_section(text: str) -> Dict[str, Any]:
    """
    Create a section block with markdown.
    
    Args:
        text: Section text (supports Slack mrkdwn)
        
    Returns:
        Section block dict
    """
    return {
        "type": "section",
        "text": {
            "type": "mrkdwn",
            "text": text[:3000]  # Slack limit
        }
    }


def create_divider() -> Dict[str, Any]:
    """
    Create a divider block.
    
    Returns:
        Divider block dict
    """
    return {"type": "divider"}


def create_context(elements: List[str]) -> Dict[str, Any]:
    """
    Create a context block (small, muted text).
    
    Args:
        elements: List of text elements
        
    Returns:
        Context block dict
    """
    return {
        "type": "context",
        "elements": [
            {"type": "mrkdwn", "text": el[:500]}
            for el in elements[:10]
        ]
    }


# =============================================================================
# Helper Functions
# =============================================================================

def build_links_section(metadata: PaperMetadata) -> str:
    """
    Build the links section text.
    
    Args:
        metadata: Paper metadata
        
    Returns:
        Formatted links text
    """
    links = []
    
    if metadata.doi:
        links.append(f"• *DOI:* <https://doi.org/{metadata.doi}|{metadata.doi}>")
    
    if metadata.arxiv_id:
        links.append(f"• *arXiv:* <https://arxiv.org/abs/{metadata.arxiv_id}|{metadata.arxiv_id}>")
    
    if metadata.url and not metadata.arxiv_id:
        # Don't duplicate if we already have arxiv link
        links.append(f"• *Paper:* <{metadata.url}|View on {metadata.publisher}>")
    
    if links:
        return "🔗 *Links*\n" + "\n".join(links)
    
    return ""


def truncate_text(text: str, max_length: int = 500) -> str:
    """
    Truncate text to max length with ellipsis.
    
    Tries to break at word boundary.
    
    Args:
        text: Text to truncate
        max_length: Maximum length
        
    Returns:
        Truncated text
    """
    if len(text) <= max_length:
        return text
    
    # Try to break at word boundary
    truncated = text[:max_length]
    last_space = truncated.rfind(' ')
    
    if last_space > max_length * 0.8:  # Only if space is reasonably close to end
        truncated = truncated[:last_space]
    
    return truncated.rstrip('.,;:') + "..."


def get_fallback_text(metadata: PaperMetadata) -> str:
    """
    Get fallback plain text for notifications.
    
    Slack uses this for notifications and accessibility.
    
    Args:
        metadata: Paper metadata
        
    Returns:
        Plain text summary
    """
    parts = ["📄 Paper:"]
    
    if metadata.title:
        parts.append(metadata.title)
    
    if metadata.authors:
        parts.append(f"by {', '.join(metadata.authors[:2])}")
        if len(metadata.authors) > 2:
            parts.append("et al.")
    
    return " ".join(parts)
