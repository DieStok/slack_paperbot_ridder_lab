# Code & Data enrichment

Runs after the shell `PaperMetadata` has been built. Scans three source tiers in order, classifies each discovered URL by platform, validates with a cached HEAD probe, then labels data links via heuristic + optional LLM. Output lands in `meta.external_links`.

```mermaid
flowchart TB
    META[PaperMetadata<br/>from resolver/enricher chain] --> ORCH[CodeDataEnricher.enrich]

    ORCH --> SRC[Walk all configured sources<br/>accumulate links; no short-circuit]

    subgraph Source_tiers["Source tiers"]
        direction LR
        EP[EuropePmcFulltextSource<br/>DOI → PMCID → fullTextXML]
        AR[ArxivAr5ivSource<br/>ar5iv.labs HTML<br/>scoped to ltx_document]
        CR[Crawl4AiPageSource<br/>reuse artifact OR fresh crawl<br/>arxiv.org/pdf → /abs]
    end

    SRC --> EP
    SRC --> AR
    SRC --> CR

    EP --> CLS[patterns.classify<br/>regex per platform]
    AR --> CLS
    CR --> CLS

    subgraph Platforms
        direction LR
        PC[github / gitlab /<br/>bitbucket / codeberg]
        PD[zenodo / huggingface /<br/>figshare / dryad /<br/>osf / synapse]
    end

    CLS --> CL[ClassifiedLink list]
    PC -.-> CL
    PD -.-> CL

    CL --> FLT[filter:<br/>platform_enabled +<br/>blocklist_urls +<br/>reserved_user_slots]
    FLT --> DDP[dedup by URL]
    DDP --> VAL[LinkValidator<br/>HEAD probe<br/>30-day diskcache]

    VAL -->|alive| LAB[labeling]
    VAL -->|dead| X[drop]

    subgraph Labelers
        H[HeuristicLabeler<br/>tag-prefix +<br/>sentence window]
        L[LlmLabeler<br/>Pydantic _LabelBatch<br/>via OllamaClient]
    end

    LAB --> H
    H -->|data links<br/>still unlabeled| L
    L --> CAP[cap per category<br/>code first, data after]
    H --> CAP

    CAP --> OUT[meta.external_links<br/>ExternalLink kind/platform/url/label]
```

**Defaults in `_DEFAULT_BLOCKLIST_URLS`** — ar5iv infra, arXiv infra, and generic framework repos (tensorflow, pytorch, transformers, numpy, etc). Overridable via `extractors.code_data_links.blocklist_urls` in `config/config.yaml`.

**Reserved user slots** — `huggingface.co/docs/*`, `github.com/features`, etc; see `patterns.py::LinkPattern.reserved_user_slots`.

**Trace hooks** — per-tier timings recorded via `trace.time_step('codedata:<name>')`; hard errors appended to `trace.errors` so they surface in the diagnostics footer.
