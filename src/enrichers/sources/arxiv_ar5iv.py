"""arXiv ar5iv source.

ar5iv.labs.arxiv.org renders arXiv papers as full HTML (abstract, body, and
references), making URL extraction straightforward. Only applies to
PaperMetadata with `arxiv_id` set (typically from ArxivLocator).
"""

from __future__ import annotations

from typing import List, Optional, Tuple

from bs4 import BeautifulSoup

from ...diagnostics import ChainTrace
from ...models.paper_metadata import PaperMetadata
from ...utils.logger import get_logger
from ..patterns import ClassifiedLink, classify, extract_from_text
from ._base import LinkSource


class ArxivAr5ivSource(LinkSource):
    name = 'arxiv_ar5iv'

    def __init__(
        self,
        *,
        base_url: str = 'https://ar5iv.labs.arxiv.org',
        timeout_s: int = 20,
    ):
        self._base = base_url.rstrip('/')
        self._timeout = timeout_s
        self._log = get_logger()

    def find(
        self,
        meta: PaperMetadata,
        trace: ChainTrace,
    ) -> Tuple[Optional[str], List[Tuple[ClassifiedLink, str]]]:
        if not meta.arxiv_id:
            return None, []
        html = self._fetch_html(meta.arxiv_id)
        if not html:
            return None, []

        # Use BeautifulSoup to (a) grab every <a href="…"> for precise URL
        # extraction and (b) produce a plain-text body the labeler can scan.
        soup = BeautifulSoup(html, 'lxml')
        body_text = ' '.join(soup.get_text(' ').split())

        links: List[ClassifiedLink] = []
        seen: set[str] = set()
        for a in soup.find_all('a', href=True):
            href = a['href']
            cl = classify(href)
            if cl and cl.url not in seen:
                seen.add(cl.url)
                links.append(cl)

        # Also sweep the body text for URLs that weren't in anchor tags
        # (e.g., when the paper just writes a URL in prose).
        for cl in extract_from_text(body_text):
            if cl.url not in seen:
                seen.add(cl.url)
                links.append(cl)

        if not links:
            return None, []
        return self.name, [(l, body_text) for l in links]

    def _fetch_html(self, arxiv_id: str) -> Optional[str]:
        import requests

        url = f'{self._base}/html/{arxiv_id}'
        try:
            r = requests.get(
                url, timeout=self._timeout,
                headers={
                    'User-Agent': 'slack-paper-bot/1.1 (+ar5iv-scanner)',
                    'Accept': 'text/html',
                },
            )
        except requests.RequestException as e:
            self._log.info(f'[ar5iv] fetch failed: {e}')
            return None
        if r.status_code != 200:
            self._log.info(f'[ar5iv] {url} -> {r.status_code}')
            return None
        return r.text
