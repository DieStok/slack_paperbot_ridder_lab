"""Extract paper metadata from Nature journals."""

import re
from typing import Optional, List
from bs4 import BeautifulSoup

from .base_extractor import BaseExtractor
from ..models.paper_metadata import PaperMetadata
from ..utils.logger import get_logger


# Nature sub-journals that may have different HTML structures
NATURE_SUBJOURNALS = [
    'nature.com/nbt',        # Nature Biotechnology
    'nature.com/ng',         # Nature Genetics
    'nature.com/nm',         # Nature Medicine
    'nature.com/nmeth',      # Nature Methods
    'nature.com/neuro',      # Nature Neuroscience
    'nature.com/nchembio',   # Nature Chemical Biology
    'nature.com/ncb',        # Nature Cell Biology
    'nature.com/ni',         # Nature Immunology
    'nature.com/nsmb',       # Nature Structural & Molecular Biology
    'nature.com/ncomms',     # Nature Communications
    'nature.com/srep',       # Scientific Reports
]


class NatureExtractor(BaseExtractor):
    """
    Extractor for nature.com papers.

    Nature HTML structure (as of 2025):
    - Title: <meta name="citation_title">
    - Authors: <meta name="dc.creator"> (multiple, "Last, First" format)
    - Abstract: <meta name="description">
    - DOI: <meta name="citation_doi">
    - Date: <meta name="citation_online_date"> or <meta name="citation_publication_date">

    Fallbacks (HTML body):
    - Title: <h1 class="c-article-title">
    - Authors: <ul class="c-article-author-list">
    - Abstract: <section aria-labelledby="Abs1"> or <div id="Abs1-content">

    Meta tag fallbacks:
    - Title: <meta property="og:title"> (has " - Nature" suffix)
    - Abstract: <meta property="og:description">
    - DOI: <meta name="DOI">

    Note: This extractor is tested primarily on Nature proper (nature.com/articles/).
    Sub-journals may have slightly different HTML structures.
    """

    publisher_name = "nature"

    def _extract_from_soup(
        self,
        soup: BeautifulSoup,
        url: str
    ) -> Optional[PaperMetadata]:
        """Extract all metadata from Nature page."""
        logger = get_logger()

        # Check for sub-journal and warn
        self._check_subjournal(url, logger)

        metadata = PaperMetadata(
            url=url,
            publisher=self.publisher_name
        )

        # Extract each field
        metadata.title = self._extract_title(soup)
        metadata.authors = self._extract_authors(soup)
        metadata.abstract = self._extract_abstract(soup)
        metadata.doi = self._extract_doi(soup)
        metadata.publication_date = self._extract_date(soup)

        return metadata

    def _check_subjournal(self, url: str, logger) -> None:
        """
        Check if URL is from a Nature sub-journal and log a warning.

        Sub-journals may have different HTML structures than Nature proper.
        """
        url_lower = url.lower()
        for subjournal in NATURE_SUBJOURNALS:
            if subjournal in url_lower:
                logger.warning(
                    f"Nature sub-journal detected ({subjournal}). "
                    f"HTML structure may differ from Nature proper. "
                    f"Extraction will be attempted but results should be verified."
                )
                return

        # Also check for any nature.com URL that's not /articles/
        if 'nature.com' in url_lower and '/articles/' not in url_lower:
            logger.warning(
                f"Non-standard Nature URL detected: {url}. "
                f"This may be a sub-journal or different content type. "
                f"Extraction will be attempted but results should be verified."
            )

    def _extract_title(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract paper title."""
        # Try citation_title meta tag first (most reliable)
        title = self._extract_meta_content(soup, name='citation_title')
        if title:
            return title

        # Try og:title (has " - Nature" suffix)
        title = self._extract_meta_content(soup, property='og:title')
        if title:
            # Remove " - Nature" or " - Nature <Subjournal>" suffix
            title = re.sub(r'\s*-\s*Nature.*$', '', title)
            return title

        # HTML body fallback: <h1 class="c-article-title">
        h1 = soup.find('h1', class_='c-article-title')
        if h1:
            return self._clean_text(h1.get_text())

        # Alternative HTML: just h1 with itemprop="headline"
        h1 = soup.find('h1', attrs={'itemprop': 'headline'})
        if h1:
            return self._clean_text(h1.get_text())

        # Last resort: first h1 in article header
        header = soup.find('header', class_='c-article-header')
        if header:
            h1 = header.find('h1')
            if h1:
                return self._clean_text(h1.get_text())

        return None

    def _extract_authors(self, soup: BeautifulSoup) -> List[str]:
        """
        Extract author list.

        Nature uses dc.creator meta tags with "Last, First" format.
        We convert to "First Last" format for consistency with other extractors.

        Note: The citation formatter (format_single_author) handles both formats,
        so either format will work for citation generation.
        """
        authors = []

        # Try dc.creator meta tags (Nature's standard)
        meta_authors = soup.find_all('meta', attrs={'name': 'dc.creator'})
        if meta_authors:
            for meta in meta_authors:
                content = meta.get('content', '')
                if content:
                    cleaned = self._clean_text(content)
                    if cleaned:
                        # Convert "Last, First" to "First Last"
                        converted = self._convert_author_format(cleaned)
                        authors.append(converted)
            return authors

        # Fallback: Try citation_author if available
        meta_authors = soup.find_all('meta', attrs={'name': 'citation_author'})
        if meta_authors:
            for meta in meta_authors:
                content = meta.get('content', '')
                if content:
                    cleaned = self._clean_text(content)
                    if cleaned:
                        authors.append(cleaned)
            return authors

        # HTML body fallback: <ul class="c-article-author-list">
        author_list = soup.find('ul', class_='c-article-author-list')
        if author_list:
            for li in author_list.find_all('li', class_='c-article-author-list__item'):
                # Try data-test attribute first
                name_elem = li.find('a', {'data-test': 'author-name'})
                if name_elem:
                    name = self._clean_text(name_elem.get_text())
                    if name:
                        authors.append(name)
                    continue

                # Try any anchor in the list item
                name_elem = li.find('a')
                if name_elem:
                    name = self._clean_text(name_elem.get_text())
                    if name and not name.startswith('http'):
                        authors.append(name)
            if authors:
                return authors

        # Alternative HTML: authors with itemprop="author"
        author_spans = soup.find_all('span', attrs={'itemprop': 'author'})
        if author_spans:
            for span in author_spans:
                name_elem = span.find('span', attrs={'itemprop': 'name'})
                if name_elem:
                    name = self._clean_text(name_elem.get_text())
                    if name:
                        authors.append(name)
            if authors:
                return authors

        return authors

    def _convert_author_format(self, name: str) -> str:
        """
        Convert "Last, First Middle" to "First Middle Last" format.

        Examples:
            "Avsec, Žiga" -> "Žiga Avsec"
            "Taylor, Kyle R." -> "Kyle R. Taylor"
            "De, Soham" -> "Soham De"

        If no comma present, returns as-is.
        """
        if ',' not in name:
            return name

        parts = name.split(',', 1)
        if len(parts) == 2:
            last = parts[0].strip()
            first = parts[1].strip()
            return f"{first} {last}"

        return name

    def _extract_abstract(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract paper abstract."""
        # Try description meta tag (contains full abstract on Nature)
        abstract = self._extract_meta_content(soup, name='description')
        if abstract:
            return abstract

        # Try og:description
        abstract = self._extract_meta_content(soup, property='og:description')
        if abstract:
            return abstract

        # HTML body fallback: <section aria-labelledby="Abs1">
        abstract_section = soup.find('section', {'aria-labelledby': 'Abs1'})
        if abstract_section:
            content = abstract_section.find('div', class_='c-article-section__content')
            if content:
                return self._clean_text(content.get_text())

        # Alternative: <div id="Abs1-content">
        abs_content = soup.find('div', id='Abs1-content')
        if abs_content:
            return self._clean_text(abs_content.get_text())

        # Try any div with abstract in class name
        abstract_div = soup.find('div', class_=lambda x: x and 'abstract' in x.lower() if x else False)
        if abstract_div:
            # Get the content div inside if present
            content = abstract_div.find('div', class_='c-article-section__content')
            if content:
                return self._clean_text(content.get_text())
            return self._clean_text(abstract_div.get_text())

        # Try section with id containing 'abstract'
        abstract_section = soup.find('section', id=lambda x: x and 'abstract' in x.lower() if x else False)
        if abstract_section:
            return self._clean_text(abstract_section.get_text())

        return None

    def _extract_doi(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract DOI."""
        # Try citation_doi meta tag
        doi = self._extract_meta_content(soup, name='citation_doi')
        if doi:
            return doi

        # Try DOI meta tag
        doi = self._extract_meta_content(soup, name='DOI')
        if doi:
            return doi

        # Try prism.doi (has "doi:" prefix)
        doi = self._extract_meta_content(soup, name='prism.doi')
        if doi:
            # Remove "doi:" prefix if present
            doi = re.sub(r'^doi:', '', doi)
            return doi

        # Try dc.identifier
        doi = self._extract_meta_content(soup, name='dc.identifier')
        if doi:
            doi = re.sub(r'^doi:', '', doi)
            return doi

        # HTML body fallback: look for DOI in article info
        doi_elem = soup.find('a', {'data-track-action': 'view doi'})
        if doi_elem:
            href = doi_elem.get('href', '')
            match = re.search(r'doi\.org/(.+)$', href)
            if match:
                return match.group(1)

        # Try abbr with title="Digital Object Identifier"
        doi_abbr = soup.find('abbr', title='Digital Object Identifier')
        if doi_abbr:
            parent = doi_abbr.parent
            if parent:
                text = parent.get_text()
                match = re.search(r'10\.\d{4,}/[^\s]+', text)
                if match:
                    return match.group(0)

        return None

    def _extract_date(self, soup: BeautifulSoup) -> Optional[str]:
        """
        Extract publication date.

        Prefers citation_online_date (full date) over citation_publication_date (partial).
        """
        # Try citation_online_date first (has full date like "2026/01/28")
        date = self._extract_meta_content(soup, name='citation_online_date')
        if date:
            return date

        # Try citation_publication_date (may be partial like "2026/01")
        date = self._extract_meta_content(soup, name='citation_publication_date')
        if date:
            return date

        # Try prism.publicationDate
        date = self._extract_meta_content(soup, name='prism.publicationDate')
        if date:
            return date

        # HTML body fallback: time element with datetime attribute
        time_elem = soup.find('time', attrs={'datetime': True})
        if time_elem:
            return time_elem.get('datetime')

        # Try article info section
        pub_date = soup.find('span', {'data-test': 'article-publication-date'})
        if pub_date:
            return self._clean_text(pub_date.get_text())

        return None
