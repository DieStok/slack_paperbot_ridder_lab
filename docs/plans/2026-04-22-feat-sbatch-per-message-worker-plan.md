---
title: sbatch-per-message worker — move paper resolution off the submit node
type: feat
status: completed
date: 2026-04-22
origin: docs/brainstorms/2026-04-22-sbatch-per-message-worker-brainstorm.md
---

# sbatch-per-message worker — move paper resolution off the submit node

## Overview

Split `run.py` into two modes driven by one CLI flag:

- **Dispatcher** (default, invoked by cron): runs on the submit node, fetches
  recent Slack messages, identifies parent messages with ≥1 paper URL that
  aren't already processed or in-flight, claims each one in state, and submits
  one `sbatch` job per parent message.
- **Worker** (`run.py --only-parent-ts <ts>`): runs on a compute node under
  SLURM, processes just that parent's message end-to-end (resolve all URLs,
  post replies, write audit HTML, mark state `done`).

The submit node stops running chromium and resolver chains. Each parent Slack
message becomes a short-lived SLURM job (default 20 min wall time) that in
turn may `sbatch` the Ollama GPU server when the LLM fallback is needed
(unchanged from today). Dispatch order in SLURM becomes the parallelism
unit: a cron fire that finds 3 unprocessed parents submits 3 independent
workers that run concurrently.

No new external systems (no queue, no workflow engine) — just SLURM,
filesystem state, and a dispatcher process tied by `flock`.

## Problem Statement

1. **Submit-node abuse.** `hpcs05`/`hpcs06` are shared submit nodes. The
   current cron runs crawl4ai's chromium, resolver HTTP clients, and the full
   enrichment chain directly on the submit node for every parent message.
   Today's 20-day seed run ran for ~14 minutes on the submit node while
   other users' interactive work competed for the same cores.
2. **No isolation between messages.** A single slow paper (chromium stuck on
   a Cloudflare challenge, slow upstream API) stalls every subsequent message
   in the same cron fire. There's no way to say "this message OOM-killed,
   but the next one is fine."
3. **Time budget is implicit.** Today's run.py has no wall-clock bound.
   If anything hangs (crawl4ai chromium, LLM response), the cron process just
   sits. SLURM enforces a wall-clock budget per job for free.
4. **Cron overlap risk.** If a cron fire takes longer than 10 min, the next
   fire can start concurrently, double-posting. No lock today.

## Proposed Solution

### Dispatcher (submit node)

`run.py` with no args → dispatcher mode. Flow:

1. Take `flock(data/dispatcher.lock)`. If held, exit 0 immediately (overlap
   is a no-op).
2. `fetch_recent_messages(...)` via Slack web client — same code as today.
3. For each message, run `should_process_message` + `get_all_paper_urls`.
   Drop messages with 0 URLs.
4. Load state. For each remaining parent:
    - If `state[ts].state == 'done'`: skip.
    - If `state[ts].state == 'in_flight'` and `now - since > grace`: reclaim
      (treat as eligible).
    - If `state[ts].state == 'in_flight'` and recent: skip.
    - Else: mark `state[ts] = {state: 'in_flight', since: now, job_id: None}`,
      flush to disk.
5. For each eligible parent, build + submit a sbatch job; update
   `state[ts].job_id` with the returned SLURM jobid.
6. Release lock; exit.

### Worker (compute node)

`run.py --only-parent-ts <ts>` → worker mode. Flow:

1. Fetch the *single* parent message by ts from Slack
   (`conversations.history` with `oldest=ts, latest=ts, inclusive=True,
   limit=1`). This avoids passing large text through env/CLI and keeps
   resolve-time messages authoritative.
2. Run `process_message(text)` → `(PaperMetadata, ChainTrace)` tuples —
   identical to today's inner loop body.
3. Apply the per-post cap and layout dispatch — identical to today's
   `bot.run_bot` multi-paper branch.
4. Post replies via `post_paper_response` / `post_paper_batch_response`.
5. Write `data/post_logs/<stamp>-<parent_ts>.html`.
6. Update state: `state[ts] = {state: 'done', since: now, job_id: <own>}`.
7. Exit 0.

If step 4 or 5 fails, exit non-zero **without** marking `done`. The
dispatcher's stale-reclaim logic catches it on the next cron fire.

