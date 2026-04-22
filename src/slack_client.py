"""Slack API client for polling messages and posting responses."""

from typing import List, Dict, Any, Optional
from datetime import datetime, timedelta

from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

from .utils.config_loader import (
    get_slack_bot_token,
    get_slack_channel_id,
    should_reply_in_thread,
    get_initial_lookback_hours,
    get_max_message_age_days,
)
from .utils.logger import get_logger
from .models.paper_metadata import PaperMetadata
from .formatters import format_as_blocks, get_fallback_text


# Cached client instance
_client: Optional[WebClient] = None


def get_client() -> WebClient:
    """
    Get Slack WebClient instance.
    
    Returns:
        Configured WebClient
    """
    global _client
    if _client is None:
        _client = WebClient(token=get_slack_bot_token())
    return _client


def fetch_recent_messages(
    oldest_ts: Optional[str] = None,
    limit: int = 100
) -> List[Dict[str, Any]]:
    """
    Fetch recent messages from the configured channel.
    
    Args:
        oldest_ts: Only fetch messages newer than this timestamp
        limit: Maximum messages to fetch
        
    Returns:
        List of message dicts from Slack API
    """
    logger = get_logger()
    client = get_client()
    channel_id = get_slack_channel_id()
    
    # If no oldest_ts, look back by configured hours
    if oldest_ts is None:
        lookback = get_initial_lookback_hours()
        oldest_time = datetime.utcnow() - timedelta(hours=lookback)
        oldest_ts = str(oldest_time.timestamp())
    
    try:
        result = client.conversations_history(
            channel=channel_id,
            oldest=oldest_ts,
            limit=limit,
            inclusive=False  # Don't include the oldest message itself
        )
        
        messages = result.get('messages', [])
        logger.info(f"Fetched {len(messages)} messages from channel")
        return messages
        
    except SlackApiError as e:
        logger.error(f"Error fetching messages: {e.response['error']}")
        return []


def fetch_message_by_ts(ts: str) -> Optional[Dict[str, Any]]:
    """Fetch a single parent message by its ``ts`` from the configured channel.

    Used by the per-message worker (``run.py --only-parent-ts TS``) so that
    the sbatch job can pull authoritative message text directly from Slack
    without needing the dispatcher to serialize it onto disk.

    Returns the message dict on hit, or ``None`` if the message isn't in the
    channel's history (deleted, wrong channel, etc.).

    Implementation: calls ``conversations.history`` with ``oldest=latest=ts,
    inclusive=True, limit=1``. That narrow window deterministically returns
    only the requested message.
    """
    logger = get_logger()
    client = get_client()
    channel_id = get_slack_channel_id()
    try:
        result = client.conversations_history(
            channel=channel_id,
            oldest=ts,
            latest=ts,
            inclusive=True,
            limit=1,
        )
    except SlackApiError as e:
        logger.error(f"Error fetching message {ts}: {e.response['error']}")
        return None

    messages = result.get('messages') or []
    for m in messages:
        if m.get('ts') == ts:
            return m
    logger.warning(f"Message ts={ts} not found in channel history")
    return None


def should_process_message(message: Dict[str, Any]) -> bool:
    """
    Determine if a message should be processed.
    
    Filters out:
    - Bot messages
    - Message subtypes (joins, leaves, etc.)
    - Messages without text
    - Messages older than max_message_age_days
    
    Args:
        message: Slack message dict
        
    Returns:
        True if message should be processed
    """
    # Ignore bot messages
    if message.get('bot_id'):
        return False
    
    # Ignore message subtypes (edits, joins, etc.)
    if message.get('subtype'):
        return False
    
    # Must have text
    if not message.get('text'):
        return False
    
    # Check message age
    max_age_days = get_max_message_age_days()
    if max_age_days > 0:
        ts = message.get('ts', '')
        if ts:
            message_time = datetime.fromtimestamp(float(ts))
            cutoff_time = datetime.now() - timedelta(days=max_age_days)
            if message_time < cutoff_time:
                return False
    
    return True


def post_paper_response(
    channel: str,
    thread_ts: str,
    metadata: PaperMetadata,
    *,
    trace=None,
) -> bool:
    """
    Post paper info as a threaded reply.

    Args:
        channel: Channel ID
        thread_ts: Parent message timestamp (for threading)
        metadata: Paper metadata to post
        trace: Optional ChainTrace; when supplied AND `diagnostic_output: true`
               is set in config, a small context-block footer is appended with
               chain-step summary and any upgrade hints.

    Returns:
        True if posted successfully
    """
    logger = get_logger()
    client = get_client()

    # Format as Block Kit (diagnostics footer baked in when trace + config enabled)
    blocks = format_as_blocks(metadata, trace=trace)
    fallback_text = get_fallback_text(metadata)
    
    try:
        kwargs = {
            'channel': channel,
            'blocks': blocks,
            'text': fallback_text,
        }
        
        # Reply in thread if configured
        if should_reply_in_thread():
            kwargs['thread_ts'] = thread_ts
        
        client.chat_postMessage(**kwargs)
        logger.info(f"Posted paper info for: {metadata.title[:50]}...")
        return True
        
    except SlackApiError as e:
        logger.error(f"Error posting to Slack: {e.response['error']}")
        return False


def post_paper_batch_response(
    channel: str,
    thread_ts: str,
    outgoing_messages: list,
) -> int:
    """Post a pre-rendered multi-message batch into a thread, in order.

    Args:
        channel: Channel ID
        thread_ts: Parent message timestamp (all messages thread under this)
        outgoing_messages: list of {"blocks": [...], "text": "..."} produced
            by `src.formatters.multipaper_renderer.render_batch`.

    Returns the number of messages successfully posted. The caller decides
    whether a partial post constitutes success.

    Order is preserved by awaiting each `chat.postMessage` serially — Slack
    assigns the timestamp at write time, so a strict write order yields a
    strict display order in the thread.
    """
    logger = get_logger()
    client = get_client()
    posted = 0

    for idx, out in enumerate(outgoing_messages, start=1):
        kwargs = {
            'channel': channel,
            'blocks': out['blocks'],
            'text': out.get('text') or f'Paper batch {idx}/{len(outgoing_messages)}',
        }
        if should_reply_in_thread():
            kwargs['thread_ts'] = thread_ts
        try:
            client.chat_postMessage(**kwargs)
            posted += 1
        except SlackApiError as e:
            logger.error(
                f"Error posting batch message {idx}/{len(outgoing_messages)}: "
                f"{e.response.get('error') if hasattr(e, 'response') else e}"
            )
            # Don't abort the rest of the batch — a single 429 shouldn't drop
            # 9 other papers. Slack's SDK already handles basic retry.
    return posted


def get_bot_user_id() -> Optional[str]:
    """
    Get the bot's own user ID.
    
    Used to avoid processing our own messages.
    
    Returns:
        Bot user ID or None
    """
    logger = get_logger()
    client = get_client()
    
    try:
        result = client.auth_test()
        return result.get('user_id')
    except SlackApiError as e:
        logger.error(f"Error getting bot user ID: {e.response['error']}")
        return None


def test_connection() -> bool:
    """
    Test Slack API connection.
    
    Returns:
        True if connection successful
    """
    logger = get_logger()
    client = get_client()
    
    try:
        result = client.auth_test()
        bot_name = result.get('user')
        team = result.get('team')
        logger.info(f"Connected to Slack as '{bot_name}' in workspace '{team}'")
        return True
    except SlackApiError as e:
        logger.error(f"Slack connection failed: {e.response['error']}")
        return False
