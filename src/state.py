"""State management for tracking processed messages."""

import json
from pathlib import Path
from typing import Set, Optional
from datetime import datetime

from .utils.config_loader import get_state_file
from .utils.logger import get_logger


class StateManager:
    """
    Manage persistent state for the bot.
    
    Tracks:
    - Which messages have been processed (by timestamp)
    - Last run timestamp
    """
    
    def __init__(self, state_file: Optional[str] = None):
        """
        Initialize state manager.
        
        Args:
            state_file: Path to state file (uses config default if None)
        """
        self.state_file = Path(state_file or get_state_file())
        self.logger = get_logger()
        self._state = self._load_state()
    
    def _load_state(self) -> dict:
        """Load state from file."""
        if self.state_file.exists():
            try:
                with open(self.state_file) as f:
                    return json.load(f)
            except (json.JSONDecodeError, IOError) as e:
                self.logger.warning(f"Error loading state file: {e}. Starting fresh.")
        
        return {
            'processed_messages': [],
            'last_run': None,
            'last_oldest_ts': None,  # Track oldest timestamp we've seen
        }
    
    def _save_state(self) -> None:
        """Save state to file."""
        # Ensure directory exists
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        
        try:
            with open(self.state_file, 'w') as f:
                json.dump(self._state, f, indent=2)
        except IOError as e:
            self.logger.error(f"Error saving state file: {e}")
    
    def is_processed(self, message_ts: str) -> bool:
        """
        Check if a message has already been processed.
        
        Args:
            message_ts: Slack message timestamp
            
        Returns:
            True if already processed
        """
        return message_ts in self._state['processed_messages']
    
    def mark_processed(self, message_ts: str) -> None:
        """
        Mark a message as processed.
        
        Args:
            message_ts: Slack message timestamp
        """
        if message_ts not in self._state['processed_messages']:
            self._state['processed_messages'].append(message_ts)
            # Keep list manageable (last 10000 messages)
            if len(self._state['processed_messages']) > 10000:
                self._state['processed_messages'] = self._state['processed_messages'][-10000:]
            self._save_state()
    
    def get_last_run(self) -> Optional[str]:
        """
        Get timestamp of last run.
        
        Returns:
            ISO format timestamp or None if first run
        """
        return self._state.get('last_run')
    
    def set_last_run(self, timestamp: Optional[str] = None) -> None:
        """
        Set last run timestamp.
        
        Args:
            timestamp: ISO format timestamp (uses current time if None)
        """
        if timestamp is None:
            timestamp = datetime.utcnow().isoformat()
        self._state['last_run'] = timestamp
        self._save_state()
    
    def get_oldest_ts(self) -> Optional[str]:
        """
        Get the oldest message timestamp we should look back to.
        
        Returns:
            Slack timestamp or None
        """
        return self._state.get('last_oldest_ts')
    
    def set_oldest_ts(self, ts: str) -> None:
        """
        Set the oldest timestamp for next run.
        
        Args:
            ts: Slack message timestamp
        """
        self._state['last_oldest_ts'] = ts
        self._save_state()
    
    def get_processed_count(self) -> int:
        """Get count of processed messages."""
        return len(self._state['processed_messages'])
    
    def clear(self) -> None:
        """Clear all state (for testing/reset)."""
        self._state = {
            'processed_messages': [],
            'last_run': None,
            'last_oldest_ts': None,
        }
        self._save_state()
        self.logger.info("State cleared")
