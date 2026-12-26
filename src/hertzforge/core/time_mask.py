"""Which samples of a record can be trusted, and why the others cannot.

A record from the field arrives with pieces missing: a dropped packet, a
channel that held its last value, a flat top where the input clipped. Two
ways of dealing with that are wrong. Closing the gap up makes a record
that never happened, with a step where the two ends meet and every later
sample at the wrong time. Filling it makes samples that look like data.
A `TimeMask` does neither: every sample keeps its place in time, and the
mask says which of them are not data and for what reason.

The mask is laid on an evenly spaced grid that runs through the gaps. A
record whose lost samples were simply left out (its time column steps, or
its counter does) is put on that grid first: `grid_from_times`,
`grid_from_counter` and `grid_from_losses` say where each stored sample
belongs, `TimeGrid.place` puts it there with NaN between, and
`on_time_grid` does both for a `TimeHistory`.

    placed, mask = on_time_grid(history)
    mask = mask.mark(missing_samples(placed.ordinate), 'missing')
    mask = mask.mark(flat_samples(placed.ordinate), 'flat')
    mask.common().segments()        # what every channel holds, whole
    mask.common().frame_starts(4096, 2048)

One frame set across all channels (`TimeMask.common`) is what a cross
spectrum needs: a term of a matrix averaged over other frames than its
neighbor makes a matrix that need not be positive semi-definite.

Two defaults here have no published source and are this project's own:
the step taken for a jump, `JUMP`, and the equal samples taken for a
flat run, `FLAT_SAMPLES`. Both are arguments.

References
----------
That a stretch with missing samples is left out of an average, and the
same one for every channel, is what both of these ask for; the grid and
the mask are bookkeeping of this project's own.

1. Himelblau, H., Wise, J. H., Piersol, A. G., & Grundvig, M. R. (1994).
   *Handbook for Dynamic Data Acquisition and Analysis*, IES-RP 012.1.
   Paragraph 4.6.4: no transform is taken over a segment holding a
   discontinuity, and one experiment's channels are analyzed over the
   same segments.
2. Department of Defense (2019). *MIL-STD-810H, Environmental
   Engineering Considerations and Laboratory Tests*. Method 514.8,
   Annex F: a block with a dropout is left out of the average and not
   deleted from the time data.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NamedTuple

import numpy as np
from numpy.typing import ArrayLike

from .stored_rows import SHARED_FROM_BYTES, PlacedRow, StoredRows, pieces, rows_of

if TYPE_CHECKING:                                    # pragma: no cover
    from .data import TimeHistory

#: why a sample is masked. The order is the bit each reason is kept in.
REASONS = ('gap', 'missing', 'flat', 'clipped', 'spike', 'user')

_BIT = {reason: np.uint8(1 << k) for k, reason in enumerate(REASONS)}

#: a time step over this many sample intervals is a jump. This project's
#: own default; no published value was found.
JUMP = 1.5

#: this many equal samples in a row are a flat run. This project's own
#: default; no published value was found.
FLAT_SAMPLES = 8

#: a stretch whose steps are mostly this many counts or fewer dithers, and
#: repeats itself by chance; its runs are flat only when longer than one
#: chance in `FLAT_CHANCE` for the whole record. This project's own.
DITHER_COUNTS = 3.0
FLAT_CHANCE = 1e-6

#: how far either side of a run its neighborhood is read, in samples, and
#: in lengths of the run where that is more. This project's own.
FLAT_REACH = 256
FLAT_REACH_RUNS = 16

#: past this share of long steps, a time column is not a record with
#: gaps: its interval was read wrongly, or its times were rounded. This
#: project's own.
MOST_JUMPS = 0.1

#: a grid is refused when it is both longer than this many samples and
#: `GRID_RATIO` times the samples stored: one wrong time would otherwise
#: ask for all the memory there is. This project's own.
GRID_SAMPLES = 50_000_000
GRID_RATIO = 10

#: a clock whose numbers are rounded by more than this share of a sample
#: interval is too coarse to keep a record's times on. This project's own.
CLOCK_ROUNDING = 1e-7


def coarse_clock(time: float, sample_rate: float) -> bool:
    """Whether numbers the size of `time` (seconds) are spaced too far
    apart to hold a sample's time at this rate: seconds since 1970 are 0.24
    microseconds apart, so a record on that clock looks unevenly sampled
    whatever its sampling was."""
    return bool(np.spacing(abs(float(time))) * float(sample_rate)
                > CLOCK_ROUNDING)


class Segment(NamedTuple):
    """A run of samples, `first` inclusive and `stop` exclusive."""

    first: int
    stop: int

    @property
    def length(self) -> int:
        """How many samples it holds."""
        return self.stop - self.first


class MaskedRun(NamedTuple):
    """A masked stretch of one channel, for one reason. `stop` is one
    past its last sample; `start_time` and `duration` are in seconds, on
    the record's own clock."""

    channel: int
    first: int
    stop: int
    reason: str
    start_time: float
    duration: float


