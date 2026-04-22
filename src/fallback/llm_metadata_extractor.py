"""LLM-based metadata extraction from crawl4ai markdown.

Called by `Crawl4AiFallback` when the `JsonCssExtractionStrategy` on
`citation_*` meta tags comes back too sparse to satisfy PaperMetadata.

Integration:
  1. Get an Ollama endpoint (reuses existing or submits sbatch) via OllamaRunner.
  2. POST native /api/chat with format=<PaperMetadataLLM.model_json_schema()>.
  3. Defensively strip any leaked <think>…</think> prefix, validate with
     Pydantic, return PaperMetadata.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, Optional

from ..diagnostics import ChainTrace
from ..llm import LlmError, OllamaClient, OllamaRunner, PaperMetadataLLM
from ..models.paper_metadata import PaperMetadata
from ..utils.logger import get_logger


_SYSTEM_PROMPT = """You are a paper-metadata extractor.

Given the markdown content of a scholarly paper's web page, return a JSON
object exactly matching the schema provided in the `format` field.

Rules (applied per field):
- `title`: the paper title as printed on the page. Strip any trailing
  " · Journal", " - Nature", or similar site-chrome suffixes.
- `authors`: list of full author names in paper order, formatted as
  "First [Middle] Last". Do NOT reorder; do NOT truncate; include ALL listed
  authors. Consortium-only author entries (e.g., "The Foo Consortium") are
  acceptable as a single entry.
- `abstract`: the full abstract as plain text. No HTML, no markdown fences,
  no "Abstract:" header. Preserve internal paragraph breaks with \\n\\n.
- `doi`: the DOI without any URL prefix (e.g. "10.1038/s41586-024-01234-5").
  null if not clearly present on the page.
- `publication_date`: ISO 8601 `YYYY-MM-DD` if a full date is available,
  otherwise `YYYY-MM` or `YYYY`. null if not clearly present.
- `journal`: the journal or venue name. null for preprints (arXiv, bioRxiv).

NEVER invent data. When in doubt, use null. Return ONLY the JSON object —
no reasoning, no explanation, no markdown code fences.
"""


class LlmMetadataExtractor:
    def __init__(self, fb_cfg: Dict[str, Any], *, project_root: Path):
        self._cfg = fb_cfg.get('llm') or {}
        self._project_root = project_root
        self._log = get_logger()
        # Thread the crawl4ai browsers path through so the sbatch runner
        # exports the right PLAYWRIGHT_BROWSERS_PATH for any in-job crawl4ai work.
        browsers_path = (fb_cfg.get('crawl4ai') or {}).get('playwright_browsers_path')
        self._runner = OllamaRunner(
            self._cfg,
            project_root=project_root,
            browsers_path_cfg=browsers_path,
        )
        self._client: Optional[OllamaClient] = None

    def _build_client(self) -> OllamaClient:
        # Lazy: first call may block for GPU sbatch + model pull.
        if self._client is None:
            self._log.info('[llm-extractor] ensuring Ollama endpoint is available')
            t0 = time.time()
            url = self._runner.ensure_available(
                timeout_s=int(self._cfg.get('request_timeout_s', 180) * 4) or 600,
            )
            self._log.info(f'[llm-extractor] endpoint ready at {url} after {time.time()-t0:.1f}s')
            self._client = OllamaClient(
                host=url,
                model=self._cfg['model'],
                num_ctx=int(self._cfg.get('context_length', 128000)),
                num_predict=int(self._cfg.get('num_predict', 2048)),
                temperature=float(self._cfg.get('temperature', 0.0)),
                request_timeout_s=int(self._cfg.get('request_timeout_s', 180)),
            )
        return self._client

    def extract(
        self,
        markdown: str,
        *,
        source_url: str,
        trace: Optional[ChainTrace] = None,
    ) -> Optional[PaperMetadata]:
        if not markdown.strip():
            return None

        max_in = int(self._cfg.get('max_input_tokens', 96000))
        # Truncate markdown to roughly fit the prompt budget.
        approx_chars = max_in * 4  # ~4 chars/token
        truncated = markdown[:approx_chars]

        user_prompt = (
            f"Paper source: {source_url}\n\n"
            f"---- PAGE MARKDOWN ----\n{truncated}\n---- END ----"
        )

        try:
            client = self._build_client()
            if trace is not None:
                trace.llm_model = client.model
                gpu = self._runner.gpu_info()
                if gpu:
                    trace.gpu_info = gpu
            data = client.chat_json(
                system=_SYSTEM_PROMPT,
                user=user_prompt,
                schema=PaperMetadataLLM,
                max_input_tokens=max_in,
            )
        except LlmError as e:
            self._log.warning(f'[llm-extractor] {e}')
            if trace is not None:
                trace.errors.append(f"llm: {str(e)[:160]}")
            return None

        # Real token counts from the Ollama response (authoritative), else approx.
        if trace is not None:
            usage = (data or {}).get('__ollama_usage__') or {}
            trace.llm_request_tokens = (
                usage.get('prompt_tokens')
                or (_approx_tokens(_SYSTEM_PROMPT) + _approx_tokens(user_prompt))
            )
            trace.llm_response_tokens = (
                usage.get('response_tokens')
                or _approx_tokens(json.dumps({k: v for k, v in data.items() if k != '__ollama_usage__'}))
            )
        # Drop the metadata-channel key before handing to PaperMetadata.
        data.pop('__ollama_usage__', None)

        # Read memory profiling snapshot (median/mean/max since job start).
        if trace is not None:
            stats = self._runner.gpu_memory_stats()
            if stats:
                trace.gpu_memory_stats = stats

        title = (data.get('title') or '').strip()
        authors = [a.strip() for a in (data.get('authors') or []) if isinstance(a, str) and a.strip()]
        if not title or not authors:
            return None

        return PaperMetadata(
            title=title,
            authors=authors,
            abstract=(data.get('abstract') or '').strip() or None,
            doi=(data.get('doi') or '').strip() or None,
            url=source_url,
            publisher=(data.get('journal') or '').lower() if data.get('journal') else '',
            publication_date=(data.get('publication_date') or '').strip() or None,
        )


def _approx_tokens(s: str) -> int:
    return max(1, len(s) // 4)
