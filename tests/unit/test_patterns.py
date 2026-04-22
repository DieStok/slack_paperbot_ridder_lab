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


@pytest.mark.parametrize("url", [
    # HuggingFace documentation / site paths — NOT models/datasets/spaces
    "https://huggingface.co/docs/hub",
    "https://huggingface.co/docs/transformers/index",
    "https://huggingface.co/blog/my-post",
    "https://huggingface.co/learn/nlp-course",
    "https://huggingface.co/chat/settings",
    "https://huggingface.co/pricing",
    "https://huggingface.co/welcome",
    "https://huggingface.co/models",              # browse page, not a repo
    "https://huggingface.co/datasets",            # browse page
    "https://huggingface.co/spaces",              # browse page
    "https://huggingface.co/tasks/token-classification",
    "https://huggingface.co/papers/2406.01234",

    # GitHub site paths (not repos)
    "https://github.com/features",
    "https://github.com/pricing",
    "https://github.com/enterprise",
    "https://github.com/topics/machine-learning",
    "https://github.com/orgs/someorg",
    "https://github.com/trending/python",
    "https://github.com/marketplace/actions/foo",

    # GitLab site paths
    "https://gitlab.com/explore/projects",
    "https://gitlab.com/users/someone/projects",

    # Bitbucket marketing
    "https://bitbucket.org/product",
    "https://bitbucket.org/pricing",
])
def test_reserved_site_paths_are_rejected(url):
    """Regression — see user report in #ce:work session: the enricher
    surfaced `huggingface.co/docs/hub` as a 'data' link. Classifier now
    rejects reserved first-path segments across every code/data platform.
    """
    assert classify(url) is None, f"{url!r} should not classify as a repo/model/dataset"


@pytest.mark.parametrize("url, platform", [
    # Real HuggingFace content URLs still pass after the reserved-path filter
    ("https://huggingface.co/openai/gpt-2", "huggingface"),
    ("https://huggingface.co/datasets/anthropic/hh-rlhf", "huggingface"),
    ("https://huggingface.co/spaces/stabilityai/stable-diffusion", "huggingface"),
    # Real GitHub content URLs still pass
    ("https://github.com/openai/gpt-2", "github"),
    ("https://github.com/microsoft/DeepSpeed", "github"),
])
def test_real_content_still_classifies(url, platform):
    cl = classify(url)
    assert cl is not None
    assert cl.platform == platform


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
