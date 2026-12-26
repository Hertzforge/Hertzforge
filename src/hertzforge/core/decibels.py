"""A typed change of level, in decibels, as the ratio it moves a level by.

One conversion for every decibel a person types. `10.0 ** x` is an OverflowError for a large
Python number, infinity for a numpy one, and zero for one far enough below: none of them says
what was typed wrongly."""

from __future__ import annotations

import math
from typing import Any

#: the most decibels a level is moved by, either way. This project's own: no two levels that are
#: measured, or tested to, are near as far apart, and a level squared after it is still a number
MOST_DB = 1000.0


def checked_db(decibels: Any, what: str = 'a change of level') -> float:
    """`decibels` as a number. `what` names it in the refusal.

    Raises
    ------
    ValueError
        For what is not finite, or is more than `MOST_DB` either way.
    """
    value = float(decibels)
    if not math.isfinite(value):
        raise ValueError(f'{what} is a finite number of decibels, not {value}')
    if abs(value) > MOST_DB:
        raise ValueError(f'{what} of {value:g} dB is past any level there is; it is from '
                         f'{-MOST_DB:g} to {MOST_DB:g} dB. Type decibels, not a ratio or a level')
    return value


def db_ratio(decibels: Any, scale: float = 10.0, what: str = 'a change of level') -> float:
    """The ratio a level is multiplied by to move it by `decibels`: `scale` is 10 for a spectral
    density and 20 for an amplitude, a shock response spectrum's among them. Raises as
    `checked_db` does."""
    return 10.0 ** (checked_db(decibels, what) / scale)
