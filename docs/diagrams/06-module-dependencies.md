# Module dependency graph

Package-level view — which top-level module imports which. Arrows point from importer → imported. Optional dependencies (guarded by try/except ImportError) are dashed.

```mermaid
flowchart TB
    RUN[run.py] --> BOT[src/bot.py]

    BOT --> URLP[src/url_processor.py]
    BOT --> SLACK[src/slack_client.py]
    BOT --> FMT[src/formatters]
    BOT --> DRY[src/dryrun]
    BOT --> DIAG[src/diagnostics.py]
    BOT --> UTILS[src/utils]

    URLP --> EXT[src/extractors]
    URLP --> DIAG

    EXT --> LOC[extractors/locators]
    EXT --> RES[extractors/resolvers]
    EXT --> ENR[src/enrichers]
    EXT --> BASE[extractors/base_extractor.py]
    EXT -.->|optional| FB[src/fallback]

    ENR --> ENRS[enrichers/sources]
    ENR --> LABP[patterns / validator /<br/>heuristic_labeler]
    ENR -.->|optional| LLMLAB[enrichers/llm_labeler]

    ENRS -.->|optional<br/>reuses fallback| FB

    FB --> LLM[src/llm]
    LLMLAB --> LLM

    LLM --> SCHE[llm/schemas.py]
    LLM --> OCL[llm/ollama_client.py]
    LLM --> ORN[llm/ollama_runner.py]

    FMT --> CITE[formatters/citation_formatter.py]
    FMT --> SLFMT[formatters/slack_formatter.py]
    FMT --> MPR[formatters/multipaper_renderer.py]
    FMT --> HTMLFMT[formatters/html_formatter.py]

    SLFMT --> DIAG
    MPR --> SLFMT

    DRY --> HTMLFMT
    DRY --> DIAG

    EXT --> MODELS[src/models/paper_metadata.py]
    ENR --> MODELS
    FMT --> MODELS
    FB --> MODELS

    style FB stroke-dasharray: 5 5
    style LLMLAB stroke-dasharray: 5 5
    style LLM stroke-dasharray: 5 5
```

**Optional extras** (`pip install -e '.[fallback]'`):
- `src/fallback/` — crawl4ai + LLM metadata path
- `src/llm/` — OllamaClient, schemas, sbatch runner
- `src/enrichers/llm_labeler.py` — optional label upgrade for data links

**Hard deps** — everything else in `src/` is required by the baseline install (`pip install -e '.[dev]'`).
