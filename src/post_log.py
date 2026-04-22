"""Local audit log of every live-run Slack post.

On each cron fire ``run_bot`` accumulates ``(parent_ts, parent_text, meta,
trace, posted)`` tuples via :meth:`PostLog.record`. At end-of-run it writes
a single HTML artifact under ``data/post_logs/YYYY-MM-DD-HHMM.html``
(gitignored) so the operator can open it in a browser, audit what was
posted, and spot missing code/data links or other regressions.

Reuses :func:`src.formatters.html_formatter.render_page` / ``render_card``
— same template as the dry-run report — so the two artifacts look
identical and one renderer is tested by both code paths.

Controlled via ``config.yaml``::

    diagnostics:
      post_logs:
        enabled: true
        retention_days: 30
        output_dir: "data/post_logs"

``enabled: false`` short-circuits both write and prune. Failures are
swallowed at WARN level — never abort a run because the audit artifact
couldn't be written.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional

from .diagnostics import ChainTrace
from .formatters.html_formatter import render_card, render_page, render_upgrades
from .models.paper_metadata import PaperMetadata
from .utils.logger import get_logger


DEFAULT_OUTPUT_DIR = "data/post_logs"
DEFAULT_RETENTION_DAYS = 30


@dataclass
class _Entry:
    parent_ts: str
    parent_text: str
    meta: Optional[PaperMetadata]
    trace: ChainTrace
    posted: bool


@dataclass
class PostLog:
    """Accumulator for one run's posts; renders to HTML at the end."""

    channel_name: str
    lookback_hours: int
    entries: List[_Entry] = field(default_factory=list)
    upgrades: list = field(default_factory=list)
    # Optional — when a worker processes exactly one parent, its post-log
    # filename is suffixed with the parent ts so concurrent workers don't
    # clobber each other's artifacts.
    parent_ts: Optional[str] = None

    def record(
        self,
        *,
        parent_ts: str,
        parent_text: str,
        meta: Optional[PaperMetadata],
        trace: ChainTrace,
        posted: bool,
    ) -> None:
        """Add one paper to the run's audit buffer."""
        self.entries.append(_Entry(
            parent_ts=parent_ts,
            parent_text=(parent_text or '')[:240],
            meta=meta,
            trace=trace,
            posted=posted,
        ))

    # ------------------------------------------------------------------ #
    # Write + prune
    # ------------------------------------------------------------------ #

    def write_html(
        self,
        *,
        project_root: Path,
        cfg: dict,
    ) -> Optional[Path]:
        """Render the accumulated entries to a single HTML file.

        Returns the written path, or None when disabled/empty/failed.
        """
        pl_cfg = _get_cfg(cfg)
        if not pl_cfg.get('enabled', True):
            return None
        if not self.entries:
            return None

        out_dir = project_root / pl_cfg.get('output_dir', DEFAULT_OUTPUT_DIR)
        log = get_logger()
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            log.warning(f'[post_log] mkdir {out_dir} failed: {e}; skipping')
            return None

        stamp = datetime.now().strftime('%Y-%m-%d-%H%M')
        if self.parent_ts:
            # Normalize Slack ts ("1776849093.370819") → safe filename stem.
            safe_ts = self.parent_ts.replace('.', '_')
            out_path = out_dir / f'{stamp}-{safe_ts}.html'
        else:
            out_path = out_dir / f'{stamp}.html'

        cards: List[str] = []
        for e in self.entries:
            # `posted=True` → green WOULD-POST pill; `False` → SKIP pill with
            # a short reason. Reuses the dry-run card renderer verbatim so the
            # audit HTML looks identical to a dry-run report.
            cards.append(render_card(
                message_ts=e.parent_ts,
                message_permalink=None,
                parent_text_preview=e.parent_text,
                meta=e.meta,
                trace=e.trace,
                would_post=e.posted,
                skip_reason=None if e.posted else 'not posted',
            ))

        total_papers = len(self.entries)
        posted = sum(1 for e in self.entries if e.posted)
        skipped = total_papers - posted

        doc = render_page(
            title=f'Paper-bot live-run · {stamp}',
            generated_at=datetime.now().isoformat(timespec='seconds'),
            channel_name=self.channel_name,
            lookback_hours=self.lookback_hours,
            total_messages=len(self.entries),   # one entry per paper; fine for audit
            candidates=total_papers,
            would_post=posted,
            skipped=skipped,
            upgrades_html=render_upgrades(self.upgrades),
            cards_html='\n'.join(cards),
        )
        try:
            out_path.write_text(doc, encoding='utf-8')
        except OSError as e:
            log.warning(f'[post_log] write {out_path} failed: {e}; skipping')
            return None

        log.info(f'[post_log] wrote {out_path} ({total_papers} paper(s))')
        return out_path


def prune_old_logs(*, project_root: Path, cfg: dict) -> int:
    """Delete post-log files older than ``retention_days``. Returns count.

    Safe no-op when the directory doesn't exist or `enabled: false`. Any
    per-file delete failure is logged at INFO and skipped.
    """
    pl_cfg = _get_cfg(cfg)
    if not pl_cfg.get('enabled', True):
        return 0

    retention = int(pl_cfg.get('retention_days', DEFAULT_RETENTION_DAYS))
    if retention <= 0:
        return 0

    out_dir = project_root / pl_cfg.get('output_dir', DEFAULT_OUTPUT_DIR)
    if not out_dir.is_dir():
        return 0

    cutoff = (datetime.now() - timedelta(days=retention)).timestamp()
    log = get_logger()
    deleted = 0
    for p in out_dir.glob('*.html'):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
                deleted += 1
        except OSError as e:                    # noqa: BLE001
            log.info(f'[post_log] prune {p} failed: {e}')
    if deleted:
        log.info(f'[post_log] pruned {deleted} log(s) older than {retention}d')
    return deleted


def _get_cfg(cfg: dict) -> dict:
    """Extract diagnostics.post_logs config with sane defaults."""
    diag = (cfg or {}).get('diagnostics') or {}
    return diag.get('post_logs') or {}
