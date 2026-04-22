"""Europe PMC full-text source.

Flow: DOI → PMCID (via Europe PMC search) → `/article/<PMCID>/fullTextXML`
→ strip JATS wrappers → scan for classified URLs.

Covers the biomedical open-access subset; Cell/Nature/Science closed access
typically won't be found here — that's what the ar5iv + crawl4ai tiers are for.
"""

from __future__ import annotations

from typing import List, Optional, Tuple
import xml.etree.ElementTree as ET

from ...diagnostics import ChainTrace
from ...models.paper_metadata import PaperMetadata
from ...utils.logger import get_logger
from ..patterns import ClassifiedLink, classify, extract_from_text
from ._base import LinkSource


class EuropePmcFulltextSource(LinkSource):
    name = 'europepmc'

    def __init__(
        self,
        *,
        base_url: str = 'https://www.ebi.ac.uk/europepmc/webservices/rest',
        timeout_s: int = 15,
    ):
        self._base = base_url.rstrip('/')
        self._timeout = timeout_s
        self._log = get_logger()

    def find(
        self,
        meta: PaperMetadata,
        trace: ChainTrace,
    ) -> Tuple[Optional[str], List[Tuple[ClassifiedLink, str]]]:
        if not meta.doi:
            return None, []

        pmcid = self._doi_to_pmcid(meta.doi)
        if not pmcid:
            return None, []

        xml_text = self._fetch_fulltext_xml(pmcid)
        if not xml_text:
            return None, []

        # Strip XML tags to get a "mostly text" body we can scan for URLs.
        # The JATS markup is loosely structured; we include the raw text
        # after tag stripping so neighbouring prose is preserved as context
        # for the heuristic labeler.
        body_text = _xml_to_text(xml_text)
        if not body_text:
            return None, []

        links = extract_from_text(body_text)
        # Europe PMC frequently wraps URLs in <ext-link>; try a direct pass too.
        try:
            root = ET.fromstring(xml_text)
            for node in root.iter():
                # strip namespace: `{ns}tag` → `tag`
                tag = node.tag.rpartition('}')[-1]
                if tag == 'ext-link':
                    href = (node.attrib.get('{http://www.w3.org/1999/xlink}href')
                            or node.attrib.get('href'))
                    if not href:
                        continue
                    cl = classify(href)
                    if cl and all(cl.url != existing.url for existing in links):
                        links.append(cl)
        except ET.ParseError:
            pass

        if not links:
            return None, []

        # Pair each link with the body text so the heuristic labeler can scan
        # sentence windows around the URL occurrences.
        return self.name, [(l, body_text) for l in links]

    # -------------------------- helpers ---------------------------------

    def _doi_to_pmcid(self, doi: str) -> Optional[str]:
        import urllib.parse
        import requests

        url = f'{self._base}/search'
        params = {
            'query': f'DOI:{doi}',
            'resultType': 'lite',
            'format': 'json',
            'pageSize': 1,
        }
        try:
            r = requests.get(url, params=params, timeout=self._timeout,
                             headers={'Accept': 'application/json'})
        except requests.RequestException as e:
            self._log.info(f'[europepmc] search failed: {e}')
            return None
        if not r.ok:
            return None
        try:
            j = r.json()
        except ValueError:
            return None
        results = (j.get('resultList') or {}).get('result') or []
        if not results:
            return None
        pmcid = results[0].get('pmcid')
        return pmcid

    def _fetch_fulltext_xml(self, pmcid: str) -> Optional[str]:
        import requests

        url = f'{self._base}/article/{pmcid}/fullTextXML'
        try:
            r = requests.get(url, timeout=self._timeout, headers={'Accept': 'application/xml'})
        except requests.RequestException as e:
            self._log.info(f'[europepmc] fulltext failed: {e}')
            return None
        if r.status_code != 200:
            self._log.info(f'[europepmc] {url} -> {r.status_code}')
            return None
        return r.text


def _xml_to_text(xml_text: str) -> str:
    """Cheap, tolerant XML → text: parse and concatenate .itertext().
    Falls back to a regex strip if parsing fails."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        import re
        return re.sub(r'<[^>]+>', ' ', xml_text)
    return ' '.join(t.strip() for t in root.itertext() if t and t.strip())
