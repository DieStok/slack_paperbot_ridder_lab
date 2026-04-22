"""Validator tests — cache + skip-validation-for-DOI behavior."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.enrichers.patterns import classify
from src.enrichers.validator import LinkValidator


def test_doi_platforms_skip_probing(tmp_path, monkeypatch):
    # Any calls to requests.head in this path would be a bug.
    import requests
    def boom(*a, **kw):
        raise AssertionError("HEAD probe should be skipped for DOI platforms")
    monkeypatch.setattr(requests, 'head', boom)

    v = LinkValidator(cache_dir=tmp_path / 'cache', ttl_days=30, timeout_s=1.0)
    cl = classify("https://doi.org/10.5281/zenodo.12345")
    assert cl is not None
    assert v.is_alive(cl) is True


def test_code_platform_probes_and_caches(tmp_path, monkeypatch):
    import requests

    calls = {"n": 0}
    class _Resp:
        status_code = 200
    def fake_head(url, **kw):
        calls["n"] += 1
        return _Resp()
    monkeypatch.setattr(requests, 'head', fake_head)

    v = LinkValidator(cache_dir=tmp_path / 'cache', ttl_days=30, timeout_s=1.0)
    cl = classify("https://github.com/org/repo")
    assert v.is_alive(cl) is True
    assert v.is_alive(cl) is True   # cached
    assert v.is_alive(cl) is True   # cached
    assert calls["n"] == 1, "HEAD should be cached after first call"


def test_dead_link_is_cached_as_dead(tmp_path, monkeypatch):
    import requests
    class _Resp:
        status_code = 404
    monkeypatch.setattr(requests, 'head', lambda *a, **kw: _Resp())

    v = LinkValidator(cache_dir=tmp_path / 'cache', ttl_days=30, timeout_s=1.0)
    cl = classify("https://github.com/deleted/repo")
    assert v.is_alive(cl) is False


def test_rate_limit_treated_as_alive(tmp_path, monkeypatch):
    # Rate-limit responses indicate liveness, not deadness.
    import requests
    class _Resp:
        status_code = 429
    monkeypatch.setattr(requests, 'head', lambda *a, **kw: _Resp())

    v = LinkValidator(cache_dir=tmp_path / 'cache', ttl_days=30, timeout_s=1.0)
    cl = classify("https://github.com/org/repo")
    assert v.is_alive(cl) is True


def test_connection_error_treated_as_dead(tmp_path, monkeypatch):
    import requests
    def fail(*a, **kw):
        raise requests.ConnectionError("no net")
    monkeypatch.setattr(requests, 'head', fail)

    v = LinkValidator(cache_dir=tmp_path / 'cache', ttl_days=30, timeout_s=1.0)
    cl = classify("https://github.com/org/repo")
    assert v.is_alive(cl) is False
