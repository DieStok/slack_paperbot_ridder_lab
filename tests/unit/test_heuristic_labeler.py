"""Heuristic labeler — tag-prefix + sentence-window rules."""

from __future__ import annotations

from src.enrichers.heuristic_labeler import HeuristicLabeler
from src.enrichers.patterns import classify, extract_from_text


def test_tag_prefix_labels_url():
    text = "We release everything. GitHub: https://github.com/org/repo"
    links = extract_from_text(text)
    labels = HeuristicLabeler().label(text, links)
    # Tag-prefix rule on code links: label is the tag itself, canonicalized
    target = next(l for l in links if l.platform == 'github')
    assert labels[target.url] == 'GitHub'


def test_sentence_window_labels_data_link():
    text = (
        "... We describe the pre-processing in detail. "
        "Data are available at https://doi.org/10.5281/zenodo.12345 for reproducibility."
    )
    links = extract_from_text(text)
    labels = HeuristicLabeler().label(text, links)
    target = next(l for l in links if l.platform == 'zenodo')
    assert labels[target.url] == 'Data'


def test_arxiv_style_multi_label_line():
    text = (
        "Resources: "
        "GitHub: https://github.com/org/repo; "
        "HuggingFace: https://huggingface.co/org/model; "
        "Zenodo: https://doi.org/10.5281/zenodo.98765"
    )
    links = extract_from_text(text)
    labels = HeuristicLabeler().label(text, links)
    assert labels == {
        "https://github.com/org/repo": "GitHub",
        "https://huggingface.co/org/model": "HuggingFace",
        "https://doi.org/10.5281/zenodo.98765": "Zenodo",
    }


def test_unlabeled_when_no_rule_fires():
    text = "We cite prior work; see https://github.com/org/repo in passing."
    links = extract_from_text(text)
    labels = HeuristicLabeler().label(text, links)
    # Neither tag-prefix nor sentence-window fires here.
    assert labels[links[0].url] is None