### State shape (new)

```python
# data/processed_messages.json
{
    "last_run": "2026-04-22T09:23:23Z",
    "last_oldest_ts": "1776848400.119309",
    "messages": {
        "1776686397.003369": {
            "state": "done",
            "since": "2026-04-22T11:32:09Z",
            "job_id": "1234567"
        },
        "1776848400.119309": {
            "state": "in_flight",
            "since": "2026-04-22T11:40:01Z",
            "job_id": "1234568"
        }
    }
}
```

Backwards-compatible: `_load_state` detects the old list shape
(`{"processed_messages": [...]}`) and migrates to the dict shape on first
load, marking every prior entry as `state: done` with `since=last_run`.

## Technical Approach

### Architecture

```mermaid
flowchart TB
    CRON[cron on submit node<br/>every 10 min] --> DSP[run.py<br/>dispatcher mode]

    DSP --> LOCK{flock data/dispatcher.lock}
    LOCK -->|held| EXIT1[exit 0]
    LOCK -->|acquired| FETCH[Slack conversations.history<br/>+ should_process + URL detection]

    FETCH --> STATE[load state;<br/>pick eligible parents<br/>reclaim stale in-flights]
    STATE --> CLAIM[mark parent in-flight<br/>persist state]
    CLAIM --> SUBMIT[sbatch one worker<br/>per parent message]

    SUBMIT --> W1[worker: run.py<br/>--only-parent-ts ts1]
    SUBMIT --> W2[worker: run.py<br/>--only-parent-ts ts2]
    SUBMIT --> W3[worker: ...]

    W1 --> FETCH1[fetch single msg by ts]
    W1 --> RESOLVE[resolver chain<br/>+ Code & Data enricher]
    RESOLVE -.->|LLM path| OLLAMA[sbatch Ollama GPU<br/>same as today]
    W1 --> POST[post replies<br/>+ write post_log HTML]
    POST --> DONE[mark parent done]
```

### Implementation Phases

#### Phase 1 — State refactor with backwards-compat

- Edit `src/state.py`:
  - Internal representation becomes `self._messages: Dict[str, MsgState]`
    where `MsgState` is a small dataclass `{state, since, job_id}`.
  - Public API kept back-compat (for `delete_bot_messages.py --clear-state`):
    - `is_processed(ts)` → `True` iff `state == 'done'`.
    - `mark_processed(ts)` → `mark_done(ts, job_id=None)`.
  - New API:
    - `claim(ts, job_id=None) -> bool` — marks in_flight, returns False if
      already in_flight (and not stale) or already done.
    - `release(ts)` — clears a stale in_flight so the dispatcher can re-sbatch.
    - `mark_done(ts, job_id=None)` — flips in_flight → done.
    - `list_in_flight() -> Iterable[(ts, since, job_id)]` — used by stale reclaim.
  - `_load_state` detects the old list format and migrates in place.
  - Keep `get_oldest_ts`/`set_oldest_ts` untouched.
- Add `tests/unit/test_state_shape.py`:
  - Old-format load → migrated on first save.
  - claim→mark_done flow.
  - Double-claim returns False.
  - claim-after-stale-reclaim succeeds.
  - Concurrent claim (two processes): only one wins (simulate with two
    StateManager instances pointing at the same temp file; note that the
    flock on the dispatcher is the actual guard — this test documents the
    in-process behavior).

#### Phase 2 — Worker mode CLI

- Edit `run.py`:
  - Add `p.add_argument('--only-parent-ts', metavar='TS')`. When set,
    invoke `bot.run_worker(parent_ts=args.only_parent_ts)`.
