# Slack Paper Bot

A Slack bot that detects academic paper links and replies with formatted metadata (title, authors, abstract, APA citation).

## Architecture

```
slack-paper-bot/
├── config/
│   ├── config.yaml      # Publishers, timeouts, logging settings
│   └── .env             # SLACK_BOT_TOKEN, SLACK_CHANNEL_ID
├── src/
│   ├── bot.py           # Main orchestrator & entry point
│   ├── slack_client.py  # Slack API (fetch messages, post replies)
│   ├── url_processor.py # URL extraction & routing to extractors
│   ├── state.py         # Deduplication (tracks processed messages)
│   ├── extractors/      # Publisher-specific metadata extraction
│   │   ├── base_extractor.py    # Abstract base (template method)
│   │   ├── arxiv_extractor.py   # ArXiv
│   │   └── biorxiv_extractor.py # BioRxiv & MedRxiv
│   ├── formatters/
│   │   ├── slack_formatter.py   # Block Kit formatting
│   │   └── citation_formatter.py # APA 7th edition citations
│   ├── models/
│   │   └── paper_metadata.py    # PaperMetadata dataclass
│   └── utils/
│       ├── config_loader.py     # YAML + env var loading
│       ├── http_client.py       # HTTP with retries
│       └── logger.py            # Rotating file logger
├── data/                # processed_messages.json (state)
├── logs/                # paper_bot.log
└── run.py               # Cron entry point
```

## Execution Flow

```
run.py → bot.main() → run_bot():
  1. Test Slack connection
  2. Load state (processed messages)
  3. Fetch recent messages from channel
  4. For each unprocessed message:
     - Extract URLs from text
     - Filter out code/blog platforms
     - Follow redirects
     - Match to supported publisher
     - Extract metadata (title, authors, abstract, DOI)
     - Format as Slack Block Kit + APA citation
     - Post threaded reply
     - Mark message as processed
  5. Save state for next run
```

## Key Components

| Component | Purpose |
|-----------|---------|
| `bot.py` | Orchestrates the full pipeline |
| `slack_client.py` | Slack API wrapper (fetch/post) |
| `url_processor.py` | URL extraction, redirect following, publisher routing |
| `extractors/` | BeautifulSoup-based metadata extraction per publisher |
| `formatters/` | Block Kit + APA citation generation |
| `state.py` | JSON-based deduplication (keeps last 10k messages) |

## Supported Publishers

- arxiv.org
- biorxiv.org
- medrxiv.org

## Configuration

**Environment variables** (in `config/.env`):
```bash
SLACK_BOT_TOKEN=xoxb-...
SLACK_CHANNEL_ID=C...
```

**YAML config** (`config/config.yaml`):
- `slack.reply_in_thread`: Post as thread reply (default: true)
- `slack.initial_lookback_hours`: Hours to look back on first run (default: 24)
- `slack.max_message_age_days`: Skip messages older than this (default: 180)
- `publishers.code_platforms`: URLs to skip (GitHub, GitLab, etc.)
- `publishers.blogs`: URLs to skip (Medium, Substack, etc.)

## Adding a New Publisher

1. Create `src/extractors/newpub_extractor.py`:
   ```python
   from .base_extractor import BaseExtractor

   class NewpubExtractor(BaseExtractor):
       publisher_name = "newpub"

       def _extract_from_soup(self, soup, url):
           # Extract metadata using BeautifulSoup
           return PaperMetadata(...)
   ```

2. Register in `src/extractors/__init__.py`:
   ```python
   EXTRACTORS['newpub'] = NewpubExtractor
   DOMAIN_MAP['newpub.com'] = 'newpub'
   ```

## Running

```bash
# Normal run (cron)
python run.py

# Process all messages regardless of age
python run.py --all-messages
```

## Development

```bash
# Install dependencies
pip install -e .

# Dry run testing (see notebooks/dry_run.ipynb)
jupyter notebook notebooks/dry_run.ipynb
```

## Design Patterns

- **Factory**: Extractor registry maps domains → extractor classes
- **Template Method**: `BaseExtractor.extract()` defines flow, subclasses implement `_extract_from_soup()`
- **Singleton**: Cached Slack client and logger instances
