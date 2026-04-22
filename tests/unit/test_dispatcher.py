"""src/bot.run_dispatcher — submit-node dispatcher behavior.

Verifies:
  * eligible parents → state claim + sbatch submit
  * already-done / in-flight parents skipped
  * parents with no paper URLs marked done without sbatch
  * filtered (should_process_message=False) messages marked done, no sbatch
  * stale in-flight entries reclaimed (and scancel'd) before re-submit
  * sbatch submit failure → state release, dispatcher keeps going
  * flock: a second dispatcher concurrent with a first is a no-op
"""

from __future__ import annotations

import multiprocessing
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import List

import pytest

from src import bot
from src.state import StateManager


# ---------------------------------------------------------------- #
# Fixtures
# ---------------------------------------------------------------- #


@pytest.fixture
def state_path(tmp_path, monkeypatch) -> Path:
    path = tmp_path / 'processed_messages.json'
    monkeypatch.setattr('src.state.get_state_file', lambda: str(path))
    return path


@pytest.fixture
def project_root(tmp_path, monkeypatch) -> Path:
    monkeypatch.setattr('src.bot.get_project_root', lambda: tmp_path)
    return tmp_path


@pytest.fixture
def slack_ok(monkeypatch):
    monkeypatch.setattr('src.bot.test_connection', lambda: True)


@pytest.fixture
def fake_cfg(monkeypatch):
    cfg = {
        'slurm': {'worker': {'time_min': 20, 'grace_extra_min': 5}},
        'dispatcher': {'lock_file': 'data/dispatcher.lock'},
    }
    monkeypatch.setattr('src.bot.get_config', lambda: cfg)
    return cfg


def _install_messages(monkeypatch, messages: List[dict]):
    monkeypatch.setattr('src.bot.fetch_recent_messages',
                        lambda oldest_ts=None: list(messages))


def _install_url_detector(monkeypatch, urls_for_text):
    """urls_for_text: callable text->List[str]"""
    monkeypatch.setattr('src.bot.get_all_paper_urls', urls_for_text)


def _install_submit_recorder(monkeypatch, *, fail_for=None, raise_for=None):
    """Returns a list that captures each (ts, cfg, project_root) call."""
    calls = []
    fail_for = set(fail_for or [])
    raise_for = set(raise_for or [])

    def fake_submit(ts, *, cfg, project_root, **_):
        calls.append({'ts': ts, 'cfg': cfg, 'project_root': project_root})
        if ts in raise_for:
            raise RuntimeError('simulated sbatch failure')
        if ts in fail_for:
            raise RuntimeError('simulated sbatch failure')
        # jobid derived from ts so we can assert on it.
        return f'jid-{ts}'

    monkeypatch.setattr('src.bot.submit_worker', fake_submit)
    return calls


def _install_scancel_recorder(monkeypatch):
    cancelled = []
    monkeypatch.setattr('src.bot.scancel',
                        lambda jid, **_: cancelled.append(jid) or True)
    return cancelled


def _install_should_process(monkeypatch, decision=True):
    monkeypatch.setattr('src.bot.should_process_message', lambda m: decision)


# ---------------------------------------------------------------- #
# Eligibility + submit
# ---------------------------------------------------------------- #


def test_eligible_parents_get_sbatched(
    state_path, project_root, slack_ok, fake_cfg, monkeypatch,
):
    _install_messages(monkeypatch, [
        {'ts': '1.1', 'text': 'https://arxiv.org/abs/2604.1'},
        {'ts': '2.2', 'text': 'https://doi.org/10.1/x https://doi.org/10.1/y'},
    ])
    _install_url_detector(monkeypatch, lambda t: t.split())
    _install_should_process(monkeypatch, True)
    calls = _install_submit_recorder(monkeypatch)

    rc = bot.run_dispatcher()

    assert rc == 0
    assert [c['ts'] for c in calls] == ['1.1', '2.2']
    sm = StateManager(state_file=str(state_path))
    assert sm._raw()['messages']['1.1']['state'] == 'in_flight'
    assert sm._raw()['messages']['1.1']['job_id'] == 'jid-1.1'
    assert sm._raw()['messages']['2.2']['job_id'] == 'jid-2.2'


def test_already_done_parent_skipped(
    state_path, project_root, slack_ok, fake_cfg, monkeypatch,
):
    # Pre-seed state: 1.1 done.
    sm = StateManager(state_file=str(state_path))
    sm.mark_done('1.1', job_id='old-jid')

    _install_messages(monkeypatch, [
        {'ts': '1.1', 'text': 'https://arxiv.org/abs/a'},
        {'ts': '2.2', 'text': 'https://arxiv.org/abs/b'},
    ])
    _install_url_detector(monkeypatch, lambda t: t.split())
    _install_should_process(monkeypatch, True)
    calls = _install_submit_recorder(monkeypatch)

    bot.run_dispatcher()

    assert [c['ts'] for c in calls] == ['2.2']   # 1.1 skipped


def test_recently_in_flight_parent_skipped(
    state_path, project_root, slack_ok, fake_cfg, monkeypatch,
):
    sm = StateManager(state_file=str(state_path))
    sm.claim('1.1', job_id='running-jid')        # recent in-flight

    _install_messages(monkeypatch, [
        {'ts': '1.1', 'text': 'https://arxiv.org/abs/a'},
    ])
    _install_url_detector(monkeypatch, lambda t: t.split())
    _install_should_process(monkeypatch, True)
    calls = _install_submit_recorder(monkeypatch)

    bot.run_dispatcher()

    assert calls == []