def runs_of(flags: ArrayLike) -> list[Segment]:
    """The runs of True in a one-dimensional array, in order."""
    flags = np.asarray(flags, dtype=bool).ravel()
    edges = np.flatnonzero(np.diff(np.concatenate(([False], flags, [False]))))
    return [Segment(int(a), int(b)) for a, b in zip(edges[::2], edges[1::2])]


def _nothing(samples: int) -> np.ndarray:
    """The codes of a channel with nothing masked: one zero, read as often as
    there are samples."""
    return np.broadcast_to(np.uint8(0), (samples,))


def _is_nothing(row: np.ndarray) -> bool:
    return row.size == 0 or row.strides == (0,)


def _reason(reason: str) -> str:
    if reason not in _BIT:
        raise ValueError(f'unknown reason {reason!r}; a sample is masked for '
                         + ', '.join(REASONS))
    return reason


class TimeMask:
    """Which samples of a record are not data, and why.

    `codes` holds one byte per sample, (channels, samples), with a bit
    for each of `REASONS`: 0 is a valid sample, and a sample masked for
    two reasons keeps both. A mask of one channel stands for every
    channel of a record. `sample_rate` is in samples per second and
    `start` is the first sample's time in seconds.

    A mask is not changed in place: `mark`, `clear` and `union` return a
    new one. Each channel's codes are a row of their own that masks share
    until one changes it, and a channel with nothing masked holds none, so
    the masks of a long record take the room of what was marked.
    """

    def __init__(self, codes: ArrayLike, sample_rate: float,
                 start: float = 0.0) -> None:
        codes = np.atleast_2d(np.asarray(codes, dtype=np.uint8))
        if codes.ndim != 2:
            raise ValueError('a mask is one row of samples per channel')
        self._set(list(codes), codes.shape[1], sample_rate, start)

    def _set(self, rows: list[np.ndarray], samples: int, sample_rate: float,
             start: float) -> None:
        if not (np.isfinite(sample_rate) and sample_rate > 0.0):
            raise ValueError('the sample rate has to be above zero')
        self._codes = rows
        self._samples = int(samples)
        self._sample_rate = float(sample_rate)
        self._start = float(start)

    @classmethod
    def empty(cls, samples: int, sample_rate: float, channels: int = 1,
              start: float = 0.0) -> TimeMask:
        """A mask with every sample valid."""
        out = cls.__new__(cls)
        out._set([_nothing(int(samples))] * int(channels), int(samples),
                 sample_rate, start)
        return out

    @property
    def codes(self) -> np.ndarray:
        """Why each sample is masked, (channels, samples), as an array of
        its own; `codes_of` reads one channel."""
        return (np.stack(self._codes) if self._codes
                else np.zeros((0, self._samples), dtype=np.uint8))

    @property
    def sample_rate(self) -> float:
        """Samples per second."""
        return self._sample_rate

    @property
    def start(self) -> float:
        """The first sample's time in seconds."""
        return self._start

    @property
    def channels(self) -> int:
        """How many channels the mask keeps apart."""
        return len(self._codes)

    @property
    def samples(self) -> int:
        """How many samples long it is, the masked ones included."""
        return self._samples

    @property
    def valid(self) -> np.ndarray:
        """True where a sample is data, (channels, samples)."""
        return self.codes == 0

    def codes_of(self, channel: int, first: int = 0,
                 stop: int | None = None) -> np.ndarray:
        """Why each sample of a piece of one channel is masked, not to be
        written into. A mask of one channel answers for any."""
        return self._codes[0 if len(self._codes) == 1 else channel][first:stop]

    def valid_of(self, channel: int, first: int = 0,
                 stop: int | None = None) -> np.ndarray:
        """True where a sample of a piece of one channel is data. A mask of
        one channel answers for any."""
        return self.codes_of(channel, first, stop) == 0

    # ---- making one mask from another ------------------------------------

    def _rows(self, channel: int | None) -> range:
        if channel is None:
            return range(self.channels)
        if not 0 <= int(channel) < self.channels:
            raise ValueError(f'the mask has {self.channels} channel'
                             f'{"s" * (self.channels != 1)}; there is no '
                             f'channel {channel}')
        return range(int(channel), int(channel) + 1)

    def _with(self, rows: list[np.ndarray]) -> TimeMask:
        out = type(self).__new__(type(self))
        out._set(rows, self._samples, self._sample_rate, self._start)
        return out

    def starting(self, start: float) -> TimeMask:
        """This mask with its first sample at another time, in seconds."""
        out = self._with(self._codes)
        out._start = float(start)
        return out

    def _changed(self, channel: int | None, flags: ArrayLike, how: Any) -> TimeMask:
        """This mask with `how(row, flags)` in place of each row of the
        channel named, or of every channel. Channels that share a row and
        the flags go on sharing one."""
        at = self._rows(channel)
        flags = np.atleast_2d(np.asarray(flags, dtype=bool))
        if flags.shape[1] != self.samples or flags.shape[0] not in (1, len(at)):
            raise ValueError(f'flags of shape {flags.shape} do not fit '
                             f'{len(at)} channels of {self.samples} '
                             'samples')
        rows, made = list(self._codes), {}
        for k, i in enumerate(at):
            which = k if len(flags) > 1 else 0
            key = id(rows[i]), which
            if key not in made:
                made[key] = (how(rows[i], flags[which]) if flags[which].any()
                             else rows[i])
            rows[i] = made[key]
        return self._with(rows)

    def mark(self, flags: ArrayLike, reason: str,
             channel: int | None = None) -> TimeMask:
        """This mask with the samples `flags` is True at masked for
        `reason`: one row for the channel named (every channel when
        None), or one row per channel."""
        bit = _BIT[_reason(reason)]
        return self._changed(channel, flags,
                             lambda row, some: row | np.where(some, bit, np.uint8(0)))

    def mark_runs(self, runs: Iterable[Sequence[int]], reason: str,
                  channel: int | None = None) -> TimeMask:
        """This mask with each (first, stop) of `runs` masked for
        `reason`. A run that reaches outside the record is refused."""
        flags = np.zeros(self.samples, dtype=bool)
        for first, stop in runs:
            if not 0 <= int(first) < int(stop) <= self.samples:
                raise ValueError(f'samples {first} to {stop} are not a run '
                                 f'of a record of {self.samples}')
            flags[int(first):int(stop)] = True
        return self.mark(flags, reason, channel)

    def mark_times(self, spans: Iterable[Sequence[float]],
                   reason: str = 'user',
                   channel: int | None = None) -> TimeMask:
        """This mask with each (start, stop) of `spans`, in seconds on
        the record's clock, masked for `reason`: what a person marks on
        a plot. A span is held to the record; one wholly outside it is
        refused."""
        runs = []
        for low, high in spans:
            first = max(round((float(low) - self.start) * self.sample_rate), 0)
            stop = min(round((float(high) - self.start) * self.sample_rate),
                       self.samples)
            if first >= stop:
                raise ValueError(f'{low:g} to {high:g} s holds no sample of '
                                 'the record')
            runs.append((first, stop))
        return self.mark_runs(runs, reason, channel)

    def clear(self, flags: ArrayLike, channel: int | None = None,
              reasons: Iterable[str] | None = None) -> TimeMask:
        """This mask with the marks taken off the samples `flags` is True
        at: for samples a stated repair has put values in. With `reasons`,
        only the marks made for those, so a sample masked for another
        reason too stays masked."""
        bits = np.uint8(0xFF) if reasons is None else np.uint8(
            sum(int(_BIT[_reason(r)]) for r in set(reasons)))
        return self._changed(channel, flags,
                             lambda row, some: np.where(some, row & ~bits, row))

    def union(self, other: TimeMask) -> TimeMask:
        """A sample masked in either is masked, with both reasons. A mask
        of one channel applies to every channel of the other."""
        if (other.samples != self.samples
                or not np.isclose(other.sample_rate, self.sample_rate, rtol=1e-6)
                or abs(other.start - self.start) * self.sample_rate > 0.5):
            raise ValueError('two masks combine only on the same samples: the '
                             f'first has {self.samples} at '
                             f'{self.sample_rate:g} a second from '
                             f'{self.start:g} s, the second {other.samples} '
                             f'at {other.sample_rate:g} from {other.start:g} s')
        if other.channels != self.channels and 1 not in (
                other.channels, self.channels):
            raise ValueError(f'a mask of {other.channels} channels does not '
                             f'fit one of {self.channels}')
        count = max(self.channels, other.channels)
        made: dict[tuple[int, int], np.ndarray] = {}
        rows = []
        for i in range(count):
            one = self._codes[0 if self.channels == 1 else i]
            two = other._codes[0 if other.channels == 1 else i]
            key = id(one), id(two)
            if key not in made:
                made[key] = (one if one is two or _is_nothing(two)
                             else two if _is_nothing(one) else one | two)
            rows.append(made[key])
        return self._with(rows)

    def take(self, channels: Sequence[int]) -> TimeMask:
        """The mask of the channels named, in that order."""
        if not len(channels):
            raise ValueError('no channel asked for')
        for channel in channels:
            self._rows(channel)
        return self._with([self._codes[int(c)] for c in channels])

    def common(self, channels: Sequence[int] | None = None) -> TimeMask:
        """One channel's mask, masked wherever any channel is (any of
        `channels` when given): what a cross spectrum's frames are cut
        from."""
        rows = self if channels is None else self.take(channels)
        return self._with([rows._common()])

    def _common(self) -> np.ndarray:
        apart = [row for row in {id(row): row for row in self._codes}.values()
                 if not _is_nothing(row)]
        if len(apart) < 2:
            return apart[0] if apart else _nothing(self.samples)
        out = apart[0] | apart[1]
        for row in apart[2:]:
            out |= row
        return out

    # ---- reading it ------------------------------------------------------

    def _row_valid(self, channel: int | None) -> np.ndarray:
        """One channel's valid samples; those every channel holds when
        None."""
        return (self._common() if channel is None
                else self._codes[self._rows(channel)[0]]) == 0

    def runs(self, channel: int | None = None,
             reason: str | None = None) -> list[MaskedRun]:
        """Every masked run, channel by channel, reason by reason. A
        stretch masked for two reasons is listed under each."""
        wanted = REASONS if reason is None else (_reason(reason),)
        channels = (range(self.channels) if channel is None
                    else self._rows(channel))
        found = []
        for row in channels:
            if _is_nothing(self._codes[row]):
                continue
            for name in wanted:
                for first, stop in runs_of(self._codes[row] & _BIT[name]):
                    found.append(MaskedRun(
                        row, first, stop, name, self.time_of(first),
                        (stop - first) / self.sample_rate))
        return found

    def time_of(self, sample: int) -> float:
        """A sample's time in seconds, on the record's clock."""
        return self.start + int(sample) / self.sample_rate

    def segments(self, channel: int | None = None,
                 least: int = 1) -> list[Segment]:
        """The contiguous valid stretches of `least` samples or more, in
        order: one channel's, or those every channel holds when None."""
        return [s for s in runs_of(self._row_valid(channel))
                if s.length >= int(least)]

    def share_valid(self, channel: int | None = None) -> float:
        """The share of the record's time that is valid, 0 to 1: one
        channel's, or what every channel holds when None. Time lost
        between packets counts as time. NaN for a record of no samples."""
        if not self.samples:
            return float('nan')
        return float(np.mean(self._row_valid(channel)))

    def frame_starts(self, length: int, hop: int, *, first: int = 0,
                     stop: int | None = None,
                     channel: int | None = None) -> np.ndarray:
        """The first sample of every frame of `length` samples that holds
        no masked sample.

        The frames restart at the beginning of each valid segment, each
        `hop` samples after the last, so a gap costs the frames it
        touches and no more. With nothing masked they are the frames of
        an ordinary average. Two frames of different segments never share
        a sample.

        Parameters
        ----------
        length, hop : int
            Samples in a frame, and from one frame's start to the next.
        first, stop : int, optional
            The samples to look in; the whole record by default.
        channel : int, optional
            One channel's frames; when None, the frames whole in every
            channel.

        Returns
        -------
        numpy.ndarray
            Sample indices, ascending; empty when no frame is whole.
        """
        length, hop = int(length), int(hop)
        if length < 1 or hop < 1:
            raise ValueError('a frame and its hop are at least one sample')
        stop = self.samples if stop is None else min(int(stop), self.samples)
        starts = []
        for a, b in self.segments(channel):
            a, b = max(a, int(first)), min(b, stop)
            if b - a >= length:
                starts.append(np.arange(a, b - length + 1, hop))
        return (np.concatenate(starts) if starts
                else np.zeros(0, dtype=int))

    # ---- as plain data ---------------------------------------------------

    def as_dict(self) -> dict[str, Any]:
        """The mask as plain data, its runs and not its samples."""
        return {'samples': self.samples, 'channels': self.channels,
                'sample_rate': self.sample_rate, 'start': self.start,
                'runs': [[r.channel, r.first, r.stop, r.reason]
                         for r in self.runs()]}

    @classmethod
    def from_dict(cls, held: Mapping[str, Any]) -> TimeMask:
        """The mask `as_dict` wrote."""
        mask = cls.empty(held['samples'], held['sample_rate'],
                         held['channels'], held['start'])
        rows: dict[int, np.ndarray] = {}
        for channel, first, stop, reason in held['runs']:
            mask._rows(channel)
            if not 0 <= first < stop <= mask.samples:
                raise ValueError(f'samples {first} to {stop} are not a run '
                                 f'of a record of {mask.samples}')
            if channel not in rows:
                rows[channel] = np.zeros(mask.samples, dtype=np.uint8)
            rows[channel][first:stop] |= _BIT[_reason(reason)]
        # channels masked alike, as by a gap, hold one row between them
        alike: dict[bytes, np.ndarray] = {}
        return mask._with([
            alike.setdefault(hashlib.sha256(rows[k]).digest(), rows[k])  # type: ignore[arg-type]
            if k in rows else _nothing(mask.samples)
            for k in range(mask.channels)])


