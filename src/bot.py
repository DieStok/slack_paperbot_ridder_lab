"""Main bot entry point - orchestrates the paper extraction pipeline."""

import sys
from datetime import datetime
from typing import List, Dict, Any

from .utils.config_loader import (
    get_slack_channel_id,
    get_log_level,
    get_log_file,
    get_log_max_size_mb,
    get_log_backup_count,
)
from .utils.logger import setup_logger, get_logger
from .slack_client import (
    fetch_recent_messages,
    should_process_message,
    post_paper_response,
    test_connection,
)
from .url_processor import process_message
from .state import StateManager


def run_bot() -> int:
    """
    Main bot execution function.
    
    1. Connects to Slack
    2. Fetches recent messages
    3. Processes new messages for paper links
    4. Posts responses for found papers
    5. Updates state
    
    Returns:
        Exit code (0 for success, 1 for error)
    """
    logger = get_logger()
    logger.info("=" * 60)
    logger.info("Starting Paper Bot run")
    logger.info(f"Time: {datetime.utcnow().isoformat()}Z")
    logger.info("=" * 60)
    
    # Test Slack connection
    if not test_connection():
        logger.error("Failed to connect to Slack. Exiting.")
        return 1
    
    # Initialize state manager
    state = StateManager()
    
    # Get the timestamp to fetch messages from
    oldest_ts = state.get_oldest_ts()
    if oldest_ts:
        logger.info(f"Fetching messages newer than ts={oldest_ts}")
    else:
        logger.info("First run - fetching recent messages based on lookback config")
    
    # Fetch recent messages
    messages = fetch_recent_messages(oldest_ts=oldest_ts)
    
    if not messages:
        logger.info("No new messages to process")
        state.set_last_run()
        return 0
    
    # Track newest message for next run
    newest_ts = None
    
    # Process messages (oldest first for chronological order)
    messages_sorted = sorted(messages, key=lambda m: float(m.get('ts', 0)))
    
    papers_found = 0
    papers_posted = 0
    
    channel_id = get_slack_channel_id()
    
    for message in messages_sorted:
        ts = message.get('ts', '')
        
        # Update newest timestamp
        if newest_ts is None or float(ts) > float(newest_ts):
            newest_ts = ts
        
        # Skip if already processed
        if state.is_processed(ts):
            logger.debug(f"Skipping already processed message: {ts}")
            continue
        
        # Check if message should be processed
        if not should_process_message(message):
            state.mark_processed(ts)
            continue
        
        text = message.get('text', '')
        logger.debug(f"Processing message {ts}: {text[:50]}...")
        
        # Try to extract paper metadata
        metadata = process_message(text)
        
        if metadata and metadata.is_valid():
            papers_found += 1
            logger.info(f"Found paper: {metadata.title}")
            
            # Post response
            if post_paper_response(channel_id, ts, metadata):
                papers_posted += 1
        
        # Mark as processed regardless of outcome
        state.mark_processed(ts)
    
    # Update state for next run
    if newest_ts:
        state.set_oldest_ts(newest_ts)
    state.set_last_run()
    
    # Summary
    logger.info("=" * 60)
    logger.info("Run complete")
    logger.info(f"Messages processed: {len(messages)}")
    logger.info(f"Papers found: {papers_found}")
    logger.info(f"Responses posted: {papers_posted}")
    logger.info("=" * 60)
    
    return 0


def main():
    """
    Main entry point with logging setup.
    
    Called by the console script or run.py.
    """
    # Set up logging
    logger = setup_logger(
        name="paper_bot",
        level=get_log_level(),
        log_file=get_log_file(),
        max_size_mb=get_log_max_size_mb(),
        backup_count=get_log_backup_count(),
    )
    
    try:
        exit_code = run_bot()
        sys.exit(exit_code)
    except KeyboardInterrupt:
        logger.info("Interrupted by user")
        sys.exit(130)
    except Exception as e:
        logger.exception(f"Unhandled exception: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