- Add `src/bot.py::run_worker(parent_ts: str) -> int`:
  - Sets up logging identically to `run_bot` (but log file derived from ts:
    `logs/worker-<ts>.log` so concurrent workers don't clobber each other).
  - Fetches the single parent via `slack_client.fetch_message_by_ts(ts)`
    (new helper in `src/slack_client.py`).
  - Mirrors the loop body from `run_bot` for one message.
  - On success: `state.mark_done(ts, job_id=os.environ.get('SLURM_JOB_ID'))`.
  - On failure: logs the exception, exits 1 — state stays `in_flight`.
  - Still writes the per-worker post-log HTML.
- Add `src/slack_client.py::fetch_message_by_ts(ts) -> Optional[dict]`:
  - `conversations.history(channel=..., oldest=ts, latest=ts,
    inclusive=True, limit=1)`. Returns the single message dict or None.
- Add `tests/unit/test_worker_mode.py`:
  - Mock Slack + `process_message`: worker fetches → resolves → posts →
    marks done.
  - Failure during post: state not flipped to done.
  - Post-log HTML carries only this parent's card.

#### Phase 3 — Dispatcher mode

- Refactor `src/bot.py::run_bot` into `run_dispatcher()` + the loop body
  extracted into a private `_process_one_message(...)`. `run_worker` calls
  `_process_one_message` for its single message.
- `run_dispatcher()`:
  1. `flock(data/dispatcher.lock, LOCK_EX | LOCK_NB)`. On `BlockingIOError`:
     log + exit 0.
  2. Fetch messages. Filter. For each candidate, call `state.claim(ts)`.
     Before: reclaim stale in-flights (`state.list_in_flight()` →
     `release(ts)` for those older than `grace_s`).
  3. For each newly-claimed parent: `slurm.submit_worker(ts)` →
     records jobid on the state entry.
  4. Update `state.set_oldest_ts(newest_ts)` + `state.set_last_run()`.
  5. Release lock.
- Add `tests/unit/test_dispatcher.py`:
  - All-new parents → N sbatch submissions.
  - Already-done parent → skipped.
  - Recently in-flight (<grace) → skipped.
  - Stale in-flight (>grace) → reclaimed and re-submitted.
  - `flock` held by another process → dispatcher exits 0 without work.
    (Simulate by forking a subprocess that grabs the lock.)

#### Phase 4 — SLURM worker submitter

- New `src/slurm/__init__.py`.
- New `src/slurm/worker_submit.py`:
  - `submit_worker(parent_ts: str, cfg: dict, project_root: Path) -> str`:
    builds a self-contained sbatch script under `tempfile.mkdtemp`, submits
    it with `sbatch --parsable`, returns jobid. Pattern copied from
    `src/llm/ollama_runner.py::_submit_sbatch`.
  - Script body:

    ```bash
    #!/bin/bash
    #SBATCH --job-name=paper-bot-<short-ts>
    #SBATCH --account=compgen
    #SBATCH --time=<slurm.worker.time_min>:00
    #SBATCH --mem=<slurm.worker.mem_gb>G
    #SBATCH --cpus-per-task=<slurm.worker.cpus>
    #SBATCH --output=<project_root>/logs/slurm-worker-%j.out
    #SBATCH --error=<project_root>/logs/slurm-worker-%j.err

    set -euo pipefail
    cd "<project_root>"

    # Per-job chromium profile so concurrent workers don't corrupt the
    # shared NFS one. $TMPDIR is SLURM-allocated (scratch).
    export PAPERBOT_BROWSER_PROFILE_DIR="${TMPDIR:-/tmp}/paperbot-browser-profile"
    mkdir -p "$PAPERBOT_BROWSER_PROFILE_DIR"

    # Repo-local chromium binary (shared, read-only)
    export PLAYWRIGHT_BROWSERS_PATH="<project_root>/browsers"

    "<project_root>/.venv/bin/python" "<project_root>/run.py" \
      --only-parent-ts "<parent_ts>"
    ```
- Add `tests/unit/test_worker_submit.py` with a mocked `subprocess.run`:
  - `submit_worker('1776...', cfg, root)` calls `sbatch --parsable` with
    the expected args.
  - The generated script carries `--time`, `--mem`, `--cpus-per-task`,
    `PAPERBOT_BROWSER_PROFILE_DIR`, and the `--only-parent-ts` arg.
  - sbatch failure raises with the stderr intact.

#### Phase 5 — Chromium profile per-job

- Edit `src/fallback/crawl4ai_fetcher.py::_crawl_async`:
  - Existing `user_data_dir_cfg = cfg.get('user_data_dir')` → prepend
    `os.environ.get('PAPERBOT_BROWSER_PROFILE_DIR')` as the highest priority
    override, falling back to config, falling back to repo-local default.
  - Make `mkdir -p` idempotent on every call (already is via `_resolve_to_project`;
    verify).
- Add test in `tests/unit/test_crawl4ai_profile_path.py`:
  - With env var set: used as `user_data_dir`.
  - Without env var: falls back to config value.

#### Phase 6 — Config + cron + docs

- `config/config.yaml`:
  ```yaml
  slurm:
    worker:
      time_min: 20                # per-parent wall budget
      mem_gb: 4
      cpus: 2
      grace_extra_min: 5          # reclaim window = time_min + this
      account: compgen
      gres: ""                    # no GPU on the worker; Ollama handles GPU
  dispatcher:
    lock_file: "data/dispatcher.lock"
  ```
- `set_cron_job.sh`: `DEFAULT_COMMAND` unchanged — still calls `run.py`
  (which is now dispatcher by default). Just update the inline comment to
  note the dispatcher/worker split.
- `CLAUDE.md`: rewrite the "Architecture at a glance" diagram to show the
  two-tier split.
- `README.md`: update section 7 (Cron setup) to explain the dispatcher
  model, note `squeue -u $USER | grep paper-bot-` as the liveness check.
- `docs/diagrams/01-system-overview.md`: update the flowchart to show
  dispatcher on submit node + sbatch → worker.
- Add `docs/diagrams/07-dispatcher-worker.md`: dedicated diagram with
  state transitions (pending → in_flight → done, stale-reclaim arc).

## Alternative Approaches Considered

1. **Single sbatch per cron fire** (monolithic). Simpler (option 1 from the
   earlier chat). Rejected in the brainstorm: a single slow paper blocks
   every subsequent message in the same cron fire, and there's no parallel
   execution across unrelated messages.
2. **sbatch per paper** (per-URL fan-out). Rejected: 10-paper LinkedIn
   digests would cold-start 10 workers for serial Slack posts; wastes
   scheduling overhead without speedup.
3. **Persistent long-running worker pool** (e.g. a 24h sbatch that polls a
   queue directory). Cleanest warm-worker model but significantly more
   code (liveness, renewal, queue semantics). YAGNI for current cadence
   (0–3 papers per 10-min fire).
4. **Cron stays inline + just wraps `run.py` in `srun`.** Moves work off
   submit node but `srun → sbatch` is the very restriction the user
   flagged. Rejected.
5. **Inbox file for message payload** (dispatcher drops `data/inbox/<ts>.json`,
   worker reads it). Considered for reducing Slack API calls. Rejected in
   favor of the worker re-fetching by ts — cleaner state lifecycle, no
   dangling files, and Slack's history API tolerates the extra call
   (Tier 3 rate).

## System-Wide Impact

### Interaction Graph

`cron` → `run.py` (dispatcher) → `flock` → `fetch_recent_messages` →
state.claim-loop → `slurm.submit_worker` → SLURM scheduler → compute node →
`run.py --only-parent-ts` → `fetch_message_by_ts` → `process_message` →
`extractors.resolve` (→ potentially `OllamaRunner._submit_sbatch` → another
SLURM job) → `post_paper_response` → `state.mark_done` → exit.

Two-level-deep callbacks:
- `state.claim(ts)` triggers a file write; concurrent claim fails via the
  dispatcher's `flock` (process-level) — the state file is NOT protected by
  its own lock since the dispatcher is its only concurrent writer.
- `OllamaRunner._submit_sbatch` within a worker issues `sbatch` from inside
  a compute-node job. Site policy gate; if disallowed we log & the worker
  exits non-zero and the parent stays `in_flight` for reclaim.

### Error & Failure Propagation

| Layer | Failure | Propagation | Recovery |
|---|---|---|---|
| Slack fetch | API error, timeout | Logged in dispatcher; no sbatch this cycle | Next cron fire retries |
| State write | Disk full, perm | Dispatcher raises; lock released by context | Operator fixes disk; next fire recovers |
| sbatch submit | SLURM outage | `submit_worker` raises; `state.release(ts)` undoes the claim | Next cron fire re-submits |
| Worker import | Syntax error | sbatch script exits non-zero; log under `logs/slurm-worker-<jobid>.err` | Fix code, wait for stale-reclaim |
| Worker resolve | Upstream HTTP | Per-resolver try/except already in place; logged to trace | `done` written anyway (cards still posted with best-effort metadata) |
| Worker post | Slack 429 / timeout | `post_paper_response` returns False; worker exits 1 | State stays `in_flight`; reclaim |
| Ollama sbatch | Nested sbatch disallowed | `OllamaRunner` raises; worker exits 1 | Operator investigates (first-time incident) |
| Worker wall-clock | SLURM kills after `time_min` | SIGTERM → process dies without `done` | Reclaim after `time_min + grace_extra_min` |
| Node death | OOM / hardware | Same as wall-clock | Reclaim timer is the fallback |

### State Lifecycle Risks

- **Orphaned `in_flight`:** covered by dispatcher-side stale reclaim
  (`since + time_min + grace_extra_min < now` → release).
- **Double-post race:** a reclaimed worker could post while the original
  (thought-dead) worker is actually still running. Mitigation: the reclaim
  window is `time_min + 5 min`. If a worker genuinely exceeds that, it will
  have been SIGKILL'd by SLURM already (SLURM sends SIGKILL shortly after
  `--time`). So double-post requires SLURM to miss its own enforcement; very
  unlikely in practice. Additional belt-and-suspenders: the worker checks
  `state[ts].state != 'done'` before posting.