# ---- what a channel's own values say ------------------------------------


def missing_samples(values: ArrayLike) -> np.ndarray:
    """True where a sample is NaN or infinite, (channels, samples)."""
    return ~np.isfinite(np.atleast_2d(np.asarray(values)))


def flat_samples(values: ArrayLike, least: int = FLAT_SAMPLES) -> np.ndarray:
    """True through every run of `least` or more exactly equal samples,
    (channels, samples), that the record's resolution does not explain.

    A held value and a run of zeros are both runs of equal samples, and
    so is a clipped flat top. A quiet stretch recorded in a few counts
    repeats itself honestly. So the record's count is read (the smallest
    step it takes), and where the samples on either side of a run move by
    `DITHER_COUNTS` of it or less, the run has to be longer than chance
    makes one there: with p the share of equal steps beside it (two
    standard errors up), and N samples in the record, longer than
    log(N/`FLAT_CHANCE`)/log(1/p). The longest other run beside it is left
    out of p, since it may be a held value too.
    `least` and those numbers are this project's own (`FLAT_SAMPLES`).
    """
    least = int(least)
    if least < 2:
        raise ValueError('a flat run is at least two equal samples')
    values = np.atleast_2d(np.asarray(values))
    return np.array([flat_in(lambda first, stop, row=row: row[first:stop], row.size, least)
                     for row in values], dtype=bool).reshape(values.shape)


