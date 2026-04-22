"""LLM-based labeler for data links that the heuristic couldn't tag.

Reuses the same Ollama endpoint the metadata LLM-fallback uses, via the
`src/llm/OllamaClient` native /api/chat path. Structured output enforced
via a Pydantic schema so we don't have to eyeball free-text responses.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from pydantic import BaseModel, Field

from ..diagnostics import ChainTrace
from ..models.paper_metadata import PaperMetadata
from ..utils.config_loader import get_project_root
from ..utils.logger import get_logger
from .patterns import ClassifiedLink


# ---------- Pydantic schema ----------

class _LabeledLink(BaseModel):
    url: str
    kind: str                       # 'code' | 'data'
    short_label: Optional[str] = Field(
        None, description="<=80 chars. Null if paper gives no context."
    )


class _LabelBatch(BaseModel):
    links: List[_LabeledLink]


_SYSTEM_PROMPT = """You label external links found in a scientific paper.

For each (url, kind) in the input, produce a short descriptive label
(<=80 characters) describing what the link contains in the context of
this paper.

Rules:
- For code URLs (GitHub/GitLab/Bitbucket/Codeberg): label may be null —
  the URL is self-describing. Only provide a label if the paper explicitly
  names the repo (e.g. "training code", "analysis scripts").
- For data URLs (Zenodo/HuggingFace/figshare/Dryad/OSF/Synapse): produce a
  descriptive label like "Single-cell expression matrix",
  "Pretrained model checkpoints", "Raw sequencing reads". Use null if the
  paper gives no context for this specific URL.

NEVER invent data. When in doubt, use null.
Return ONLY JSON matching the schema. No prose, no markdown fences.
"""


class LlmLabeler:
    def __init__(self, *, fb_cfg: Dict[str, Any], cdl_cfg: Dict[str, Any]):
        # Lazy imports keep the rest of the bot working if .[fallback] isn't installed.
        from ..llm import OllamaClient, OllamaRunner

        self._fb_cfg = fb_cfg
        llm_cfg = (fb_cfg.get('llm') or {})
        labeler_cfg = (cdl_cfg.get('labeler') or {}).get('llm') or {}

        browsers_cfg = (fb_cfg.get('crawl4ai') or {}).get('playwright_browsers_path')
        self._runner = OllamaRunner(
            llm_cfg,
            project_root=get_project_root(),
            browsers_path_cfg=browsers_cfg,
        )
        self._OllamaClient = OllamaClient
        self._model = llm_cfg['model']
        self._num_ctx = int(llm_cfg.get('context_length', 32000))
        self._num_predict = int(labeler_cfg.get('max_output_tokens', 1024))
        self._temperature = float(llm_cfg.get('temperature', 0.0))
        self._request_timeout_s = int(llm_cfg.get('request_timeout_s', 300))
        self._max_links = int(labeler_cfg.get('max_links_per_call', 20))
        self._max_input_chars = int(llm_cfg.get('max_input_tokens', 96000)) * 4

        self._client = None
        self._log = get_logger()

    def label_batch(
        self,
        links: Sequence[ClassifiedLink],
        *,
        raw_text: str,
        meta: PaperMetadata,
        trace: Optional[ChainTrace] = None,
    ) -> Dict[str, Optional[str]]:
        """Return `{normalized_url → label|None}` for the subset of `links`
        the LLM managed to label. Never raises — errors log + append to
        `trace.errors` and an empty dict is returned.
        """
        if not links:
            return {}
        # Cap per-call link count; callers decide whether to split.
        chosen = list(links)[: self._max_links]

        # Build user prompt: source-url + compact link list + surrounding text.
        lines = [f"Paper DOI: {meta.doi or '(unknown)'}", f"Paper URL: {meta.url or '(unknown)'}", ""]
        lines.append("Candidate links (url | kind):")
        for cl in chosen:
            lines.append(f"  - {cl.url} | {cl.kind}")
        lines.append("")
        lines.append("Relevant paper text:")
        lines.append("---")
        lines.append(raw_text[: self._max_input_chars])
        lines.append("---")
        user_prompt = "\n".join(lines)

        try:
            client = self._build_client()
        except Exception as e:                  # noqa: BLE001
            self._log.info(f'[llm-labeler] endpoint unavailable, skipping: {e}')
            if trace is not None:
                trace.errors.append(f'llm-labeler: endpoint unavailable: {str(e)[:120]}')
            return {}

        try:
            from ..llm import LlmError
            if trace is not None:
                trace.llm_model = client.model
            data = client.chat_json(
                system=_SYSTEM_PROMPT,
                user=user_prompt,
                schema=_LabelBatch,
                max_input_tokens=int(self._max_input_chars / 4),
            )
        except LlmError as e:
            self._log.warning(f'[llm-labeler] {e}')
            if trace is not None:
                trace.errors.append(f'llm-labeler: {str(e)[:160]}')
            return {}

        # Strip token sidecar and parse.
        usage = (data or {}).pop('__ollama_usage__', None) or {}
        if trace is not None and usage:
            trace.llm_request_tokens = (trace.llm_request_tokens or 0) + (usage.get('prompt_tokens') or 0)
            trace.llm_response_tokens = (trace.llm_response_tokens or 0) + (usage.get('response_tokens') or 0)

        out: Dict[str, Optional[str]] = {}
        for entry in data.get('links', []):
            url = entry.get('url')
            label = (entry.get('short_label') or '').strip() or None
            if url:
                out[url] = label
        return out

    def _build_client(self):
        if self._client is None:
            url = self._runner.ensure_available(timeout_s=600)
            self._client = self._OllamaClient(
                host=url,
                model=self._model,
                num_ctx=self._num_ctx,
                num_predict=self._num_predict,
                temperature=self._temperature,
                request_timeout_s=self._request_timeout_s,
            )
        return self._client