def test_parent_with_no_urls_marked_done_without_sbatch(
    state_path, project_root, slack_ok, fake_cfg, monkeypatch,
):
    _install_messages(monkeypatch, [
        {'ts': '1.1', 'text': 'just chatter, no URL'},
    ])
    _install_url_detector(monkeypatch, lambda t: [])
    _install_should_process(monkeypatch, True)
    calls = _install_submit_recorder(monkeypatch)

    bot.run_dispatcher()

    assert calls == []
    sm = StateManager(state_file=str(state_path))
    assert sm.is_processed('1.1') is True


def test_filtered_message_marked_done_no_sbatch(
    state_path, project_root, slack_ok, fake_cfg, monkeypatch,
):
    _install_messages(monkeypatch, [
        {'ts': '1.1', 'text': 'https://arxiv.org/abs/a', 'bot_id': 'B1'},  # bot msg
    ])
    _install_url_detector(monkeypatch, lambda t: t.split())
    _install_should_process(monkeypatch, False)
    calls = _install_submit_recorder(monkeypatch)

    bot.run_dispatcher()

    assert calls == []
    sm = StateManager(state_file=str(state_path))
    assert sm.is_processed('1.1') is True


# ---------------------------------------------------------------- #
# Stale reclaim
# ---------------------------------------------------------------- #


def test_stale_in_flight_reclaimed_and_resubmitted(
    state_path, project_root, slack_ok, fake_cfg, monkeypatch,
):
    # Seed: 1.1 in_flight with since=30 min ago. grace = time_min(20) + 5 = 25.
    sm = StateManager(state_file=str(state_path))
    sm.claim('1.1', job_id='stale-jid')
    sm._raw()['messages']['1.1']['since'] = (
        datetime.utcnow() - timedelta(minutes=30)
    ).isoformat()
    sm._save_state()

    _install_messages(monkeypatch, [
        {'ts': '1.1', 'text': 'https://arxiv.org/abs/a'},
    ])
    _install_url_detector(monkeypatch, lambda t: t.split())
    _install_should_process(monkeypatch, True)
    calls = _install_submit_recorder(monkeypatch)
    cancelled = _install_scancel_recorder(monkeypatch)

    bot.run_dispatcher()

    assert cancelled == ['stale-jid']            # old queued job scancel'd
    assert [c['ts'] for c in calls] == ['1.1']   # re-submitted
    sm2 = StateManager(state_file=str(state_path))
    assert sm2._raw()['messages']['1.1']['job_id'] == 'jid-1.1'


# ---------------------------------------------------------------- #
# sbatch failure path
# ---------------------------------------------------------------- #


def test_submit_failure_releases_claim_and_continues(
    state_path, project_root, slack_ok, fake_cfg, monkeypatch,
):
    _install_messages(monkeypatch, [
        {'ts': '1.1', 'text': 'https://arxiv.org/abs/a'},
        {'ts': '2.2', 'text': 'https://arxiv.org/abs/b'},
    ])
    _install_url_detector(monkeypatch, lambda t: t.split())
    _install_should_process(monkeypatch, True)
    calls = _install_submit_recorder(monkeypatch, raise_for={'1.1'})

    rc = bot.run_dispatcher()

    # 1.1 attempted + failed, 2.2 succeeded → rc=2 (partial failure)
    assert rc == 2
    assert [c['ts'] for c in calls] == ['1.1', '2.2']
    sm = StateManager(state_file=str(state_path))
    # 1.1 claim released (neither in_flight nor done) → eligible again next fire
    assert '1.1' not in sm._raw()['messages']
    # 2.2 is in_flight with jobid set
    assert sm._raw()['messages']['2.2']['state'] == 'in_flight'
    assert sm._raw()['messages']['2.2']['job_id'] == 'jid-2.2'


# ---------------------------------------------------------------- #
# flock — concurrent dispatchers
# ---------------------------------------------------------------- #


def _hold_lock_child(lock_path_s: str, hold_seconds: float):
    """Child process: acquire the flock and hold it for N seconds."""
    import fcntl as _fcntl
    import os as _os
    fd = _os.open(lock_path_s, _os.O_RDWR | _os.O_CREAT, 0o600)
    _fcntl.flock(fd, _fcntl.LOCK_EX)
    time.sleep(hold_seconds)
    _fcntl.flock(fd, _fcntl.LOCK_UN)
    _os.close(fd)


def test_flock_second_dispatcher_is_noop(
    state_path, project_root, slack_ok, fake_cfg, monkeypatch,
):
    # Make sure the parent dir for the lock exists.
    lock_path = project_root / 'data' / 'dispatcher.lock'
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    # Child process holds the lock for 2 seconds.
    p = multiprocessing.Process(target=_hold_lock_child, args=(str(lock_path), 2.0))
    p.start()
    # Give the child time to grab the lock.
    time.sleep(0.4)

    # We install nothing that would be called: if the dispatcher ran its
    # inner body, it would crash on the missing messages fixture.
    calls_made = {'count': 0}
    def recorder(*a, **kw):
        calls_made['count'] += 1
        return []
    monkeypatch.setattr('src.bot.fetch_recent_messages', recorder)

    rc = bot.run_dispatcher()
    assert rc == 0
    assert calls_made['count'] == 0

    p.join()


def test_flock_released_after_successful_run(
    state_path, project_root, slack_ok, fake_cfg, monkeypatch,
):
    _install_messages(monkeypatch, [])
    bot.run_dispatcher()

    # A second (sequential) run should still find nothing to do, not
    # "already running". Ensures the lock is released on context exit.
    _install_messages(monkeypatch, [])
    rc = bot.run_dispatcher()
    assert rc == 0