def flat_in(read: Callable[[int, int], np.ndarray], size: int,
            least: int = FLAT_SAMPLES) -> np.ndarray:
    """`flat_samples` of one channel of `size` samples, of which `read` gives
    the piece from one sample to another: a block is held at a time."""
    if int(least) < 2:
        raise ValueError('a flat run is at least two equal samples')
    flags = np.zeros(size, dtype=bool)
    if size < 2:
        return flags
    equal = np.empty(size - 1, dtype=bool)
    for a, b in pieces(size - 1):
        row = read(a, b + 1)
        equal[a:b] = row[1:] == row[:-1]
    # a run of equal steps from `first` to `stop` holds one sample more
    every = np.flatnonzero(np.diff(equal, prepend=False, append=False)).reshape(-1, 2)
    found = every[every[:, 1] - every[:, 0] + 1 >= int(least)]
    if len(found):
        for (a, b), needed in zip(found, _chance_run(read, size, found, every)):
            if b - a + 1 >= needed:
                flags[a:b + 1] = True
    return flags


def _steps(read: Callable[[int, int], np.ndarray], size: int
           ) -> Iterator[tuple[int, int, np.ndarray]]:
    """(first, stop, how far the samples move) of each block of a channel's
    steps, infinite at one that is not a number."""
    for a, b in pieces(size - 1):
        with np.errstate(invalid='ignore'):
            moved = np.abs(np.diff(read(a, b + 1)))
        yield a, b, np.where(np.isfinite(moved), moved, np.inf)


