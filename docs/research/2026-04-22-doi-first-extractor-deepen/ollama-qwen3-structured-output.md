# Ollama + Qwen3.6-35B-A3B Structured Output: Actionable Report

**Research prompt:** Using a local LLM (Qwen3.6-35B-A3B MoE, `hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q8_K_XL`) under Ollama on HPC to return a structured PaperMetadata JSON. Coverage: current best pattern for JSON output, context window management, Qwen3 thinking-mode behavior, prompt shape, reliability.

## 0. Blocker you must resolve first

**The exact model you named (`hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q8_K_XL`) does not currently run in Ollama** — Unsloth's own docs say "Currently no Qwen3.6 GGUF works in Ollama due to separate mmproj vision files. Use llama.cpp compatible backends." Community workarounds exist (e.g. `batiai/qwen3.6-35b:q6` / `:iq4` — text-only, vision tower stripped) or run llama.cpp-server directly and keep the OpenAI-compat surface. If you need Q8 specifically and Ollama specifically, plan to either (a) use a re-packaged text-only Qwen3.6 from the Ollama registry, or (b) switch to `llama-server` with `--mmproj` and point your code at that. Assuming you clear this, everything below applies.

## 1. Structured output

- **Use the native `/api/chat` `format` field with a full JSON Schema (not `format:"json"`).** Ollama 0.5+ constrains decoding to the schema via grammar. `format:"json"` is prompt-level only and strictly worse.
- **OpenAI-compat `response_format={"type":"json_schema",...}` is not fully supported** — tracking issue [ollama/ollama#10001](https://github.com/ollama/ollama/issues/10001). It's either ignored or partially translated. Use the native endpoint.
- **Generate the schema with Pydantic**: `PaperMetadata.model_json_schema()` and pass it as `format=` in the `ollama` Python client.
- **Also paste the schema into the system prompt as text** — docs.ollama.com explicitly recommends this; grammar constrains shape, prompt grounds semantics (which field means what).
- **Keep the schema shallow.** Deep/recursive schemas are a documented failure mode. Your PaperMetadata is already flat — good.

## 2. Context, KV cache, output cap

- **Default `num_ctx` when set via `options`** works per-request and overrides the server default; `OLLAMA_CONTEXT_LENGTH` is the server-wide ceiling. Per-request wins only up to what the server allows — set both.
- **Ollama's VRAM-auto defaults**: <24 GB→4k, 24–48 GB→32k, 48+ GB→256k. If you're on a single A100/H100 80 GB you get 256k by default; otherwise explicitly set `num_ctx`.
- **Silent truncation is real**: inputs longer than `num_ctx` are clipped server-side with only a debug log line. Always measure token count before sending and reject oversized inputs in your code rather than trusting Ollama.
- **KV cache at 128k for a 35B-A3B MoE at Q8**: rough estimate ≈ 25–35 GB for FP16 KV, ≈ 13–18 GB with Q8 KV quantization (`OLLAMA_KV_CACHE_TYPE=q8_0`) which Unsloth reports as lossless. With ~38.5 GB of weights (UD-Q8_K_XL) plus KV plus activations, 128k on a 80 GB card is tight but feasible; on anything smaller, cap at 32k–64k.
- **`num_predict` default is 128** — far too short. Set `num_predict: 2048` (hard cap for your 1–2k budget). Do **not** use `-1` in production; it's clamped to 10×`num_ctx` which can run forever.

## 3. Qwen3 thinking mode

- Qwen3.x is thinking-on by default and emits `<think>...</think>` before the JSON. This **does break** schema-constrained decoding in practice because the grammar only kicks in when JSON starts — the `<think>` block consumes tokens and occasionally leaks.
- **Disable via `think=False`** in the Python client, or `"think": false` in `/api/chat` JSON. In-prompt `/no_think` also works as a fallback.
- **Known flakiness**: [ollama#12907](https://github.com/ollama/ollama/issues/12907), [#12917](https://github.com/ollama/ollama/issues/12917), [#14617](https://github.com/ollama/ollama/issues/14617) — `think=False` sometimes still emits reasoning on certain Qwen3 builds. **Defensive parse**: strip `^<think>.*?</think>\s*` from the raw response before `json.loads`, even when thinking is disabled.

## 4. Prompt shape

- System prompt: role ("paper-metadata extractor"), the Pydantic-derived schema verbatim, explicit "return JSON only, no prose, no markdown fences", field semantics for `doi` (regex `10\..+/.+`), `publication_date` (ISO 8601), and "use null if unknown — never fabricate".
- **Zero-shot is fine** with schema grounding + grammar. Add 1 few-shot only if you see systematic errors on a specific field (e.g. author order). Token cost is negligible on 128k.

## 5. Reliability

- **Temperature 0** with Qwen3.6 is *not* bitwise deterministic across runs on Ollama (MoE routing + non-deterministic CUDA reductions). It's reproducible enough for QA though; prefer `0.0` over `0.1` for extraction.
- **Retry loop**: try 1 at temp 0; on Pydantic failure, retry 1 with temp 0.2 and the validation error fed back as a user message ("previous response failed: {err}. Fix and return corrected JSON."); on second failure, fall back to a reduced prompt (truncate markdown to first 8k tokens, drop few-shots). On third failure, return the BeautifulSoup extractor's partial result and log.
- **Hard limits in code**: 30s timeout per call, max 3 attempts, always validate against `PaperMetadata`, never trust the raw string.

## Concrete call shape (Python)

```python
from ollama import Client
client = Client()
resp = client.chat(
    model="qwen3.6:35b-a3b-q8",  # after you resolve §0
    messages=[{"role":"system","content":SYS},{"role":"user","content":md}],
    format=PaperMetadata.model_json_schema(),
    think=False,
    options={"temperature":0.0, "num_ctx":64000, "num_predict":2048},
)
raw = re.sub(r"^<think>.*?</think>\s*", "", resp.message.content, flags=re.S)
paper = PaperMetadata.model_validate_json(raw)
```

## Sources

- [Ollama structured outputs docs](https://docs.ollama.com/capabilities/structured-outputs)
- [Ollama structured outputs blog](https://ollama.com/blog/structured-outputs)
- [Ollama context length docs](https://docs.ollama.com/context-length)
- [Ollama thinking docs](https://docs.ollama.com/capabilities/thinking)
- [ollama#10001 — OpenAI json_schema response_format gap](https://github.com/ollama/ollama/issues/10001)
- [ollama#14617, #12907, #12917 — Qwen3 nothink bugs](https://github.com/ollama/ollama/issues/14617)
- [Unsloth Qwen3.6 docs — Ollama incompatibility, recommended params](https://unsloth.ai/docs/models/qwen3.6)
- [unsloth/Qwen3.6-35B-A3B-GGUF model card](https://huggingface.co/unsloth/Qwen3.6-35B-A3B-GGUF)
- [Glukhov — Qwen3 + Ollama structured output pitfalls](https://www.glukhov.org/post/2025/09/llm-structured-output-with-ollama-in-python-and-go/)
- [Matt Williams on num_predict](https://technovangelist.com/notes/num_predict)
