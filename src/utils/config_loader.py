"""Load configuration from YAML files and environment variables."""

import os
from pathlib import Path
from typing import Dict, Any, List, Optional

import yaml
from dotenv import load_dotenv


# Find project root and load .env
def _find_project_root() -> Path:
    """Find project root by looking for pyproject.toml."""
    current = Path(__file__).resolve()
    for parent in [current] + list(current.parents):
        if (parent / 'pyproject.toml').exists():
            return parent
    return Path.cwd()


PROJECT_ROOT = _find_project_root()

# Load .env file from config directory or project root
_env_paths = [
    PROJECT_ROOT / 'config' / '.env',
    PROJECT_ROOT / '.env',
]
for env_path in _env_paths:
    if env_path.exists():
        load_dotenv(env_path)
        break


# Cache for config
_config: Optional[Dict[str, Any]] = None


def get_project_root() -> Path:
    """Get the project root directory."""
    return PROJECT_ROOT


def load_yaml_config(config_path: Optional[str] = None) -> Dict[str, Any]:
    """
    Load configuration from config.yaml.
    
    Args:
        config_path: Optional path to config file
        
    Returns:
        Configuration dictionary
    """
    if config_path:
        path = Path(config_path)
    else:
        path = PROJECT_ROOT / 'config' / 'config.yaml'
    
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    
    with open(path) as f:
        return yaml.safe_load(f) or {}


def get_config() -> Dict[str, Any]:
    """
    Get configuration (cached).
    
    Returns:
        Configuration dictionary
    """
    global _config
    if _config is None:
        config_path = os.getenv('CONFIG_PATH')
        _config = load_yaml_config(config_path)
    return _config


# =============================================================================
# Slack Configuration
# =============================================================================

def get_slack_bot_token() -> str:
    """
    Get Slack bot token from environment.
    
    Returns:
        Bot token (xoxb-...)
        
    Raises:
        ValueError: If token not set
    """
    token = os.getenv('SLACK_BOT_TOKEN')
    if not token:
        raise ValueError(
            "SLACK_BOT_TOKEN not set. "
            "Copy config/.env.example to config/.env and fill in your token."
        )
    return token


def get_slack_channel_id() -> str:
    """
    Get target Slack channel ID from environment.
    
    Returns:
        Channel ID (C...)
        
    Raises:
        ValueError: If not set
    """
    channel_id = os.getenv('SLACK_CHANNEL_ID')
    if not channel_id:
        raise ValueError(
            "SLACK_CHANNEL_ID not set. "
            "Copy config/.env.example to config/.env and fill in your channel ID."
        )
    return channel_id


def should_reply_in_thread() -> bool:
    """Check if bot should reply in thread."""
    config = get_config()
    return config.get('slack', {}).get('reply_in_thread', True)


def get_initial_lookback_hours() -> int:
    """Get how far back to look on first run."""
    config = get_config()
    return config.get('slack', {}).get('initial_lookback_hours', 24)


def get_max_message_age_days() -> int:
    """
    Get maximum age of messages to process (in days).
    
    Messages older than this will be ignored.
    Returns 0 if no limit is set or if PROCESS_ALL_MESSAGES env var is set.
    """
    # Check for override (e.g., from --all-messages flag)
    if os.getenv('PROCESS_ALL_MESSAGES', '').lower() == 'true':
        return 0
    
    config = get_config()
    return config.get('slack', {}).get('max_message_age_days', 180)


# =============================================================================
# Publisher Configuration
# =============================================================================

def get_supported_publishers() -> List[str]:
    """Get list of supported publisher domains."""
    config = get_config()
    return config.get('publishers', {}).get('supported', [])


def get_code_platforms() -> List[str]:
    """Get list of code platform domains to ignore."""
    config = get_config()
    return config.get('publishers', {}).get('code_platforms', [])


def get_blog_platforms() -> List[str]:
    """Get list of blog platform domains to ignore."""
    config = get_config()
    return config.get('publishers', {}).get('blogs', [])


# =============================================================================
# HTTP Configuration
# =============================================================================

def get_http_timeout() -> int:
    """Get HTTP request timeout."""
    config = get_config()
    return config.get('http', {}).get('timeout', 15)


def get_http_max_retries() -> int:
    """Get maximum retry attempts."""
    config = get_config()
    return config.get('http', {}).get('max_retries', 3)


def get_http_retry_delay() -> int:
    """Get delay between retries in seconds."""
    config = get_config()
    return config.get('http', {}).get('retry_delay', 2)


# =============================================================================
# Logging Configuration
# =============================================================================

def get_log_level() -> str:
    """Get logging level."""
    # Environment variable takes precedence
    env_level = os.getenv('LOG_LEVEL')
    if env_level:
        return env_level
    config = get_config()
    return config.get('logging', {}).get('level', 'INFO')


def get_log_file() -> str:
    """Get log file path (relative to project root)."""
    config = get_config()
    relative_path = config.get('logging', {}).get('file', 'logs/paper_bot.log')
    return str(PROJECT_ROOT / relative_path)


def get_log_max_size_mb() -> int:
    """Get max log file size in MB."""
    config = get_config()
    return config.get('logging', {}).get('max_size_mb', 10)


def get_log_backup_count() -> int:
    """Get number of log backup files to keep."""
    config = get_config()
    return config.get('logging', {}).get('backup_count', 5)


# =============================================================================
# State Configuration
# =============================================================================

def get_state_file() -> str:
    """Get state file path (relative to project root)."""
    config = get_config()
    relative_path = config.get('state', {}).get('file', 'data/processed_messages.json')
    return str(PROJECT_ROOT / relative_path)
