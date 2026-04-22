"""Build and submit one sbatch job per Slack parent message.

Modeled on :mod:`src.llm.ollama_runner` (same tempdir + ``sbatch --parsable``
pattern). Kept intentionally small: the worker script itself is a single
``run.py --only-parent-ts`` invocation; all heavy logic lives in
:func:`src.bot.run_worker`.

Sbatch-from-sbatch caveat: when the worker needs the LLM fallback it
``sbatch``es an Ollama GPU job from inside this compute-node job. That's
a standard SLURM pattern (the same one workflow engines like snakemake /
nextflow rely on). If ``compgen``'s policy ever disallows it we'll see it
fail at the point of need rather than here.
"""

from __future__ import annotations

import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..utils.logger import get_logger


@dataclass
class WorkerSubmitConfig:
    """Resource knobs for each per-message worker sbatch job.

    Loaded from ``config/config.yaml::slurm.worker.*`` with sensible
    defaults. See :meth:`from_config` for the parse.
    """

    time_min: int = 20
    mem_gb: int = 4
    cpus: int = 2
    account: str = 'compgen'
    gres: str = ''                    # normally empty — GPU is Ollama's job
    partition: str = ''

    @classmethod
    def from_config(cls, cfg: dict) -> 'WorkerSubmitConfig':
        slurm_cfg = (cfg or {}).get('slurm') or {}
        wcfg = slurm_cfg.get('worker') or {}
        return cls(
            time_min=int(wcfg.get('time_min', 20)),
            mem_gb=int(wcfg.get('mem_gb', 4)),
            cpus=int(wcfg.get('cpus', 2)),
            account=str(wcfg.get('account', 'compgen')),
            gres=str(wcfg.get('gres', '') or ''),
            partition=str(wcfg.get('partition', '') or ''),
        )


def submit_worker(
    parent_ts: str,
    *,
    cfg: dict,
    project_root: Path,
    _subprocess_run=subprocess.run,   # test seam
    _tempdir_factory=None,            # test seam
) -> str:
    """Submit one worker sbatch job for ``parent_ts`` and return its jobid.

    Raises :class:`RuntimeError` if sbatch exits non-zero; the dispatcher
    catches this and :meth:`src.state.StateManager.release` 's the claim.
    """
    log = get_logger()
    wcfg = WorkerSubmitConfig.from_config(cfg)
    script_text = _build_script(parent_ts, wcfg, project_root)

    if _tempdir_factory is None:
        tmp_dir = Path(tempfile.mkdtemp(prefix=f'paperbot_worker_{_safe_ts(parent_ts)}_'))
    else:
        tmp_dir = Path(_tempdir_factory())
    script_path = tmp_dir / 'worker.sbatch'
    script_path.write_text(script_text)

    cmd = ['sbatch', '--parsable', str(script_path)]
    log.info(f'[worker-submit] $ {" ".join(cmd)}')
    result = _subprocess_run(cmd, capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        raise RuntimeError(
            f'sbatch failed for parent_ts={parent_ts}: '
            f'rc={result.returncode}  stderr={result.stderr.strip()}'
        )
    jobid = result.stdout.strip().split(';')[0]
    log.info(f'[worker-submit] parent_ts={parent_ts} -> jobid={jobid}')
    return jobid


def scancel(job_id: str, *, _subprocess_run=subprocess.run) -> bool:
    """Best-effort ``scancel`` for a previously-submitted job.

    Used when the dispatcher reclaims a stale in-flight entry: if the old
    job is still queued (e.g. never started, partition was saturated), we
    cancel it so the new submit is the single source of truth. Returns
    True on success, False on any error (logged at INFO).
    """
    log = get_logger()
    try:
        r = _subprocess_run(
            ['scancel', job_id],
            capture_output=True, text=True, timeout=10,
        )
    except Exception as e:                      # noqa: BLE001
        log.info(f'[worker-submit] scancel({job_id}) failed: {e}')
        return False
    if r.returncode != 0:
        log.info(f'[worker-submit] scancel({job_id}) returncode={r.returncode}: {r.stderr.strip()}')
        return False
    log.info(f'[worker-submit] scancel({job_id}) ok')
    return True


# ------------------------------------------------------------------ #
# Internals
# ------------------------------------------------------------------ #


def _build_script(parent_ts: str, wcfg: WorkerSubmitConfig, project_root: Path) -> str:
    """Compose the sbatch body for one worker job.

    The body calls ``run.py --only-parent-ts TS`` from the repo's venv;
    ``$TMPDIR`` (SLURM-allocated scratch) holds the per-job chromium
    profile so concurrent workers don't corrupt a shared profile on NFS.
    ``PLAYWRIGHT_BROWSERS_PATH`` points at the repo-local (shared,
    read-only) chromium binaries.
    """
    project_root = project_root.resolve()
    job_name = f'paper-bot-{_safe_ts(parent_ts)}'
    gres_line = f'#SBATCH --gres={wcfg.gres}\n' if wcfg.gres else ''
    partition_line = f'#SBATCH --partition={wcfg.partition}\n' if wcfg.partition else ''

    return f"""#!/bin/bash
#SBATCH --job-name={job_name}
#SBATCH --account={wcfg.account}
#SBATCH --time={wcfg.time_min:02d}:00
#SBATCH --mem={wcfg.mem_gb}G
#SBATCH --cpus-per-task={wcfg.cpus}
{partition_line}{gres_line}#SBATCH --output={project_root}/logs/slurm-worker-%j.out
#SBATCH --error={project_root}/logs/slurm-worker-%j.err
#SBATCH --gres=tmpspace:5G

set -euo pipefail
cd "{project_root}"

# Per-job chromium profile — $TMPDIR is SLURM-allocated scratch so
# concurrent workers never share state.
export PAPERBOT_BROWSER_PROFILE_DIR="${{TMPDIR:-/tmp}}/paperbot-browser-profile-$SLURM_JOB_ID"
mkdir -p "$PAPERBOT_BROWSER_PROFILE_DIR"

# Repo-local chromium binaries (shared, read-only).
export PLAYWRIGHT_BROWSERS_PATH="{project_root}/browsers"

"{project_root}/.venv/bin/python" "{project_root}/run.py" \\
  --only-parent-ts "{parent_ts}"
"""


def _safe_ts(ts: str) -> str:
    """Slack ts ('1776849093.370819') → SLURM-safe job-name stem."""
    return ts.replace('.', '_')
