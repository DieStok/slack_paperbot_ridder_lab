"""
Extractor registry and factory.

Usage:
    from src.extractors import extract_paper_metadata
    
    result = extract_paper_metadata("https://arxiv.org/abs/2301.12345")
"""

from typing import Optional, Dict, Type

from .base_extractor import BaseExtractor
from .arxiv_extractor import ArxivExtractor
from .biorxiv_extractor import BiorxivExtractor
from .nature_extractor import NatureExtractor
from ..models.paper_metadata import PaperMetadata
from ..utils.logger import get_logger


# Registry mapping publisher names to extractor classes
EXTRACTORS: Dict[str, Type[BaseExtractor]] = {
    'arxiv': ArxivExtractor,
    'biorxiv': BiorxivExtractor,
    'medrxiv': BiorxivExtractor,  # Same extractor as biorxiv
    'nature': NatureExtractor,
    # Add more as you implement them:
    # 'cell': CellExtractor,
    # 'science': ScienceExtractor,
}


# Domain to publisher mapping
DOMAIN_MAP = {
    'arxiv.org': 'arxiv',
    'biorxiv.org': 'biorxiv',
    'medrxiv.org': 'medrxiv',
    'nature.com': 'nature',
    # Add more:
    # 'cell.com': 'cell',
    # 'science.org': 'science',
    # 'sciencemag.org': 'science',
}


def identify_publisher(url: str) -> Optional[str]:
    """
    Identify publisher from URL domain.
    
    Args:
        url: Paper URL
        
    Returns:
        Publisher name or None if not recognized
    """
    url_lower = url.lower()
    for domain, publisher in DOMAIN_MAP.items():
        if domain in url_lower:
            return publisher
    return None


def get_extractor(publisher: str) -> Optional[BaseExtractor]:
    """
    Get extractor instance for a publisher.
    
    Args:
        publisher: Publisher name
        
    Returns:
        Extractor instance or None
    """
    extractor_class = EXTRACTORS.get(publisher)
    if extractor_class:
        return extractor_class()
    return None


def extract_paper_metadata(url: str) -> Optional[PaperMetadata]:
    """
    Main convenience function: auto-detect publisher and extract.
    
    This is the primary API for the extraction library.
    
    Args:
        url: Paper URL
        
    Returns:
        PaperMetadata or None if extraction failed
        
    Example:
        >>> from src.extractors import extract_paper_metadata
        >>> result = extract_paper_metadata("https://arxiv.org/abs/2301.12345")
        >>> print(result.title)
        "Paper Title Here"
    """
    logger = get_logger()
    
    # Identify publisher from URL
    publisher = identify_publisher(url)
    if not publisher:
        logger.debug(f"Unsupported publisher for URL: {url}")
        return None
    
    # Get appropriate extractor
    extractor = get_extractor(publisher)
    if not extractor:
        logger.debug(f"No extractor available for publisher: {publisher}")
        return None
    
    # Extract and return
    return extractor.extract(url)


def is_supported_url(url: str) -> bool:
    """
    Check if URL is from a supported publisher.
    
    Args:
        url: URL to check
        
    Returns:
        True if we have an extractor for this URL
    """
    return identify_publisher(url) is not None


def list_supported_publishers() -> Dict[str, str]:
    """
    Get list of supported publishers.
    
    Returns:
        Dict mapping publisher names to extractor class names
    """
    return {name: cls.__name__ for name, cls in EXTRACTORS.items()}


# Make key items available at package level
__all__ = [
    'extract_paper_metadata',
    'identify_publisher',
    'get_extractor',
    'is_supported_url',
    'list_supported_publishers',
    'BaseExtractor',
    'ArxivExtractor',
    'BiorxivExtractor',
    'NatureExtractor',
]
