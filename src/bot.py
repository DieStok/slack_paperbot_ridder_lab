"""Bot orchestrator — live cron path + dry-run path.

Entry points:
  `main()`           — live run; fetches messages, resolves, posts, updates state
  `main_dry_run(..)` — dry-run; resolves but never posts; writes HTML artifact
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta
from typing import Optional

from .diagnostics import ChainTrace
from .formatters.multipaper_renderer import render_batch
from .post_log import PostLog, prune_old_logs
from .slack_client import (
    fetch_recent_messages,
    post_paper_batch_response,
    post_paper_response,
    should_process_message,
    test_connection,
)
from .state import StateManager
from .upgrades import UpgradeChecker
from .url_processor import process_message
from .utils.config_loader import (
    get_config,
    get_log_backup_count,
    get_log_file,
    get_log_level,
    get_log_max_size_mb,
    get_project_root,
    get_slack_channel_id,
)
from .utils.logger import get_logger, setup_logger


def run_bot() -> int:
    """Live run: scan new messages, resolve papers, post threaded replies, advance state.

    Returns exit code (0 success, 1 error).
    """
    logger = get_logger()
    logger.info('=' * 60)
    logger.info('Starting Paper Bot run')
    logger.info(f'Time: {datetime.utcnow().isoformat()}Z')
    logger.info('=' * 60)

    if not test_connection():
        logger.error('Failed to connect to Slack. Exiting.')
        return 1

    state = StateManager()

    # One-shot override: `run.py --lookback-hours N` widens the fetch window.
    # Dedup via state.processed_messages still blocks double-posting.
    lookback_override_s = os.getenv('LOOKBACK_HOURS_OVERRIDE')
    if lookback_override_s:
        try:
            hours = int(lookback_override_s)
            oldest_ts = str((datetime.utcnow() - timedelta(hours=hours)).timestamp())
            logger.info(
                f'Live run with --lookback-hours={hours} override '
                f'(state.last_oldest_ts ignored for this run; '
                f'already-processed messages still skipped via dedup)'
            )
        except ValueError:
            logger.warning(f'Invalid LOOKBACK_HOURS_OVERRIDE={lookback_override_s!r}; ignoring')
            oldest_ts = state.get_oldest_ts()
    else:
        oldest_ts = state.get_oldest_ts()

    if oldest_ts:
        logger.info(f'Fetching messages newer than ts={oldest_ts}')
    else:
        logger.info('First run - fetching recent messages based on lookback config')

    messages = fetch_recent_messages(oldest_ts=oldest_ts)
    if not messages:
        logger.info('No new messages to process')
        state.set_last_run()
        return 0

    messages_sorted = sorted(messages, key=lambda m: float(m.get('ts', 0)))
    channel_id = get_slack_channel_id()

    # Config for multi-paper handling.
    cfg = get_config()

    # One upgrade check per run (cheap — cached 24h). Result threaded into each trace.
    upgrades = _check_upgrades_non_fatal()

    papers_found = 0
    papers_posted = 0
    newest_ts: Optional[str] = None

    # Local audit log: one HTML artifact per run under data/post_logs/.
    # See src/post_log.py and `diagnostics.post_logs.*` in config.yaml.
    post_log = PostLog(
        channel_name=cfg.get('slack', {}).get('channel_name', channel_id),
        lookback_hours=int(lookback_override_s) if lookback_override_s and lookback_override_s.isdigit() else 0,
    )
    post_log.upgrades = upgrades

    for message in messages_sorted:
        ts = message.get('ts', '')
        if newest_ts is None or float(ts) > float(newest_ts):
            newest_ts = ts

        if state.is_processed(ts):
            logger.debug(f'Skipping already processed message: {ts}')
            continue

        if not should_process_message(message):
            state.mark_processed(ts)
            continue

        text = message.get('text', '')
        logger.debug(f'Processing message {ts}: {text[:50]}...')

        results = process_message(text)
        if not results:
            state.mark_processed(ts)
            continue

        # Re-attach upgrade nudges to every trace in the batch so diagnostics
        # stay consistent across multi-paper posts.
        for _, t in results:
            t.upgrades_available = upgrades

        # Keep only valid (resolved) papers. Unresolved ones are logged but
        # don't produce a Slack reply — same behavior as today's single-paper
        # path.
        valid = [(m, t) for m, t in results if m and m.is_valid()]
        papers_found += len(valid)
        for m, _ in valid:
            logger.info(f'Found paper: {m.title}')

        if not valid:
            state.mark_processed(ts)
            continue

        slack_cfg = cfg.get('slack', {}) or {}
        cap = int(slack_cfg.get('max_papers_per_post', 10))
        layout = slack_cfg.get('multi_paper_layout', 'chunked')
        cards_per_reply = int(slack_cfg.get('chunked_cards_per_reply', 4))

        if len(valid) == 1:
            # Single-paper post: preserve today's exact rendering. Spare the
            # reader the "1 of 1" banners.
            m, t = valid[0]
            ok = post_paper_response(channel_id, ts, m, trace=t)
            if ok:
                papers_posted += 1
            post_log.record(parent_ts=ts, parent_text=text, meta=m, trace=t, posted=bool(ok))
        else:
            # Multi-paper post: apply cap, render batch, post serially.
            batch = valid[:cap]
            skipped = [t.url for _, t in valid[cap:]]
            outgoing = render_batch(
                batch, layout=layout, skipped_urls=skipped,
                chunked_cards_per_reply=cards_per_reply,
            )
            posted = post_paper_batch_response(channel_id, ts, outgoing)
            logger.info(
                f"Multi-paper post: {len(valid)} resolved, {len(batch)} in batch, "
                f"{len(skipped)} skipped. {posted}/{len(outgoing)} replies sent."
            )
            if posted:
                papers_posted += len(batch)
            # Audit every paper in the batch (including the ones cut by the
            # per-post cap — we mark those as not-posted so the reason surfaces
            # in the HTML).
            batch_ok = posted > 0
            for m, t in batch:
                post_log.record(parent_ts=ts, parent_text=text, meta=m, trace=t, posted=batch_ok)
            for m, t in valid[cap:]:
                post_log.record(parent_ts=ts, parent_text=text, meta=m, trace=t, posted=False)

        state.mark_processed(ts)

    if newest_ts:
        state.set_oldest_ts(newest_ts)
    state.set_last_run()

    # Write the run's audit HTML and prune old ones. Best-effort — any
    # failure logs at WARN and does not affect the exit code.
    try:
        post_log.write_html(project_root=get_project_root(), cfg=cfg)
        prune_old_logs(project_root=get_project_root(), cfg=cfg)
    except Exception as e:                      # noqa: BLE001 — audit must not break the run
        logger.warning(f'[post_log] unexpected error: {e}')

    logger.info('=' * 60)
    logger.info('Run complete')
    logger.info(f'Messages processed: {len(messages)}')
    logger.info(f'Papers found: {papers_found}')
    logger.info(f'Responses posted: {papers_posted}')
    if upgrades:
        logger.info(f'Upgrades available: {len(upgrades)} — see dry-run HTML for details')
    logger.info('=' * 60)
    return 0


def _check_upgrades_non_fatal():
    """Run upgrade check if enabled; silently return [] on any error."""
    cfg = get_config()
    dcfg = cfg.get('diagnostics', {}).get('upgrade_checks', {})
    if not dcfg.get('enabled', True):
        return []
    try:
        checker = UpgradeChecker(
            cache_dir=get_project_root() / 'data' / 'upgrade_cache',
            cache_ttl_s=dcfg.get('cache_ttl_seconds', 86400),
            network_timeout_s=dcfg.get('network_timeout_s', 5),
        )
        return checker.check_all()
    except Exception as e:                     # noqa: BLE001
        get_logger().info(f'[upgrades] check failed (non-fatal): {e}')
        return []


# ------------------------------------------------------------------ #
# Entry points
# ------------------------------------------------------------------ #


def main() -> None:
    """Console script entry — live cron path."""
    logger = setup_logger(
        name='paper_bot',
        level=get_log_level(),
        log_file=get_log_file(),
        max_size_mb=get_log_max_size_mb(),
        backup_count=get_log_backup_count(),
    )
    try:
        exit_code = run_bot()
        sys.exit(exit_code)
    except KeyboardInterrupt:
        logger.info('Interrupted by user')
        sys.exit(130)
    except Exception as e:                     # noqa: BLE001
        logger.exception(f'Unhandled exception: {e}')
        sys.exit(1)


def main_dry_run(
    *,
    lookback_hours: Optional[int] = None,
    open_browser: bool = False,
) -> int:
    """Dry-run entry. Never posts; writes HTML artifact and stdout table."""
    setup_logger(
        name='paper_bot',
        level=get_log_level(),
        log_file=get_log_file(),
        max_size_mb=get_log_max_size_mb(),
        backup_count=get_log_backup_count(),
    )
    logger = get_logger()
    try:
        if not test_connection():
            logger.error('Failed to connect to Slack. Exiting.')
            return 1
        # Import here to avoid circular init (dryrun.report imports slack_client etc.)
        from .dryrun import run_dry_run
        return run_dry_run(lookback_hours=lookback_hours, open_browser=open_browser)
    except KeyboardInterrupt:
        logger.info('Interrupted by user')
        return 130
    except Exception as e:                     # noqa: BLE001
        logger.exception(f'Unhandled exception: {e}')
        return 1


if __name__ == '__main__':
    main()
