"""The memory a long operation may take, and its refusal before it begins.

An operation whose arrays grow with a record or a matrix says beforehand
about what they take. One that would pass the limit is refused with the
size and what to ask for instead, since a machine that runs out of memory
stops the program and all that was not saved with it.
"""

from __future__ import annotations

from .sparse_solve import MEMORY_SHARE, physical_memory

__all__ = ['MOST_BYTES', 'gigabytes', 'most_bytes', 'refuse_over']

#: the most one operation may take, in bytes: 8 GB, so that what runs on a
#: large machine runs on an ordinary one. This project's own.
MOST_BYTES = 8 * 2 ** 30


def most_bytes() -> float:
    """What one operation may take here: `MOST_BYTES`, or on a small machine
    the share of its memory a factorization may take."""
    try:
        return min(MOST_BYTES, MEMORY_SHARE * physical_memory())
    except OSError:
        return MOST_BYTES


def gigabytes(size: float) -> str:
    """A size in words, in the gigabytes a machine's memory is sold in."""
    value = size / 2 ** 30
    return f'{value:.0f} GB' if value >= 10.0 else f'{value:.2g} GB'


def refuse_over(needed: float, doing: str, instead: str) -> None:
    """Raise ValueError where `needed` bytes are over the limit. `doing`
    begins the sentence and `instead` says what to ask for."""
    most = most_bytes()
    if needed > most:
        raise ValueError(f'{doing} would take about {gigabytes(needed)} of memory, over the '
                         f'{gigabytes(most)} one step may take here. {instead}')
