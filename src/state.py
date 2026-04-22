"""State management for tracking processed Slack messages.

State shape (new — post 2026-04-22 sbatch-per-message refactor)::

    {
        "last_run": "2026-04-22T09:23:23Z",
        "last_oldest_ts": "1776848400.119309",
        "messages": {
            "<parent_ts>": {
                "state":   "in_flight" | "done",
                "since":   "<iso timestamp when this state was entered>",
                "job_id":  "<slurm jobid or null>",
            },
            ...
        },
    }

The old shape was ``{"processed_messages": [<ts>, ...], ...}``. On first load
we detect the list form and migrate in place, stamping every entry as
``state: done, since: last_run``. Conservative: pre-refactor entries were in
fact processed, so marking them done prevents double-posting.

Concurrency: the dispatcher process holds a flock on
``data/dispatcher.lock`` — only one dispatcher writes to this file at a
time. Workers write their own single ``mark_done`` call; that's the only
write path from compute nodes. StateManager itself is intentionally NOT
flocked; the dispatcher-level lock is the guarantee.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .utils.config_loader import get_state_file
from .utils.logger import get_logger


class StateManager:
    """Persistent state for the bot. See module docstring for shape."""

    def __init__(self, state_file: Optional[str] = None):
        self.state_file = Path(state_file or get_state_file())
        self.logger = get_logger()
        self._state = self._load_state()

    # ------------------------------------------------------------------ #
    # Load / save / migration
    # ------------------------------------------------------------------ #

    def _load_state(self) -> dict:
        if not self.state_file.exists():
            return self._empty_state()
        try:
            with open(self.state_file) as f:
                raw = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            self.logger.warning(f"Error loading state file: {e}. Starting fresh.")
            return self._empty_state()

        return self._migrate_if_needed(raw)

    def _save_state(self) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(self.state_file, 'w') as f:
                json.dump(self._state, f, indent=2)
        except OSError as e:
            self.logger.error(f"Error saving state file: {e}")

    @staticmethod
    def _empty_state() -> dict:
        return {
            'last_run': None,
            'last_oldest_ts': None,
            'messages': {},
        }

    def _migrate_if_needed(self, raw: dict) -> dict:
        """Old list-shape → new dict-shape, conservative (old entries = done)."""
        if 'messages' in raw and isinstance(raw['messages'], dict):
            # Already new shape.
            raw.setdefault('last_run', None)
            raw.setdefault('last_oldest_ts', None)
            return raw

        # Old shape: {"processed_messages": [ts, ...], "last_run": ..., "last_oldest_ts": ...}
        old_list: List[str] = raw.get('processed_messages') or []
        since = raw.get('last_run') or datetime.utcnow().isoformat()
        migrated = {
            'last_run': raw.get('last_run'),
            'last_oldest_ts': raw.get('last_oldest_ts'),
            'messages': {
                ts: {'state': 'done', 'since': since, 'job_id': None}
                for ts in old_list
            },
        }
        self.logger.info(
            f'state: migrated {len(old_list)} pre-refactor entries to dict shape'
        )
        return migrated

    # ------------------------------------------------------------------ #
    # Dispatcher-worker API (new)
    # ------------------------------------------------------------------ #

    def claim(self, message_ts: str, *, job_id: Optional[str] = None) -> bool:
        """Mark a parent ``in_flight`` iff it's eligible.

        Returns True when the claim succeeds, False when the message is
        already ``done`` or already ``in_flight`` (callers should reclaim
        stale ``in_flight`` entries via :meth:`release` first).
        """
        entry = self._state['messages'].get(message_ts)
        if entry is not None:
            if entry.get('state') in ('done', 'in_flight'):
                return False
        self._state['messages'][message_ts] = {
            'state': 'in_flight',
            'since': datetime.utcnow().isoformat(),
            'job_id': job_id,
        }
        self._save_state()
        return True

    def release(self, message_ts: str) -> bool:
        """Drop an ``in_flight`` marker so the parent becomes eligible again.

        Used for stale-reclaim and for post-sbatch cleanup when submission
        itself failed. No-op if the entry doesn't exist or is ``done``.
        """
        entry = self._state['messages'].get(message_ts)
        if not entry or entry.get('state') != 'in_flight':
            return False
        self._state['messages'].pop(message_ts, None)
        self._save_state()
        return True

    def mark_done(self, message_ts: str, *, job_id: Optional[str] = None) -> None:
        """Flip ``in_flight`` (or absent) → ``done``. Called by the worker."""
        prev = self._state['messages'].get(message_ts) or {}
        self._state['messages'][message_ts] = {
            'state': 'done',
            'since': datetime.utcnow().isoformat(),
            'job_id': job_id if job_id is not None else prev.get('job_id'),
        }
        self._save_state()

    def set_job_id(self, message_ts: str, job_id: str) -> None:
        """Update a previously-claimed ``in_flight`` entry with its sbatch jobid."""
        entry = self._state['messages'].get(message_ts)
        if entry is None:
            return
        entry['job_id'] = job_id
        self._save_state()

    def list_in_flight(self) -> List[Tuple[str, datetime, Optional[str]]]:
        """Return ``[(ts, since_dt, job_id), ...]`` for all ``in_flight`` entries."""
        out: List[Tuple[str, datetime, Optional[str]]] = []
        for ts, entry in self._state['messages'].items():
            if entry.get('state') != 'in_flight':
                continue
            since_s = entry.get('since') or ''
            try:
                since_dt = datetime.fromisoformat(since_s)
            except ValueError:
                since_dt = datetime.utcnow()       # treat unparseable as "now"
            out.append((ts, since_dt, entry.get('job_id')))
        return out

    def reclaim_stale(self, *, grace: timedelta) -> List[Tuple[str, Optional[str]]]:
        """Release every ``in_flight`` entry older than ``grace``.

        Returns the list of ``(ts, job_id_to_scancel)`` tuples the caller
        should ``scancel`` as a belt-and-suspenders guard (in case the old
        job is still queued). The entries are already released from state
        before this returns.
        """
        now = datetime.utcnow()
        reclaimed: List[Tuple[str, Optional[str]]] = []
        for ts, since, job_id in self.list_in_flight():
            if now - since > grace:
                reclaimed.append((ts, job_id))
        for ts, _ in reclaimed:
            self.release(ts)
        if reclaimed:
            self.logger.info(
                f'state: reclaimed {len(reclaimed)} stale in_flight entr(y|ies) '
                f'(> {grace.total_seconds():.0f}s old)'
            )
        return reclaimed

    # ------------------------------------------------------------------ #
    # Legacy API (shims over the dict shape)
    # ------------------------------------------------------------------ #

    def is_processed(self, message_ts: str) -> bool:
        """True iff the message has been *completed* (state=done)."""
        entry = self._state['messages'].get(message_ts)
        return bool(entry and entry.get('state') == 'done')

    def mark_processed(self, message_ts: str) -> None:
        """Legacy shim — equivalent to :meth:`mark_done` without a job_id."""
        self.mark_done(message_ts, job_id=None)

    def get_processed_count(self) -> int:
        return sum(
            1 for e in self._state['messages'].values()
            if e.get('state') == 'done'
        )

    # ------------------------------------------------------------------ #
    # Scalars (unchanged)
    # ------------------------------------------------------------------ #

    def get_last_run(self) -> Optional[str]:
        return self._state.get('last_run')

    def set_last_run(self, timestamp: Optional[str] = None) -> None:
        self._state['last_run'] = timestamp or datetime.utcnow().isoformat()
        self._save_state()

    def get_oldest_ts(self) -> Optional[str]:
        return self._state.get('last_oldest_ts')

    def set_oldest_ts(self, ts: str) -> None:
        self._state['last_oldest_ts'] = ts
        self._save_state()

    # ------------------------------------------------------------------ #
    # Introspection + reset (used by scripts/delete_bot_messages.py)
    # ------------------------------------------------------------------ #

    def all_message_ts(self) -> List[str]:
        """Return every tracked ``parent_ts`` regardless of state."""
        return list(self._state['messages'].keys())

    def forget(self, message_ts: str) -> bool:
        """Remove a tracked ``parent_ts`` from state entirely.

        Used by ``scripts/delete_bot_messages.py --clear-state`` so a
        message can be re-posted on the next cron fire.
        """
        if message_ts in self._state['messages']:
            self._state['messages'].pop(message_ts)
            self._save_state()
            return True
        return False

    def clear(self) -> None:
        self._state = self._empty_state()
        self._save_state()
        self.logger.info("State cleared")

    # ------------------------------------------------------------------ #
    # Raw access (tests / debugging)
    # ------------------------------------------------------------------ #

    def _raw(self) -> dict:
        """Return the underlying dict (tests only — do NOT mutate)."""
        return self._state
