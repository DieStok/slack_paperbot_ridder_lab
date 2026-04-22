"""src/state.py — new dict shape, migration, claim/release/done semantics."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from src.state import StateManager


@pytest.fixture
def state_path(tmp_path) -> Path:
    return tmp_path / 'processed_messages.json'


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text())


# ------------------------------------------------------------------ #
# Migration from old list shape
# ------------------------------------------------------------------ #


class TestMigration:
    def test_old_list_shape_migrates_to_dict_on_first_save(self, state_path):
        state_path.write_text(json.dumps({
            'processed_messages': ['1.1', '2.2', '3.3'],
            'last_run': '2026-04-20T10:00:00',
            'last_oldest_ts': '0.5',
        }))
        sm = StateManager(state_file=str(state_path))
        # Trigger a save by marking something done.
        sm.mark_done('4.4', job_id='jid')
        on_disk = _load_json(state_path)
        assert 'messages' in on_disk
        assert set(on_disk['messages'].keys()) == {'1.1', '2.2', '3.3', '4.4'}
        for ts in ('1.1', '2.2', '3.3'):
            assert on_disk['messages'][ts]['state'] == 'done'
            assert on_disk['messages'][ts]['job_id'] is None
        assert on_disk['last_run'] == '2026-04-20T10:00:00'
        assert on_disk['last_oldest_ts'] == '0.5'

    def test_new_dict_shape_loaded_unchanged(self, state_path):
        state_path.write_text(json.dumps({
            'last_run': '2026-04-20T10:00:00',
            'last_oldest_ts': '0.5',
            'messages': {
                '1.1': {'state': 'done', 'since': '2026-04-20T09:00:00', 'job_id': 'jid'},
            },
        }))
        sm = StateManager(state_file=str(state_path))
        assert sm.is_processed('1.1') is True
        raw = sm._raw()
        assert raw['messages']['1.1']['job_id'] == 'jid'

    def test_missing_file_starts_empty(self, state_path):
        sm = StateManager(state_file=str(state_path))
        assert sm.get_processed_count() == 0
        assert sm.all_message_ts() == []


# ------------------------------------------------------------------ #
# claim / release / mark_done
# ------------------------------------------------------------------ #


class TestClaimReleaseDone:
    def test_first_claim_succeeds(self, state_path):
        sm = StateManager(state_file=str(state_path))
        assert sm.claim('1.1') is True
        assert sm.is_processed('1.1') is False    # in_flight, not done
        raw = sm._raw()
        assert raw['messages']['1.1']['state'] == 'in_flight'

    def test_double_claim_returns_false(self, state_path):
        sm = StateManager(state_file=str(state_path))
        sm.claim('1.1')
        assert sm.claim('1.1') is False

    def test_claim_after_done_returns_false(self, state_path):
        sm = StateManager(state_file=str(state_path))
        sm.claim('1.1')
        sm.mark_done('1.1', job_id='jid')
        assert sm.claim('1.1') is False

    def test_release_undoes_in_flight(self, state_path):
        sm = StateManager(state_file=str(state_path))
        sm.claim('1.1')
        assert sm.release('1.1') is True
        # Now eligible again.
        assert sm.claim('1.1') is True

    def test_release_is_noop_on_done(self, state_path):
        sm = StateManager(state_file=str(state_path))
        sm.claim('1.1')
        sm.mark_done('1.1')
        assert sm.release('1.1') is False
        assert sm.is_processed('1.1') is True

    def test_mark_done_without_prior_claim(self, state_path):
        # Legacy behavior: mark_processed used to be called without claim.
        sm = StateManager(state_file=str(state_path))
        sm.mark_done('1.1', job_id='jid')
        assert sm.is_processed('1.1') is True

    def test_mark_done_preserves_existing_job_id_when_called_without_one(self, state_path):
        sm = StateManager(state_file=str(state_path))
        sm.claim('1.1', job_id='jid-original')
        sm.mark_done('1.1')     # no job_id kwarg
        raw = sm._raw()
        assert raw['messages']['1.1']['job_id'] == 'jid-original'

    def test_set_job_id_updates_in_flight_entry(self, state_path):
        sm = StateManager(state_file=str(state_path))
        sm.claim('1.1')
        sm.set_job_id('1.1', 'jid-later')
        assert sm._raw()['messages']['1.1']['job_id'] == 'jid-later'


# ------------------------------------------------------------------ #
# list_in_flight + reclaim_stale
# ------------------------------------------------------------------ #


class TestListAndReclaim:
    def test_list_in_flight_returns_only_in_flight(self, state_path):
        sm = StateManager(state_file=str(state_path))
        sm.claim('1.1')
        sm.claim('2.2')
        sm.mark_done('2.2')
        flight = dict((ts, jid) for ts, _, jid in sm.list_in_flight())
        assert flight == {'1.1': None}

    def test_reclaim_stale_only_takes_entries_past_grace(self, state_path):
        sm = StateManager(state_file=str(state_path))
        sm.claim('old.1', job_id='old-jid')
        sm.claim('new.2', job_id='new-jid')
        # Backdate old.1 by 30 minutes.
        raw = sm._raw()
        raw['messages']['old.1']['since'] = (
            datetime.utcnow() - timedelta(minutes=30)
        ).isoformat()
        sm._save_state()

        reclaimed = sm.reclaim_stale(grace=timedelta(minutes=20))
        assert reclaimed == [('old.1', 'old-jid')]
        # old.1 released; new.2 still in flight.
        assert 'old.1' not in sm._raw()['messages']
        assert sm._raw()['messages']['new.2']['state'] == 'in_flight'

    def test_reclaim_stale_no_matches(self, state_path):
        sm = StateManager(state_file=str(state_path))
        sm.claim('recent.1')
        assert sm.reclaim_stale(grace=timedelta(minutes=20)) == []


# ------------------------------------------------------------------ #
# Legacy API (is_processed / mark_processed / get_processed_count)
# ------------------------------------------------------------------ #


class TestLegacyShims:
    def test_is_processed_only_true_for_done(self, state_path):
        sm = StateManager(state_file=str(state_path))
        sm.claim('1.1')
        assert sm.is_processed('1.1') is False
        sm.mark_done('1.1')
        assert sm.is_processed('1.1') is True

    def test_mark_processed_is_mark_done_shim(self, state_path):
        sm = StateManager(state_file=str(state_path))
        sm.mark_processed('1.1')
        assert sm.is_processed('1.1') is True

    def test_get_processed_count_excludes_in_flight(self, state_path):
        sm = StateManager(state_file=str(state_path))
        sm.claim('1.1')
        sm.mark_done('2.2')
        assert sm.get_processed_count() == 1


# ------------------------------------------------------------------ #
# all_message_ts + forget + clear
# ------------------------------------------------------------------ #


class TestIntrospection:
    def test_all_message_ts_includes_all_states(self, state_path):
        sm = StateManager(state_file=str(state_path))
        sm.claim('1.1')
        sm.mark_done('2.2')
        assert set(sm.all_message_ts()) == {'1.1', '2.2'}

    def test_forget_removes_tracked_entry(self, state_path):
        sm = StateManager(state_file=str(state_path))
        sm.mark_done('1.1')
        assert sm.forget('1.1') is True
        assert sm.is_processed('1.1') is False
        assert sm.forget('1.1') is False   # already gone

    def test_clear_empties_everything(self, state_path):
        sm = StateManager(state_file=str(state_path))
        sm.claim('1.1')
        sm.mark_done('2.2')
        sm.set_last_run('2026-04-22T00:00:00')
        sm.set_oldest_ts('0.5')
        sm.clear()
        assert sm.get_processed_count() == 0
        assert sm.all_message_ts() == []
        assert sm.get_last_run() is None
        assert sm.get_oldest_ts() is None


# ------------------------------------------------------------------ #
# Scalars
# ------------------------------------------------------------------ #


def test_last_run_and_oldest_ts_round_trip(state_path):
    sm = StateManager(state_file=str(state_path))
    sm.set_last_run('2026-04-22T12:00:00')
    sm.set_oldest_ts('1776000000.000')
    # Re-instantiate to force reload from disk.
    sm2 = StateManager(state_file=str(state_path))
    assert sm2.get_last_run() == '2026-04-22T12:00:00'
    assert sm2.get_oldest_ts() == '1776000000.000'
