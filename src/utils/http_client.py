"""HTTP client utilities for fetching web pages."""

import time
import requests
from typing import Optional

from .config_loader import get_http_timeout, get_http_max_retries, get_http_retry_delay
from .logger import get_logger


# User agent to avoid being blocked
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


def get_session() -> requests.Session:
    """
    Create a configured requests session.
    
    Returns:
        Session with appropriate headers set
    """
    session = requests.Session()
    session.headers.update({
        'User-Agent': USER_AGENT,
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.5',
    })
    return session


def fetch_url(
    url: str,
    timeout: Optional[int] = None,
    max_retries: Optional[int] = None
) -> Optional[str]:
    """
    Fetch HTML content from URL with retry logic.
    
    Args:
        url: URL to fetch
        timeout: Request timeout in seconds (uses config default if None)
        max_retries: Maximum retry attempts (uses config default if None)
        
    Returns:
        HTML content as string, or None if failed
    """
    logger = get_logger()
    
    if timeout is None:
        timeout = get_http_timeout()
    if max_retries is None:
        max_retries = get_http_max_retries()
    
    retry_delay = get_http_retry_delay()
    session = get_session()
    
    for attempt in range(max_retries):
        try:
            response = session.get(url, timeout=timeout)
            response.raise_for_status()
            return response.text
            
        except requests.exceptions.Timeout:
            logger.warning(f"Timeout fetching {url} (attempt {attempt + 1}/{max_retries})")
            
        except requests.exceptions.HTTPError as e:
            logger.warning(f"HTTP error fetching {url}: {e}")
            # Don't retry on 4xx errors (client errors)
            if response.status_code < 500:
                return None
                
        except requests.exceptions.RequestException as e:
            logger.warning(f"Error fetching {url}: {e}")
        
        # Wait before retrying (exponential backoff)
        if attempt < max_retries - 1:
            sleep_time = retry_delay * (2 ** attempt)
            logger.debug(f"Retrying in {sleep_time} seconds...")
            time.sleep(sleep_time)
    
    logger.error(f"Failed to fetch {url} after {max_retries} attempts")
    return None


def get_final_url(url: str, timeout: Optional[int] = None) -> str:
    """
    Follow redirects and get final URL.
    
    Useful for handling shortened URLs (bit.ly, etc.)
    
    Args:
        url: Original URL
        timeout: Request timeout
        
    Returns:
        Final URL after following redirects (or original if request fails)
    """
    if timeout is None:
        timeout = get_http_timeout()
    
    try:
        session = get_session()
        response = session.head(url, timeout=timeout, allow_redirects=True)
        return response.url
    except requests.exceptions.RequestException:
        # Return original URL if we can't follow redirects
        return url
