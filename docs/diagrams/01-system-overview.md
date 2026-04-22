# System overview

End-to-end path from a Slack message to the threaded reply(s). Each post may contain multiple paper URLs; the bot caps at `slack.max_papers_per_post` and preserves source-text order.

```mermaid
flowchart LR
    A[Slack channel] -->|cron: run.py| B[run_bot]
    B --> C[fetch new messages<br/>processed_messages.json dedup]
    C --> D[url_processor.get_all_paper_urls<br/>order-preserving + dedup]
    D --> E[process_message]
    E -->|per URL| F[extractors.resolve]
    F --> G[PaperMetadata + ChainTrace]
    G --> H{one paper<br/>or many?}
    H -->|1| I[slack_formatter<br/>format_as_blocks]
    H -->|N > 1| J[multipaper_renderer<br/>chunked / compact / per_paper]
    I --> K[post_paper_response]
    J --> K
    K -->|chat.postMessage<br/>thread_ts| A

    B -.->|--dry-run| L[html_formatter<br/>dry_runs/*.html]
```

**Key entry points**

| Module | Role |
|---|---|
| `run.py` | Cron wrapper. Parses CLI flags, invokes `run_bot` or `main_dry_run`. |
| `src/bot.py` | `run_bot`, `main_dry_run` — top-level orchestration. |
| `src/url_processor.py` | URL extraction + `process_message`. |
| `src/extractors/__init__.py` | `resolve(url) -> PaperMetadata` (chain entry). |
| `src/formatters/` | `slack_formatter`, `multipaper_renderer`, `html_formatter`. |
| `src/slack_client.py` | Thin wrapper around `slack_sdk` web client. |
