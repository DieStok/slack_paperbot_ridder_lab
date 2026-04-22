"""Live integration tests for the full DOI-first chain.

Selected with `pytest -m live`. One parametrized test covers all 7 real-world
URLs (the 6 from the fyi-papers channel + the Baek et al. Science fixture
pick). Each URL must produce a valid PaperMetadata with the expected DOI/id.

Failure modes we *want* to catch:
  - CrossRef schema drift (title turns into a string instead of a list, etc.)
  - Publisher URL rewrites (Nature, Cell) breaking a locator
  - A resolver silently returning None when upstream 5xx's briefly

To run:
  uv run pytest -m live
"""

from __future__ import annotations

import pytest

from src.diagnostics import ChainTrace
from src.extractors import resolve


CASES = [
    pytest.param(
        "https://www.nature.com/articles/s41586-026-10326-9",
        {"doi": "10.1038/s41586-026-10326-9",
         "title_substr": "multiomics and deep learning",
         "min_authors": 15},
        id="nature",
    ),
    pytest.param(
        "https://www.cell.com/cell/fulltext/S0092-8674(26)00174-1",
        {"doi": "10.1016/j.cell.2026.02.009",
         "title_substr": "minimal cell",
         "min_authors": 5},
        id="cell",
    ),
    pytest.param(
        "https://www.sciencedirect.com/science/article/pii/S2405471226000165",
        {"doi": "10.1016/j.cels.2026.101534",
         "title_substr": "foundation models",
         "min_authors": 1},
        id="sciencedirect",
    ),
    pytest.param(
        "https://www.science.org/doi/10.1126/science.abj8754",
        {"doi": "10.1126/science.abj8754",
         "title_substr": "three-track neural network",
         "min_authors": 20},
        id="science",
    ),
    pytest.param(
        "https://academic.oup.com/bioinformatics/advance-article/doi/"
        "10.1093/bioinformatics/btag109/8513493",
        {"doi": "10.1093/bioinformatics/btag109",
         "title_substr": "antibody",
         "min_authors": 3},
        id="oup_bioinformatics",
    ),
    pytest.param(
        "https://doi.org/10.64898/2026.04.04.715328",
        {"doi": "10.64898/2026.04.04.715328",
         "title_substr": "genetic background",
         "min_authors": 5},
        id="biorxiv_new_prefix",
    ),
    pytest.param(
        "https://arxiv.org/abs/2604.01949",
        {"arxiv_id": "2604.01949",
         "title_substr": "annbatch",
         "min_authors": 3},
        id="arxiv",
    ),
    # Regression: Cell Genomics PII with a letter in the ISSN body (2666-979X)
    # used to break the PII regex. ChromBERT, posted to fyi-papers on 2026-04-17.
    pytest.param(
        "https://www.cell.com/cell-genomics/fulltext/S2666-979X(25)00386-6",
        {"doi": "10.1016/j.xgen.2025.101130",
         "title_substr": "chrombert",
         "min_authors": 5},
        id="cell_genomics_pii_with_letter",
    ),
]


@pytest.mark.live
@pytest.mark.parametrize("url, expected", CASES)
def test_chain_resolves_real_url(url, expected):
    trace = ChainTrace(url=url)
    meta = resolve(url, trace=trace)

    assert meta is not None, f"chain returned None for {url}; steps={trace.steps}"
    assert meta.is_valid(), f"metadata incomplete for {url}: {meta}"

    assert expected["title_substr"].lower() in (meta.title or "").lower(), (
        f"title mismatch for {url}: got {meta.title!r}"
    )
    assert len(meta.authors) >= expected["min_authors"], (
        f"too few authors for {url}: {len(meta.authors)}"
    )
    if "doi" in expected:
        assert meta.doi == expected["doi"]
    if "arxiv_id" in expected:
        assert meta.arxiv_id == expected["arxiv_id"]

    # Every case should produce a real abstract (>200 chars) in 2026.
    assert meta.abstract and len(meta.abstract) > 200, (
        f"abstract missing/short for {url}: {meta.abstract!r}"
    )

    # Chain trace sanity
    assert trace.producing_step is not None
    assert trace.total_s > 0
