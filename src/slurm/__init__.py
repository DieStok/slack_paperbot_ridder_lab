"""SLURM integration — sbatch one worker per Slack parent message.

See plan ``docs/plans/2026-04-22-feat-sbatch-per-message-worker-plan.md``.
"""

from .worker_submit import WorkerSubmitConfig, submit_worker, scancel

__all__ = ['WorkerSubmitConfig', 'submit_worker', 'scancel']
