"""Dry-run mode: traverse the bot pipeline but print/render instead of posting.

Entry point: `run_dry_run(...)` — called by `bot.run_bot(mode='dryrun')`.
"""

from .report import run_dry_run

__all__ = ['run_dry_run']
