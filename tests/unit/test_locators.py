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
