"""ChainTrace timing + short_summary formatter tests."""

from __future__ import annotations

import time

from src.diagnostics import ChainTrace


def test_time_step_records_outcome_and_detail():
    t = ChainTrace(url="https://example.com")
    with t.time_step("locator:nature") as h:
        h.outcome = "hit"
        h.detail = "doi=10.1038/x"
    assert len(t.steps) == 1
    s = t.steps[0]
    assert s.step == "locator:nature"
    assert s.outcome == "hit"
    assert s.detail == "doi=10.1038/x"
    assert s.duration_s >= 0


def test_time_step_defaults_outcome_to_miss_when_not_set():
    t = ChainTrace(url="https://example.com")
    with t.time_step("silent_step"):
        pass
    assert t.steps[0].outcome == "miss"


def test_total_s_sums_steps():
    t = ChainTrace(url="https://example.com")
    with t.time_step("a") as h:
        h.outcome = "hit"
        time.sleep(0.01)
    with t.time_step("b") as h:
        h.outcome = "miss"
        time.sleep(0.005)
    assert t.total_s > 0
    assert abs(t.total_s - sum(s.duration_s for s in t.steps)) < 1e-6


def test_short_summary_shape():
    t = ChainTrace(url="https://example.com")
    t.identifier_kind = "doi"
    t.identifier_value = "10.1038/foo"
    t.producing_step = "crossref"
    with t.time_step("crossref") as h:
        h.outcome = "hit"
    summary = t.short_summary()
    assert "crossref" in summary
    assert "10.1038/foo" in summary
