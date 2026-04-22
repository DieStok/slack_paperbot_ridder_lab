"""LinkPattern registry tests — classification + normalization."""

from __future__ import annotations

import pytest

from src.enrichers.patterns import classify, extract_from_text


@pytest.mark.parametrize("url, platform, kind, normalized", [
    ("https://github.com/org/repo", "github", "code", "https://github.com/org/repo"),
    ("https://github.com/org/repo/tree/main/src", "github", "code", "https://github.com/org/repo"),
    ("http://www.github.com/ORG/Repo", "github", "code", "https://github.com/ORG/Repo"),

    ("https://gitlab.com/user/proj", "gitlab", "code", "https://gitlab.com/user/proj"),
    # GitLab sub-path under `/-/` gets stripped to the repo root
    ("https://gitlab.com/group/subgroup/repo/-/commit/abc", "gitlab", "code",
     "https://gitlab.com/group/subgroup/repo"),

    ("https://bitbucket.org/org/repo", "bitbucket", "code", "https://bitbucket.org/org/repo"),
    ("https://codeberg.org/org/repo", "codeberg", "code", "https://codeberg.org/org/repo"),

    ("https://huggingface.co/openai/gpt", "huggingface", "data", "https://huggingface.co/openai/gpt"),
    ("https://hf.co/openai/gpt/tree/main", "huggingface", "data",
     "https://huggingface.co/openai/gpt"),
    ("https://huggingface.co/datasets/org/ds", "huggingface", "data",
     "https://huggingface.co/datasets/org/ds"),

    ("https://zenodo.org/record/12345",       "zenodo", "data",
     "https://doi.org/10.5281/zenodo.12345"),
    ("https://doi.org/10.5281/zenodo.12345",  "zenodo", "data",
     "https://doi.org/10.5281/zenodo.12345"),
    ("https://zenodo.org/records/98765",      "zenodo", "data",
     "https://doi.org/10.5281/zenodo.98765"),

    ("https://osf.io/abc12",                  "osf", "data", "https://osf.io/abc12"),
])
def test_classify_known_platforms(url, platform, kind, normalized):
    cl = classify(url)
    assert cl is not None, f"{url!r} should classify"
    assert cl.platform == platform
    assert cl.kind == kind
    assert cl.url == normalized
    assert cl.pattern.platform == platform
    # Validation flag: code + HF → True, DOI-based → False
    if platform in ('zenodo', 'figshare', 'dryad', 'osf', 'synapse'):
        assert cl.pattern.validate is False
    else:
        assert cl.pattern.validate is True


@pytest.mark.parametrize("url", [
    "https://example.com/some/paper",
    "https://nature.com/articles/xxx",
    "https://doi.org/10.1038/foo",         # DOI but not zenodo-shaped
    "https://huggingface.co/topleveluser",  # missing repo slug
])
def test_classify_unknown_urls_return_none(url):
    assert classify(url) is None


def test_extract_from_text_preserves_order_and_dedupes():
    text = """
    Code: https://github.com/org/repo (main line)
    We also uploaded weights to https://huggingface.co/org/model and
    backed up everything at https://doi.org/10.5281/zenodo.12345 .
    We link the repo again at https://github.com/org/repo for clarity.
    """
    links = extract_from_text(text)
    # 3 distinct URLs, GitHub duplicate dropped, preserving first-seen order
    assert [l.platform for l in links] == ['github', 'huggingface', 'zenodo']
    assert len(links) == 3
