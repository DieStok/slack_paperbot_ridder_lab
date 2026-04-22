# crawl4ai + LLM fallback

The last-resort metadata path when the entire DOI-first chain returns nothing. Gated behind the `.[fallback]` install extra (crawl4ai + ollama + pydantic). The same crawl4ai fetch is opportunistically reused by the Code & Data enricher via `ChainTrace.crawl4ai_artifacts`.

```mermaid
flowchart TB
    URL[paper URL<br/>DOI chain returned None] --> FC[Crawl4AiFallback._crawl]

    FC --> BROWSER[Playwright chromium<br/>PLAYWRIGHT_BROWSERS_PATH=<br/>repo/browsers/]
    BROWSER --> FILT[PruningContentFilter<br/>→ fit_markdown]
    FILT --> MD[markdown artifact]

    MD --> ART[ChainTrace.crawl4ai_artifacts<br/>path stashed for reuse]
    MD --> LLM[LlmMetadataExtractor]

    LLM --> SCH[Pydantic schemas<br/>src/llm/schemas.py]
    SCH --> OC[OllamaClient<br/>native /api/chat<br/>format=JSON schema<br/>think=False]

    OC --> RUN[OllamaRunner<br/>sbatch on HPC]

    subgraph SLURM_job["sbatch job (HPC)"]
        direction TB
        GRES[--gres=gpu:7g.79gb:1<br/>79 GB A100 slice]
        ENV[OLLAMA_CONTEXT_LENGTH=128000<br/>OLLAMA_KV_CACHE_TYPE=q8_0]
        MODEL[batiai/qwen3.6-35b:q6]
        GRES --> ENV --> MODEL
    end

    RUN -.-> SLURM_job
    SLURM_job --> OC

    OC --> OUT[PaperMetadata<br/>+ ChainTrace telemetry]

    OC -.->|telemetry| TEL[tokens in/out, model,<br/>cold-start secs, GPU info,<br/>VRAM stats]
    TEL --> OUT

    OUT --> CHAIN[resume extractor chain<br/>enrichers still run]
```

**Artifact reuse** — once `Crawl4AiFallback._crawl` writes its markdown, the path gets stashed on `ChainTrace.crawl4ai_artifacts`. `Crawl4AiPageSource` in the Code & Data enricher reads that path first, so the publisher page is fetched at most once per paper.

**Ollama boot** — `OllamaRunner` submits an sbatch job on first invocation, polls for readiness, then caches the endpoint. Idle jobs time out; next call re-boots.
