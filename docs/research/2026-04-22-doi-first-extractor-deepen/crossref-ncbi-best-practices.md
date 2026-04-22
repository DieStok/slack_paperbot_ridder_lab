# CrossRef + NCBI E-utilities Integration Guide (2026)

**Research prompt:** Current best practices for using CrossRef REST API and NCBI E-utilities from a Python service that resolves academic paper metadata from DOIs. Specifically: polite-pool headers, rate limits, PII lookups, abstract handling, reliability patterns.

## 1. CrossRef

**Polite pool (still the standard in 2026).** No auth tokens; identify via User-Agent with a contact mailto. Format recommended by CrossRef docs:

```
User-Agent: YourApp/1.0 (https://example.org; mailto:you@example.org)
```

Alternatively pass `?mailto=you@example.org` as a query param. Polite-pool users get routed to a separate, less-congested backend with better latency and priority during load spikes. No recent auth changes — the Metadata Plus paid tier exists but is unnecessary for a low-volume bot. Docs: https://api.crossref.org/swagger-ui/index.html and https://www.crossref.org/documentation/retrieve-metadata/rest-api/tips-for-using-the-crossref-rest-api/

**Rate limits.** CrossRef does not publish hard numeric limits for the public/polite pools; they use dynamic limits returned on every response:

- `X-Rate-Limit-Limit`: max requests allowed in the interval (often ~50)
- `X-Rate-Limit-Interval`: window length (e.g. `1s`)

Compute `allowed/interval` and throttle locally. Honor 429 with exponential backoff. The anonymous pool sees much more aggressive throttling during heavy load.

**`works/{doi}` reliability.** Common failure modes: 404 for DOIs registered <1–24h ago (CrossRef indexes asynchronously), transient 503/504 during deposit spikes. `GET /works?filter=doi:10.xxxx/yyy` rarely helps when `works/{doi}` 404s — it queries the same index. Better fallback: DOI content negotiation (`curl -LH "Accept: application/vnd.citationstyles.csl+json" https://doi.org/<doi>`) which hits the registration agency directly and often works before CrossRef's search index catches up.

**PII → DOI via alternative-id.** Syntax: `GET /works?filter=alternative-id:S0092867424001234&rows=1`. Strip dots from PIIs (`S0092-8674(24)01234-5` → `S0092867424012345`); CrossRef's matching is punctuation-insensitive in practice but cleaner input is more reliable. Some Cell Press records still store PII in `alternative-id` rather than as the primary ID, so this path is required for pre-DOI-resolution Elsevier links.

**Abstract.** Present in ~60–70% of records, wrapped in JATS XML (`<jats:p>`, `<jats:sec>`, etc.). Cleanest strip: `lxml` with `etree.tostring(method="text")`, or for dependency-light code: `BeautifulSoup(abstract, "lxml-xml").get_text(" ", strip=True)`. Avoid regex-stripping tags — JATS has entities and nested structured abstracts.

**JSON gotchas.** `title` is always a list (take `[0]`). Dates are `issued.date-parts: [[2025, 3, 14]]` — nested list, year-only is `[[2025]]`. Authors: `given`/`family`/`sequence`, sometimes `name` only (consortia). Always guard every field.

**Second-tier fallbacks.** OpenAlex (`api.openalex.org/works/doi:<doi>`, no key needed, richer affiliations, same polite-pool mailto convention) and Europe PMC (`europepmc.org/webservices/rest/search?query=DOI:<doi>&resultType=core&format=json`) — Europe PMC particularly good for abstracts when CrossRef has none.

## 2. NCBI E-utilities

**`tool=` and `email=`.** Both strongly recommended, not enforced, in 2026. NCBI contacts you before blocking if behavior looks abusive — without them you get blocked silently.

**API key.** 3 rps → 10 rps. Free, obtain via NCBI account → Settings → API Key Management. Worth it even for low volume — 10-minute setup, and it future-proofs against traffic bursts. Pass as `&api_key=...`.

**DOI lookup in one step.** Yes — skip esearch:
```
efetch.fcgi?db=pubmed&id=<PMID>&retmode=xml
```
requires a PMID, but for DOI you can use the ID converter:
```
https://www.ncbi.nlm.nih.gov/pmc/utils/idconv/v1.0/?ids=<doi>&format=json&tool=...&email=...
```
returns PMID + PMCID in one call, then one `efetch`. This avoids esearch's looser rate accounting.

**429/500 behavior.** 429 is rare; NCBI prefers silent throttling or IP-level blocks. 500s are moderately common during 9am-5pm ET. Exponential backoff with retry 3–4×.

**Structured abstracts.** Iterate `<AbstractText>` elements; each may have a `Label` attribute (BACKGROUND, METHODS, RESULTS, CONCLUSIONS). Join as `f"{label}: {text}"` per section, separated by `\n\n`. Unlabeled: concatenate text nodes with single space.

**PMC full-text.** Use only when the paper has a PMCID and you need beyond-abstract content (figures, methods). For a metadata bot, abstract + citation is sufficient — skip PMC.

## 3. Reliability Patterns

**Retry with jitter.** `tenacity` with `wait_exponential_jitter(initial=1, max=30)`, 4 attempts, retry on 429/500/502/503/504 + connection errors. Honor `Retry-After` on 429.

**Caching.** By DOI, TTL 30–90 days (metadata rarely changes post-publication). `diskcache` is the sweet spot for a cron bot — zero infra, survives restarts, faster than re-hitting the API. Redis only if running multi-process or distributed.

**Circuit breaker.** Not worth it for this bot. Both services have high availability, your traffic is low, and a cron-scheduled pipeline can simply fail that run and retry next tick. Circuit breakers matter for synchronous user-facing request paths, not batch enrichment.
