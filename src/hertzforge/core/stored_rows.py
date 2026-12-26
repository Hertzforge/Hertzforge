"""The samples of a long record, read a piece at a time.

A project's reader maps a large array from its file (`io.native`), so its
bytes stay on the disk until something reads them. A record stored as
32-bit numbers, which is what a control run records, would lose that the
moment it became doubles: 16 channels of 30 minutes at 51.2 kHz are 6 GB
in the file and 12 GB as doubles. `StoredRows` keeps such a record as it
is stored and gives any piece of a channel as doubles, the same numbers
the whole array would hold. A `TimeHistory` made from one becomes an
ordinary array only when something reads its `ordinate`.

`samples` is how a computation in blocks reads a record, whichever way its
samples are kept, and `pieces` cuts a channel into blocks of `BLOCK`
samples. A record no longer than a block is read whole, so what is
computed from a short record is computed as it always was.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:                                    # pragma: no cover
    from .data import TimeHistory
    from .time_mask import TimeMask

#: samples of one channel read at once: 32 MB as doubles. This project's own.
BLOCK = 2 ** 22

#: from how many bytes, as doubles, one changed channel of a record is put
#: beside the others rather than in a copy of them all. This project's own.
SHARED_FROM_BYTES = 2 ** 28


class PlacedRow:
    """A channel with gaps on its true time: `values` at their `positions`,
    ascending, of a row of `size` samples, NaN between them. A piece is laid
    out when it is read."""

    def __init__(self, values: np.ndarray, positions: np.ndarray, size: int) -> None:
        self.values, self.positions, self.size = values, positions, int(size)

    @property
    def shape(self) -> tuple[int]:
        """(samples,), as an array says it."""
        return (self.size,)

    ndim = 1

    def __getitem__(self, piece: slice) -> np.ndarray:
        first, stop, _step = piece.indices(self.size)
        out = np.full(max(stop - first, 0), np.nan)
        here = slice(*np.searchsorted(self.positions, (first, max(stop, first))))
        out[self.positions[here] - first] = self.values[here]
        return out


class StoredRows:
    """The rows of an ordinate, each an array of real numbers of one
    length, read as doubles.

    Parameters
    ----------
    rows : sequence of numpy.ndarray
        One to a channel: a whole two-dimensional array, or arrays kept
        apart. None is copied.
    """

    #: what the array it stands for is
    dtype = np.dtype(np.float64)
    ndim = 2

    def __init__(self, rows: np.ndarray | Sequence[np.ndarray | PlacedRow]) -> None:
        # the whole array is held as well as its rows: a mapping lasts as
        # long as the array it was made for
        self._held: Any = rows
        #: whether another history may hold these rows too
        self._lent = False
        self._rows: list[np.ndarray | PlacedRow] = list(rows)
        if len({row.shape for row in self._rows}) != 1 or self._rows[0].ndim != 1:
            raise ValueError('the rows of an ordinate are of one length')

    def __deepcopy__(self, memo: dict[int, Any]) -> StoredRows:
        # nothing writes into the rows while they are shared: a history that
        # is edited holds an array of its own by then
        self._lent = True
        return self

    def __reduce__(self) -> tuple[Any, ...]:
        # as plain arrays, each once: a pickle takes those without a copy,
        # and a mapped file's own kind of array with one
        return type(self), ([row if isinstance(row, PlacedRow) else np.asarray(row)
                             for row in self._rows],)

    @property
    def shape(self) -> tuple[int, int]:
        """(channels, samples)."""
        return len(self._rows), self._rows[0].size

    @property
    def size(self) -> int:
        """How many samples there are in all."""
        return len(self._rows) * self._rows[0].size

    @property
    def nbytes(self) -> int:
        """The bytes it takes as doubles."""
        return self.dtype.itemsize * self.size

    @property
    def in_memory(self) -> int:
        """The bytes of the rows that are not read from a file."""
        return sum(row.nbytes for row in self._rows
                   if isinstance(row, np.ndarray) and not isinstance(row, np.memmap))

    def stored(self, channel: int, first: int = 0, stop: int | None = None) -> np.ndarray:
        """A piece of one channel as it is stored, not copied."""
        return self._rows[channel][first:stop]

    def read(self, channel: int, first: int = 0, stop: int | None = None) -> np.ndarray:
        """A piece of one channel as doubles, copied only where it is stored
        as anything else."""
        return np.asarray(self.stored(channel, first, stop), dtype=np.float64)

    def blocks(self) -> Iterator[tuple[int, int, np.ndarray]]:
        """(channel, first sample, doubles) of every piece, channel by channel."""
        channels, count = self.shape
        for channel in range(channels):
            for first in range(0, count, BLOCK):
                yield channel, first, self.read(channel, first, first + BLOCK)

    def at(self, places: np.ndarray) -> np.ndarray:
        """The samples at `places`, counted through the channels in order."""
        return np.array([self._rows[channel][sample:sample + 1][0] for channel, sample in
                         zip(*np.divmod(places, self.shape[1]), strict=True)], dtype=np.float64)

    def whole(self) -> np.ndarray:
        """All of it as one array of doubles, which a long record may be too
        large for. An array of doubles nobody else holds is given as it is."""
        if (not self._lent and isinstance(self._held, np.ndarray)
                and self._held.dtype == np.float64):
            return self._held
        out = np.empty(self.shape)
        for channel, first, values in self.blocks():
            out[channel, first:first + values.size] = values
        return out

    def taking(self, channels: Sequence[int]) -> StoredRows:
        """The rows of the channels named, in that order."""
        self._lent = True
        return StoredRows([self._rows[k] for k in channels])

    def with_row(self, channel: int, values: np.ndarray) -> StoredRows:
        """These rows with another in place of one, the others shared."""
        self._lent = True
        rows = list(self._rows)
        rows[channel] = values
        return StoredRows(rows)


def rows_of(history: TimeHistory) -> StoredRows:
    """A history's samples to be read by the piece, whichever way it keeps
    them. A complex ordinate is read by its real part."""
    held = history.stored
    return held if isinstance(held, StoredRows) else StoredRows(np.real(held))


def samples(history: TimeHistory, channel: int, first: int = 0, stop: int | None = None,
            mask: TimeMask | None = None) -> np.ndarray:
    """A piece of one channel as doubles, NaN at each sample a `mask` says is
    not data."""
    values = rows_of(history).read(channel, first, stop)
    if mask is not None:
        values = np.where(mask.valid_of(channel, first, stop), values, np.nan)
    return values


def with_row(history: TimeHistory, channel: int, values: np.ndarray
             ) -> np.ndarray | StoredRows:
    """A history's samples with one channel's replaced: a copy, or for a long
    record its own rows with one beside them, so that a repair to a channel
    takes the memory of that channel."""
    rows = rows_of(history)
    if isinstance(history.stored, StoredRows) or rows.nbytes >= SHARED_FROM_BYTES:
        return rows.with_row(channel, values)
    out = np.array(np.real(history.ordinate), dtype=float)
    out[channel] = values
    return out


def pieces(count: int, block: int | None = None) -> Iterator[tuple[int, int]]:
    """(first, stop) of each block of `count` samples, in order."""
    block = BLOCK if block is None else block
    for first in range(0, count, block):
        yield first, min(first + block, count)
