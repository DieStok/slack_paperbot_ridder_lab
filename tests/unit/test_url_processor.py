"""URL extraction / filtering / Slack-format tests. No network."""

from __future__ import annotations

import pytest

from src.url_processor import (
    extract_urls_from_text,
    is_blog_platform,
    is_code_platform,
)


def test_extracts_slack_formatted_urls():
    text = "check this <https://www.nature.com/articles/s41586-026-10326-9|cool paper>"
    assert extract_urls_from_text(text) == [
        "https://www.nature.com/articles/s41586-026-10326-9"
    ]


def test_extracts_plain_urls():
    text = "great paper: https://arxiv.org/abs/2604.01949 you should read it"
    assert extract_urls_from_text(text) == ["https://arxiv.org/abs/2604.01949"]


def test_strips_trailing_punctuation():
    text = "paper here: https://arxiv.org/abs/2604.01949."
    assert extract_urls_from_text(text) == ["https://arxiv.org/abs/2604.01949"]


def test_code_platform_filter():
    assert is_code_platform("https://github.com/some/repo")
    assert is_code_platform("https://gitlab.com/some/repo")
    assert not is_code_platform("https://nature.com/some/paper")


def test_blog_platform_filter():
    assert is_blog_platform("https://medium.com/@user/post")
    assert is_blog_platform("https://substack.com/p/post")
    assert not is_blog_platform("https://www.cell.com/cell/fulltext/S...")


def test_multiple_urls_are_all_returned():
    text = (
        "First <https://arxiv.org/abs/2604.01949|arxiv> then "
        "https://www.nature.com/articles/s41586-026-10326-9"
    )
    urls = extract_urls_from_text(text)
    assert len(urls) == 2
    assert any("arxiv.org" in u for u in urls)
    assert any("nature.com" in u for u in urls)
