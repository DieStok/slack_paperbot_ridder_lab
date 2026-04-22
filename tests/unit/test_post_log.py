"""src/post_log.py — live-run audit HTML + retention prune."""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from src.diagnostics import ChainTrace
from src.models.paper_metadata import PaperMetadata
from src.post_log import PostLog, prune_old_logs


@pytest.fixture
def cfg():
    return {
        'diagnostics': {
            'post_logs': {
                'enabled': True,
                'retention_days': 30,
                'output_dir': 'data/post_logs',
            },
        },
    }


@pytest.fixture
def meta():
    return PaperMetadata(
        title='A Paper', authors=['Alice', 'Bob'], abstract='Ok.',
        doi='10.1234/x', url='https://doi.org/10.1234/x',
        publisher='nature', publication_date='2026-03-15',
    )


@pytest.fixture
def trace():
    return ChainTrace(url='https://example.com/x')


# ---------------------------------------------------------------- #
# Write
# ---------------------------------------------------------------- #


def test_empty_run_writes_no_file(tmp_path, cfg):
    pl = PostLog(channel_name='c', lookback_hours=24)
    assert pl.write_html(project_root=tmp_path, cfg=cfg) is None
    # directory may or may not exist; either way, no html files written.
    assert list((tmp_path / 'data' / 'post_logs').glob('*.html')) == []


def test_populated_run_writes_file_with_title(tmp_path, cfg, meta, trace):
    pl = PostLog(channel_name='fyi-papers', lookback_hours=24)
    pl.record(parent_ts='1.2', parent_text='a link', meta=meta, trace=trace, posted=True)
    out = pl.write_html(project_root=tmp_path, cfg=cfg)
    assert out is not None and out.exists()
    body = out.read_text(encoding='utf-8')
    # Title carries the live-run marker so humans can tell it apart from dry-run reports.
    assert 'live-run' in body
    assert 'A Paper' in body
    assert 'fyi-papers' in body


def test_disabled_skips_write(tmp_path, meta, trace):
    pl = PostLog(channel_name='c', lookback_hours=24)
    pl.record(parent_ts='1', parent_text='x', meta=meta, trace=trace, posted=True)
    off = {'diagnostics': {'post_logs': {'enabled': False}}}
    assert pl.write_html(project_root=tmp_path, cfg=off) is None


def test_not_posted_renders_as_skip(tmp_path, cfg, meta, trace):
    pl = PostLog(channel_name='c', lookback_hours=24)
    pl.record(parent_ts='1', parent_text='x', meta=meta, trace=trace, posted=False)
    out = pl.write_html(project_root=tmp_path, cfg=cfg)
    body = out.read_text(encoding='utf-8')
    assert 'SKIP' in body
    assert 'not posted' in body


# ---------------------------------------------------------------- #
# Prune
# ---------------------------------------------------------------- #


def test_prune_removes_old_files(tmp_path, cfg):
    log_dir = tmp_path / 'data' / 'post_logs'
    log_dir.mkdir(parents=True)
    old = log_dir / 'old.html'
    new = log_dir / 'new.html'
    old.write_text('<html/>', encoding='utf-8')
    new.write_text('<html/>', encoding='utf-8')
    # Backdate `old` to 60 days ago.
    past = (datetime.now() - timedelta(days=60)).timestamp()
    os.utime(old, (past, past))

    deleted = prune_old_logs(project_root=tmp_path, cfg=cfg)
    assert deleted == 1
    assert not old.exists()
    assert new.exists()


def test_prune_noop_when_directory_missing(tmp_path, cfg):
    assert prune_old_logs(project_root=tmp_path, cfg=cfg) == 0


def test_prune_noop_when_disabled(tmp_path):
    log_dir = tmp_path / 'data' / 'post_logs'
    log_dir.mkdir(parents=True)
    old = log_dir / 'old.html'
    old.write_text('<html/>', encoding='utf-8')
    past = (datetime.now() - timedelta(days=60)).timestamp()
    os.utime(old, (past, past))

    off = {'diagnostics': {'post_logs': {'enabled': False, 'retention_days': 30}}}
    assert prune_old_logs(project_root=tmp_path, cfg=off) == 0
    assert old.exists()


def test_prune_noop_when_retention_zero(tmp_path):
    log_dir = tmp_path / 'data' / 'post_logs'
    log_dir.mkdir(parents=True)
    (log_dir / 'any.html').write_text('<html/>', encoding='utf-8')
    off = {'diagnostics': {'post_logs': {'enabled': True, 'retention_days': 0}}}
    assert prune_old_logs(project_root=tmp_path, cfg=off) == 0
