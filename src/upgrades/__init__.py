"""Upgrade-availability checks for the bot's external deps.

Surfaced in Slack diagnostics (when `diagnostic_output: true`) and in the
dry-run HTML report header.
"""

from .version_check import UpgradeChecker

__all__ = ['UpgradeChecker']
