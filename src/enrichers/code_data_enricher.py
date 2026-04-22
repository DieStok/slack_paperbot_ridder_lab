"""Top-level Code & Data enricher (AbstractEnricher subclass).

Runs after the existing resolver/enricher chain has populated the shell of
`PaperMetadata`. Scans configured source tiers in order; classifies +
validates + labels the discovered URLs; writes the survivors into
`meta.external_links`.

Failure-tolerant: every source is try/except'd; hard errors append to
`ChainTrace.errors` so they surface in the diagnostics footer without
aborting the rest of the extraction chain.
"""

from __future__ import annotations

import time
from typing import List, Optional, Sequence

from ..diagnostics import ChainTrace
from ..extractors.base_extractor import AbstractEnricher
from ..models.paper_metadata import ExternalLink, PaperMetadata
from ..utils.logger import get_logger
from .heuristic_labeler import HeuristicLabeler
from .patterns import ClassifiedLink, platform_enabled
from .sources import LinkSource
from .validator import LinkValidator


class CodeDataEnricher(AbstractEnricher):
    """AbstractEnricher subclass wired into `DoiResolverExtractor._enrichers`."""

    name = 'code_data_links'

    def __init__(
        self,
        *,
        sources: Sequence[LinkSource],
        validator: LinkValidator,
        heuristic_labeler: HeuristicLabeler,
        llm_labeler=None,          # optional; built lazily in src/extractors/__init__
        platform_flags: Optional[dict] = None,
        max_per_category: int = 5,
        blocklist_urls: Optional[Sequence[str]] = None,
    ):
        self._sources = list(sources)
        self._validator = validator
        self._heuristic = heuristic_labeler
        self._llm = llm_labeler
        self._platform_flags = platform_flags or {}
        self._max_per_category = max_per_category
        # Normalize case + trailing slashes so config entries match what
        # `classify()` produces.
        self._blocklist = {
            u.rstrip('/').lower() for u in (blocklist_urls or [])
        }
        self._log = get_logger()

    # AbstractEnricher is not a `ChainTrace`-aware interface in the original
    # design; we still want timings to flow into the trace. The enricher
    # reaches into the `trace` via the ambient context set by the caller —
    # see `DoiResolverExtractor._run_enricher_with_trace` (added if not
    # already present). For now, we accept a plain `PaperMetadata` and read
    # the trace indirectly from `meta.__trace__` if the caller stashed one.
    def enrich(self, meta: PaperMetadata) -> bool:
        # Fast exit: per-config master switch lives upstream. If there are
        # no sources wired in, we have nothing to do.
        if not self._sources:
            return False

        # The orchestrator passes the trace by attaching it to the meta via
        # a private attribute. This keeps the existing AbstractEnricher
        # signature unchanged while letting us record per-tier timings.
        trace: Optional[ChainTrace] = getattr(meta, '_code_data_trace', None)

        all_classified: List[ClassifiedLink] = []
        all_raw_text: List[str] = []        # for the labeler to scan later
        producing: Optional[str] = None

        for src in self._sources:
            with _maybe_time(trace, f'codedata:{src.name}') as h:
                try:
                    tier_name, links_or_text = src.find(meta, trace) if trace is not None else src.find(meta, ChainTrace(url=meta.url or ''))
                except Exception as e:      # noqa: BLE001
                    self._log.warning(f'[codedata:{src.name}] error: {e}')
                    if trace is not None:
                        trace.errors.append(f'codedata:{src.name}: {str(e)[:160]}')
                    if h is not None:
                        h.outcome = 'error'
                        h.detail = str(e)[:120]
                    continue
                # Concrete sources may return either (name, list[ClassifiedLink])
                # OR (name, list[tuple[ClassifiedLink, raw_text_snippet]]). Accept both.
                if not links_or_text:
                    if h is not None:
                        h.outcome = 'miss'
                    continue
                # Normalize: accept list[ClassifiedLink] or list[tuple[ClassifiedLink, str]]
                if isinstance(links_or_text[0], tuple):
                    for cl, raw in links_or_text:
                        all_classified.append(cl)
                        if raw:
                            all_raw_text.append(raw)
                else:
                    all_classified.extend(links_or_text)
                if h is not None:
                    h.outcome = 'hit'
                    h.detail = f'{len(all_classified)} links so far'
                if producing is None:
                    producing = tier_name or src.name
                # Don't short-circuit after first hit — later tiers may add
                # links the first missed. Dedup across tiers happens below.

        if not all_classified:
            return False

        # Filter disabled platforms (config switch) AND the URL blocklist
        # (infrastructure repos like dginev/ar5iv, generic framework repos
        # like tensorflow/tensor2tensor — anything users don't want surfaced).
        filtered: List[ClassifiedLink] = [
            cl for cl in all_classified
            if platform_enabled(cl.platform, self._platform_flags)
            and cl.url.rstrip('/').lower() not in self._blocklist
        ]

        # Dedup (normalized URL keeps first-occurrence order).
        deduped: List[ClassifiedLink] = []
        seen: set[str] = set()
        for cl in filtered:
            if cl.url in seen:
                continue
            seen.add(cl.url)
            deduped.append(cl)

        # Validate: drop dead links.
        alive: List[ClassifiedLink] = []
        for cl in deduped:
            try:
                if self._validator.is_alive(cl):
                    alive.append(cl)
            except Exception as e:          # noqa: BLE001
                self._log.info(f'[validator] {cl.url} error {e}; keeping optimistically')
                alive.append(cl)

        if not alive:
            return False

        # Labels — heuristic first over the concatenated raw text.
        joined_text = '\n'.join(all_raw_text)
        labels = self._heuristic.label(joined_text, alive)

        # Optional LLM labeler: only for DATA links that still have no label.
        unlabeled_data = [cl for cl in alive if cl.kind == 'data' and not labels.get(cl.url)]
        if self._llm and unlabeled_data:
            try:
                llm_labels = self._llm.label_batch(unlabeled_data, raw_text=joined_text, meta=meta, trace=trace)
                for url, label in llm_labels.items():
                    if label:
                        labels[url] = label
            except Exception as e:          # noqa: BLE001
                self._log.warning(f'[llm-labeler] error: {e}')
                if trace is not None:
                    trace.errors.append(f'llm-labeler: {str(e)[:160]}')

        # Sort (code first, data after; preserve within-group order) and cap.
        code = [cl for cl in alive if cl.kind == 'code'][: self._max_per_category]
        data = [cl for cl in alive if cl.kind == 'data'][: self._max_per_category]

        meta.external_links = [
            ExternalLink(kind=cl.kind, platform=cl.platform, url=cl.url, label=labels.get(cl.url))
            for cl in (code + data)
        ]

        if trace is not None and producing:
            # Stash on the trace for diagnostics footer rendering (no new field
            # needed if ChainTrace has gain an attribute there; tolerate missing).
            try:
                setattr(trace, 'code_data_source', producing)
            except AttributeError:
                pass

        return bool(meta.external_links)


# ------------------------------------------------------------------ #
# Helpers
# ------------------------------------------------------------------ #

class _NullHandle:
    """Stand-in used when no trace is available."""
    outcome: Optional[str] = None
    detail: Optional[str] = None


class _NullCtx:
    def __enter__(self):
        return _NullHandle()

    def __exit__(self, *_exc):
        return False


def _maybe_time(trace: Optional[ChainTrace], step: str):
    """Return `trace.time_step(step)` when trace is supplied; else a no-op."""
    if trace is not None:
        return trace.time_step(step)
    return _NullCtx()
