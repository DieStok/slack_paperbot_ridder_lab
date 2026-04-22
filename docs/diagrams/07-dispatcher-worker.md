# Dispatcher ↔ Worker state transitions

One row in `data/processed_messages.json` per Slack parent message. Transitions are driven by the submit-node dispatcher and each compute-node worker.

```mermaid
stateDiagram-v2
    [*] --> untracked: parent ts not in state

    untracked --> in_flight: dispatcher.claim()<br/>+ submit_worker()<br/>+ set_job_id()

    in_flight --> done: worker.run_worker() success<br/>→ state.mark_done(job_id)

    in_flight --> untracked: worker exits 1<br/>→ dispatcher.reclaim_stale()<br/>(after time_min + grace_extra_min)

    done --> [*]

    note right of in_flight
      entry carries:
        state: in_flight
        since:  ISO timestamp
        job_id: SLURM id
    end note

    note left of done
      carries:
        state: done
        since:  ISO timestamp
        job_id: SLURM id
    end note
```

## Submit-side (dispatcher) flow

```mermaid
flowchart TB
    CRON[cron every 10 min] --> DISPATCHER[run.py<br/>dispatcher mode]
    DISPATCHER --> FL{flock<br/>data/dispatcher.lock}
    FL -->|held by another<br/>cron fire| EXIT0[exit 0]
    FL -->|acquired| RECLAIM[state.reclaim_stale<br/>grace = time_min + 5m]
    RECLAIM --> CANCEL[scancel old jobids<br/>belt-and-suspenders]
    CANCEL --> FETCH[fetch_recent_messages]
    FETCH --> LOOP{for each msg}
    LOOP -->|bot / subtype| MD1[state.mark_done]
    LOOP -->|no URLs| MD2[state.mark_done]
    LOOP -->|already done<br/>or in_flight| SKIP[skip]
    LOOP -->|eligible| CLAIM[state.claim]
    CLAIM --> SUBMIT[slurm.submit_worker]
    SUBMIT -->|success| SETJ[state.set_job_id]
    SUBMIT -->|failure| REL[state.release<br/>next fire retries]
    MD1 --> NEXT
    MD2 --> NEXT
    SKIP --> NEXT
    SETJ --> NEXT
    REL --> NEXT[next message]
```

## Compute-side (worker) flow

```mermaid
flowchart TB
    START[run.py --only-parent-ts TS] --> LOG[logs/worker-TS.log]
    LOG --> CONN[slack_client.test_connection]
    CONN --> FETCH[fetch_message_by_ts<br/>conversations.history<br/>oldest=latest=ts]
    FETCH --> PROC[_process_one_message]
    PROC -->|per URL| RES[extractors.resolve]
    RES --> ENR[CodeDataEnricher<br/>EuropePMC / ar5iv / crawl4ai]
    ENR -.->|optional| OLL[sbatch Ollama GPU<br/>nested sbatch]
    OLL -.-> ENR
    PROC --> POST[post_paper_response<br/>post_paper_batch_response]
    POST --> PL[post_log.write_html<br/>data/post_logs/<br/>stamp-ts.html]
    PL --> MD[state.mark_done<br/>job_id=$SLURM_JOB_ID]
    MD --> DONE[exit 0]

    POST -.->|post failure| FAIL[exit 1<br/>state stays in_flight<br/>→ next dispatcher reclaims]
```

## Concurrency guarantees

- **Single dispatcher at a time.** `flock(data/dispatcher.lock, LOCK_EX|LOCK_NB)` — overlapping cron fires exit 0.
- **No shared chromium profile.** Each worker exports `PAPERBOT_BROWSER_PROFILE_DIR=$TMPDIR/paperbot-browser-profile-$SLURM_JOB_ID` (SLURM-allocated scratch), so crawl4ai's managed browser state is per-job.
- **Ollama endpoint file reuse.** `data/ollama_endpoint.txt` stays shared; the first requester boots a GPU sbatch, subsequent workers reuse the same URL. Matches pre-refactor behavior.
- **Reclaim safety.** When a stale entry is reclaimed, its recorded `job_id` is `scancel`'d before resubmission so a still-queued old job can't double-post.
