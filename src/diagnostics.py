"""Diagnostics / chain-trace data carried through the resolver pipeline.

Populated by `DoiResolverExtractor.extract()`. Surfaced either as a compact
Slack context-block footer (when `diagnostic_output: true` in config) or as an
expandable panel in dry-run HTML reports.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class StepTiming:
    """One step in the resolver chain and how it fared."""

    step: str                 # 'locator:nature' | 'crossref' | 'ncbi' | 'openalex' |
                              # 'europepmc' | 'legacy_html:nature' | 'crawl4ai' | 'llm' | ...
    start_ts: float
    end_ts: float
    outcome: str              # 'hit' | 'miss' | 'error' | 'skip'
    detail: str = ""          # e.g., "HTTP 200", "PMID 41951735", "timeout", "disabled by config"

    @property
    def duration_s(self) -> float:
        return self.end_ts - self.start_ts


@dataclass
class UpgradeAvailable:
    """One entry per dependency whose newer version could be pulled in."""

    package: str              # 'crawl4ai', 'ollama' (python client), 'ollama-server', 'playwright'
    installed_version: str
    latest_version: str
    upgrade_cmd: str          # e.g., "uv pip install -U 'crawl4ai>=0.9.0'"
    source: str               # 'PyPI' | 'GitHub Releases' | 'Ollama API /api/version'


@dataclass
class ChainTrace:
    """The provenance of one extraction attempt.

    Mutable during the pipeline (resolvers append steps via time_step).
    """

    url: str
    identifier_kind: Optional[str] = None    # 'doi' | 'arxiv' | None
    identifier_value: Optional[str] = None
    steps: List[StepTiming] = field(default_factory=list)
    producing_step: Optional[str] = None     # which step yielded PaperMetadata that survived
    crawl4ai_artifacts: List[str] = field(default_factory=list)
    llm_request_tokens: Optional[int] = None
    llm_response_tokens: Optional[int] = None
    ollama_cold_start_s: Optional[float] = None
    upgrades_available: List[UpgradeAvailable] = field(default_factory=list)

    @property
    def total_s(self) -> float:
        return sum(s.duration_s for s in self.steps)

    @contextmanager
    def time_step(self, step: str):
        """Context manager that appends one StepTiming at exit.

        The caller sets attributes on the yielded handle (outcome, detail).

        Usage:
            with trace.time_step('crossref') as h:
                ...
                h.outcome = 'hit'
                h.detail = 'HTTP 200'
        """
        handle = _StepHandle(step=step)
        start = time.time()
        try:
            yield handle
        finally:
            end = time.time()
            self.steps.append(StepTiming(
                step=step,
                start_ts=start,
                end_ts=end,
                outcome=handle.outcome or 'miss',
                detail=handle.detail or '',
            ))

    def short_summary(self) -> str:
        """One-line human string used in Slack context footer.

        Example: "Resolved via crossref+ncbi  ·  1.9s  ·  DOI 10.1038/s41586-026-10326-9"
        """
        path = self.producing_step or 'unresolved'
        ident = (
            f"  ·  DOI {self.identifier_value}"
            if self.identifier_kind == 'doi' and self.identifier_value
            else f"  ·  arXiv {self.identifier_value}"
            if self.identifier_kind == 'arxiv' and self.identifier_value
            else ""
        )
        return f"Resolved via {path}  ·  {self.total_s:.1f}s{ident}"


class _StepHandle:
    """Mutable handle yielded from ChainTrace.time_step."""

    __slots__ = ('step', 'outcome', 'detail')

    def __init__(self, step: str):
        self.step = step
        self.outcome: Optional[str] = None
        self.detail: Optional[str] = None