- **Stale state file:** dispatcher's lock guarantees a single writer; state
  is always flushed to disk after each claim/release/mark_done.

### API Surface Parity

- `scripts/delete_bot_messages.py --clear-state` needs to clear both `done`
  and `in_flight` entries (it currently operates on the list-shaped state).
  Update in the same phase as the state refactor.
- `src/dryrun/report.py` reads `state.get_oldest_ts()` — unchanged.
- External callers of `state.is_processed(ts)`: only `bot.run_bot` today.
  Semantics preserved (`done == processed`).

### Integration Test Scenarios

1. **Dispatcher + worker, real Slack mocked out.** Dispatcher marks 2
   parents in-flight and writes sbatch scripts to a temp dir (we intercept
   `subprocess.run`). Verify sbatch commands are correct and state file
   advances. Then manually invoke `run_worker(ts)` on each script's parent
   and verify state transitions to `done`.
2. **Stale reclaim end-to-end.** Seed state with an `in_flight` entry
   timestamped 30 min ago. Run dispatcher. Verify it releases + re-claims +
   re-sbatches.
3. **Concurrent cron.** Start two dispatchers in parallel; second must
   exit 0 without work (flock verification).
4. **Worker post failure.** Mock `post_paper_response` to return False.
   Worker exits 1; state file's entry for this parent remains `in_flight`.
