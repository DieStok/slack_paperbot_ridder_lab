#!/usr/bin/env python3
"""Entry script for running the paper bot via cron (or manually).

Usage
-----
    uv run run.py                         # normal run; ignores messages >180d old
    uv run run.py --all-messages          # process ALL messages regardless of age
    uv run run.py --dry-run               # scan + resolve but never post; writes HTML
    uv run run.py --dry-run --lookback-hours 48 --open
                                          # custom lookback window, open HTML in browser

Cron example (08:00, 10:00, 12:00, 14:00, 16:00, 18:00, 22:00):
    0 8,10,12,14,16,18,22 * * * cd /path/to/slack-paper-bot && .venv/bin/python run.py
"""

import argparse
import os
import sys
from pathlib import Path

# Ensure the project root is on the Python path (editable install also handles this).
project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))


def _parse_argv() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description='Slack Paper Bot — fetch recent messages, extract paper metadata, post or preview.'
    )
    p.add_argument('--all-messages', action='store_true',
                   help='Process all messages regardless of age (overrides max_message_age_days)')
    p.add_argument('--dry-run', action='store_true',
                   help='Scan and resolve papers, but never post or update state; write HTML artifact.')
    p.add_argument('--lookback-hours', type=int, default=None,
                   help='Override the fetch window (hours). In live mode this temporarily ignores '
                        'state.last_oldest_ts so you can post for a wider backlog on one run; '
                        'dedup via state.processed_messages still prevents double-posting.')
    p.add_argument('--open', action='store_true',
                   help='Open dry-run HTML artifact in a browser when it finishes (dry-run only).')
    p.add_argument('--only-parent-ts', metavar='TS', default=None,
                   help='Worker mode (SLURM): process exactly this parent-message timestamp '
                        'and exit. Used by the dispatcher when it sbatches one job per '
                        'message. Mutually exclusive with --dry-run.')
    return p.parse_args()


def main():
    args = _parse_argv()
    if args.all_messages:
        os.environ['PROCESS_ALL_MESSAGES'] = 'true'
    if args.lookback_hours is not None:
        # Consumed by bot.run_bot + dryrun.report when the arg isn't passed
        # through explicitly. Env var is the simplest thread-through.
        os.environ['LOOKBACK_HOURS_OVERRIDE'] = str(args.lookback_hours)

    if args.dry_run and args.only_parent_ts:
        print('error: --dry-run and --only-parent-ts are mutually exclusive',
              file=sys.stderr)
        sys.exit(2)

    if args.dry_run:
        from src.bot import main_dry_run
        sys.exit(main_dry_run(lookback_hours=args.lookback_hours, open_browser=args.open))

    if args.only_parent_ts:
        from src.bot import main_worker
        main_worker(args.only_parent_ts)
        return

    from src.bot import main as bot_main
    bot_main()


if __name__ == '__main__':
    main()
