#!/usr/bin/env python3
"""Delete bot-posted messages from the configured Slack channel.

Three modes (pick one):

  --all                         Delete every message posted by this bot in the
                                channel's last N hours (see --lookback-hours).
                                Walks top-level messages AND their threads,
                                because the bot replies in threads.

  --parent-ts TS [TS ...]       For each parent-message timestamp, find bot
                                replies in that thread and delete them.
                                Useful when you know which papers you want
                                to un-annotate.

  --reply-ts TS [TS ...]        Delete the listed bot-reply timestamps
                                directly. Pass-through to chat.delete with
                                no thread lookup. Use when you already know
                                the exact bot-reply ts values.

Other flags:

  --dry-run                     List what would be deleted, delete nothing.
  --clear-state                 Also remove each parent ts from
                                data/processed_messages.json so the next
                                `run.py` will re-post for those parents.
                                Only affects the parent ts, not the bot ts.
  --lookback-hours N            Only for --all. Default 48.

Requires `SLACK_BOT_TOKEN` and `SLACK_CHANNEL_ID` in config/.env. Slack only
lets the bot delete messages IT posted — you can't nuke human messages here.

Rate limits: chat.delete is Tier 3 (~50/min). Script paces itself at 0.3 s
between API calls to stay comfortably under the cap.

Usage
-----
    uv run scripts/delete_bot_messages.py --all --lookback-hours 48 --dry-run
    uv run scripts/delete_bot_messages.py --all --lookback-hours 48
    uv run scripts/delete_bot_messages.py --parent-ts 1776686397.003369
    uv run scripts/delete_bot_messages.py --parent-ts 1776686397.003369 --clear-state
    uv run scripts/delete_bot_messages.py --reply-ts 1776700123.456 1776700234.567
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable, List, Set

# Make `src.*` importable when running directly.
_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

from slack_sdk.errors import SlackApiError  # noqa: E402

from src.slack_client import get_bot_user_id, get_client, test_connection  # noqa: E402
from src.utils.config_loader import get_slack_channel_id, get_state_file  # noqa: E402
from src.utils.logger import get_logger, setup_logger  # noqa: E402


RATE_LIMIT_SLEEP_S = 0.3


def _parse_argv() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Delete bot-posted messages from Slack.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--all', action='store_true',
                      help='Delete every bot message in the last --lookback-hours.')
    mode.add_argument('--parent-ts', nargs='+', metavar='TS', default=None,
                      help='Delete bot replies under these parent-message timestamps.')
    mode.add_argument('--reply-ts', nargs='+', metavar='TS', default=None,
                      help='Delete these bot-reply timestamps directly.')

    p.add_argument('--lookback-hours', type=int, default=48,
                   help='Window for --all (default: 48).')
    p.add_argument('--dry-run', action='store_true',
                   help='List what would be deleted; delete nothing.')
    p.add_argument('--clear-state', action='store_true',
                   help='Also remove matching parent ts from '
                        'data/processed_messages.json so the bot re-posts on '
                        'the next run.py.')
    return p.parse_args()


def main() -> int:
    args = _parse_argv()
    setup_logger(name='paper_bot', level='INFO', log_file='logs/delete_bot.log',
                 max_size_mb=5, backup_count=2)
    log = get_logger()

    if not test_connection():
        log.error('Slack auth.test failed — check SLACK_BOT_TOKEN in config/.env')
        return 1

    client = get_client()
    channel_id = get_slack_channel_id()
    bot_user_id = get_bot_user_id()
    if not bot_user_id:
        log.error('Could not determine our bot user_id via auth.test')
        return 1

    parents_touched: Set[str] = set()
    if args.all:
        targets = _collect_all(client, channel_id, bot_user_id, args.lookback_hours)
    elif args.parent_ts:
        targets = _collect_from_parent_ts(client, channel_id, bot_user_id, args.parent_ts)
    else:
        targets = [{'ts': ts, 'parent_ts': None, 'text_preview': '(direct)'} for ts in args.reply_ts]

    if not targets:
        print('No bot messages matched. Nothing to delete.')
        return 0

    _print_preview(targets, dry_run=args.dry_run)

    if args.dry_run:
        print(f'\nDry run: {len(targets)} message(s) would be deleted. Re-run without --dry-run to proceed.')
        return 0

    # Execute deletes
    deleted = 0
    for t in targets:
        if _delete_one(client, channel_id, t['ts']):
            deleted += 1
            if t.get('parent_ts'):
                parents_touched.add(t['parent_ts'])
        time.sleep(RATE_LIMIT_SLEEP_S)

    print(f'\nDeleted {deleted}/{len(targets)} message(s).')

    if args.clear_state:
        # For --parent-ts and --all, the parent ts are known and we clear them.
        # For --reply-ts, we don't know parent unambiguously; print a hint.
        to_clear: Set[str] = set(parents_touched)
        if args.parent_ts:
            to_clear.update(args.parent_ts)
        if to_clear:
            cleared = _clear_state(to_clear)
            print(f'State cleared: {cleared} parent-ts entries removed from processed_messages.json.')
        else:
            print('--clear-state had nothing to do (no known parent ts for --reply-ts targets).')

    return 0 if deleted == len(targets) else 2


# ------------------------------------------------------------------ #
# Target collection
# ------------------------------------------------------------------ #


def _collect_all(client, channel_id: str, bot_user_id: str, lookback_hours: int) -> List[dict]:
    """Walk channel history + each thread, collect every bot message ts."""
    log = get_logger()
    oldest_ts = str((datetime.utcnow() - timedelta(hours=lookback_hours)).timestamp())
    log.info(f'Collecting bot messages in last {lookback_hours}h (channel={channel_id}) …')

    targets: List[dict] = []
    cursor = None
    page = 0
    while True:
        page += 1
        try:
            resp = client.conversations_history(
                channel=channel_id,
                oldest=oldest_ts,
                limit=200,
                inclusive=True,
                cursor=cursor,
            )
        except SlackApiError as e:
            log.error(f'conversations.history failed: {e.response.get("error")}')
            break
        time.sleep(RATE_LIMIT_SLEEP_S)

        msgs = resp.get('messages', [])
        log.info(f'  page {page}: {len(msgs)} top-level messages')
        for msg in msgs:
            ts = msg.get('ts', '')
            # Top-level bot message
            if msg.get('user') == bot_user_id or msg.get('bot_id'):
                if _is_ours(msg, bot_user_id):
                    targets.append({'ts': ts, 'parent_ts': None,
                                    'text_preview': _preview(msg)})
            # Walk thread for bot replies
            if msg.get('reply_count', 0) > 0 or msg.get('thread_ts') == ts:
                targets.extend(_collect_from_thread(client, channel_id, ts, bot_user_id))
        cursor = resp.get('response_metadata', {}).get('next_cursor') or None
        if not cursor:
            break

    return targets


def _collect_from_parent_ts(
    client, channel_id: str, bot_user_id: str, parent_ts_list: List[str],
) -> List[dict]:
    out: List[dict] = []
    for parent_ts in parent_ts_list:
        out.extend(_collect_from_thread(client, channel_id, parent_ts, bot_user_id))
    return out


def _collect_from_thread(
    client, channel_id: str, parent_ts: str, bot_user_id: str,
) -> List[dict]:
    log = get_logger()
    try:
        resp = client.conversations_replies(
            channel=channel_id, ts=parent_ts, limit=200,
        )
    except SlackApiError as e:
        log.warning(f'conversations.replies({parent_ts}) failed: {e.response.get("error")}')
        return []
    time.sleep(RATE_LIMIT_SLEEP_S)

    out: List[dict] = []
    for m in resp.get('messages', []):
        if m.get('ts') == parent_ts:
            continue   # parent itself, not our reply
        if _is_ours(m, bot_user_id):
            out.append({
                'ts': m.get('ts', ''),
                'parent_ts': parent_ts,
                'text_preview': _preview(m),
            })
    return out


def _is_ours(msg: dict, bot_user_id: str) -> bool:
    """True if the message was posted by THIS bot (not a different bot)."""
    if msg.get('user') == bot_user_id:
        return True
    # `bot_id` is a different namespace; cross-check via `bot_profile.user_id`
    # when present.
    bp = msg.get('bot_profile') or {}
    if bp.get('app_id') and msg.get('user') == bot_user_id:
        return True
    # Plain `bot_id` alone isn't enough — could be any bot. Require our user.
    return False


def _preview(msg: dict) -> str:
    """Short human preview for the dry-run table."""
    text = (msg.get('text') or '').replace('\n', ' ')
    if not text:
        blocks = msg.get('blocks') or []
        for b in blocks:
            el = (b.get('text') or {}).get('text') or ''
            if el:
                text = el.replace('\n', ' ')
                break
    return text[:90]


# ------------------------------------------------------------------ #
# Deletion
# ------------------------------------------------------------------ #


def _delete_one(client, channel_id: str, ts: str) -> bool:
    log = get_logger()
    try:
        client.chat_delete(channel=channel_id, ts=ts)
        log.info(f'  deleted {ts}')
        return True
    except SlackApiError as e:
        err = e.response.get('error') if hasattr(e, 'response') else str(e)
        if err == 'message_not_found':
            log.info(f'  {ts} already gone')
            return False
        if err == 'ratelimited':
            retry = int(e.response.headers.get('Retry-After', '5'))
            log.warning(f'  ratelimited; sleeping {retry}s')
            time.sleep(retry)
            return _delete_one(client, channel_id, ts)
        log.error(f'  chat.delete({ts}) failed: {err}')
        return False


# ------------------------------------------------------------------ #
# State
# ------------------------------------------------------------------ #


def _clear_state(parent_ts_set: Set[str]) -> int:
    """Remove matching parent_ts entries from the state file so the next
    cron fire re-processes them. Handles both the new dict shape
    (``{"messages": {ts: {...}}}``) and the pre-2026-04-22 list shape
    (``{"processed_messages": [ts, ...]}``) for forward-compat during
    deploy transitions.
    """
    path = Path(get_state_file())
    if not path.exists():
        return 0
    try:
        state = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return 0

    removed = 0

    # New dict shape
    msgs = state.get('messages')
    if isinstance(msgs, dict):
        for ts in list(msgs.keys()):
            if ts in parent_ts_set:
                msgs.pop(ts)
                removed += 1

    # Legacy list shape (pre-refactor)
    old_list = state.get('processed_messages')
    if isinstance(old_list, list):
        kept = [t for t in old_list if t not in parent_ts_set]
        removed += (len(old_list) - len(kept))
        state['processed_messages'] = kept

    path.write_text(json.dumps(state, indent=2))
    return removed


# ------------------------------------------------------------------ #
# Output
# ------------------------------------------------------------------ #


def _print_preview(targets: Iterable[dict], *, dry_run: bool) -> None:
    header_mode = 'DRY RUN — would delete:' if dry_run else 'Deleting:'
    targets = list(targets)
    print(header_mode)
    print(f'{"TS":<20}  {"PARENT_TS":<20}  TEXT PREVIEW')
    print('-' * 100)
    for t in targets:
        print(f'{t["ts"]:<20}  {str(t.get("parent_ts") or "-"):<20}  {t["text_preview"]}')


if __name__ == '__main__':
    sys.exit(main())
