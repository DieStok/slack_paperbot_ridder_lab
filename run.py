#!/usr/bin/env python3
"""
Entry script for running the paper bot via cron.

Usage:
    python run.py                  # Normal run (ignores messages > 6 months old)
    python run.py --all-messages   # Process ALL messages regardless of age

Cron example (runs at 08:00, 10:00, 12:00, 14:00, 16:00, 18:00, 22:00):
    0 8,10,12,14,16,18,22 * * * cd /path/to/slack-paper-bot && ./run.py
"""

import sys
import os
from pathlib import Path

# Ensure the src directory is in Python path
project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))

# Check for --all-messages flag
if '--all-messages' in sys.argv:
    os.environ['PROCESS_ALL_MESSAGES'] = 'true'
    sys.argv.remove('--all-messages')

from src.bot import main

if __name__ == "__main__":
    main()
