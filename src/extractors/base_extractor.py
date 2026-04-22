"""Abstract base class for all paper extractors."""

from abc import ABC, abstractmethod
from typing import Optional
from bs4 import BeautifulSoup

from ..models.paper_metadata import PaperMetadata
from ..utils.http_client import fetch_url
from ..utils.logger import get_logger


class BaseExtractor(ABC):
    """
    Abstract base class that all publisher extractors inherit from.
    
    To create a new extractor:
    1. Subclass BaseExtractor
    2. Set publisher_name class attribute
    3. Implement _extract_from_soup() method
    4. Register in extractors/__init__.py
    """
    
    # Override in subclasses
    publisher_name: str = "unknown"
    
    def extract(self, url: str) -> Optional[PaperMetadata]:
        """
        Main extraction method. Fetches page and extracts metadata.
        
        Args:
            url: Paper URL
            
        Returns:
            PaperMetadata object or None if extraction failed
        """
        logger = get_logger()
        
        # Fetch the page
        html = fetch_url(url)
        if not html:
            logger.warning(f"Failed to fetch URL: {url}")
            return None
        
        # Parse HTML
        soup = BeautifulSoup(html, 'lxml')
        
        # Extract using subclass implementation
        try:
            metadata = self._extract_from_soup(soup, url)
            if metadata and metadata.is_valid():
                logger.debug(f"Successfully extracted: {metadata.title[:50]}...")
                return metadata
            else:
                logger.warning(f"Incomplete extraction from {url}")
                return None
        except Exception as e:
            logger.error(f"Error extracting from {url}: {e}")
            return None
    
    @abstractmethod
    def _extract_from_soup(
        self, 
        soup: BeautifulSoup, 
        url: str
    ) -> Optional[PaperMetadata]:
        """
        Extract metadata from parsed HTML.
        
        Subclasses must implement this with publisher-specific logic.
        
        Args:
            soup: Parsed BeautifulSoup object
            url: Original URL (for reference)
            
        Returns:
            PaperMetadata object or None
        """
        pass
    
    def _clean_text(self, text: Optional[str]) -> Optional[str]:
        """
        Clean up extracted text.
        
        - Strips whitespace
        - Normalizes internal whitespace
        - Returns None for empty strings
        
        Args:
            text: Raw text to clean
            
        Returns:
            Cleaned text or None
        """
        if not text:
            return None
        
        # Normalize whitespace
        cleaned = ' '.join(text.split())
        cleaned = cleaned.strip()
        
        return cleaned if cleaned else None
    
    def _extract_meta_content(
        self, 
        soup: BeautifulSoup, 
        name: Optional[str] = None,
        property: Optional[str] = None
    ) -> Optional[str]:
        """
        Extract content from meta tags.
        
        Many papers have metadata in <meta> tags like:
        <meta name="citation_title" content="Paper Title">
        <meta property="og:title" content="Paper Title">
        
        Args:
            soup: BeautifulSoup object
            name: Value of 'name' attribute
            property: Value of 'property' attribute
            
        Returns:
            Content value or None
        """
        tag = None
        if name:
            tag = soup.find('meta', attrs={'name': name})
        elif property:
            tag = soup.find('meta', attrs={'property': property})
        
        if tag and tag.get('content'):
            return self._clean_text(tag['content'])
        
        return None
