# API Testing Strategy: Research Report

**Research prompt:** Dual-suite test strategy for a Python service calling CrossRef, NCBI E-utilities, and arXiv: fast offline unit tests using recorded API responses + `pytest -m live` integration suite hitting real APIs on demand or weekly.

## 1. Fixture-Recording Libraries (2026 state)

**VCR.py** — Actively maintained. Current stable is **8.1.0 (Dec 2025)**. Supports `requests`, `urllib3` v1/v2, `httpx`, `httpcore`, `aiohttp`, `http.client`, `tornado`, `boto3`. Caveat: urllib3 v2 requires Python >=3.10; older v1 support was dropped to address CVEs. Historic `httpx` patching was moved to `httpcore` to fix `ResponseNotRead` errors. ([vcrpy changelog](https://vcrpy.readthedocs.io/en/latest/changelog.html), [installation](https://vcrpy.readthedocs.io/en/latest/installation.html))

**pytest-recording** — The de-facto VCR integration for pytest. Current **0.13.4 (May 2025)**. `pytest-vcr` is obsolete and incompatible with it — uninstall before use. ([GitHub](https://github.com/kiwicom/pytest-recording), [PyPI](https://pypi.org/project/pytest-recording/))
```bash
pip install pytest-recording
```
```python
@pytest.mark.vcr  # cassettes/{module}/{test_name}.yaml
def test_crossref(...): ...
```
Defaults to `record_mode=none` to block stray network calls. Override with `pytest --record-mode=once|new_episodes|rewrite`.

**responses** — Still maintained by Sentry (release Feb 2026). Only mocks `requests`, not `httpx`. Good for simple, hand-written mocks; no cassette format. ([getsentry/responses](https://github.com/getsentry/responses))

**JSON-API-specific tooling** — No mainstream "JSON-only cassette" format has replaced VCR. The closest modern alternatives are `respx` (httpx-native, 3-6× faster than `requests-mock` on large suites, [lundberg/respx](https://github.com/lundberg/respx)) and `pytest-httpx` for httpx users. If you use `requests`, stick with VCR + `responses`.

**Request matching gotchas** — VCR's default matcher is `['method','scheme','host','port','path','query']`. Query-param ordering caused mismatches historically; register a custom matcher that parses with `urllib.parse.parse_qs` and compares as dicts ([vcrpy #299](https://github.com/kevin1024/vcrpy/issues/299), [Advanced Features](https://vcrpy.readthedocs.io/en/latest/advanced.html)). Timestamps/tokens in URLs require `filter_query_parameters` or a custom matcher.

## 2. Recommended workflow

- **Scrub secrets automatically** via `vcr_config` fixture:
  ```python
  @pytest.fixture(scope="module")
  def vcr_config():
      return {
          "filter_headers": ["authorization", "api-key"],
          "filter_query_parameters": ["api_key", "token"],
          "before_record_response": scrub_body,  # for response bodies
      }
  ```
  ([Simon Willison TIL](https://til.simonwillison.net/pytest/pytest-recording-vcr))
- **Record-once, replay-many**: commit cassettes, run CI with default `--record-mode=none`. Re-record with `pytest --record-mode=rewrite` locally, or on a scheduled CI job that commits updated cassettes via PR.
- **Stale detection**: nightly/weekly job runs the live suite (next section). Schema drift (e.g., CrossRef field rename) will fail there first.

## 3. Plain-JSON fixture approach (alternative)

Idiomatic 2026 pattern if you skip VCR: `respx` for httpx or `responses` for requests, loading bodies from `tests/fixtures/*.json`:
```python
@pytest.fixture
def crossref_doi_response():
    return json.loads((FIXTURES / "crossref_10_1038_nature12373.json").read_text())

@pytest.mark.parametrize("fixture_name", ["arxiv_2301", "biorxiv_2024"])
def test_extract(fixture_name, responses):
    body = (FIXTURES / f"{fixture_name}.json").read_text()
    responses.add(responses.GET, URL, body=body, status=200)
```
Gotchas: (a) parametrize IDs must be strings, not Path objects — use filenames; (b) don't load JSON at collection time if files are large — load inside the test or fixture; (c) keep one fixture file per logical response, not per test, to avoid drift.

## 4. Live-test markers

**`pyproject.toml`:**
```toml
[tool.pytest.ini_options]
markers = ["live: hits real external APIs (deselected by default)"]
addopts = "-m 'not live'"
```
Then `pytest` skips live, `pytest -m live` runs only them. ([pytest custom markers](https://docs.pytest.org/en/stable/example/markers.html))

**Weekly CI** (GitHub Actions):
```yaml
on:
  schedule:
    - cron: '0 9 * * 1'  # Mondays 09:00 UTC
  workflow_dispatch:
jobs:
  live:
    steps:
      - run: pytest -m live --maxfail=3
```

**Throttling/cost control**: use `pytest-xdist` with `-n 1` to serialize; add an `autouse` fixture that `time.sleep(0.1)` between live calls (CrossRef requests ≤50/sec with mailto; NCBI 3/sec without API key, 10/sec with). Cache per-DOI fixtures in `tests/fixtures/live_snapshots/` so reruns don't re-hit. Fail loud on schema drift by asserting on required fields rather than full-body equality.

---

**Recommendation for this project** (`src/extractors/` uses `requests` via `utils/http_client.py`): adopt `pytest-recording` + VCR for the offline suite (cassettes in `tests/cassettes/`), keep a small set of hand-curated JSON fixtures in `tests/fixtures/` for the formatter/citation tests that don't need full HTTP, and add a `@pytest.mark.live` suite that exercises one representative URL per publisher weekly.

## Sources
- [kiwicom/pytest-recording (GitHub)](https://github.com/kiwicom/pytest-recording)
- [pytest-recording on PyPI](https://pypi.org/project/pytest-recording/)
- [vcrpy 8.0 docs](https://vcrpy.readthedocs.io/)
- [vcrpy Advanced Features / custom matchers](https://vcrpy.readthedocs.io/en/latest/advanced.html)
- [vcrpy issue #299 — query param ordering](https://github.com/kevin1024/vcrpy/issues/299)
- [Simon Willison — Using VCR with pytest-recording](https://til.simonwillison.net/pytest/pytest-recording-vcr)
- [Redacting secrets from VCR cassettes](https://imoskvin.com/blog/redacting-vcrpy-cassettes/)
- [getsentry/responses](https://github.com/getsentry/responses)
- [lundberg/respx](https://github.com/lundberg/respx)
- [pytest custom markers docs](https://docs.pytest.org/en/stable/example/markers.html)
- [pytest parametrize docs](https://docs.pytest.org/en/stable/example/parametrize.html)
- [GitHub Actions scheduled workflows](https://oneuptime.com/blog/post/2025-12-20-scheduled-workflows-cron-github-actions/view)
