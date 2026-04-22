---
title: sbatch per Slack-message — move paper resolution off the submit node
date: 2026-04-22
type: brainstorm
status: active
---

# sbatch per Slack-message — move paper resolution off the submit node

## What We're Building

A two-tier architecture on the HPC:

- **Dispatcher** (stays on the submit node, cron-triggered every 10 min).
  - Fetches new Slack messages (light I/O).
  - For each unprocessed parent message with ≥1 paper URL, marks it
    `in_flight` in state and submits **one sbatch job per parent message**.
  - Exits. Never runs a resolver, chromium, or LLM.
- **Worker** (one sbatch per parent message, on a compute node).
  - Runs the full DOI-first chain for every URL in that parent.
  - Posts Slack replies (multi-paper batch if N > 1).
  - Writes its own `data/post_logs/<stamp>-<parent_ts>.html`.
  - Marks the parent `done` on success; frees the marker.
  - May itself `sbatch` the Ollama server when the LLM fallback is needed
    (same behaviour as today's `OllamaRunner`).

Granularity = one sbatch **per Slack message**. A LinkedIn digest with 12 URLs
→ 1 worker job that handles all 12 in source-text order. A regular single-
paper post → its own tiny job.

## Why This Approach

**Submit node stops hosting chromium + resolver chains.** That's the whole
point of moving — hpcs05/hpcs06 are shared submit nodes and cron today does
minutes of heavy work there.

**Per-message granularity is the sweet spot.** Per-paper would fan out
excessively (10 papers per digest = 10 cold starts + 10 flock dances on
processed_messages.json) without giving proportional speedup, because Slack
reply order within a parent is still serial. Monolithic (one sbatch per cron
fire) couples unrelated messages — a slow paper blocks the rest.

**Nested sbatch (worker → Ollama) is a standard SLURM pattern.** The
"sbatch from srun" restriction doesn't apply; we're always inside an `sbatch`
script, never inside an interactive `srun`. Matches today's code verbatim.

## Key Decisions

- **Dispatcher stays on the submit node.** Cron unchanged in cadence (10
  min). The cron command changes from "run `run.py`" to "run
  `dispatcher.py`" (new thin entry point).
- **Always sbatch.** No fast-path for trivial messages. Simplicity wins;
  5-10s SLURM scheduling overhead at 10-min cadence is negligible.
- **State model:** each entry in `processed_messages.json` is
  `{parent_ts: {state: 'in_flight' | 'done', since: <iso>, job_id: <slurm>?}}`.
  Dispatcher writes `in_flight` **before** sbatch; worker flips to `done`
  on successful exit.
- **Auto-reclaim stale markers.** Dispatcher treats any `in_flight` older
  than `worker_time_min + 5 min` as crashed/dead and re-eligible. Handles
  node-death / OOM-kill / hung Ollama without operator intervention.
- **One dispatcher at a time.** `flock` on `data/dispatcher.lock`; a cron
  fire that overlaps with a still-running dispatcher exits immediately.
  Workers run independently of the dispatcher lock (they're separate SLURM
  jobs).
- **Time allocation** per worker: fixed default **20 min** per message, not
  per paper. Config knob at `slurm.worker.time_min` (default 20). Per-paper
  scaling is a YAGNI for now.
- **Resources:** `--cpus-per-task=2 --mem=4G` — crawl4ai's chromium is the
  hungriest thing; fits. No GPU on worker (Ollama is the only GPU user,
  sbatched separately as today).
- **Worker logs:** `logs/slurm-<jobid>.out` via `sbatch --output=…`.
- **Post logs:** one HTML per worker: `data/post_logs/<YYYY-MM-DD-HHMM>-<parent_ts>.html`.
  No cross-process rendezvous. Still gitignored, still 30-day auto-prune.
- **Chromium profile per job:** `--user-data-dir=$TMPDIR/browser-profile`
  (SLURM-allocated). Kills NFS-corruption risk when multiple workers run
  concurrently. Repo-local `browsers/` stays the source of the chromium
  binary itself (shared, read-only).
- **Ollama endpoint file:** `data/ollama_endpoint.txt` remains the shared
  singleton. Workers reuse it if warm; first requester boots it.
- **CLI contract for the worker:** `run.py --only-parent-ts <ts>` processes
  exactly that parent's message and exits. Orthogonal to `--dry-run`.

## Resolved Questions

- *Fast-path for trivial messages?* No. Always sbatch.
- *State coordination?* Dispatcher marks `in_flight` before sbatch; single
  state file; auto-reclaim on grace-period expiry.
- *Time policy?* Fixed default 20 min, config-tunable.
- *Worker→Ollama nesting?* Yes, same as today.
- *Post-log shape?* One HTML per worker, suffixed with `<parent_ts>`.
- *Crash recovery?* Timestamped marker + dispatcher-side reclaim.
- *Cron overlap?* flock on the dispatcher; overlapping cron fire is a no-op.

## Open Questions

None — all design choices resolved. Ready to plan.

## Success Criteria

- After installing the new cron, `squeue -u $USER` shows one `paper-bot-<ts>`
  job per parent message being processed; the submit node runs no chromium.
- A paper that used to take 90s on the submit node now takes ~90s on a
  compute node, with ~10s additional SLURM queue time.
- Two messages landing in the same 10-min window are processed **in parallel**
  (distinct sbatch jobs), not serially.
- Killing a worker mid-run (e.g. `scancel <jobid>`) does not leave a stuck
  `in_flight` marker for longer than grace period; the next cron picks it up.
- Two cron fires in the same minute (race) do not cause double-posting — the
  second dispatcher exits via flock.
- Unit tests for dispatcher state transitions (pending → in_flight → done;
  stale reclaim; overlap no-op) all green.
- Ops smoke test: `./set_cron_job.sh --minutes 10` installs the new cron
  command; one real run processes a fresh parent end-to-end.

## Scope Boundaries (out of scope)

- No external queue system (Redis, RabbitMQ, etc.). Filesystem + SLURM is
  enough for this cadence.
- No workflow engine (snakemake, nextflow). Overkill.
- No per-paper fan-out. Granularity stays per-message.
- Not switching to the OpenAI-compatible Ollama endpoint.
- No changes to `scripts/delete_bot_messages.py` beyond understanding the new
  state shape.
- No cron→sbatch hand-off for `--dry-run` mode. Dry-runs still run on the
  submit node (interactive use case, one-off by the operator).

## Sources

- Current submit-node orchestrator: `src/bot.py::run_bot`.
- Existing sbatch pattern (Ollama): `src/llm/ollama_runner.py`.
- State file + API: `src/state.py`.
- Cron installer: `set_cron_job.sh`.
- HPC conventions: `/home/cog/dstoker/.claude/CLAUDE.md` (SLURM templates,
  `$TMPDIR`, `--account=compgen`).
- Architecture diagrams: `docs/diagrams/01-system-overview.md`,
  `docs/diagrams/04-fallback-chain.md` (will need an update for the
  worker/dispatcher split).