def _chance_run(read: Callable[[int, int], np.ndarray], size: int,
                found: np.ndarray, every: np.ndarray) -> np.ndarray:
    """How long each run of equal samples in `found` has to be, given what
    the samples beside it do: 0 where they move by more than a few counts.
    Runs are (first, stop) of equal steps, and `every` holds all of them."""
    first, stop = found.T
    lengths = every[:, 1] - every[:, 0]
    count = min((float(some.min()) for _a, _b, moved in _steps(read, size)
                 if (some := moved[(moved > 0.0) & np.isfinite(moved)]).size),
                default=math.inf)
    if not math.isfinite(count):
        return np.zeros(len(first))
    few = DITHER_COUNTS * count * (1.0 + 1e-6)
    reach = np.maximum(FLAT_REACH, FLAT_REACH_RUNS * (stop - first))
    beside = ((np.maximum(first - reach, 0), first),
              (stop, np.minimum(stop + reach, size - 1)))
    # how many steps are known, equal and small ahead of each place asked for
    places = np.unique(np.concatenate([each for pair in beside for each in pair]))
    totals = np.zeros((3, places.size), dtype=np.int64)
    before = np.zeros(3, dtype=np.int64)
    for a, b, moved in _steps(read, size):
        here = slice(*np.searchsorted(places, (a, b), side='right'))
        for k, flags in enumerate((np.isfinite(moved), moved == 0.0,
                                   (moved > 0.0) & (moved <= few))):
            reached = np.cumsum(flags)
            totals[k, here] = before[k] + reached[places[here] - a - 1]
            before[k] += reached[-1]
    needed = np.zeros(len(first))
    for low, high in beside:
        steps, same, dither = (totals[:, np.searchsorted(places, high)]
                               - totals[:, np.searchsorted(places, low)])
        # the longest run there may be a held value itself, and is not
        # counted as what the dither does
        begin = np.searchsorted(every[:, 0], low)
        end = np.searchsorted(every[:, 1], high, side='right')
        longest = np.array([lengths[a:b].max() if b > a else 0
                            for a, b in zip(begin, end)])
        steps, same = steps - longest, same - longest
        # two standard errors up, since a short look sees few changes
        count = np.maximum(steps, 1)
        share = same / count
        share = np.minimum(share + 2.0 * np.sqrt(share * (1.0 - share) / count),
                           1.0 - 0.5 / count)
        dithers = (dither > 0) & (2 * dither >= steps - same) & (same > 0)
        with np.errstate(divide='ignore'):
            chance = np.log(size / FLAT_CHANCE) / -np.log(
                np.where(dithers, share, 0.5))
        needed = np.maximum(needed, np.where(dithers, chance, 0.0))
    return needed


