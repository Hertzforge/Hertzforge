"""The words a specification's limit pairs are shown in.

The inner pair of limits is named 'warning' in the code, the API and the
files (`warning_lower`, `warning_upper`), and shown as the alarm limits, the
name the control service gives the same pair. Text built from a pair's name
takes its words from here, so every screen, message and report says alarm.
"""

from __future__ import annotations


def pair_word(pair: str) -> str:
    """'warning' -> 'alarm'; any other pair ('abort') as it is named."""
    return 'alarm' if pair == 'warning' else pair
