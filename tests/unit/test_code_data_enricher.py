"""CodeDataEnricher orchestration — blocklist + disabled-platform filtering."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Tuple

import pytest

from src.diagnostics import ChainTrace
from src.enrichers.code_data_enricher import CodeDataEnricher
from src.enrichers.heuristic_labeler import HeuristicLabeler
from src.enrichers.patterns import ClassifiedLink, classify
from src.enrichers.sources._base import LinkSource
from src.enrichers.validator import LinkValidator
from src.models.paper_metadata import PaperMetadata


class _StubSource(LinkSource):
    """Fake source that returns pre-canned classified links + their raw text."""

    name = 'stub'

    def __init__(self, urls: List[str], raw_text: str = ''):
        self._urls = urls
        self._raw = raw_text

    def find(self, meta, trace) -> Tuple[Optional[str], List[Tuple[ClassifiedLink, str]]]:
        out: List[Tuple[ClassifiedLink, str]] = []
        for u in self._urls:
            cl = classify(u)
            if cl:
                out.append((cl, self._raw))
        return (self.name, out) if out else (None, [])


class _StubValidator(LinkValidator):
    """Validator that always says alive; never touches the network."""

    def __init__(self):
        # Deliberately skip the parent __init__ so we don't touch diskcache.
        self._cache = None

    def is_alive(self, link):
        return True


@pytest.fixture
def meta():
    return PaperMetadata(
        title="Attention Is All You Need",
        authors=["Ashish Vaswani", "Noam Shazeer"],
        abstract="Transformer.",
        doi=None,
        url="https://arxiv.org/abs/1706.03762",
        publisher="arxiv",
        publication_date="2017-06-12",
        arxiv_id="1706.03762",
    )


def test_blocklist_filters_infrastructure_and_framework_repos(meta):
    """Regression: users reported `github.com/dginev/ar5iv` and
    `github.com/tensorflow/tensor2tensor` appearing on the Transformer paper.
    Blocklist now removes both while keeping the paper's real repo.
    """
    src = _StubSource(
        urls=[
            "https://github.com/dginev/ar5iv",                   # ar5iv renderer
            "https://github.com/tensorflow/tensor2tensor",       # generic framework
            "https://github.com/openai/paper-reference-impl",    # real paper repo
        ],
        raw_text="Code available at github.com/openai/paper-reference-impl",
    )
    enricher = CodeDataEnricher(
        sources=[src],
        validator=_StubValidator(),
        heuristic_labeler=HeuristicLabeler(),
        blocklist_urls=[
            "https://github.com/dginev/ar5iv",
            "https://github.com/tensorflow/tensor2tensor",
        ],
    )
    changed = enricher.enrich(meta)
    assert changed is True
    urls = [l.url for l in meta.external_links]
    assert "https://github.com/dginev/ar5iv" not in urls
    assert "https://github.com/tensorflow/tensor2tensor" not in urls
    assert "https://github.com/openai/paper-reference-impl" in urls


def test_blocklist_case_insensitive_with_trailing_slash(meta):
    src = _StubSource(urls=["https://github.com/Dginev/Ar5iv/"])
    enricher = CodeDataEnricher(
        sources=[src],
        validator=_StubValidator(),
        heuristic_labeler=HeuristicLabeler(),
        blocklist_urls=["https://github.com/dginev/ar5iv"],
    )
    changed = enricher.enrich(meta)
    # Only one link, and it's in the blocklist → filtered out → no change.
    assert changed is False
    assert meta.external_links == []


def test_platform_flags_override_blocklist(meta):
    """Disabling a whole platform beats individual blocklist entries."""
    src = _StubSource(urls=["https://github.com/legit/paper-repo"])
    enricher = CodeDataEnricher(
        sources=[src],
        validator=_StubValidator(),
        heuristic_labeler=HeuristicLabeler(),
        platform_flags={"github": False},
    )
    changed = enricher.enrich(meta)
    assert changed is False
    assert meta.external_links == []


def test_empty_blocklist_means_no_filtering(meta):
    src = _StubSource(urls=["https://github.com/tensorflow/tensor2tensor"])
    enricher = CodeDataEnricher(
        sources=[src],
        validator=_StubValidator(),
        heuristic_labeler=HeuristicLabeler(),
        blocklist_urls=[],   # explicitly empty
    )
    assert enricher.enrich(meta) is True
    assert meta.external_links[0].url == "https://github.com/tensorflow/tensor2tensor"
