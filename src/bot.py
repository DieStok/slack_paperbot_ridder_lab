"""Bot orchestrator — dispatcher + worker split (plan 2026-04-22-feat-sbatch-per-message).

Entry points:
  * ``run_dispatcher()`` — submit-node mode. Fetches new messages and submits
    one sbatch job per eligible parent. Wired in Phase 3.
  * ``run_worker(parent_ts)`` — compute-node mode. Processes exactly one
    parent message end-to-end (resolve → post → post-log → mark done).
  * ``main_dry_run(...)`` — preview; resolves but never posts; writes HTML
    under ``dry_runs/``. Unchanged.

Backwards-compat:
  * ``run_bot()`` still exists as a temporary alias to ``run_dispatcher()``
    so the Phase-2 commit keeps the world working before Phase 3 installs
    the real dispatcher. Once Phase 3 lands, existing callers keep working.
"""

from __future__ import annotations

import errno
import fcntl
import os
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .diagnostics import ChainTrace
from .formatters.multipaper_renderer import render_batch
from .post_log import PostLog, prune_old_logs
from .slack_client import (
    fetch_message_by_ts,
    fetch_recent_messages,
    post_paper_batch_response,
    post_paper_response,
    should_process_message,
    test_connection,
)
from .slurm import scancel, submit_worker
from .state import StateManager
from .upgrades import UpgradeChecker
from .url_processor import process_message
from .url_processor import get_all_paper_urls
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


DEFAULT_DISPATCHER_LOCK = 'data/dispatcher.lock'


# ------------------------------------------------------------------ #
# Per-message body — shared by run_bot (legacy) and run_worker
# ------------------------------------------------------------------ #


def _process_one_message(
    *,
    message: Dict[str, Any],
    cfg: dict,
    upgrades: list,
    post_log: PostLog,
    channel_id: str,
) -> Tuple[int, int]:
    """Resolve + post every paper URL in one Slack parent message.

    Returns ``(papers_found, papers_posted)``. Does NOT touch state — the
    caller decides whether to ``mark_done`` (worker: on success only) or
    whether to skip state writes entirely (dry-run callers).
    """
    logger = get_logger()
    ts = message.get('ts', '')
    text = message.get('text', '')

    if not should_process_message(message):
        return 0, 0

    logger.debug(f'Processing message {ts}: {text[:50]}...')
    results = process_message(text)
    if not results:
        return 0, 0

    # Re-attach upgrade nudges to every trace in the batch.
    for _, t in results:
        t.upgrades_available = upgrades

    valid = [(m, t) for m, t in results if m and m.is_valid()]
    for m, _ in valid:
        logger.info(f'Found paper: {m.title}')

    papers_found = len(valid)
    papers_posted = 0
    if not valid:
        return papers_found, 0

    slack_cfg = cfg.get('slack', {}) or {}
    cap = int(slack_cfg.get('max_papers_per_post', 10))
    layout = slack_cfg.get('multi_paper_layout', 'chunked')
    cards_per_reply = int(slack_cfg.get('chunked_cards_per_reply', 4))

    if len(valid) == 1:
        m, t = valid[0]
        ok = post_paper_response(channel_id, ts, m, trace=t)
        if ok:
            papers_posted += 1
        post_log.record(parent_ts=ts, parent_text=text, meta=m, trace=t, posted=bool(ok))
    else:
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
        batch_ok = posted > 0
        for m, t in batch:
            post_log.record(parent_ts=ts, parent_text=text, meta=m, trace=t, posted=batch_ok)
        for m, t in valid[cap:]:
            post_log.record(parent_ts=ts, parent_text=text, meta=m, trace=t, posted=False)

    return papers_found, papers_posted


# ------------------------------------------------------------------ #
# Dispatcher — submit-node mode. One sbatch per eligible parent.
# ------------------------------------------------------------------ #