5. **Migration from old state.** Seed `data/processed_messages.json` in
   the old list shape. Dispatcher first-load migrates; all prior parents
   come up `done`; no double-posting on the next fire.

## Acceptance Criteria

### Functional Requirements

**Dispatcher**
- [ ] `run.py` with no args takes `flock(data/dispatcher.lock, LOCK_EX|LOCK_NB)`;
      a concurrent second invocation exits 0 immediately, logging "dispatcher
      already running".
- [ ] After fetching messages the dispatcher reclaims any `in_flight` entry
      whose `since` is older than `time_min + grace_extra_min`.
- [ ] For every eligible parent the dispatcher calls `sbatch --parsable` and
      persists the returned jobid under `state.messages[ts].job_id`.
- [ ] Dispatcher never runs `process_message`, crawl4ai, or any resolver.

**Worker**
- [ ] `run.py --only-parent-ts TS` fetches exactly that parent message and
      processes *only* its URLs.
- [ ] Worker writes `data/post_logs/<YYYY-MM-DD-HHMM>-<parent_ts>.html`.
- [ ] Worker marks `state.messages[ts] = {state: 'done', ...}` on success.
- [ ] Worker exits non-zero on post failure, leaving state as `in_flight`.
- [ ] Worker uses `$TMPDIR/paperbot-browser-profile` when running under SLURM.

**State + migration**
- [ ] Loading an old list-shaped state file migrates in place; every prior
      entry is stamped `state: done, since: last_run`.
- [ ] `state.claim(ts)` returns False if the entry is already `in_flight`
      (non-stale) or `done`.
