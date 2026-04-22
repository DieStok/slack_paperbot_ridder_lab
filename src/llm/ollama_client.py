"""Thin Ollama client that calls the native `/api/chat` endpoint.

Why native, not OpenAI-compat:
  - Ollama's `format=<JSON Schema>` constrains decoding server-side via
    grammar — much more reliable than the OpenAI-compat `response_format`
    (ollama#10001: ignored or partially translated).
  - Supports the `think=False` field needed to disable Qwen3's thinking mode.

Qwen3 thinking mode caveat (ollama#14617 / #12907 / #12917): `think=False`
is sometimes disregarded on certain Qwen3 builds. We defensively strip a
leaked `<think>…</think>` prefix before `json.loads`.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, Optional

import ollama
from pydantic import BaseModel, ValidationError


_THINK_PREFIX_RE = re.compile(r'^<think>.*?</think>\s*', re.DOTALL)


class LlmError(RuntimeError):
    """Any runtime LLM failure (transport, schema, validation)."""


class LlmInputTooLargeError(LlmError):
    """Input exceeds `max_input_tokens`; caller should truncate and retry."""


class OllamaClient:
    """Minimal wrapper around `ollama.Client.chat()` with defensive parsing."""

    def __init__(
        self,
        *,
        host: Optional[str] = None,
        model: str,
        num_ctx: int,
        num_predict: int = 2048,
        temperature: float = 0.0,
        request_timeout_s: int = 180,
    ):
        # `ollama.Client` takes an optional host; defaults to env var OLLAMA_HOST
        # or http://127.0.0.1:11434.
        self._client = ollama.Client(host=host, timeout=request_timeout_s) if host else ollama.Client(timeout=request_timeout_s)
        self._model = model
        self._num_ctx = num_ctx
        self._num_predict = num_predict
        self._temperature = temperature

    @property
    def model(self) -> str:
        return self._model

    def chat_json(
        self,
        *,
        system: str,
        user: str,
        schema: BaseModel | Dict[str, Any],
        max_input_tokens: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Send a chat completion, receive a dict shaped by `schema`.

        `schema` may be either a Pydantic model class (we'll call
        `.model_json_schema()`) or a raw JSON Schema dict.
        """
        # Defensive input-size check — Ollama silently truncates otherwise.
        if max_input_tokens is not None:
            approx = _approx_token_count(system) + _approx_token_count(user)
            if approx > max_input_tokens:
                raise LlmInputTooLargeError(
                    f"input approx {approx} tokens > max_input_tokens={max_input_tokens}"
                )

        if isinstance(schema, type) and issubclass(schema, BaseModel):
            fmt = schema.model_json_schema()
            pyd_cls: Optional[type[BaseModel]] = schema
        else:
            fmt = schema
            pyd_cls = None

        try:
            response = self._client.chat(
                model=self._model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                format=fmt,
                think=False,                 # disable Qwen3 thinking prefix
                options={
                    "temperature": self._temperature,
                    "num_ctx": self._num_ctx,
                    "num_predict": self._num_predict,
                },
            )
        except Exception as e:                # noqa: BLE001 — wrap every client error
            raise LlmError(f"ollama.chat() failed: {e}") from e

        raw = response.message.content if hasattr(response, 'message') else response.get('message', {}).get('content', '')
        if not raw:
            raise LlmError("ollama returned empty content")

        # Defensive <think> strip — Qwen3 occasionally leaks the reasoning block
        # even when `think=False` is set.
        cleaned = _THINK_PREFIX_RE.sub('', raw).strip()

        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as e:
            raise LlmError(f"response was not JSON after strip: {e} · raw={cleaned[:400]!r}") from e

        if pyd_cls is not None:
            try:
                pyd_cls(**parsed)             # validate; result discarded (we return the dict)
            except ValidationError as e:
                raise LlmError(f"JSON did not validate against schema: {e}") from e

        # Attach token counts from the Ollama response — useful for diagnostics.
        # Ollama's /api/chat returns `prompt_eval_count` + `eval_count`.
        prompt_tokens = getattr(response, 'prompt_eval_count', None) or (
            response.get('prompt_eval_count') if isinstance(response, dict) else None
        )
        out_tokens = getattr(response, 'eval_count', None) or (
            response.get('eval_count') if isinstance(response, dict) else None
        )
        parsed.setdefault('__ollama_usage__', {})
        parsed['__ollama_usage__'] = {
            'prompt_tokens': prompt_tokens,
            'response_tokens': out_tokens,
        }
        return parsed

    # Useful for upgrade checks + runner availability pings
    def ping(self) -> bool:
        try:
            self._client.list()
            return True
        except Exception:                     # noqa: BLE001
            return False


def _approx_token_count(text: str) -> int:
    """Rough, cheap tokenization (no tokenizer dep). ~4 chars per token."""
    return max(1, len(text) // 4)
