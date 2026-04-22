"""Formatting utilities for papers and Slack messages."""

from .citation_formatter import (
    format_apa_citation,
    format_authors_apa,
    format_authors_short,
    format_single_author,
    extract_year,
    to_sentence_case,
    get_source_name,
)

from .slack_formatter import (
    format_as_blocks,
    format_as_blocks_compact,
    create_header,
    create_section,
    create_divider,
    create_context,
    build_links_section,
    truncate_text,
    get_fallback_text,
)

__all__ = [
    # Citation formatting
    'format_apa_citation',
    'format_authors_apa',
    'format_authors_short',
    'format_single_author',
    'extract_year',
    'to_sentence_case',
    'get_source_name',
    # Slack formatting
    'format_as_blocks',
    'format_as_blocks_compact',
    'create_header',
    'create_section',
    'create_divider',
    'create_context',
    'build_links_section',
    'truncate_text',
    'get_fallback_text',
]
