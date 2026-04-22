# Slack Paper Bot 📄

A Slack bot that monitors a channel for academic paper links and automatically posts formatted metadata (title, authors, abstract, DOI, APA citation) as threaded replies.

## Features

- **Automatic paper detection**: Extracts paper URLs from messages
- **Metadata extraction**: Fetches title, authors, abstract, DOI from supported publishers
- **APA citations**: Generates properly formatted APA 7th edition citations
- **Rich formatting**: Uses Slack Block Kit for beautiful messages
- **Cron-based**: Runs on a schedule (no webhooks needed)
- **State tracking**: Remembers processed messages to avoid duplicates

## Supported Publishers

- ✅ ArXiv (arxiv.org)
- ✅ BioRxiv (biorxiv.org)
- ✅ MedRxiv (medrxiv.org)
- 🔲 Nature (nature.com) - extractor not yet implemented
- 🔲 Cell (cell.com) - extractor not yet implemented
- 🔲 Science (science.org) - extractor not yet implemented

## Installation

### 1. Clone and Setup

```bash
git clone <your-repo-url>
cd slack-paper-bot

# Create virtual environment with uv
uv venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate

# Install dependencies
uv pip install -e .
```

### 2. Create Slack App

1. Go to https://api.slack.com/apps
2. Click **"Create New App"** → **"From scratch"**
3. Name it (e.g., "Paper Bot") and select your workspace

**Add OAuth Scopes:**
- Go to **OAuth & Permissions**
- Under **Bot Token Scopes**, add:
  - `channels:history` - Read messages
  - `channels:read` - View channel info
  - `chat:write` - Post messages

**Install the App:**
- Click **"Install to Workspace"**
- Copy the **Bot User OAuth Token** (starts with `xoxb-`)

**Get Channel ID:**
- In Slack, right-click your target channel
- Click "View channel details"
- Scroll down to find the Channel ID (starts with `C`)

### 3. Configure

```bash
# Copy example config
cp config/.env.example config/.env

# Edit with your values
nano config/.env
```

Fill in:
```bash
SLACK_BOT_TOKEN=xoxb-your-token-here
SLACK_CHANNEL_ID=C0123456789
```

### 4. Invite Bot to Channel

In Slack:
```
/invite @Paper Bot
```

### 5. Test Run

```bash
python run.py
```

You should see output like:
```
2024-01-15 10:00:00 - paper_bot - INFO - Starting Paper Bot run
2024-01-15 10:00:00 - paper_bot - INFO - Connected to Slack as 'Paper Bot' in workspace 'Your Workspace'
2024-01-15 10:00:01 - paper_bot - INFO - Fetched 5 messages from channel
...
```

### 6. Setup Cron Job

Edit your crontab:
```bash
crontab -e
```

Add this line (adjust path to your installation):
```cron
0 8,10,12,14,16,18,22 * * * cd /path/to/slack-paper-bot && /path/to/slack-paper-bot/.venv/bin/python run.py >> /path/to/slack-paper-bot/logs/cron.log 2>&1
```

This runs at: 08:00, 10:00, 12:00, 14:00, 16:00, 18:00, and 22:00.

## Project Structure

```
slack-paper-bot/
├── config/
│   ├── config.yaml          # App configuration
│   └── .env.example         # Environment template
├── src/
│   ├── bot.py               # Main orchestrator
│   ├── slack_client.py      # Slack API interactions
│   ├── url_processor.py     # URL extraction & routing
│   ├── state.py             # Track processed messages
│   ├── extractors/          # Paper metadata extractors
│   │   ├── base_extractor.py
│   │   ├── arxiv_extractor.py
│   │   └── biorxiv_extractor.py
│   ├── formatters/          # Output formatting
│   │   ├── citation_formatter.py
│   │   └── slack_formatter.py
│   ├── models/
│   │   └── paper_metadata.py
│   └── utils/
│       ├── config_loader.py
│       ├── http_client.py
│       └── logger.py
├── data/                    # State persistence
├── logs/                    # Log files
├── run.py                   # Cron entry script
├── pyproject.toml
└── README.md
```

## Configuration

### config/config.yaml

```yaml
slack:
  channel_name: "fyi-papers"
  reply_in_thread: true
  initial_lookback_hours: 24  # How far back on first run

publishers:
  supported:
    - arxiv.org
    - biorxiv.org
    # Add more as needed

logging:
  level: INFO
  file: logs/paper_bot.log
```

### Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `SLACK_BOT_TOKEN` | Yes | Bot OAuth token (xoxb-...) |
| `SLACK_CHANNEL_ID` | Yes | Channel to monitor (C...) |
| `LOG_LEVEL` | No | Override log level |
| `CONFIG_PATH` | No | Custom config file path |

## Logs

Logs are written to `logs/paper_bot.log` with automatic rotation.

View recent logs:
```bash
tail -f logs/paper_bot.log
```

## Troubleshooting

### "SLACK_BOT_TOKEN not set"
- Ensure `config/.env` exists and has your token
- Check the token starts with `xoxb-`

### "Error fetching messages: channel_not_found"
- Verify `SLACK_CHANNEL_ID` is correct
- Ensure bot is invited to the channel

### "Error fetching messages: not_in_channel"
- Invite the bot: `/invite @Paper Bot`

### Papers not being detected
- Check the URL is from a supported publisher
- Check logs for extraction errors
- The publisher's HTML structure may have changed

### Duplicate responses
- The state file (`data/processed_messages.json`) tracks processed messages
- To reset: delete the state file

## Adding New Extractors

1. Create `src/extractors/newpublisher_extractor.py`:

```python
from .base_extractor import BaseExtractor
from ..models.paper_metadata import PaperMetadata

class NewPublisherExtractor(BaseExtractor):
    publisher_name = "newpublisher"
    
    def _extract_from_soup(self, soup, url):
        metadata = PaperMetadata(url=url, publisher=self.publisher_name)
        # Extract fields using BeautifulSoup
        metadata.title = ...
        metadata.authors = ...
        return metadata
```

2. Register in `src/extractors/__init__.py`:

```python
from .newpublisher_extractor import NewPublisherExtractor

EXTRACTORS['newpublisher'] = NewPublisherExtractor
DOMAIN_MAP['newpublisher.com'] = 'newpublisher'
```

## License

MIT
