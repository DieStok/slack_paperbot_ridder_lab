"""Extract URLs from Slack messages and route them through the DOI-first chain."""

from __future__ import annotations

import re
from typing import List, Optional, Tuple
from urllib.parse import urlparse

from .diagnostics import ChainTrace
from .extractors import is_supported_url, resolve
from .models.paper_metadata import PaperMetadata
from .utils.config_loader import get_blog_platforms, get_code_platforms
from .utils.http_client import get_final_url
from .utils.logger import get_logger


# =============================================================================
# URL extraction (unchanged from pre-refactor — Slack formats are stable)
# =============================================================================

def extract_urls_from_text(text: str) -> List[str]:
    """Extract all URLs from a Slack message.

    Slack-formatted:  <https://example.com|example.com>
    Plain pastes:     https://example.com
    """
    urls: List[str] = []

    slack_pattern = r'<(https?://[^|>]+)(?:\|[^>]*)?>'
    for match in re.finditer(slack_pattern, text):
        urls.append(match.group(1))

    plain_pattern = r'(?<![<|])(https?://[^\s<>]+)'
    for match in re.finditer(plain_pattern, text):
        url = match.group(1)
        url = re.sub(r'[.,;:!?\'"]+$', '', url)
        if url not in urls:
            urls.append(url)

    return urls


def get_domain(url: str) -> str:
    parsed = urlparse(url)
    domain = parsed.netloc.lower()
    if domain.startswith('www.'):
        domain = domain[4:]
    return domain


def is_code_platform(url: str) -> bool:
    domain = get_domain(url)
    return any(plat in domain for plat in get_code_platforms())


def is_blog_platform(url: str) -> bool:
    domain = get_domain(url)
    return any(blog in domain for blog in get_blog_platforms())


def get_all_paper_urls(
    text: str,
    follow_redirects: bool = True,
) -> List[str]:
    """Return every supported paper URL in `text`, preserving source order.

    Order matters: multi-paper posts (e.g. a "15 Papers That Changed AI" list)
    render replies in the same order the URLs appeared in the source message.
    See the order-preservation invariant in
    `docs/plans/2026-04-22-feat-code-data-link-enrichment-plan.md`.

    De-duplicated by final URL (after redirect resolution) while keeping the
    first occurrence's index.
    """
    logger = get_logger()
    out: List[str] = []
    seen: set[str] = set()

    for url in extract_urls_from_text(text):
        if is_code_platform(url):
            logger.debug(f"Skipping code platform URL: {url}")
            continue
        if is_blog_platform(url):
            logger.debug(f"Skipping blog platform URL: {url}")
            continue
        final_url = get_final_url(url) if follow_redirects else url
        if not is_supported_url(final_url):
            continue
        if final_url in seen:
            continue
        seen.add(final_url)
        out.append(final_url)
    return out


def get_first_paper_url(
    text: str,
    follow_redirects: bool = True,
) -> Optional[str]:
    """Return the first URL in `text` that looks like a paper link.

    Thin wrapper over `get_all_paper_urls`, kept for backwards compatibility
    with `notebooks/dry_run.ipynb` and any external callers pre-dating
    multi-paper support.
    """
    urls = get_all_paper_urls(text, follow_redirects=follow_redirects)
    return urls[0] if urls else None


def process_message(
    text: str,
) -> List[Tuple[Optional[PaperMetadata], ChainTrace]]:
    """Main entry from bot.run_bot — text → list of (metadata, trace) per URL.

    Order-preserving: the i-th tuple corresponds to the i-th paper URL in the
    source text (after code/blog filtering + de-dup by final URL). Every URL
    gets its own trace; failed resolutions keep their trace so diagnostics
    still flow.

    Returns an empty list when the message contains no supported paper URL
    (pure text, only blog/code links, etc.).
    """
    logger = get_logger()
    paper_urls = get_all_paper_urls(text)
    if not paper_urls:
        return []
    logger.info(f"Found {len(paper_urls)} paper URL(s): {', '.join(paper_urls[:3])}"
                + (f" …and {len(paper_urls) - 3} more" if len(paper_urls) > 3 else ""))

    out: List[Tuple[Optional[PaperMetadata], ChainTrace]] = []
    for url in paper_urls:
        trace = ChainTrace(url=url)
        meta = resolve(url, trace=trace)
        out.append((meta, trace))
    return out


def process_message_with_trace(text: str) -> Tuple[Optional[PaperMetadata], ChainTrace]:
    """Legacy single-paper convenience.

    Kept so existing callers (and the synthetic-preview HTML generator) don't
    break. For multi-paper handling, call `process_message` directly.
    """
    results = process_message(text)
    if not results:
        return None, ChainTrace(url="")
    return results[0]
