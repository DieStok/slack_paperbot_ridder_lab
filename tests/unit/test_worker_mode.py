"""src/bot.run_worker — single-parent processing end-to-end.

Verifies:
  * happy path resolves + posts + marks state done
  * post failure leaves state in_flight for reclaim
  * missing Slack message → non-zero exit, no state mutation
  * post-log HTML filename is suffixed with the parent_ts
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from unittest import mock

import pytest

from src import bot
from src.diagnostics import ChainTrace
from src.models.paper_metadata import PaperMetadata
from src.state import StateManager


@pytest.fixture
def state_path(tmp_path, monkeypatch) -> Path:
    path = tmp_path / 'processed_messages.json'
    monkeypatch.setattr('src.state.get_state_file', lambda: str(path))
    return path


@pytest.fixture
def post_logs_dir(tmp_path, monkeypatch) -> Path:
    """Redirect post_log + project_root to tmp_path so the worker's HTML
    artifact lands inside the test sandbox."""
    monkeypatch.setattr('src.bot.get_project_root', lambda: tmp_path)
    return tmp_path / 'data' / 'post_logs'


@pytest.fixture
def fake_cfg(monkeypatch):
    cfg = {
        'slack': {'channel_name': 'fyi-papers', 'max_papers_per_post': 10,
                  'multi_paper_layout': 'chunked', 'chunked_cards_per_reply': 4},
        'diagnostics': {
            'post_logs': {'enabled': True, 'retention_days': 30,
                          'output_dir': 'data/post_logs'},
            'upgrade_checks': {'enabled': False},
        },
    }
    monkeypatch.setattr('src.bot.get_config', lambda: cfg)
    return cfg


@pytest.fixture
def _slack_channel(monkeypatch):
    monkeypatch.setattr('src.bot.get_slack_channel_id', lambda: 'C123')


@pytest.fixture
def _connects(monkeypatch):
    monkeypatch.setattr('src.bot.test_connection', lambda: True)


def _meta(title='A Paper'):
    return PaperMetadata(
        title=title, authors=['Alice'], abstract='ok',
        doi='10.1234/x', url='https://doi.org/10.1234/x',
        publisher='nature', publication_date='2026-03-15',
    )


# ------------------------------------------------------------------ #
# Happy path
# ------------------------------------------------------------------ #


def test_worker_happy_path_marks_done(
    state_path, post_logs_dir, fake_cfg, _slack_channel, _connects, monkeypatch,
):
    monkeypatch.setattr('src.bot.fetch_message_by_ts',
                        lambda ts: {'ts': ts, 'text': 'https://doi.org/10.1234/x',
                                    'user': 'U1'})
    monkeypatch.setattr('src.bot.should_process_message', lambda m: True)
    meta, trace = _meta(), ChainTrace(url='https://doi.org/10.1234/x')
    monkeypatch.setattr('src.bot.process_message', lambda text: [(meta, trace)])
    monkeypatch.setattr('src.bot.post_paper_response',
                        lambda ch, ts, m, trace=None: True)

    rc = bot.run_worker('1.1')

    assert rc == 0
    # State flipped to done.
    sm = StateManager(state_file=str(state_path))
    assert sm.is_processed('1.1') is True
    # HTML artifact exists and is suffixed with the parent_ts.
    assert post_logs_dir.exists()
    htmls = list(post_logs_dir.glob('*-1_1.html'))
    assert len(htmls) == 1


def test_worker_records_slurm_jobid_on_done(
    state_path, post_logs_dir, fake_cfg, _slack_channel, _connects, monkeypatch,
):
    monkeypatch.setenv('SLURM_JOB_ID', 'jid-999')
    monkeypatch.setattr('src.bot.fetch_message_by_ts',
                        lambda ts: {'ts': ts, 'text': 'x', 'user': 'U1'})
    monkeypatch.setattr('src.bot.should_process_message', lambda m: True)
    meta, trace = _meta(), ChainTrace(url='x')
    monkeypatch.setattr('src.bot.process_message', lambda text: [(meta, trace)])
    monkeypatch.setattr('src.bot.post_paper_response',
                        lambda ch, ts, m, trace=None: True)

    bot.run_worker('2.2')
    sm = StateManager(state_file=str(state_path))
    assert sm._raw()['messages']['2.2']['job_id'] == 'jid-999'


# ------------------------------------------------------------------ #
# Failure paths
# ------------------------------------------------------------------ #


def test_worker_post_failure_leaves_in_flight(
    state_path, post_logs_dir, fake_cfg, _slack_channel, _connects, monkeypatch,
):
    # Seed state as in_flight so the dispatcher has already claimed this parent.
    sm = StateManager(state_file=str(state_path))
    sm.claim('3.3', job_id='claimed-jid')

    monkeypatch.setattr('src.bot.fetch_message_by_ts',
                        lambda ts: {'ts': ts, 'text': 'x', 'user': 'U1'})
    monkeypatch.setattr('src.bot.should_process_message', lambda m: True)
    meta, trace = _meta(), ChainTrace(url='x')
    monkeypatch.setattr('src.bot.process_message', lambda text: [(meta, trace)])
    monkeypatch.setattr('src.bot.post_paper_response',
                        lambda ch, ts, m, trace=None: False)   # post fails

    rc = bot.run_worker('3.3')

    assert rc == 1
    sm2 = StateManager(state_file=str(state_path))
    assert sm2.is_processed('3.3') is False    # still in_flight, awaiting reclaim
    # Entry remains in_flight, not deleted.
    assert sm2._raw()['messages']['3.3']['state'] == 'in_flight'


def test_worker_missing_message_exits_nonzero(
    state_path, post_logs_dir, fake_cfg, _slack_channel, _connects, monkeypatch,
):
    monkeypatch.setattr('src.bot.fetch_message_by_ts', lambda ts: None)

    rc = bot.run_worker('4.4')

    assert rc == 1
    sm = StateManager(state_file=str(state_path))
    # No state written at all for this parent.
    assert '4.4' not in sm._raw()['messages']


def test_worker_no_papers_in_message_marks_done(
    state_path, post_logs_dir, fake_cfg, _slack_channel, _connects, monkeypatch,
):
    """If process_message returns [] (no URLs survived filtering), the
    worker still marks the parent done — re-running wouldn't help."""
    monkeypatch.setattr('src.bot.fetch_message_by_ts',
                        lambda ts: {'ts': ts, 'text': 'just a chat message',
                                    'user': 'U1'})
    monkeypatch.setattr('src.bot.should_process_message', lambda m: True)
    monkeypatch.setattr('src.bot.process_message', lambda text: [])

    rc = bot.run_worker('5.5')

    assert rc == 0
    sm = StateManager(state_file=str(state_path))
    assert sm.is_processed('5.5') is True


def test_worker_slack_connect_failure(
    state_path, post_logs_dir, fake_cfg, _slack_channel, monkeypatch,
):
    monkeypatch.setattr('src.bot.test_connection', lambda: False)

    rc = bot.run_worker('6.6')

    assert rc == 1
    sm = StateManager(state_file=str(state_path))
    assert '6.6' not in sm._raw()['messages']
