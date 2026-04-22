---
title: "SLURM: move compute off the submit node with one sbatch per Slack message"
category: integration-issues
tags: [slurm, sbatch, cron, hpc, dispatcher, worker, nested-sbatch]
module: src/bot.py, src/slurm/worker_submit.py, src/state.py
symptom: "Cron-triggered bot runs chromium + full resolver chain on the shared submit node (hpcs05/hpcs06), hogging CPU and competing with other users' interactive work."
root_cause: "Heavy work lived in run_bot(), invoked directly from cron on the submit node. No isolation between messages; no wall-clock bound; no concurrency control between overlapping cron fires."
date: 2026-04-22
---

# Move compute off the submit node with one sbatch per Slack message

## The problem

Our cron fired `run.py` directly on the submit node every 10 minutes. Each run fetched Slack messages, ran the full DOI-first chain *inline*, and (when crawl4ai was needed) spun up chromium on the submit node. A 20-day backfill ran for ~14 minutes on the submit node.

## The almost-always-wrong answer ("can't sbatch from srun")

New HPC users often hear: **"You can't sbatch from within an srun."** This is literally true on most clusters, and it's usually quoted as a reason to avoid fan-out patterns entirely.

But the restriction is **narrow**: it applies to *interactive* `srun` allocations (single-step jobs you open a shell in). It does **not** apply to:

- **submit node → `sbatch`.** Always fine. That's how cron launches jobs today.
- **`sbatch` script → nested `sbatch`.** Standard SLURM pattern — it's what workflow engines (snakemake, nextflow) rely on.

So: if the cron `sbatch`es a dispatcher, and that dispatcher `sbatch`es workers, and those workers `sbatch` the Ollama GPU job when needed — all three hops are allowed.

## The solution: dispatcher/worker split

Split the single `run_bot` entry point into:

- **Dispatcher** (submit node, called by cron). Lightweight: fetches Slack messages, decides which unprocessed parents are eligible, and submits **one `sbatch` worker per parent message**. No chromium. No resolvers. No LLM.
- **Worker** (compute node, `run.py --only-parent-ts TS`). Runs the full resolver chain + posting + audit log for exactly one Slack parent message. May `sbatch` Ollama if the LLM fallback fires.

### Granularity: why per-message, not per-paper or one-big-sbatch

- **Per-paper** (fan out 10 workers for a 10-URL digest): wasted scheduling overhead; paper replies within a parent are serialized by Slack thread order anyway.
- **One sbatch per cron fire**: a single slow paper blocks everyone else's messages; no parallel execution across unrelated posts.
- **Per Slack parent message**: the natural boundary. A 10-paper digest stays together (posts threaded under the same parent), but two unrelated posts arriving in the same 10-min window run in parallel on different nodes.

### Concurrency guards

| Risk | Guard |
|---|---|
| Two cron fires overlap and double-dispatch | `flock(data/dispatcher.lock, LOCK_EX \| LOCK_NB)` — second dispatcher exits 0 immediately. |
| Worker OOM / node crash / SLURM timeout leaves `in_flight` marker forever | Stale-reclaim: dispatcher releases any `in_flight` older than `time_min + grace_extra_min` minutes on next fire. |
| Reclaimed worker's old job is still queued → double-post when new worker runs | On reclaim, `scancel` the stale `job_id` **before** resubmitting. |
| Concurrent workers corrupt shared chromium profile on NFS | Per-job profile: `PAPERBOT_BROWSER_PROFILE_DIR="$TMPDIR/paperbot-browser-profile-$SLURM_JOB_ID"`. |

### State shape

```json
{
  "messages": {
    "<parent_ts>": {
      "state":  "in_flight | done",
      "since":  "ISO timestamp",
      "job_id": "SLURM id"
    }
  },
  "last_run": "...",
  "last_oldest_ts": "..."
}
```

`state.claim(ts)` returns False if `in_flight` or `done`. Dispatcher always calls it **before** sbatch; if `claim` succeeds and submit fails, `state.release(ts)` undoes so the next fire retries.

Migration: pre-refactor state files (flat `processed_messages: [...]`) auto-migrate on first load, stamping every prior entry `done` with `since=last_run` (conservative — prevents re-posts of already-processed messages).

## Solution code (skeleton)

```python
# src/bot.py::run_dispatcher
@contextmanager
def _dispatcher_lock(lock_path):
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
                yield False
                return
            raise
        try:
            yield True
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def run_dispatcher():
    with _dispatcher_lock(lock_path) as acquired:
        if not acquired:
            return 0   # another dispatcher is running; overlap is a no-op
        state = StateManager()

        # Reclaim + scancel stale in_flight BEFORE fetching new messages
        for ts, old_jid in state.reclaim_stale(grace=timedelta(minutes=time_min + 5)):
            if old_jid:
                scancel(old_jid)

        for msg in fetch_recent_messages(oldest_ts=state.get_oldest_ts()):
            ts = msg['ts']
            if state.is_processed(ts) or state._raw()['messages'].get(ts, {}).get('state') == 'in_flight':
                continue
            if not get_all_paper_urls(msg['text']):
                state.mark_done(ts)        # remember: no URLs, nothing to do
                continue
            if not state.claim(ts):
                continue
            try:
                jobid = submit_worker(ts, cfg=cfg, project_root=project_root)
            except Exception:
                state.release(ts)
                continue
            state.set_job_id(ts, jobid)
```

```bash
# src/slurm/worker_submit.py::_build_script (the sbatch body)
#!/bin/bash
#SBATCH --job-name=paper-bot-<safe_ts>
#SBATCH --account=compgen
#SBATCH --time=20:00
#SBATCH --mem=4G
#SBATCH --cpus-per-task=2
#SBATCH --output=<project_root>/logs/slurm-worker-%j.out

export PAPERBOT_BROWSER_PROFILE_DIR="${TMPDIR:-/tmp}/paperbot-browser-profile-$SLURM_JOB_ID"
mkdir -p "$PAPERBOT_BROWSER_PROFILE_DIR"
export PLAYWRIGHT_BROWSERS_PATH="<project_root>/browsers"

"<project_root>/.venv/bin/python" "<project_root>/run.py" --only-parent-ts "<ts>"
```

## Prevention / follow-up

- When designing any fan-out pattern on SLURM, enumerate **shared-resource contention points** first: profile directories, endpoint state files, log files, state JSON. Every one of them needs either a per-job scoping (like `$TMPDIR`) or single-writer guarantees (like the dispatcher flock).
- Always include stale-reclaim + scancel. Without scancel a still-queued old worker can race the new submission and double-post.
- Keep the dispatcher dumb. Anything that can fail (HTTP, LLM, chromium) belongs in the worker — the dispatcher's worst case should be "exits 0 after a few Slack API calls".

## References

- Plan: [docs/plans/2026-04-22-feat-sbatch-per-message-worker-plan.md](../../plans/2026-04-22-feat-sbatch-per-message-worker-plan.md)
- Brainstorm: [docs/brainstorms/2026-04-22-sbatch-per-message-worker-brainstorm.md](../../brainstorms/2026-04-22-sbatch-per-message-worker-brainstorm.md)
- State transitions diagram: [docs/diagrams/07-dispatcher-worker.md](../../diagrams/07-dispatcher-worker.md)
- Existing precedent — nested `sbatch` for Ollama: `src/llm/ollama_runner.py::_submit_sbatch`.
- Commits: `742d168` (state refactor), `cb3800a` (worker CLI), `42fb35d` (submit_worker), `374dccc` (dispatcher + flock), `7c783f3` (chromium profile).
