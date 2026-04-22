"""src/slurm/worker_submit — sbatch script generation + submission."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import List, Optional

import pytest

from src.slurm.worker_submit import (
    WorkerSubmitConfig,
    submit_worker,
    scancel,
    _build_script,
)


@dataclass
class FakeCompleted:
    stdout: str = ''
    stderr: str = ''
    returncode: int = 0


# ------------------------------------------------------------------ #
# WorkerSubmitConfig
# ------------------------------------------------------------------ #


class TestWorkerSubmitConfig:
    def test_defaults_when_config_empty(self):
        wc = WorkerSubmitConfig.from_config({})
        assert wc.time_min == 20
        assert wc.mem_gb == 4
        assert wc.cpus == 2
        assert wc.account == 'compgen'
        assert wc.gres == ''

    def test_reads_slurm_worker_block(self):
        wc = WorkerSubmitConfig.from_config({
            'slurm': {'worker': {'time_min': 30, 'mem_gb': 8, 'cpus': 4,
                                 'account': 'other', 'gres': 'gpu:1',
                                 'partition': 'short'}}
        })
        assert (wc.time_min, wc.mem_gb, wc.cpus) == (30, 8, 4)
        assert wc.account == 'other'
        assert wc.gres == 'gpu:1'
        assert wc.partition == 'short'


# ------------------------------------------------------------------ #
# Script generation
# ------------------------------------------------------------------ #


class TestBuildScript:
    def test_script_contains_all_directives(self, tmp_path):
        wc = WorkerSubmitConfig(time_min=20, mem_gb=4, cpus=2, account='compgen')
        s = _build_script('1776849093.370819', wc, tmp_path)
        assert '#!/bin/bash' in s
        assert '#SBATCH --job-name=paper-bot-1776849093_370819' in s
        assert '#SBATCH --account=compgen' in s
        assert '#SBATCH --time=20:00' in s
        assert '#SBATCH --mem=4G' in s
        assert '#SBATCH --cpus-per-task=2' in s
        assert '--only-parent-ts "1776849093.370819"' in s
        assert 'PAPERBOT_BROWSER_PROFILE_DIR' in s
        assert 'PLAYWRIGHT_BROWSERS_PATH' in s
        # Uses the repo-local venv
        assert f'{tmp_path.resolve()}/.venv/bin/python' in s

    def test_gres_line_emitted_only_when_set(self, tmp_path):
        wc = WorkerSubmitConfig(gres='')
        assert '--gres=gpu' not in _build_script('1.1', wc, tmp_path)

        wc2 = WorkerSubmitConfig(gres='gpu:1')
        out = _build_script('1.1', wc2, tmp_path)
        assert '#SBATCH --gres=gpu:1' in out

    def test_partition_line_emitted_only_when_set(self, tmp_path):
        assert '#SBATCH --partition=' not in _build_script(
            '1.1', WorkerSubmitConfig(), tmp_path,
        )
        out = _build_script('1.1', WorkerSubmitConfig(partition='short'), tmp_path)
        assert '#SBATCH --partition=short' in out


# ------------------------------------------------------------------ #
# submit_worker — with mocked subprocess
# ------------------------------------------------------------------ #


class TestSubmitWorker:
    def test_happy_path_returns_jobid(self, tmp_path):
        calls: List[List[str]] = []

        def fake_run(cmd, **kwargs):
            calls.append(list(cmd))
            return FakeCompleted(stdout='1234567\n', returncode=0)

        jobid = submit_worker(
            '1.1',
            cfg={'slurm': {'worker': {'time_min': 15}}},
            project_root=tmp_path,
            _subprocess_run=fake_run,
        )
        assert jobid == '1234567'
        assert calls[0][:2] == ['sbatch', '--parsable']
        script_path = Path(calls[0][2])
        assert script_path.exists()
        body = script_path.read_text()
        assert '--only-parent-ts "1.1"' in body
        assert '#SBATCH --time=15:00' in body

    def test_parsable_strips_trailing_cluster_suffix(self, tmp_path):
        # Real slurm output is "jobid;cluster" when --parsable (not --parsable2)
        def fake_run(cmd, **_):
            return FakeCompleted(stdout='1234567;compgen-cluster', returncode=0)

        jobid = submit_worker(
            '1.1', cfg={}, project_root=tmp_path, _subprocess_run=fake_run,
        )
        assert jobid == '1234567'

    def test_sbatch_failure_raises(self, tmp_path):
        def fake_run(cmd, **_):
            return FakeCompleted(stderr='invalid account', returncode=1)

        with pytest.raises(RuntimeError, match='sbatch failed'):
            submit_worker(
                '1.1', cfg={}, project_root=tmp_path, _subprocess_run=fake_run,
            )


# ------------------------------------------------------------------ #
# scancel
# ------------------------------------------------------------------ #


class TestScancel:
    def test_success_returns_true(self):
        def fake_run(cmd, **_):
            assert cmd == ['scancel', '1234']
            return FakeCompleted(returncode=0)
        assert scancel('1234', _subprocess_run=fake_run) is True

    def test_non_zero_returns_false(self):
        def fake_run(cmd, **_):
            return FakeCompleted(returncode=1, stderr='no such job')
        assert scancel('nope', _subprocess_run=fake_run) is False

    def test_exception_returns_false(self):
        def fake_run(cmd, **_):
            raise FileNotFoundError('scancel not in PATH')
        assert scancel('1234', _subprocess_run=fake_run) is False
