"""Shared pytest fixtures.

Live tests are marked with `@pytest.mark.live` (or `live_gpu` for the Phase-2
LLM path). Default `pytest` invocation skips them via `addopts = "-m 'not
live and not live_gpu'"` in `pyproject.toml`.
"""

from __future__ import annotations

import pytest


# pytest-recording / VCR.py global config — scrub credentials from cassettes.
@pytest.fixture(scope="module")
def vcr_config():
    return {
        "filter_headers": [
            "authorization",
            "x-api-key",
            "api-key",
            "cookie",
            "set-cookie",
        ],
        "filter_query_parameters": [
            "api_key",
            "token",
            ("mailto", "redacted@example.org"),
        ],
        # Match by method + url (ignore body & headers during replay)
        "match_on": ("method", "scheme", "host", "port", "path", "query"),
    }
