"""A list of numbers as a person types it.

Commas, semicolons and spaces all separate, so '1, 2', '1;2' and '1 2' are
the same two numbers, and a space never glues two values into one. Every
form that takes a list reads it here, so a list typed one way is read one
way wherever it is typed.
"""

from __future__ import annotations

import math
import re
from typing import Any


def parse_numbers(text: Any, what: str = 'a list of numbers') -> list[float]:
    """The numbers in `text`, each one finite; [] for a blank `text`.

    Refused with a ValueError that quotes `text` and says it is not
    `what`, for an item that is not a number or one that is not finite.
    """
    typed = str(text).strip()
    try:
        values = [float(part) for part in re.split(r'[,;\s]+', typed) if part]
    except ValueError:
        raise ValueError(f'{typed!r} is not {what}') from None
    if not all(math.isfinite(value) for value in values):
        raise ValueError(f'{typed!r} is not {what}')
    return values
