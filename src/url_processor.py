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


def get_first_paper_url(
    text: str,
    follow_redirects: bool = True,
) -> Optional[str]:
    """Return the first URL in `text` that looks like a paper link.

    Skips code platforms / blogs, optionally follows redirects, then checks
    `extractors.is_supported_url` for locator-chain coverage.
    """
    logger = get_logger()
    urls = extract_urls_from_text(text)

    for url in urls:
        if is_code_platform(url):
            logger.debug(f"Skipping code platform URL: {url}")
            continue
        if is_blog_platform(url):
            logger.debug(f"Skipping blog platform URL: {url}")
            continue
        final_url = get_final_url(url) if follow_redirects else url
        if is_supported_url(final_url):
            return final_url
    return None


def process_message(
    text: str,
    *,
    trace: Optional[ChainTrace] = None,
) -> Optional[PaperMetadata]:
    """Main entry from bot.run_bot — text → PaperMetadata or None.

    The optional `trace` is mutated in place with per-step timings so callers
    (live posts with `diagnostic_output: true`, dry-run reports) can surface
    the chain trace without re-running.
    """
    logger = get_logger()
    paper_url = get_first_paper_url(text)
    if not paper_url:
        return None
    logger.info(f"Found paper URL: {paper_url}")

    # If the caller didn't hand us a trace, still create one internally for logs.
    own_trace = trace is None
    t = trace if trace is not None else ChainTrace(url=paper_url)
    # If the caller gave us a trace whose url differs (url_processor resolved the
    # redirect), update it to match the final URL we actually extracted against.
    if not own_trace and t.url != paper_url:
        t.url = paper_url

    return resolve(paper_url, trace=t)


def process_message_with_trace(text: str) -> Tuple[Optional[PaperMetadata], ChainTrace]:
    """Convenience: return `(metadata, trace)` in one call.

    Useful for `bot.run_bot(mode='dryrun')` where the trace must be surfaced
    alongside the metadata.
    """
    paper_url = get_first_paper_url(text) or ""
    trace = ChainTrace(url=paper_url)
    if not paper_url:
        return None, trace
    meta = resolve(paper_url, trace=trace)
    return meta, trace
