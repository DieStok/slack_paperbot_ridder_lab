"""Small HTTP helper shared by resolvers — polite headers, JSON accept, retries.

Keeps resolver bodies focused on the per-API shape. We intentionally don't
reuse `utils/http_client.fetch_url` here because that targets HTML fetching
(browser UA, HTML Accept header) and doesn't play nicely with JSON APIs.
"""

from __future__ import annotations

import time
from typing import Any, Dict, Optional

import requests

from ...utils.logger import get_logger


_RETRY_STATUSES = {429, 500, 502, 503, 504}


def polite_user_agent(app: str, version: str, mailto: str) -> str:
    """CrossRef's recommended polite-pool format."""
    return f"{app}/{version} (mailto:{mailto})"


def request_json(
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout_s: int = 15,
    max_retries: int = 3,
    retry_base_delay_s: float = 1.0,
) -> Optional[Dict[str, Any]]:
    """GET a JSON endpoint, honoring 429/5xx with exponential backoff.

    Returns the parsed JSON body or None on terminal failure.
    """
    log = get_logger()
    hdrs = dict(headers or {})
    hdrs.setdefault('Accept', 'application/json')

    attempt = 0
    while True:
        try:
            resp = requests.get(url, params=params, headers=hdrs, timeout=timeout_s)
        except requests.RequestException as e:
            log.warning(f"[resolver-http] {url} attempt {attempt+1} error: {e}")
            resp = None

        if resp is not None and resp.status_code == 200:
            try:
                return resp.json()
            except ValueError:
                log.warning(f"[resolver-http] {url} returned 200 with non-JSON body")
                return None

        # Retry decision
        retry_after_hdr = resp.headers.get('Retry-After') if resp is not None else None
        should_retry = resp is None or resp.status_code in _RETRY_STATUSES
        if not should_retry or attempt >= max_retries:
            if resp is not None:
                log.info(f"[resolver-http] {url} -> HTTP {resp.status_code}, giving up")
            return None

        sleep_s = retry_base_delay_s * (2 ** attempt)
        if retry_after_hdr:
            try:
                sleep_s = max(sleep_s, float(retry_after_hdr))
            except ValueError:
                pass
        log.debug(f"[resolver-http] retry {attempt+1} in {sleep_s:.1f}s for {url}")
        time.sleep(sleep_s)
        attempt += 1


def request_text(
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout_s: int = 15,
    max_retries: int = 2,
) -> Optional[str]:
    """GET an endpoint and return the body as text (for XML efetch etc.)."""
    log = get_logger()
    hdrs = dict(headers or {})
    attempt = 0
    while True:
        try:
            resp = requests.get(url, params=params, headers=hdrs, timeout=timeout_s)
        except requests.RequestException as e:
            log.warning(f"[resolver-http] {url} attempt {attempt+1} error: {e}")
            resp = None

        if resp is not None and resp.status_code == 200:
            return resp.text

        should_retry = resp is None or resp.status_code in _RETRY_STATUSES
        if not should_retry or attempt >= max_retries:
            if resp is not None:
                log.info(f"[resolver-http] {url} -> HTTP {resp.status_code}")
            return None
        time.sleep(1.0 * (2 ** attempt))
        attempt += 1
