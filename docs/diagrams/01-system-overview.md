# System overview

End-to-end path from a Slack message to the threaded reply(s). As of the 2026-04-22 sbatch-per-message refactor, the cron on the submit node runs **dispatcher** mode — it fans out one SLURM `sbatch` job per unprocessed Slack parent message. The **worker** job runs on a compute node and does the actual resolving + posting. See [07-dispatcher-worker.md](07-dispatcher-worker.md) for the state-transition view.

```mermaid
flowchart LR
    A[Slack channel] -->|cron every 10 min<br/>submit node| B[run.py<br/>dispatcher]
    B --> LOCK[flock<br/>data/dispatcher.lock]
    LOCK --> RECL[reclaim stale<br/>in_flight entries]
    RECL --> C[fetch new messages<br/>+ filter via state]
    C --> D[get_all_paper_urls<br/>per message]
    D --> E{message<br/>has URLs?}
    E -->|no| N[mark_done;<br/>no sbatch]
    E -->|yes| CLAIM[state.claim = in_flight]
    CLAIM --> SBATCH[sbatch ONE worker<br/>per parent message]

    SBATCH -. launches .-> W[run.py<br/>--only-parent-ts TS<br/>compute node]
    W --> WF[fetch the single<br/>msg by ts]
    WF --> P[process_message]
    P -->|per URL| EXTR[extractors.resolve]
    EXTR --> G[PaperMetadata + ChainTrace]
    G --> H{one paper<br/>or many?}
    H -->|1| I[slack_formatter<br/>format_as_blocks]
    H -->|N > 1| J[multipaper_renderer<br/>chunked / compact / per_paper]
    I --> K[post_paper_response]
    J --> K
    K -->|chat.postMessage<br/>thread_ts| A
    K --> PL[post_log.write<br/>data/post_logs/<br/>stamp-ts.html]
    PL --> DONE[state.mark_done]

    B -.->|run.py --dry-run<br/>interactive only| L[html_formatter<br/>dry_runs/*.html]
```

**Key entry points**

| Module | Role |
|---|---|
| `run.py` | Cron wrapper + CLI. Flags: `--dry-run`, `--lookback-hours N`, `--only-parent-ts TS` (worker mode). |
| `src/bot.py` | `run_dispatcher` (submit node), `run_worker` (compute node), `main_dry_run`. |
| `src/slurm/worker_submit.py` | Builds + submits one sbatch per parent; `scancel` helper. |
| `src/url_processor.py` | URL extraction + `process_message`. |
| `src/extractors/__init__.py` | `resolve(url) -> PaperMetadata` (chain entry). |
| `src/formatters/` | `slack_formatter`, `multipaper_renderer`, `html_formatter`. |
| `src/slack_client.py` | Thin wrapper around `slack_sdk` web client. |
| `src/state.py` | `StateManager` — dict-shaped `messages[ts] = {state, since, job_id}`. |
| `src/post_log.py` | Per-worker HTML audit artifact under `data/post_logs/`. |
