"""Extract and process URLs from Slack messages."""

import re
from typing import Optional, List
from urllib.parse import urlparse

from .extractors import extract_paper_metadata, is_supported_url
from .models.paper_metadata import PaperMetadata
from .utils.config_loader import get_code_platforms, get_blog_platforms
from .utils.http_client import get_final_url
from .utils.logger import get_logger


def extract_urls_from_text(text: str) -> List[str]:
    """
    Extract all URLs from message text.
    
    Slack formats URLs as: <https://example.com|example.com>
    But users might also paste plain URLs.
    
    Args:
        text: Slack message text
        
    Returns:
        List of URLs found
    """
    urls = []
    
    # Pattern 1: Slack-formatted URLs <url|display>
    slack_pattern = r'<(https?://[^|>]+)(?:\|[^>]*)?>'
    for match in re.finditer(slack_pattern, text):
        urls.append(match.group(1))
    
    # Pattern 2: Plain URLs (if not already found)
    plain_pattern = r'(?<![<|])(https?://[^\s<>]+)'
    for match in re.finditer(plain_pattern, text):
        url = match.group(1)
        # Remove trailing punctuation that's not part of URL
        url = re.sub(r'[.,;:!?\'"]+$', '', url)
        if url not in urls:
            urls.append(url)
    
    return urls


def get_domain(url: str) -> str:
    """
    Extract domain from URL.
    
    Args:
        url: Full URL
        
    Returns:
        Domain (e.g., 'arxiv.org')
    """
    parsed = urlparse(url)
    domain = parsed.netloc.lower()
    # Remove 'www.' prefix
    if domain.startswith('www.'):
        domain = domain[4:]
    return domain


def is_code_platform(url: str) -> bool:
    """
    Check if URL is from a code platform (GitHub, etc.)
    
    Args:
        url: URL to check
        
    Returns:
        True if from code platform
    """
    domain = get_domain(url)
    platforms = get_code_platforms()
    return any(plat in domain for plat in platforms)


def is_blog_platform(url: str) -> bool:
    """
    Check if URL is from a blog platform.
    
    Args:
        url: URL to check
        
    Returns:
        True if from blog platform
    """
    domain = get_domain(url)
    blogs = get_blog_platforms()
    return any(blog in domain for blog in blogs)


def get_first_paper_url(text: str, follow_redirects: bool = True) -> Optional[str]:
    """
    Get first paper URL from message, ignoring code/blog links.
    
    Args:
        text: Slack message text
        follow_redirects: Whether to follow URL redirects
        
    Returns:
        First valid paper URL or None
    """
    logger = get_logger()
    urls = extract_urls_from_text(text)
    
    for url in urls:
        # Skip code platforms
        if is_code_platform(url):
            logger.debug(f"Skipping code platform URL: {url}")
            continue
        
        # Skip blog platforms
        if is_blog_platform(url):
            logger.debug(f"Skipping blog platform URL: {url}")
            continue
        
        # Follow redirects if needed (for bit.ly etc.)
        if follow_redirects:
            final_url = get_final_url(url)
        else:
            final_url = url
        
        # Check if it's a supported paper URL
        if is_supported_url(final_url):
            return final_url
    
    return None


def process_message(text: str) -> Optional[PaperMetadata]:
    """
    Process a Slack message and extract paper metadata.
    
    This is the main entry point for message processing.
    
    Args:
        text: Slack message text
        
    Returns:
        PaperMetadata if a paper was found and extracted, None otherwise
    """
    logger = get_logger()
    
    # Find paper URL
    paper_url = get_first_paper_url(text)
    if not paper_url:
        return None
    
    logger.info(f"Found paper URL: {paper_url}")
    
    # Extract metadata
    metadata = extract_paper_metadata(paper_url)
    
    return metadata
