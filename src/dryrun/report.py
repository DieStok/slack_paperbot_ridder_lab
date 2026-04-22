"""Dry-run driver: scan recent messages, run the resolver chain on each, and
emit both a stdout table and a timestamped HTML artifact under `dry_runs/`.

Never calls `chat.postMessage` and never mutates `data/processed_messages.json`.
"""

from __future__ import annotations

import os
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from slack_sdk.errors import SlackApiError

from ..diagnostics import ChainTrace
from ..formatters.html_formatter import render_card, render_page, render_upgrades
from ..slack_client import fetch_recent_messages, get_client, should_process_message
from ..upgrades import UpgradeChecker
from ..url_processor import process_message
from ..utils.config_loader import (
    get_config,
    get_initial_lookback_hours,
    get_project_root,
    get_slack_channel_id,
)
from ..utils.logger import get_logger


def run_dry_run(
    *,
    lookback_hours: Optional[int] = None,
    open_browser: bool = False,
) -> int:
    """Main dry-run entry. Returns exit code (0 success, 1 error)."""
    log = get_logger()

    channel_id = get_slack_channel_id()
    hours = lookback_hours if lookback_hours is not None else get_initial_lookback_hours()

    log.info('=' * 60)
    log.info(f'Starting dry-run (lookback={hours}h, channel={channel_id})')

    oldest_time = datetime.utcnow() - timedelta(hours=hours)
    oldest_ts = str(oldest_time.timestamp())

    messages = fetch_recent_messages(oldest_ts=oldest_ts)
    if messages is None:
        log.error('Failed to fetch messages.')
        return 1
    messages = sorted(messages, key=lambda m: float(m.get('ts', 0)))

    # Upgrade-availability check (cheap; can be disabled in config).
    upgrades = []
    cfg = get_config()
    if (cfg.get('diagnostics', {}).get('upgrade_checks', {}).get('enabled', True)):
        try:
            checker = UpgradeChecker(
                cache_dir=get_project_root() / 'data' / 'upgrade_cache',
                cache_ttl_s=cfg.get('diagnostics', {}).get('upgrade_checks', {}).get('cache_ttl_seconds', 86400),
                network_timeout_s=cfg.get('diagnostics', {}).get('upgrade_checks', {}).get('network_timeout_s', 5),
            )
            upgrades = checker.check_all()
        except Exception as e:                 # noqa: BLE001
            log.info(f'[dry-run] upgrade check failed (non-fatal): {e}')

    slack = get_client()
    candidates = 0
    would_post = 0
    skipped = 0
    cards_html_parts: list[str] = []

    print(_header_banner(hours, len(messages)))
    print(_table_header())

    for msg in messages:
        ts = msg.get('ts', '')
        text = msg.get('text', '') or ''

        if not should_process_message(msg):
            print(_table_row(ts, text[:60], 'filtered', False))
            cards_html_parts.append(render_card(
                message_ts=ts,
                message_permalink=_safe_permalink(slack, channel_id, ts),
                parent_text_preview=text[:260],
                meta=None,
                trace=ChainTrace(url=''),
                would_post=False,
                skip_reason='filtered (bot/subtype/empty/too-old)',
            ))
            skipped += 1
            continue

        results = process_message(text)
        if not results:
            skipped += 1
            print(_table_row(ts, text[:60], 'no-paper', False))
            cards_html_parts.append(render_card(
                message_ts=ts,
                message_permalink=_safe_permalink(slack, channel_id, ts),
                parent_text_preview=text[:260],
                meta=None,
                trace=ChainTrace(url=''),
                would_post=False,
                skip_reason='no paper URL',
            ))
            continue

        permalink = _safe_permalink(slack, channel_id, ts)
        # Mirror the live run's cap so the "would post" count is accurate.
        cap = int(cfg.get('slack', {}).get('max_papers_per_post', 10))
        # Multi-paper posts get one card per paper, preserving source order.
        # Each card shares the ts/parent preview so the grouping is visible.
        for i, (meta, trace) in enumerate(results, start=1):
            candidates += 1
            parent_preview = text[:260]
            if len(results) > 1:
                parent_preview = f"[paper {i}/{len(results)}] " + parent_preview
            over_cap = (len(results) > 1 and i > cap)
            if over_cap:
                skipped += 1
                print(_table_row(
                    ' ' * len(ts),
                    f'   \u21b3 paper {i}/{len(results)}',
                    'capped', False,
                    (meta.title[:50] + '  (over cap)') if (meta and meta.title) else None,
                ))
                cards_html_parts.append(render_card(
                    message_ts=ts, message_permalink=permalink,
                    parent_text_preview=parent_preview,
                    meta=meta, trace=trace, would_post=False,
                    skip_reason=f'over max_papers_per_post={cap}',
                ))
                continue
            if meta is not None and meta.is_valid():
                would_post += 1
                print(_table_row(
                    ts if i == 1 else ' ' * len(ts),
                    parent_preview[:60] if i == 1 else f'   \u21b3 paper {i}/{len(results)}',
                    trace.producing_step or '?', True, meta.title,
                ))
                cards_html_parts.append(render_card(
                    message_ts=ts, message_permalink=permalink,
                    parent_text_preview=parent_preview,
                    meta=meta, trace=trace, would_post=True,
                ))
            else:
                skipped += 1
                print(_table_row(
                    ts if i == 1 else ' ' * len(ts),
                    parent_preview[:60] if i == 1 else f'   \u21b3 paper {i}/{len(results)}',
                    'resolve-fail', False,
                ))
                cards_html_parts.append(render_card(
                    message_ts=ts, message_permalink=permalink,
                    parent_text_preview=parent_preview,
                    meta=meta, trace=trace, would_post=False,
                    skip_reason='all resolvers missed',
                ))

    out_dir = get_project_root() / cfg.get('dryrun', {}).get('output_dir', 'dry_runs')
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y-%m-%d-%H%M')
    out_path = out_dir / f'{stamp}.html'
    channel_name = cfg.get('slack', {}).get('channel_name', channel_id)
    html_doc = render_page(
        title=f'Paper-bot dry-run · {stamp}',
        generated_at=datetime.now().isoformat(timespec='seconds'),
        channel_name=channel_name,
        lookback_hours=hours,
        total_messages=len(messages),
        candidates=candidates,
        would_post=would_post,
        skipped=skipped,
        upgrades_html=render_upgrades(upgrades),
        cards_html='\n'.join(cards_html_parts),
    )
    out_path.write_text(html_doc, encoding='utf-8')

    print()
    print(_table_footer(len(messages), candidates, would_post, skipped))
    print(f'HTML artifact: {out_path}')

    if open_browser and os.environ.get('DISPLAY'):
        try:
            webbrowser.open(f'file://{out_path}')
        except Exception as e:                 # noqa: BLE001
            log.info(f'[dry-run] webbrowser.open failed (ignored): {e}')

    return 0