- [ ] `state.list_in_flight()` returns all in-flight entries with age.
- [ ] `scripts/delete_bot_messages.py --clear-state` clears both `done` and
      `in_flight` entries.

**SLURM submitter**
- [ ] Generated sbatch script carries `--job-name=paper-bot-<short-ts>`,
      `--account=compgen`, `--time`, `--mem`, `--cpus-per-task`, and
      `--output=logs/slurm-worker-%j.out`.
- [ ] Script exports `PAPERBOT_BROWSER_PROFILE_DIR` and
      `PLAYWRIGHT_BROWSERS_PATH` before calling `run.py`.
- [ ] sbatch failure surfaces stderr and raises (caught by dispatcher,
      which then `state.release(ts)`).

**Testing**
- [ ] `tests/unit/test_state_shape.py` — migration + claim/release/done +
      concurrent-claim semantics.
- [ ] `tests/unit/test_dispatcher.py` — eligible-picking, reclaim,
      flock, sbatch dispatch (mocked).
- [ ] `tests/unit/test_worker_mode.py` — happy path + post-failure.
- [ ] `tests/unit/test_worker_submit.py` — sbatch script + CLI.
- [ ] `tests/unit/test_crawl4ai_profile_path.py` — env-var override.
- [ ] All existing unit tests still pass (146+).

### Non-Functional Requirements

- [ ] Dispatcher wall-clock under 10 s for a typical cron fire (Slack
      API + state I/O only; no heavy work).
