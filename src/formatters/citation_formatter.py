"""Generate APA 7th Edition citations from paper metadata."""

import re
from typing import List, Optional

from ..models.paper_metadata import PaperMetadata


def format_apa_citation(metadata: PaperMetadata) -> str:
    """
    Format paper metadata as APA 7th Edition citation.
    
    Args:
        metadata: Paper metadata
        
    Returns:
        APA formatted citation string
        
    Example:
        Vaswani, A., Shazeer, N., Parmar, N., ... & Polosukhin, I. (2017). 
        Attention is all you need. arXiv. https://doi.org/10.48550/arXiv.1706.03762
    """
    if not metadata.is_valid():
        return ""
    
    parts = []
    
    # Authors
    if metadata.authors:
        authors_str = format_authors_apa(metadata.authors)
        parts.append(authors_str)
    
    # Year
    year = extract_year(metadata)
    if year:
        parts.append(f"({year}).")
    else:
        parts.append("(n.d.).")  # No date
    
    # Title (in sentence case for APA)
    if metadata.title:
        title = to_sentence_case(metadata.title)
        parts.append(f"{title}.")
    
    # Source/Publisher
    source = get_source_name(metadata)
    if source:
        parts.append(f"{source}.")
    
    # DOI or URL
    if metadata.doi:
        parts.append(f"https://doi.org/{metadata.doi}")
    elif metadata.url:
        parts.append(metadata.url)
    
    return " ".join(parts)


def format_authors_apa(authors: List[str]) -> str:
    """
    Format author list according to APA 7th Edition.
    
    Rules:
        - 1 author: "Smith, J."
        - 2 authors: "Smith, J., & Doe, A."
        - 3-20 authors: "Smith, J., Doe, A., & Jones, B."
        - 21+ authors: First 19 authors, ..., last author
    
    Args:
        authors: List of author names
        
    Returns:
        APA formatted author string
    """
    if not authors:
        return ""
    
    # Convert names to APA format (Last, F. M.)
    formatted = [format_single_author(name) for name in authors]
    
    if len(formatted) == 1:
        return formatted[0]
    
    elif len(formatted) == 2:
        return f"{formatted[0]}, & {formatted[1]}"
    
    elif len(formatted) <= 20:
        # All but last, comma separated, & before last
        all_but_last = ", ".join(formatted[:-1])
        return f"{all_but_last}, & {formatted[-1]}"
    
    else:
        # 21+ authors: first 19, ..., last
        first_19 = ", ".join(formatted[:19])
        return f"{first_19}, ... {formatted[-1]}"


def format_single_author(name: str) -> str:
    """
    Format a single author name to APA style.
    
    Converts:
        "John Smith" -> "Smith, J."
        "John A. Smith" -> "Smith, J. A."
        "Smith, John" -> "Smith, J."
        
    Args:
        name: Author name in any format
        
    Returns:
        APA formatted name
    """
    name = name.strip()
    
    # Already in "Last, First" format?
    if ',' in name:
        parts = name.split(',', 1)
        last = parts[0].strip()
        first_parts = parts[1].strip().split()
        initials = ' '.join(f"{p[0]}." for p in first_parts if p)
        return f"{last}, {initials}" if initials else last
    
    # "First Last" or "First Middle Last" format
    parts = name.split()
    if len(parts) == 1:
        return parts[0]
    
    last = parts[-1]
    first_parts = parts[:-1]
    initials = ' '.join(f"{p[0]}." for p in first_parts if p)
    
    return f"{last}, {initials}" if initials else last


def extract_year(metadata: PaperMetadata) -> Optional[str]:
    """
    Extract publication year from metadata.
    
    Tries:
        1. publication_date field
        2. ArXiv ID (YYMM.NNNNN -> 20YY)
        3. DOI patterns
        
    Args:
        metadata: Paper metadata
        
    Returns:
        4-digit year string or None
    """
    # Try publication_date
    if metadata.publication_date:
        match = re.search(r'(19|20)\d{2}', metadata.publication_date)
        if match:
            return match.group(0)
    
    # Try ArXiv ID (format: YYMM.NNNNN)
    if metadata.arxiv_id:
        match = re.match(r'(\d{2})\d{2}\.', metadata.arxiv_id)
        if match:
            yy = int(match.group(1))
            # Assume 20xx for YY < 91, 19xx otherwise
            year = 2000 + yy if yy < 91 else 1900 + yy
            return str(year)
    
    # Try to find year in DOI
    if metadata.doi:
        match = re.search(r'(19|20)\d{2}', metadata.doi)
        if match:
            return match.group(0)
    
    return None


def to_sentence_case(title: str) -> str:
    """
    Convert title to sentence case for APA.
    
    APA uses sentence case for article titles:
    "Attention Is All You Need" -> "Attention is all you need"
    
    Preserves:
        - First letter capitalized
        - Acronyms (all caps, 2+ letters)
        - Proper nouns (heuristic: words with internal capitals)
        
    Args:
        title: Original title
        
    Returns:
        Sentence case title
    """
    if not title:
        return ""
    
    words = title.split()
    result = []
    
    for i, word in enumerate(words):
        # Keep first word capitalized
        if i == 0:
            result.append(word)
        # Keep acronyms (all uppercase, 2+ letters)
        elif word.isupper() and len(word) > 1:
            result.append(word)
        # Keep words with internal capitals (like "iPhone", "GPT-4")
        elif any(c.isupper() for c in word[1:]):
            result.append(word)
        # Lowercase everything else
        else:
            result.append(word.lower())
    
    return ' '.join(result)


def get_source_name(metadata: PaperMetadata) -> str:
    """
    Get source/publisher name for citation.
    
    Args:
        metadata: Paper metadata
        
    Returns:
        Source name string
    """
    publisher_names = {
        'arxiv': 'arXiv',
        'biorxiv': 'bioRxiv',
        'medrxiv': 'medRxiv',
        'nature': 'Nature',
        'cell': 'Cell',
        'science': 'Science',
    }
    
    return publisher_names.get(metadata.publisher, metadata.publisher.title())


def format_authors_short(authors: List[str], max_display: int = 3) -> str:
    """
    Format a short author list for display (not citation).
    
    Args:
        authors: List of author names
        max_display: Maximum authors to show
        
    Returns:
        Short formatted string like "Smith, J., Doe, A., and 5 others"
    """
    if not authors:
        return ""
    
    formatted = [format_single_author(name) for name in authors[:max_display]]
    
    if len(authors) <= max_display:
        if len(formatted) == 1:
            return formatted[0]
        elif len(formatted) == 2:
            return f"{formatted[0]} & {formatted[1]}"
        else:
            return f"{', '.join(formatted[:-1])}, & {formatted[-1]}"
    else:
        remaining = len(authors) - max_display
        return f"{', '.join(formatted)}, and {remaining} others"
