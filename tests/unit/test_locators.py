"""URL pattern → identifier, for every locator that doesn't require network.

The Cell and ScienceDirect locators call CrossRef's alt-id search, so they're
covered in `tests/integration/test_end_to_end.py` (live-marked) rather than
re-mocked here; that keeps the unit suite fast and dependency-free.
"""

from __future__ import annotations

import pytest

from src.extractors.locators import (
    ArxivLocator,
    BiorxivLocator,
    CellLocator,
    GenericDoiLocator,
    NatureLocator,
    OupLocator,
    ScienceLocator,
)


@pytest.mark.parametrize(
    "url, locator_cls, expected_kind, expected_value",
    [
        # Nature — DOI derivable from URL alone, no HTTP needed.
        (
            "https://www.nature.com/articles/s41586-026-10326-9",
            NatureLocator, "doi", "10.1038/s41586-026-10326-9",
        ),
        (
            "https://www.nature.com/articles/s41587-025-01234-5",
            NatureLocator, "doi", "10.1038/s41587-025-01234-5",
        ),
        # Science — DOI after /doi/ or /doi/full/
        (
            "https://www.science.org/doi/10.1126/science.abj8754",
            ScienceLocator, "doi", "10.1126/science.abj8754",
        ),
        (
            "https://www.science.org/doi/full/10.1126/science.ade2574",
            ScienceLocator, "doi", "10.1126/science.ade2574",
        ),
        # Oxford — strip trailing numeric manuscript id; then fall-through variant
        (
            "https://academic.oup.com/bioinformatics/advance-article/doi/"
            "10.1093/bioinformatics/btag109/8513493",
            OupLocator, "doi", "10.1093/bioinformatics/btag109",
        ),
        # Classic bioRxiv 10.1101 with /content/ path + version suffix
        (
            "https://www.biorxiv.org/content/10.1101/2024.01.02.573745v2",
            BiorxivLocator, "doi", "10.1101/2024.01.02.573745",
        ),
        # New preprint-registrar 10.64898 prefix on biorxiv.org itself
        (
            "https://www.biorxiv.org/content/10.64898/2026.04.04.715328",
            BiorxivLocator, "doi", "10.64898/2026.04.04.715328",
        ),
        # arXiv — returns arxiv kind (not DOI)
        (
            "https://arxiv.org/abs/2604.01949",
            ArxivLocator, "arxiv", "2604.01949",
        ),
        (
            "https://arxiv.org/pdf/2604.01949v2",
            ArxivLocator, "arxiv", "2604.01949",
        ),
    ],
)
def test_locator_url_pattern(url, locator_cls, expected_kind, expected_value):
    loc = locator_cls()
    assert loc.matches(url)
    ident = loc.locate(url)
    assert ident is not None, f"{locator_cls.__name__} returned None for {url}"
    assert ident.kind == expected_kind
    assert ident.value == expected_value
    assert ident.source_url == url


@pytest.mark.parametrize("url, expected_doi", [
    ("https://doi.org/10.1038/s41586-026-10326-9", "10.1038/s41586-026-10326-9"),
    # New preprint-registrar prefix posted as a bare doi.org link
    ("https://doi.org/10.64898/2026.04.04.715328", "10.64898/2026.04.04.715328"),
])
def test_generic_doi_matches_bare_doi_link(url, expected_doi):
    loc = GenericDoiLocator()
    assert loc.matches(url)
    ident = loc.locate(url)
    assert ident is not None
    assert ident.kind == "doi"
    assert ident.value == expected_doi


class _FakeCrossrefForCell:
    """Minimal stub — the CellLocator only calls `.search_alt_id(pii, issn=...)`
    so we can pre-seed what CrossRef would have returned."""

    def __init__(self, *, issn_scoped: dict, unscoped: dict):
        self._issn_scoped = issn_scoped
        self._unscoped = unscoped
        self.calls: list = []

    def search_alt_id(self, pii: str, issn=None):
        self.calls.append((pii, issn))
        if issn is not None:
            return self._issn_scoped.get((pii, issn))
        return self._unscoped.get(pii)


def test_cell_locator_accepts_pii_with_letter_in_issn_body():
    """Cell Genomics PIIs embed the ISSN `2666-979X`; the non-digit `X` used
    to break the PII regex. Regression test for the ChromBERT case where
    `https://www.cell.com/cell-genomics/fulltext/S2666-979X(25)00386-6`
    silently fell through to `resolve-fail`."""
    url = "https://www.cell.com/cell-genomics/fulltext/S2666-979X(25)00386-6"
    fake = _FakeCrossrefForCell(
        issn_scoped={("S2666979X25003866", "2666-979X"): "10.1016/j.xgen.2025.101130"},
        unscoped={},
    )
    loc = CellLocator(fake)
    ident = loc.locate(url)
    assert ident is not None, "Cell Genomics PII must resolve"
    assert ident.kind == "doi"
    assert ident.value == "10.1016/j.xgen.2025.101130"
    assert fake.calls == [("S2666979X25003866", "2666-979X")]


def test_cell_locator_retries_unscoped_when_issn_search_misses():
    """CrossRef's alternative-id index is not always ISSN-tight for Cell-
    family records; when the ISSN-scoped query misses, the locator retries
    unscoped. Confirmed behavior needed for ChromBERT-class URLs."""
    url = "https://www.cell.com/cell-genomics/fulltext/S2666-979X(25)00386-6"
    fake = _FakeCrossrefForCell(
        issn_scoped={},    # ISSN-scoped misses
        unscoped={"S2666979X25003866": "10.1016/j.xgen.2025.101130"},
    )
    loc = CellLocator(fake)
    ident = loc.locate(url)
    assert ident is not None
    assert ident.value == "10.1016/j.xgen.2025.101130"
    assert fake.calls[0] == ("S2666979X25003866", "2666-979X")   # scoped attempt first
    assert fake.calls[1] == ("S2666979X25003866", None)           # unscoped retry


def test_oup_no_doi_in_path_returns_none():
    """`/article-abstract/<vol>/<issue>/<page>/<manuscript>` has no DOI to find.
    These URLs fall through to crawl4ai fallback in Phase 2."""
    loc = OupLocator()
    url = "https://academic.oup.com/nar/article-abstract/52/5/2345/7008322"
    assert loc.matches(url)
    assert loc.locate(url) is None


@pytest.mark.parametrize("url", [
    "https://example.com/some/paper",
    "https://github.com/user/repo",
    "https://blog.example.com/post",
])
def test_locators_dont_claim_non_publisher_urls(url):
    for locator in (NatureLocator(), ScienceLocator(), OupLocator(),
                    BiorxivLocator(), ArxivLocator()):
        assert not locator.matches(url)