# ------------------------------------------------------------------ #
# Stdout formatting helpers
# ------------------------------------------------------------------ #

def _header_banner(hours: int, n_messages: int) -> str:
    return f"\nDry-run: scanning {n_messages} messages from the last {hours}h\n"


def _table_header() -> str:
    return (
        f"{'TS':<17} {'PARENT (head)':<60} {'CHAIN-STEP':<14} {'POST?':<5} TITLE\n"
        + '-' * 120
    )


def _table_row(ts: str, parent: str, step: str, would_post: bool, title: Optional[str] = None) -> str:
    return (
        f"{ts:<17} "
        f"{parent.replace(chr(10), ' ')[:60]:<60} "
        f"{step:<14} "
        f"{('YES' if would_post else 'NO'):<5} "
        f"{title[:60] if title else ''}"
    )


def _table_footer(total: int, candidates: int, would_post: int, skipped: int) -> str:
    return (
        '-' * 120
        + f"\n{total} messages scanned · {candidates} candidates · "
        f"{would_post} would post · {skipped} skipped"
    )


def _safe_permalink(client, channel_id: str, ts: str) -> Optional[str]:
    """Best-effort permalink lookup — tolerated to fail (e.g., in offline tests)."""
    if not ts or not client:
        return None
    try:
        r = client.chat_getPermalink(channel=channel_id, message_ts=ts)
        return r.get('permalink')
    except SlackApiError:
        return None
