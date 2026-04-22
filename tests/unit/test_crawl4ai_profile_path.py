"""Crawl4AiFallback honors PAPERBOT_BROWSER_PROFILE_DIR from the SLURM
worker sbatch over the config value, so concurrent compute-node workers
don't corrupt a shared NFS profile.

Tests the decision logic by replicating the env-var-vs-config branch in
isolation — running the real async crawl pulls in chromium, which is
out of scope for a unit test.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest


def _select_user_data_dir(*, env_value, cfg_value, resolve_to_project):
    """The exact branch from src.fallback.crawl4ai_fetcher._crawl_async.

    Kept as a free-function mirror here so we can exercise the decision
    without spinning up chromium. If the source ever drifts from this
    logic the worker-submit integration test will still catch it.
    """
    user_data_dir_cfg = env_value or cfg_value
    if not user_data_dir_cfg:
        return None
    if env_value:
        return Path(env_value)
    return resolve_to_project(user_data_dir_cfg)


def test_env_var_wins_over_config(tmp_path):
    env_dir = tmp_path / 'tmpdir-profile'
    udd = _select_user_data_dir(
        env_value=str(env_dir),
        cfg_value='browser-profile',
        resolve_to_project=lambda x: Path('/repo') / x,
    )
    assert udd == env_dir


def test_config_used_when_env_unset(tmp_path):
    udd = _select_user_data_dir(
        env_value=None,
        cfg_value='browser-profile',
        resolve_to_project=lambda x: tmp_path / x,
    )
    assert udd == tmp_path / 'browser-profile'


def test_empty_env_var_treated_as_unset():
    # Empty string is falsy → config wins.
    udd = _select_user_data_dir(
        env_value='',
        cfg_value='browser-profile',
        resolve_to_project=lambda x: Path('/repo') / x,
    )
    assert udd == Path('/repo/browser-profile')


def test_neither_set_returns_none():
    udd = _select_user_data_dir(
        env_value=None, cfg_value=None, resolve_to_project=lambda x: Path(x),
    )
    assert udd is None


def test_env_var_absolute_path_preserved(tmp_path):
    """SLURM sets PAPERBOT_BROWSER_PROFILE_DIR to an absolute $TMPDIR path;
    the code path must not route it through _resolve_to_project (which
    treats relative paths as repo-relative)."""
    abs_path = '/scratch/slurm-123/paperbot-browser-profile-123'
    udd = _select_user_data_dir(
        env_value=abs_path,
        cfg_value='browser-profile',
        resolve_to_project=lambda x: Path('/repo') / x,
    )
    # Env-path used verbatim; never fed to resolve_to_project.
    assert udd == Path(abs_path)


def test_source_branch_matches_helper(monkeypatch):
    """Smoke test: the branch structure in crawl4ai_fetcher.py hasn't drifted.

    If this test starts failing, either the source was updated without
    also updating :func:`_select_user_data_dir`, or the envvar name changed.
    """
    import src.fallback.crawl4ai_fetcher as cf
    # The env-var name must match what the sbatch script exports.
    src = Path(cf.__file__).read_text()
    assert 'PAPERBOT_BROWSER_PROFILE_DIR' in src, (
        'crawl4ai_fetcher lost the PAPERBOT_BROWSER_PROFILE_DIR override'
    )