def filled_samples(values: ArrayLike,
                   gaps: Iterable[Sequence[int]]) -> np.ndarray:
    """True over each known gap and over the fill that spills out of it,
    (channels, samples).

    `gaps` are (first, stop) sample runs known to hold no data, from a
    log or a packet counter, in a record somebody has filled. Where the
    fill is one value right across the gap (zeros, or the last value
    held), the equal samples that carry on past either end are fill as
    well, however few: a log that places a gap to the nearest packet
    misses some. When the value held is the last one measured, that
    first sample is data and stays.
    """
    values = np.atleast_2d(np.asarray(values))
    flags = np.zeros(values.shape, dtype=bool)
    count = values.shape[1]
    for first, stop in gaps:
        first, stop = int(first), int(stop)
        if not 0 <= first < stop <= count:
            raise ValueError(f'samples {first} to {stop} are not a run of a '
                             f'record of {count}')
        for row, held in zip(values, flags):
            held[first:stop] = True
            fill = row[first]
            if not np.all(row[first:stop] == fill):
                continue
            end = stop
            while end < count and row[end] == fill:
                end += 1
            begin = first
            while begin > 0 and row[begin - 1] == fill:
                begin -= 1
            if fill != 0 and begin < first:
                begin += 1
            held[begin:end] = True
    return flags


# ---- where the stored samples belong in time ----------------------------


@dataclass(frozen=True, eq=False)
class TimeGrid:
    """Where each stored sample of a record sits on an evenly spaced
    grid that runs through its gaps.

    `positions` is the grid sample of each stored one, ascending;
    `samples` is the grid's length; `sample_rate` and `start` are its
    clock.
    """

    positions: np.ndarray
    samples: int
    sample_rate: float
    start: float = 0.0

    @property
    def gaps(self) -> list[Segment]:
        """The runs of grid samples nothing was stored for."""
        ends = np.flatnonzero(np.diff(self.positions) > 1)
        return [Segment(int(self.positions[k]) + 1, int(self.positions[k + 1]))
                for k in ends]

    @property
    def lost(self) -> int:
        """How many samples are lost altogether."""
        return self.samples - len(self.positions)

    @property
    def times(self) -> np.ndarray:
        """The grid's times, in seconds."""
        return self.start + self.elapsed

    @property
    def elapsed(self) -> np.ndarray:
        """The grid's times from its first sample, in seconds."""
        return np.arange(self.samples) / self.sample_rate

    def mask(self, channels: int = 1) -> TimeMask:
        """The mask of the gaps, the same on every channel."""
        return TimeMask.empty(
            self.samples, self.sample_rate, channels,
            self.start).mark_runs(self.gaps, 'gap')

    def place(self, values: ArrayLike) -> np.ndarray:
        """The stored samples at their places, (channels, grid samples),
        with NaN where nothing was stored."""
        values = np.atleast_2d(np.asarray(values, dtype=float))
        if values.shape[1] != len(self.positions):
            raise ValueError(f'{values.shape[1]} samples for a grid laid out '
                             f'from {len(self.positions)}')
        out = np.full((values.shape[0], self.samples), np.nan)
        out[:, self.positions] = values
        return out