@contextmanager
def _dispatcher_lock(lock_path: Path):
    """Advisory flock on the dispatcher lock file.

    Yields True when this process holds the lock, False when another
    dispatcher is already running (in which case the caller should exit 0).
    The lock is released on context exit regardless of outcome.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
                yield False
                return
            raise
        try:
            yield True
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
    finally:
        os.close(fd)


def run_dispatcher() -> int:
    """Submit-node entry point. Fetches new Slack messages; for each
    parent with paper URLs that isn't already ``done``/``in_flight``,
    claims the entry and submits one sbatch worker job.

    Never runs chromium, resolvers, or ``process_message`` bodies — that
    is the worker's job on a compute node.
    """
    logger = get_logger()
    logger.info('=' * 60)
    logger.info('Starting Paper Bot DISPATCHER')
    logger.info(f'Time: {datetime.utcnow().isoformat()}Z')
    logger.info('=' * 60)

    cfg = get_config()
    project_root = get_project_root()
    lock_path = project_root / (
        (cfg.get('dispatcher') or {}).get('lock_file', DEFAULT_DISPATCHER_LOCK)
    )

    with _dispatcher_lock(lock_path) as acquired:
        if not acquired:
            logger.info('dispatcher already running (flock held); exiting')
            return 0
        return _dispatch_inner(cfg=cfg, project_root=project_root)


def _dispatch_inner(*, cfg: dict, project_root: Path) -> int:
    """Inner dispatcher body — assumes the flock is already held."""
    logger = get_logger()

    if not test_connection():
        logger.error('Failed to connect to Slack. Exiting.')
        return 1

    state = StateManager()

    # Stale-reclaim first. For each reclaimed entry, scancel the stale
    # job (best-effort): if it's still queued it would double-post on top
    # of the new sbatch we're about to submit.
    grace = _grace_delta(cfg)
    reclaimed = state.reclaim_stale(grace=grace)
    for _ts, old_jid in reclaimed:
        if old_jid:
            scancel(old_jid)

    # Decide the fetch window.
    lookback_override_s = os.getenv('LOOKBACK_HOURS_OVERRIDE')
    if lookback_override_s:
        try:
            hours = int(lookback_override_s)
            oldest_ts = str((datetime.utcnow() - timedelta(hours=hours)).timestamp())
            logger.info(
                f'Dispatcher with --lookback-hours={hours} override '
                '(state.last_oldest_ts ignored for this fire; already-processed '
                'messages still skipped via dedup)'
            )
        except ValueError:
            logger.warning(f'Invalid LOOKBACK_HOURS_OVERRIDE={lookback_override_s!r}; ignoring')
            oldest_ts = state.get_oldest_ts()
    else:
        oldest_ts = state.get_oldest_ts()

    if oldest_ts:
        logger.info(f'Fetching messages newer than ts={oldest_ts}')
    else:
        logger.info('First fire — fetching recent messages based on lookback config')

    messages = fetch_recent_messages(oldest_ts=oldest_ts)
    if not messages:
        logger.info('No new messages to process')
        state.set_last_run()
        return 0

    messages_sorted = sorted(messages, key=lambda m: float(m.get('ts', 0)))
    newest_ts: Optional[str] = None

    submitted = 0
    skipped_existing = 0
    skipped_no_urls = 0
    submit_failures = 0

    for message in messages_sorted:
        ts = message.get('ts', '')
        if not ts:
            continue
        if newest_ts is None or float(ts) > float(newest_ts):
            newest_ts = ts

        if not should_process_message(message):
            # Mark filtered-out messages done so the dispatcher doesn't
            # rescan them on every fire (same behavior as run_bot).
            state.mark_done(ts)
            continue

        # Already handled (done) or actively running (in_flight, non-stale)?
        if state.is_processed(ts):
            skipped_existing += 1
            continue

        entry = state._raw()['messages'].get(ts)
        if entry is not None and entry.get('state') == 'in_flight':
            skipped_existing += 1
            continue

        text = message.get('text') or ''
        urls = get_all_paper_urls(text) or []
        if not urls:
            state.mark_done(ts)       # nothing to do; remember so we don't rescan
            skipped_no_urls += 1
            continue

        # Eligible. Claim → submit_worker → record jobid.
        claimed = state.claim(ts)
        if not claimed:                                 # race guard (flock should prevent this)
            logger.info(f'dispatcher: lost race on parent_ts={ts}; skipping')
            continue
        try:
            jobid = submit_worker(ts, cfg=cfg, project_root=project_root)
        except Exception as e:                          # noqa: BLE001
            logger.warning(f'dispatcher: submit_worker({ts}) failed: {e}')
            state.release(ts)
            submit_failures += 1
            continue
        state.set_job_id(ts, jobid)
        submitted += 1
        logger.info(f'dispatcher: submitted worker for ts={ts} jobid={jobid} ({len(urls)} url(s))')

    if newest_ts:
        state.set_oldest_ts(newest_ts)
    state.set_last_run()

    logger.info('=' * 60)
    logger.info('Dispatcher complete')
    logger.info(f'Messages scanned: {len(messages)}')
    logger.info(f'Submitted: {submitted}')
    logger.info(f'Skipped (already handled): {skipped_existing}')
    logger.info(f'Skipped (no paper URLs): {skipped_no_urls}')
    if reclaimed:
        logger.info(f'Stale in-flight entries reclaimed: {len(reclaimed)}')
    if submit_failures:
        logger.warning(f'sbatch submissions failed: {submit_failures}')
    logger.info('=' * 60)
    return 0 if submit_failures == 0 else 2


def _grace_delta(cfg: dict) -> timedelta:
    """Reclaim window = ``slurm.worker.time_min`` + ``grace_extra_min``."""
    slurm_cfg = (cfg or {}).get('slurm') or {}
    wcfg = slurm_cfg.get('worker') or {}
    time_min = int(wcfg.get('time_min', 20))
    extra = int(wcfg.get('grace_extra_min', 5))
    return timedelta(minutes=time_min + extra)


# ------------------------------------------------------------------ #
# Legacy path — kept for --lookback-hours one-off backfills
# ------------------------------------------------------------------ #


def run_bot() -> int:
    """Legacy live-run entry point (kept until Phase 3 dispatcher wires in).

    Behaviorally identical to pre-refactor: fetches recent messages, loops
    over them, posts replies, flushes state. Will be replaced by
    :func:`run_dispatcher` in Phase 3 of the sbatch-per-message plan.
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
    cfg = get_config()
    upgrades = _check_upgrades_non_fatal()

    papers_found = 0
    papers_posted = 0
    newest_ts: Optional[str] = None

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

        found, posted = _process_one_message(
            message=message, cfg=cfg, upgrades=upgrades,
            post_log=post_log, channel_id=channel_id,
        )
        papers_found += found
        papers_posted += posted
        state.mark_processed(ts)

    if newest_ts:
        state.set_oldest_ts(newest_ts)
    state.set_last_run()

    try:
        post_log.write_html(project_root=get_project_root(), cfg=cfg)
        prune_old_logs(project_root=get_project_root(), cfg=cfg)
    except Exception as e:                      # noqa: BLE001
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


