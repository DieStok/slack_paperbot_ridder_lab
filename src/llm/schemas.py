"""Pydantic schemas used with Ollama's native /api/chat `format` field.

The native endpoint constrains decoding to a JSON Schema server-side
(grammar-based), which is materially more reliable for Qwen3 variants than
the OpenAI-compat `response_format` (ollama#10001).

We keep this schema *flat* — deep/recursive schemas are a known failure mode.
"""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class PaperMetadataLLM(BaseModel):
    """Shape the LLM must return. Mirrors `src.models.paper_metadata.PaperMetadata`.

    Field-level semantics are enforced by the system prompt (see
    `src/fallback/llm_metadata_extractor.py`), not the schema. The schema
    only constrains shape: types, nullability, required fields.
    """

    title: str = Field(..., description="Paper title as it appears on the publisher page")
    authors: List[str] = Field(..., description="Full author names in paper order (First Last)")
    abstract: Optional[str] = Field(None, description="Full abstract as plain text, no HTML")
    doi: Optional[str] = Field(None, description="DOI without URL prefix, e.g. 10.1038/s41586-024-01234-5")
    publication_date: Optional[str] = Field(None, description="ISO 8601 date (YYYY-MM-DD) if known")
    journal: Optional[str] = Field(None, description="Journal or venue name; null for preprints")


PAPER_METADATA_JSON_SCHEMA = PaperMetadataLLM.model_json_schema()