def _grid(steps: np.ndarray, rate: float, start: float) -> TimeGrid:
    """A grid from the whole number of intervals between samples."""
    total = int(np.sum(steps)) + 1
    stored = len(steps) + 1
    if total > GRID_SAMPLES and total > GRID_RATIO * stored:
        raise ValueError(
            f'{stored} samples are spread over {total} sample intervals: '
            'split the record at its long gaps, or correct the time that '
            'puts them so far apart')
    positions = np.concatenate(([0], np.cumsum(steps, dtype=np.int64)))
    return TimeGrid(positions, total, float(rate), float(start))


def grid_from_times(times: ArrayLike, *, sample_interval: float | None = None,
                    jump: float = JUMP) -> TimeGrid:
    """The grid of a record with a time column.

    A step over `jump` sample intervals is a gap, of the nearest whole
    number of samples; any other step is one interval, so jitter in the
    column does not add up to a sample over a long record. The interval
    is the median step unless `sample_interval` states it, in seconds.

    Refused, with the sample named: a time that is not a number, and
    times that repeat or run backward, since there is more than one way
    to read those. Refused as well is a column where more than
    `MOST_JUMPS` of the steps are long: its times were rounded, or its
    interval is another.
    """
    times = np.asarray(times, dtype=float).ravel()
    if times.size < 2:
        raise ValueError('a time column needs at least two samples')
    bad = np.flatnonzero(~np.isfinite(times))
    if bad.size:
        raise ValueError(f'the time of sample {int(bad[0]) + 1} is not a '
                         'number')
    if not float(jump) > 1.0:
        raise ValueError('a jump is more than one sample interval')
    steps = np.diff(times)
    wrong = np.flatnonzero(steps <= 0.0)
    if wrong.size:
        k = int(wrong[0])
        raise ValueError(
            f'time does not run forward at sample {k + 2}: {times[k + 1]:.9g} '
            f's after {times[k]:.9g} s')
    interval = (float(np.median(steps)) if sample_interval is None
                else float(sample_interval))
    if not (np.isfinite(interval) and interval > 0.0):
        raise ValueError('the sample interval has to be above zero')
    long_steps = steps > float(jump) * interval
    if np.mean(long_steps) > MOST_JUMPS:
        raise ValueError(
            f'{100.0 * np.mean(long_steps):.3g} % of the time steps are over '
            f'{jump:g} intervals of {interval:.6g} s: the times are rounded '
            'or the interval is another, so state the sample interval')
    if sample_interval is None and not np.all(long_steps):
        # the mean of the ordinary steps: a rounded column's median is
        # only as good as its rounding
        interval = float(np.mean(steps[~long_steps]))
    whole = np.ones(steps.size, dtype=np.int64)
    whole[long_steps] = np.maximum(
        np.rint(steps[long_steps] / interval).astype(np.int64), 2)
    return _grid(whole, 1.0 / interval, times[0])


def grid_from_counter(counter: ArrayLike, sample_rate: float, *,
                      samples_per_count: int = 1, modulo: int | None = None,
                      start: float = 0.0) -> TimeGrid:
    """The grid of a record with a sample counter or a packet counter.

    `counter` is one number per packet of `samples_per_count` samples
    (one per sample by default), going up by one. `modulo` is what it
    rolls over at: 256 for a one-byte sequence number, 16384 for a
    fourteen-bit one. A loss of an exact multiple of `modulo` packets
    leaves no trace in the counter, so check the time as well. A counter
    that repeats, or that runs backward with no `modulo`, is refused.
    """
    counter = np.asarray(counter)
    if counter.ndim != 1 or counter.size < 1:
        raise ValueError('a counter is one number per packet')
    whole = np.rint(np.asarray(counter, dtype=float))
    if not np.all(np.isfinite(whole)) or np.any(whole != counter):
        raise ValueError('a counter holds whole numbers')
    per = int(samples_per_count)
    if per < 1:
        raise ValueError('a packet holds at least one sample')
    steps = np.diff(whole.astype(np.int64))
    if modulo is not None:
        if int(modulo) < 2:
            raise ValueError('a counter rolls over at two or more')
        steps = steps % int(modulo)
    wrong = np.flatnonzero(steps <= 0)
    if wrong.size:
        k = int(wrong[0]) + 1
        raise ValueError(f'the counter does not go up at packet {k + 1}: '
                         f'{counter[k]} after {counter[k - 1]}')
    every = np.ones(counter.size * per - 1, dtype=np.int64)
    # the step into each packet's first sample skips the packets lost
    every[per - 1::per] = (steps - 1) * per + 1
    return _grid(every, sample_rate, start)


