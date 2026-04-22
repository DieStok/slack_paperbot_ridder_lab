# DOI-first extractor chain

The load-bearing abstraction. A URL funnels through **Locators** (URL → identifier), **Resolvers** (identifier → metadata, merged first-hit-wins per field), then **Enrichers** (fill gaps — abstract, code/data links). Legacy HTML scrapers and a crawl4ai+LLM fallback sit on the side, both opt-in.

```mermaid
flowchart TB
    URL[paper URL] --> LOC{Locator<br/>matches domain?}

    subgraph Locators
        NL[NatureLocator]
        CL[CellLocator]
        SD[ScienceDirectLocator]
        SCI[ScienceLocator]
        OUP[OupLocator]
        BR[BiorxivLocator]
        AX[ArxivLocator]
        GD[GenericDoiLocator]
    end

    LOC -->|URL → DOI or arXiv ID| ID[ResolvedIdentifier]

    ID --> RES[Resolver chain<br/>each can_resolve ident<br/>merge first-hit-wins]

    subgraph Resolvers
        CR[CrossrefResolver]
        ARX[ArxivResolver]
        OA[OpenAlexResolver]
        EP[EuropePmcResolver]
        NC[NcbiResolver]
    end

    RES --> META[PaperMetadata<br/>title/authors/abstract/doi/url/date]

    META --> ENR[Enricher chain<br/>fill holes in order]

    subgraph Enrichers
        NCE[NcbiResolver<br/>abstract]
        EPE[EuropePmcResolver<br/>abstract]
        OAE[OpenAlexResolver<br/>abstract]
        CRE[CrossrefResolver<br/>abstract]
        CDE[CodeDataEnricher<br/>external_links]
    end

    ENR --> FULL[fully-populated<br/>PaperMetadata]

    META -.->|if chain fails<br/>and flag set| LEG[Legacy HTML<br/>ArxivExtractor<br/>BiorxivExtractor<br/>NatureExtractor]
    META -.->|last resort<br/>.fallback extra| FB[crawl4ai + LLM<br/>fallback chain]
    LEG -.-> FULL
    FB -.-> FULL

    FULL --> TRACE[ChainTrace<br/>steps, timings, errors,<br/>LLM tokens, GPU info]
```

**Locator registration order** — publisher-specific first, generic DOI last. See `src/extractors/__init__.py::_build_extractor`.

**Resolver order** — `crossref → arxiv → openalex → europepmc → ncbi`. Each one's `can_resolve(ident)` gates participation; fields merge first-hit-wins.

**Enricher order (for abstract)** — `ncbi → europepmc → openalex → crossref`. `CodeDataEnricher` appended when `extractors.code_data_links.enabled: true`.
