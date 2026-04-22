"""Extract paper metadata from BioRxiv and MedRxiv."""

import re
from typing import Optional, List
from bs4 import BeautifulSoup

from .base_extractor import BaseExtractor
from ..models.paper_metadata import PaperMetadata


class BiorxivExtractor(BaseExtractor):
    """
    Extractor for biorxiv.org and medrxiv.org papers.
    
    Both sites share the same HTML structure as they're run by the same organization.
    """
    
    publisher_name = "biorxiv"
    
    def _extract_from_soup(
        self, 
        soup: BeautifulSoup, 
        url: str
    ) -> Optional[PaperMetadata]:
        """Extract all metadata from BioRxiv/MedRxiv page."""
        # Determine actual publisher from URL
        if 'medrxiv.org' in url:
            publisher = 'medrxiv'
        else:
            publisher = 'biorxiv'
        
        metadata = PaperMetadata(
            url=url,
            publisher=publisher
        )
        
        # Extract each field
        metadata.title = self._extract_title(soup)
        metadata.authors = self._extract_authors(soup)
        metadata.abstract = self._extract_abstract(soup)
        metadata.doi = self._extract_doi(soup)
        metadata.publication_date = self._extract_date(soup)
        
        return metadata
    
    def _extract_title(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract paper title."""
        # Try meta tag first
        title = self._extract_meta_content(soup, name='citation_title')
        if title:
            return title
        
        # Try h1#page-title
        h1 = soup.find('h1', id='page-title')
        if h1:
            return self._clean_text(h1.get_text())
        
        # Try og:title
        title = self._extract_meta_content(soup, property='og:title')
        if title:
            return title
        
        return None
    
    def _extract_authors(self, soup: BeautifulSoup) -> List[str]:
        """Extract author list."""
        authors = []
        
        # Try meta tags
        meta_authors = soup.find_all('meta', attrs={'name': 'citation_author'})
        if meta_authors:
            for meta in meta_authors:
                content = meta.get('content', '')
                if content:
                    cleaned = self._clean_text(content)
                    if cleaned:
                        authors.append(cleaned)
            return authors
        
        # Try author links
        author_div = soup.find('div', class_='highwire-cite-authors')
        if author_div:
            for span in author_div.find_all('span', class_='highwire-citation-author'):
                name = self._clean_text(span.get_text())
                if name:
                    authors.append(name)
        
        return authors
    
    def _extract_abstract(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract paper abstract."""
        # Try meta tag
        abstract = self._extract_meta_content(soup, name='citation_abstract')
        if abstract:
            return abstract
        
        # Try abstract section
        abstract_div = soup.find('div', class_='abstract')
        if abstract_div:
            # Get the paragraph content
            p = abstract_div.find('p')
            if p:
                return self._clean_text(p.get_text())
            return self._clean_text(abstract_div.get_text())
        
        # Try og:description
        abstract = self._extract_meta_content(soup, property='og:description')
        if abstract:
            return abstract
        
        return None
    
    def _extract_doi(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract DOI."""
        # Try meta tag
        doi = self._extract_meta_content(soup, name='citation_doi')
        if doi:
            return doi
        
        # Try finding DOI in page
        doi_span = soup.find('span', class_='highwire-cite-metadata-doi')
        if doi_span:
            text = doi_span.get_text()
            match = re.search(r'10\.\d{4,}/[^\s]+', text)
            if match:
                return match.group(0)
        
        return None
    
    def _extract_date(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract publication date."""
        date = self._extract_meta_content(soup, name='citation_publication_date')
        if date:
            return date
        
        date = self._extract_meta_content(soup, name='citation_date')
        if date:
            return date
        
        return None
