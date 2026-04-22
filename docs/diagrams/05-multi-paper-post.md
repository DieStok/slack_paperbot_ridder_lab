# Multi-paper posting

One Slack message can contain several paper URLs (LinkedIn digests typically carry 5–15). The bot preserves source-text order, caps at `slack.max_papers_per_post`, and dispatches to one of three layout renderers.

```mermaid
flowchart TB
    MSG[Slack message text] --> GU[url_processor.get_all_paper_urls<br/>order-preserving, de-duping]
    GU --> URLS["list of URLs<br/>[u1, u2, …, uN]"]

    URLS --> PROC[url_processor.process_message<br/>resolve each, in order]
    PROC --> PAIRS["list of<br/>(PaperMetadata, ChainTrace)"]

    PAIRS --> CAP{len > max_papers_per_post?<br/>default 10}
    CAP -->|yes| DROP[drop tail<br/>+N skipped footer]
    CAP -->|no| KEEP[keep all]
    DROP --> LAY[layout dispatch]
    KEEP --> LAY

    LAY -->|config: multi_paper_layout| R{which layout?}

    subgraph chunked["chunked (default)"]
        CH[group into replies<br/>4 cards per reply]
    end

    subgraph compact["compact"]
        CM[one reply, one card per paper<br/>title·authors one-liner]
    end

    subgraph per_paper["per_paper"]
        PP[one threaded reply per paper<br/>full slack_formatter card each]
    end

    R --> CH
    R --> CM
    R --> PP

    CH --> POST[slack_client.post_paper_batch_response<br/>ordered serial posts]
    CM --> POST
    PP --> POST

    POST -->|chat.postMessage<br/>thread_ts=parent_ts| SLACK[Slack thread]
    POST --> STATE[processed_messages.json<br/>mark parent_ts done]
```

**Two-layer dedup** — `get_oldest_ts` at fetch-time (skip already-processed parents) and `is_processed` at post-time (race-safe re-check).

**Ordering guarantee** — list comprehensions throughout preserve insertion order from the source text; serial posting preserves thread order. A LinkedIn digest's 15 URLs will always thread 1 → 15 in the original order.