def grid_from_losses(samples: int, losses: Iterable[Sequence[int]],
                     sample_rate: float, *, start: float = 0.0) -> TimeGrid:
    """The grid of a record whose recorder listed what it lost.

    `samples` is how many were stored, one after another, and each of
    `losses` is (at, lost): `lost` samples are missing just before
    stored sample `at`, which is how a run's folder lists its gaps.
    """
    samples = int(samples)
    if samples < 1:
        raise ValueError('a record needs a sample')
    steps = np.ones(samples - 1, dtype=np.int64)
    for at, lost in losses:
        if not 0 < int(at) < samples:
            raise ValueError(f'a loss at sample {at} is not between two '
                             f'samples of a record of {samples}')
        if int(lost) < 0:
            raise ValueError('a loss is a number of samples, zero or more')
        steps[int(at) - 1] += int(lost)
    return _grid(steps, sample_rate, start)


def _placed(grid: TimeGrid, history: TimeHistory) -> Any:
    """A record's samples at their places on a grid, a long one's put there
    as they are read."""
    held = history.stored
    if not isinstance(held, StoredRows) and held.nbytes < SHARED_FROM_BYTES:
        return grid.place(np.real(held))
    rows = rows_of(history)
    return StoredRows([PlacedRow(rows.stored(k), grid.positions, grid.samples)
                       for k in range(history.num_records)])


def on_time_grid(history: TimeHistory, *,
                 losses: Iterable[Sequence[int]] | None = None,
                 sample_interval: float | None = None,
                 jump: float = JUMP) -> tuple[TimeHistory, TimeMask]:
    """A time history laid out on its true time, and the mask of its gaps.

    A history that is evenly spaced already, with no `losses` listed,
    comes back as it is. Otherwise every stored sample goes to its place
    and the lost ones are NaN, masked as a gap on every channel. The
    history's marks (its averaging, its shocks) and its source are
    carried.

    A record on a clock too coarse for its sample rate (`coarse_clock`;
    seconds since 1970, say) comes back with its times counted from its own
    first sample, and the mask's `start` keeps the clock time that was.
    Everything read from the mask is on the record's own clock still.

    Parameters
    ----------
    history : TimeHistory
        The record as it was stored.
    losses : sequence of (int, int), optional
        What the recorder listed, as `grid_from_losses` takes it; the
        record's times then say nothing about the gaps and are read only
        for the rate and the start.
    sample_interval, jump : float
        As `grid_from_times` takes them.

    Returns
    -------
    (TimeHistory, TimeMask)
        The mask has one row per record of the history.
    """
    from .data import TimeHistory
    from .filters import carrying_marks

    channels = history.num_records
    count = len(history.abscissa)
    if losses is not None:
        try:
            rate = history.sample_rate
        except ValueError:
            even = grid_from_times(history.abscissa, jump=jump,
                                   sample_interval=sample_interval)
            if even.lost or not coarse_clock(history.abscissa[-1],
                                             even.sample_rate):
                raise
            rate = even.sample_rate
        grid = grid_from_losses(count, losses, rate,
                                start=float(history.abscissa[0]))
    else:
        try:
            rate = history.sample_rate
        except ValueError:
            grid = grid_from_times(history.abscissa, jump=jump,
                                   sample_interval=sample_interval)
        else:
            return history, TimeMask.empty(count, rate, channels,
                                           float(history.abscissa[0]))
    end = max(abs(grid.start), abs(grid.start + grid.elapsed[-1]))
    placed = carrying_marks(history, TimeHistory(
        grid.elapsed if coarse_clock(end, grid.sample_rate) else grid.times,
        _placed(grid, history),
        **history.record_fields()))
    placed.source = history.source
    return placed, grid.mask(channels)
