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
    blocks = []

    # Header
    blocks.append(create_header("📄 Research Paper"))

    # Divider
    blocks.append(create_divider())

    # Title (large, bold)
    if metadata.title:
        blocks.append(create_section(f"*{metadata.title}*"))

    # Authors
    if metadata.authors:
        authors_text = format_authors_short(metadata.authors, max_display=4)
        year = extract_year(metadata)
        if year:
            authors_text = f"{authors_text} ({year})"
        blocks.append(create_section(f"👥 {authors_text}"))

    # Abstract — never truncate, keep as one section. Slack may collapse
    # long abstracts behind "Show more"; splitting across blocks produced
    # worse visual clutter in multi-paper threads so we accept the collapse.
    if metadata.abstract:
        blocks.append(create_section(f"📝 _{metadata.abstract}_"))

    # Links section
    links = build_links_section(metadata)
    if links:
        blocks.append(create_section(links))

    # Divider before citation
    blocks.append(create_divider())

    # Code & Data section (only when the enricher found links).
    code_data_blocks = _format_code_data_section(metadata)
    if code_data_blocks:
        blocks.append(create_divider())
        blocks.extend(code_data_blocks)

    # APA Citation
    citation = format_apa_citation(metadata)
    if citation:
        blocks.append(create_section("*📚 Citation (APA 7th)*"))
        blocks.append(create_section(f"```{citation}```"))

    # Diagnostics footer (opt-in via config.diagnostic_output)
    diag_elems = _diagnostics_elements(trace)
    if diag_elems:
        blocks.append(create_context(diag_elems))

    return blocks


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
        # Don't duplicate if we already have arxiv link. When `publisher` is
        # empty fall back to the URL's registrable domain so we never render
        # a dangling `View on ` (with trailing space). If neither a publisher
        # nor a parseable domain is available, drop the bullet entirely.
        if metadata.publisher:
            label = f"View on {metadata.publisher}"
        else:
            domain = _domain_of(metadata.url)
            label = f"View on {domain}" if domain else ""
        if label:
            links.append(f"• *Paper:* <{metadata.url}|{label}>")
    
    if links:
        return "🔗 *Links*\n" + "\n".join(links)
    
    return ""


def _domain_of(url: str) -> str:
    """Return the URL's host stripped of a leading 'www.'.

    Used as a fallback label for the 'View on <publisher>' bullet when
    PaperMetadata has no `publisher` set. Returns '' on unparseable input —
    caller should then omit the bullet.
    """
    if not url:
        return ""
    from urllib.parse import urlparse
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:                           # noqa: BLE001
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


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
