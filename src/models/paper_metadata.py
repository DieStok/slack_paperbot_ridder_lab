"""Data model for paper metadata."""

from dataclasses import dataclass, field, asdict
from typing import Optional, List


@dataclass
class ExternalLink:
    """One code or data URL found in a paper's full-text or page.

    Populated by `src.enrichers.code_data_enricher.CodeDataEnricher` when the
    `extractors.code_data_links` config block is enabled. Rendered by
    `src.formatters.slack_formatter` as a dedicated `🔧 Code & Data` section
    and by `src.formatters.html_formatter` as a mirror in dry-run cards.
    """

    kind: str                      # 'code' | 'data'
    platform: str                  # 'github' | 'gitlab' | 'zenodo' | 'huggingface' | …
    url: str                       # canonical, normalized (repo root / doi form)
    label: Optional[str] = None    # e.g. "Pretrained checkpoints"; None for code links


@dataclass
class PaperMetadata:
    """
    Container for extracted paper information.
    
    Attributes:
        title: Paper title
        authors: List of author names
        abstract: Paper abstract text
        doi: Digital Object Identifier
        url: Original paper URL
        publisher: Publisher name (e.g., 'arxiv', 'nature')
        publication_date: Publication date string
        arxiv_id: ArXiv ID if applicable (e.g., '2301.12345')
    """
    title: Optional[str] = None
    authors: List[str] = field(default_factory=list)
    abstract: Optional[str] = None
    doi: Optional[str] = None
    url: str = ""
    publisher: str = ""
    publication_date: Optional[str] = None
    arxiv_id: Optional[str] = None
    external_links: List[ExternalLink] = field(default_factory=list)
    
    def is_valid(self) -> bool:
        """
        Check if we have minimum required data.
        
        Returns:
            True if title and at least one author are present
        """
        return bool(self.title and self.authors and len(self.authors) > 0)
    
    def to_dict(self) -> dict:
        """
        Convert to dictionary for serialization.
        
        Returns:
            Dictionary representation of the metadata
        """
        return asdict(self)
    
    @classmethod
    def from_dict(cls, data: dict) -> 'PaperMetadata':
        """
        Create instance from dictionary.
        
        Args:
            data: Dictionary with metadata fields
            
        Returns:
            PaperMetadata instance
        """
        return cls(**data)
    
    def __str__(self) -> str:
        """Human-readable representation."""
        authors_str = ', '.join(self.authors[:3])
        if len(self.authors) > 3:
            authors_str += f' (+{len(self.authors) - 3} more)'
        title_preview = self.title[:50] + '...' if self.title and len(self.title) > 50 else self.title
        return f"PaperMetadata(title='{title_preview}', authors=[{authors_str}])"
