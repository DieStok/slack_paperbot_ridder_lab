"""Extract paper metadata from ArXiv."""

import re
from typing import Optional, List
from bs4 import BeautifulSoup

from .base_extractor import BaseExtractor
from ..models.paper_metadata import PaperMetadata


class ArxivExtractor(BaseExtractor):
    """
    Extractor for arxiv.org papers.
    
    ArXiv HTML structure (as of 2024):
    - Title: <h1 class="title mathjax"> or <meta name="citation_title">
    - Authors: <div class="authors"> or <meta name="citation_author">
    - Abstract: <blockquote class="abstract mathjax"> or <meta name="citation_abstract">
    - DOI: <meta name="citation_doi"> or <td class="tablecell arxivdoi">
    """
    
    publisher_name = "arxiv"
    
    def _extract_from_soup(
        self, 
        soup: BeautifulSoup, 
        url: str
    ) -> Optional[PaperMetadata]:
        """Extract all metadata from ArXiv page."""
        metadata = PaperMetadata(
            url=url,
            publisher=self.publisher_name
        )
        
        # Extract ArXiv ID from URL
        metadata.arxiv_id = self._extract_arxiv_id(url)
        
        # Extract each field
        metadata.title = self._extract_title(soup)
        metadata.authors = self._extract_authors(soup)
        metadata.abstract = self._extract_abstract(soup)
        metadata.doi = self._extract_doi(soup)
        metadata.publication_date = self._extract_date(soup)
        
        return metadata
    
    def _extract_arxiv_id(self, url: str) -> Optional[str]:
        """
        Extract ArXiv ID from URL.
        
        Examples:
            https://arxiv.org/abs/2301.12345 -> 2301.12345
            https://arxiv.org/abs/2301.12345v2 -> 2301.12345v2
            https://arxiv.org/abs/hep-th/9901001 -> hep-th/9901001
        """
        # Pattern for new-style IDs: YYMM.NNNNN
        pattern = r'arxiv\.org/abs/([0-9]{4}\.[0-9]{4,5}(?:v[0-9]+)?)'
        match = re.search(pattern, url)
        if match:
            return match.group(1)
        
        # Pattern for old-style IDs: category/YYMMNNN
        pattern = r'arxiv\.org/abs/([a-z-]+/[0-9]{7}(?:v[0-9]+)?)'
        match = re.search(pattern, url, re.IGNORECASE)
        if match:
            return match.group(1)
        
        return None
    
    def _extract_title(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract paper title."""
        # Try meta tag first (most reliable)
        title = self._extract_meta_content(soup, name='citation_title')
        if title:
            return title
        
        # Try h1.title
        h1 = soup.find('h1', class_='title')
        if h1:
            text = h1.get_text()
            # Remove "Title:" prefix if present
            text = re.sub(r'^Title:\s*', '', text)
            return self._clean_text(text)
        
        return None
    
    def _extract_authors(self, soup: BeautifulSoup) -> List[str]:
        """Extract author list."""
        authors = []
        
        # Try meta tags first (multiple citation_author tags)
        meta_authors = soup.find_all('meta', attrs={'name': 'citation_author'})
        if meta_authors:
            for meta in meta_authors:
                content = meta.get('content', '')
                if content:
                    cleaned = self._clean_text(content)
                    if cleaned:
                        authors.append(cleaned)
            return authors
        
        # Try div.authors
        div = soup.find('div', class_='authors')
        if div:
            # Authors are usually in <a> tags
            for a in div.find_all('a'):
                name = self._clean_text(a.get_text())
                if name:
                    authors.append(name)
        
        return authors
    
    def _extract_abstract(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract paper abstract."""
        # Try meta tag first
        abstract = self._extract_meta_content(soup, name='citation_abstract')
        if abstract:
            return abstract
        
        # Try blockquote.abstract
        blockquote = soup.find('blockquote', class_='abstract')
        if blockquote:
            text = blockquote.get_text()
            # Remove "Abstract:" prefix
            text = re.sub(r'^Abstract:\s*', '', text)
            return self._clean_text(text)
        
        return None
    
    def _extract_doi(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract DOI if available."""
        # Try meta tag
        doi = self._extract_meta_content(soup, name='citation_doi')
        if doi:
            return doi
        
        # Try the DOI cell in the table
        doi_cell = soup.find('td', class_='arxivdoi')
        if doi_cell:
            link = doi_cell.find('a')
            if link and link.get('href'):
                href = link['href']
                # Extract DOI from URL like https://doi.org/10.1234/...
                match = re.search(r'doi\.org/(.+)$', href)
                if match:
                    return match.group(1)
        
        return None
    
    def _extract_date(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract publication date."""
        # Try meta tags
        date = self._extract_meta_content(soup, name='citation_date')
        if date:
            return date
        
        date = self._extract_meta_content(soup, name='citation_publication_date')
        if date:
            return date
        
        date = self._extract_meta_content(soup, name='citation_online_date')
        if date:
            return date
        
        return None
