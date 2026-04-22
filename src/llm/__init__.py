"""Reusable LLM module — talks to a local Ollama server on HPC.

Kept deliberately free of paper-bot specifics (no imports from
`src.extractors` or `src.models`). Future features (paper summarization,
daily digests) can reuse `OllamaClient` + `OllamaRunner` directly.
"""

from .ollama_client import OllamaClient, LlmError, LlmInputTooLargeError
from .ollama_runner import OllamaRunner
from .schemas import PAPER_METADATA_JSON_SCHEMA, PaperMetadataLLM

__all__ = [
    'OllamaClient',
    'OllamaRunner',
    'LlmError',
    'LlmInputTooLargeError',
    'PAPER_METADATA_JSON_SCHEMA',
    'PaperMetadataLLM',
]
