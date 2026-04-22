---
title: "Concurrency isolation checklist for SLURM parallel workers"
category: runtime-errors
tags: [slurm, concurrency, race-condition, nfs, playwright, state-file]
module: src/fallback/crawl4ai_fetcher.py, src/llm/ollama_runner.py, src/state.py
symptom: "Parallel SLURM jobs sharing a repo-rooted NFS path step on each other: corrupted browser profile, log-file interleaving, post-log artifact collisions."
root_cause: "When fanning out compute-node jobs, every shared resource (browser profile, state JSON, endpoint file, log file) becomes a contention point. Forgetting any one of them causes subtle, intermittent bugs."
date: 2026-04-22
---

# Concurrency isolation checklist for SLURM parallel workers

When the bot moved from `cron → single-run.py` to `cron → dispatcher → N sbatch workers`, each parallel worker needed to touch (or avoid touching) the same shared filesystem resources. Skipping any single item below breaks concurrency subtly. Keep this list as a reviewable checkbox when adding new fan-out patterns.

## Checklist

### 1. Chromium / Playwright browser profile

**Shared profile on NFS breaks under concurrent write.** Playwright's managed browser stores cookies, cache, and lock files in `user_data_dir`. Two workers writing to the same directory corrupt it.

**Fix:** per-job profile under SLURM-allocated scratch.

```bash
# In the sbatch script:
export PAPERBOT_BROWSER_PROFILE_DIR="${TMPDIR:-/tmp}/paperbot-browser-profile-$SLURM_JOB_ID"
mkdir -p "$PAPERBOT_BROWSER_PROFILE_DIR"
```

```python
# In src/fallback/crawl4ai_fetcher.py::_crawl_async - env var wins over config:
env_profile = _os.environ.get('PAPERBOT_BROWSER_PROFILE_DIR')
user_data_dir_cfg = env_profile or cfg.get('user_data_dir')
```

The submit-node (dispatcher + dry-run) path still uses the repo-local profile — there's only ever one of those at a time.

### 2. Chromium binary path

The binary itself (`browsers/chromium-*/chrome-linux64/chrome`) is **read-only** and shareable across jobs. Export the path, not a copy.

```bash
export PLAYWRIGHT_BROWSERS_PATH="<project_root>/browsers"
```

### 3. State file (`data/processed_messages.json`)

**Single writer per role.** Our guarantee:
- Dispatcher is the only writer *on the submit node*, and only one dispatcher runs at a time (flock).
- Each worker is the only writer for its own `parent_ts` (`state.mark_done` once on success).

No shared-writer scenarios, so no file-level locking is needed on the state JSON itself. The `flock(data/dispatcher.lock)` in the dispatcher is what keeps the submit-node side sane.

### 4. Ollama endpoint state (`data/ollama_endpoint.txt`)

**Intentional singleton.** Multiple workers can *reuse* the same Ollama GPU job — first requester boots it, later requesters read the endpoint URL out of this file. `OllamaRunner.ensure_available()` handles the cold/warm logic.

Contention is avoided by:
- File is written once per boot (atomic write, ≤100 bytes).
- Readers tolerate a stale URL: they ping `/api/tags`, and if it's dead they fall through to a fresh `sbatch`.

No locking needed.

### 5. Log file routing

Concurrent workers writing to the same `logs/paper_bot.log` would interleave output line-by-line — unreadable for debugging.

**Fix:** per-worker log file suffixed with the parent ts:

```python
# src/bot.py::main_worker
log_file = f'logs/worker-{parent_ts}.log'
```

SLURM's stdout/stderr goes to `logs/slurm-worker-<jobid>.out/err` (one pair per job) — no contention.

### 6. Post-log HTML artifacts

Concurrent workers writing the same `data/post_logs/2026-04-22-1234.html` would clobber each other. Suffix with parent ts:

```python
# src/post_log.py::write_html
safe_ts = self.parent_ts.replace('.', '_')
out_path = out_dir / f'{stamp}-{safe_ts}.html'
```

### 7. `data/dispatcher.lock`

`flock` is advisory, not mandatory. A process that doesn't call `flock` on this file can write to it freely — it only coordinates processes that *do* call `flock`. We enforce this by having exactly one entry point (dispatcher mode) that takes the lock.

### 8. sbatch resource over-allocation under fan-out

If the dispatcher submits 10 workers simultaneously, each asking for 4 GB and 2 CPUs, a saturated partition might queue them instead of running them. That's fine behaviorally (they eventually run), but:
- Stale-reclaim fires after `time_min + grace_extra_min` **of wall time**, not "time since job actually started". A job stuck in queue for 25 minutes gets reclaimed + `scancel`d even though it never ran. This is by design — the new submit is the source of truth.
- Keep per-worker resources small enough to avoid starving other users' jobs.

## Prevention

When adding a new fan-out pattern (another fan-out target, a different per-paper resource, etc.):

1. **List every path the code touches under** `data/`, `logs/`, `browser-profile/`, `$TMPDIR`.
2. For each path, classify it as: shared-read-only / shared-write-with-guarantee / per-job-scoped.
3. For "shared-write-with-guarantee", document the guarantee (dispatcher flock, single-writer-per-role, atomic boot-time write, ...).
4. If you can't articulate a guarantee cleanly, make the path per-job instead.
5. Add a test that spawns two processes targeting the same resource and verifies no corruption.

## References

- Plan: [docs/plans/2026-04-22-feat-sbatch-per-message-worker-plan.md](../../plans/2026-04-22-feat-sbatch-per-message-worker-plan.md) (§ "System-Wide Impact — State Lifecycle Risks")
- Related solution: [../integration-issues/slurm-sbatch-per-message-dispatcher-pattern.md](../integration-issues/slurm-sbatch-per-message-dispatcher-pattern.md)
- Architecture diagram: [docs/diagrams/07-dispatcher-worker.md](../../diagrams/07-dispatcher-worker.md) (see § "Concurrency guarantees")
- Commits: `7c783f3` (chromium profile env override), `cb3800a` (per-worker log file + post-log filename), `374dccc` (flock).