- [ ] Submit-node memory use from dispatcher: < 200 MB RSS.
- [ ] Concurrent workers do not clobber `data/ollama_endpoint.txt`
      (protected by `OllamaRunner`'s existing idle-reuse logic).
- [ ] Concurrent workers do not corrupt the chromium profile (per-job
      `$TMPDIR` isolates them).

### Quality Gates

- [ ] All Phase 1-6 acceptance boxes ticked.
- [ ] `CLAUDE.md` + `README.md` reflect the new architecture.
- [ ] `docs/diagrams/01-system-overview.md` updated;
      `docs/diagrams/07-dispatcher-worker.md` added.
- [ ] Ops smoke-tested: delete all bot replies, let cron fire → observe
      `squeue` shows paper-bot-<ts> jobs → verify posts appear + state
      entries flip to `done`.

## Success Metrics

- Submit node no longer runs chromium. `ps -u $USER` on hpcs05 during a
  cron fire shows no `chrome`, no long-lived Python.
- Two messages arriving in the same 10-min window get processed in parallel
  (distinct concurrent jobids in `squeue`).
- Mean wall-clock per message, measured from cron fire to Slack reply: ≤
  (queue wait ≈ 10 s) + (today's on-submit time).
- Crash-recovery: `scancel`ing a worker leaves the parent reclaimable
  within `time_min + 5` min without operator intervention.
- 0 double-posts across 10 parallel workers in a soak test.

## Dependencies & Prerequisites

- SLURM policy allows `sbatch → sbatch` (assumed per the brainstorm; if
  `compgen` disallows it, Phase 4 falls back to having the dispatcher
  pre-boot Ollama in a separate phase — this is noted but considered
  out-of-scope for v1 since the current setup already `sbatch`es Ollama
  from the submit-node process without issue).
- `$TMPDIR` is SLURM-allocated on compute nodes (HPC-CLAUDE.md confirms).
- `data/dispatcher.lock` path is writable from cron (home-dir env-var
  expansion works; cron already runs in project root via `cd $SCRIPT_DIR`).

## Risk Analysis & Mitigation

| Risk | Mitigation |
|---|---|
| `sbatch` inside worker denied by site policy | Log at ERROR; worker exits 1; stale-reclaim puts the parent back. Follow-up: dispatcher-side Ollama pre-boot (deferred; current Ollama sbatch from submit node has never failed). |
| SLURM queue saturated | Worker waits in queue; parent stays `in_flight` past `time_min`; reclaim fires but the job is still queued → double-submit. Mitigation: when reclaiming, also `scancel` the recorded `job_id` first. |
| Slack `conversations.history` by-ts returns empty | Worker logs + exits 1. Reclaim puts parent back. Likely a permissions change — surfaces as an ops issue within one cron cycle. |
| `flock` on NFS unreliable | Python's `fcntl.flock` is advisory and supported on NFSv4 (UMC HPC). Fallback if needed: pidfile + liveness check. |
| Old in-flight entries from a pre-refactor run | Migration marks them `done` (conservative — they were processed in the old world). |
| Worker job_id not yet populated when reclaim checks | `list_in_flight` only returns entries past grace; by then jobid is always set (claim → sbatch → jobid update is one function call). |

## Resource Requirements

- No new external dependencies.
- Disk: `data/post_logs/` growth is unchanged (30-day auto-prune).
- Compute: 4 GB + 2 CPU × (messages/cron fire). Typical day: 5 fires × 1
  message = 10 CPU-minutes. Negligible on compgen.

## Future Considerations

- If volumes grow (> 20 messages per fire), migrate to a queue worker
  pattern (option 3 from brainstorm) — but keep the dispatcher as the
  entry point so config shape remains stable.
- The worker could `sbatch --dependency=afterok` its Ollama job so the
  Ollama job doesn't linger if the worker exits early; currently `Ollama`
  self-times-out on idle, which is fine.

## Documentation Plan

- `CLAUDE.md` Architecture diagram: swap cron→run.py flowchart arm with
  cron→dispatcher→(sbatch×N) workers.
- `README.md` Section 7 (Cron setup): clarify that cron now launches
  dispatchers; workers are visible via `squeue`.
- `docs/diagrams/01-system-overview.md` + new
  `docs/diagrams/07-dispatcher-worker.md` (state transitions).
- `docs/diagrams/04-fallback-chain.md`: add a note that Ollama sbatch is
  now sbatch-from-sbatch instead of sbatch-from-submit-node.

## Sources & References

### Origin

- **Brainstorm document:** [docs/brainstorms/2026-04-22-sbatch-per-message-worker-brainstorm.md](../brainstorms/2026-04-22-sbatch-per-message-worker-brainstorm.md).
  Key decisions carried forward:
  - Always sbatch; no fast-path (see brainstorm: "Always sbatch").
  - One sbatch per Slack parent message, not per-paper / not monolithic.
  - Dispatcher marks `in_flight` before sbatch; stale-reclaim after grace
    (see brainstorm: "Auto-reclaim stale markers").
  - Worker→Ollama nested sbatch kept as-is (see brainstorm: "Worker
    sbatches Ollama — same as today").
  - One HTML per worker under `post_logs/` (see brainstorm: "Post-log shape").
  - flock on `data/dispatcher.lock` for cron overlap (see brainstorm:
    "Dispatcher takes a flock").

### Internal references

- Current orchestrator (to split): `src/bot.py::run_bot` lines 44–190.
- Existing sbatch precedent: `src/llm/ollama_runner.py::_submit_sbatch`
  (line 178), `_sbatch_script` (line 208).
- State API to refactor: `src/state.py` — `is_processed` (l. 58),
  `mark_processed` (l. 70), `_load_state` (l. 32), `_save_state` (l. 47).
- Slack client: `src/slack_client.py::fetch_recent_messages` (l. 38);
  need new `fetch_message_by_ts`.
- CLI entry point: `run.py::_parse_argv` (l. 25).
- Cron installer: `set_cron_job.sh::DEFAULT_COMMAND`.
- Crawl4ai profile path: `src/fallback/crawl4ai_fetcher.py::_crawl_async`
  (l. 95, `user_data_dir_cfg`).
- Delete-state helper: `scripts/delete_bot_messages.py::_clear_state`
  (l. 294).
- HPC conventions: `/home/cog/dstoker/.claude/CLAUDE.md` (SLURM
  template, `$TMPDIR`, `--account=compgen`).

### Related prior plans

- `docs/plans/2026-04-22-feat-doi-first-extractor-chain-plan.md` —
  resolver chain that runs inside the worker.
- `docs/plans/2026-04-22-feat-code-data-link-enrichment-plan.md` —
  Code & Data enricher (runs inside the worker).
- `docs/plans/2026-04-22-fix-fulltext-url-post-logs-render-bugs-plan.md` —
  post-log writer (becomes per-worker, suffixed with parent_ts).