# ------------------------------------------------------------------ #
# Worker — runs on a compute node under SLURM
# ------------------------------------------------------------------ #


def run_worker(parent_ts: str) -> int:
    """Worker entry — process exactly one Slack parent message by ``ts``.

    Invoked by ``run.py --only-parent-ts TS`` inside an sbatch job the
    dispatcher submitted on the submit node. Flow:

      1. Fetch the single parent message via Slack web client.
      2. Resolve every paper URL in the message.
      3. Post replies (single or batched).
      4. Write per-worker post-log HTML.
      5. Mark ``state.messages[ts] = done`` on success.

    On any failure before step 5 the function returns non-zero and the
    parent stays ``in_flight``; the dispatcher's stale-reclaim picks it up
    on the next cron fire (see ``state.reclaim_stale``).
    """
    logger = get_logger()
    logger.info('=' * 60)
    logger.info(f'Starting Paper Bot WORKER for parent_ts={parent_ts}')
    logger.info(f'Time: {datetime.utcnow().isoformat()}Z')
    slurm_jobid = os.environ.get('SLURM_JOB_ID')
    if slurm_jobid:
        logger.info(f'SLURM_JOB_ID={slurm_jobid}')
    logger.info('=' * 60)

    if not test_connection():
        logger.error('Failed to connect to Slack. Exiting.')
        return 1

    message = fetch_message_by_ts(parent_ts)
    if message is None:
        logger.error(f'Worker: message ts={parent_ts} not found; aborting')
        return 1

    cfg = get_config()
    channel_id = get_slack_channel_id()
    upgrades = _check_upgrades_non_fatal()

    post_log = PostLog(
        channel_name=cfg.get('slack', {}).get('channel_name', channel_id),
        lookback_hours=0,
    )
    post_log.upgrades = upgrades
    # Tag the post-log filename with the parent ts so concurrent workers'
    # artifacts don't clobber each other.
    post_log.parent_ts = parent_ts

    try:
        papers_found, papers_posted = _process_one_message(
            message=message, cfg=cfg, upgrades=upgrades,
            post_log=post_log, channel_id=channel_id,
        )
    except Exception as e:                      # noqa: BLE001
        logger.exception(f'Worker raised while processing {parent_ts}: {e}')
        # Don't mark done — let the dispatcher reclaim this entry.
        return 1

    # Write audit artifact. Best-effort.
    try:
        post_log.write_html(project_root=get_project_root(), cfg=cfg)
        prune_old_logs(project_root=get_project_root(), cfg=cfg)
    except Exception as e:                      # noqa: BLE001
        logger.warning(f'[post_log] unexpected error: {e}')

    # Mark done iff ≥1 Slack post went out OR the parent had no papers to
    # post (nothing-to-do is still "processed" — we shouldn't retry it).
    # Failure to post at least one paper means we keep the parent in_flight
    # so the dispatcher reclaims it.
    if papers_found == 0 or papers_posted > 0:
        state = StateManager()
        state.mark_done(parent_ts, job_id=slurm_jobid)
        logger.info(f'Worker: marked parent_ts={parent_ts} done')
    else:
        logger.error(
            f'Worker: no papers posted for parent_ts={parent_ts} '
            f'(found={papers_found}); leaving in_flight for reclaim'
        )
        return 1

    logger.info('=' * 60)
    logger.info(f'Worker complete — papers_found={papers_found}, posted={papers_posted}')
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
    """Console script entry — live cron path = dispatcher mode."""
    logger = setup_logger(
        name='paper_bot',
        level=get_log_level(),
        log_file=get_log_file(),
        max_size_mb=get_log_max_size_mb(),
        backup_count=get_log_backup_count(),
    )
    try:
        exit_code = run_dispatcher()
        sys.exit(exit_code)
    except KeyboardInterrupt:
        logger.info('Interrupted by user')
        sys.exit(130)
    except Exception as e:                     # noqa: BLE001
        logger.exception(f'Unhandled exception: {e}')
        sys.exit(1)


def main_worker(parent_ts: str) -> None:
    """Console script entry for the worker. Called from ``run.py --only-parent-ts``."""
    # Each worker writes to its own log file so concurrent workers don't
    # interleave into the single paper_bot.log.
    log_file = f'logs/worker-{parent_ts}.log'
    logger = setup_logger(
        name='paper_bot',
        level=get_log_level(),
        log_file=log_file,
        max_size_mb=get_log_max_size_mb(),
        backup_count=get_log_backup_count(),
    )
    try:
        exit_code = run_worker(parent_ts)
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
