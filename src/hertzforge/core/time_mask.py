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

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NamedTuple

import numpy as np
from numpy.typing import ArrayLike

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


def _reason(reason: str) -> str:
    if reason not in _BIT:
        raise ValueError(f'unknown reason {reason!r}; a sample is masked for '
                         + ', '.join(REASONS))
    return reason


@dataclass(frozen=True, eq=False)
class TimeMask:
    """Which samples of a record are not data, and why.

    `codes` holds one byte per sample, (channels, samples), with a bit
    for each of `REASONS`: 0 is a valid sample, and a sample masked for
    two reasons keeps both. A mask of one channel stands for every
    channel of a record. `sample_rate` is in samples per second and
    `start` is the first sample's time in seconds.

    A mask is not changed in place: `mark`, `clear` and `union` return a
    new one.
    """

    codes: np.ndarray
    sample_rate: float
    start: float = 0.0

    def __post_init__(self) -> None:
        codes = np.atleast_2d(np.asarray(self.codes, dtype=np.uint8))
        if codes.ndim != 2:
            raise ValueError('a mask is one row of samples per channel')
        if not (np.isfinite(self.sample_rate) and self.sample_rate > 0.0):
            raise ValueError('the sample rate has to be above zero')
        object.__setattr__(self, 'codes', codes)
        object.__setattr__(self, 'sample_rate', float(self.sample_rate))
        object.__setattr__(self, 'start', float(self.start))

    @classmethod
    def empty(cls, samples: int, sample_rate: float, channels: int = 1,
              start: float = 0.0) -> TimeMask:
        """A mask with every sample valid."""
        return cls(np.zeros((int(channels), int(samples)), dtype=np.uint8),
                   sample_rate, start)

    @property
    def channels(self) -> int:
        """How many channels the mask keeps apart."""
        return self.codes.shape[0]

    @property
    def samples(self) -> int:
        """How many samples long it is, the masked ones included."""
        return self.codes.shape[1]

    @property
    def valid(self) -> np.ndarray:
        """True where a sample is data, (channels, samples)."""
        return self.codes == 0

    # ---- making one mask from another ------------------------------------

    def _rows(self, channel: int | None) -> Any:
        if channel is None:
            return slice(None)
        if not 0 <= int(channel) < self.channels:
            raise ValueError(f'the mask has {self.channels} channel'
                             f'{"s" * (self.channels != 1)}; there is no '
                             f'channel {channel}')
        return slice(int(channel), int(channel) + 1)

    def _with(self, codes: np.ndarray) -> TimeMask:
        return TimeMask(codes, self.sample_rate, self.start)

    def mark(self, flags: ArrayLike, reason: str,
             channel: int | None = None) -> TimeMask:
        """This mask with the samples `flags` is True at masked for
        `reason`: one row for the channel named (every channel when
        None), or one row per channel."""
        bit = _BIT[_reason(reason)]
        codes = self.codes.copy()
        rows = codes[self._rows(channel)]
        flags = np.atleast_2d(np.asarray(flags, dtype=bool))
        if flags.shape[1] != self.samples or flags.shape[0] not in (
                1, rows.shape[0]):
            raise ValueError(f'flags of shape {flags.shape} do not fit '
                             f'{rows.shape[0]} channels of {self.samples} '
                             'samples')
        rows |= np.where(flags, bit, np.uint8(0))
        return self._with(codes)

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
        codes = self.codes.copy()
        rows = codes[self._rows(channel)]
        rows[np.broadcast_to(np.asarray(flags, dtype=bool),
                             rows.shape)] &= ~bits
        return self._with(codes)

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
        return self._with(self.codes | other.codes)

    def take(self, channels: Sequence[int]) -> TimeMask:
        """The mask of the channels named, in that order."""
        if not len(channels):
            raise ValueError('no channel asked for')
        for channel in channels:
            self._rows(channel)
        return self._with(self.codes[[int(c) for c in channels]])

    def common(self, channels: Sequence[int] | None = None) -> TimeMask:
        """One channel's mask, masked wherever any channel is (any of
        `channels` when given): what a cross spectrum's frames are cut
        from."""
        rows = self if channels is None else self.take(channels)
        return self._with(np.bitwise_or.reduce(rows.codes, axis=0)[None, :])

    # ---- reading it ------------------------------------------------------

    def _row_valid(self, channel: int | None) -> np.ndarray:
        """One channel's valid samples; those every channel holds when
        None."""
        return ~np.any(self.codes[self._rows(channel)] != 0, axis=0)

    def runs(self, channel: int | None = None,
             reason: str | None = None) -> list[MaskedRun]:
        """Every masked run, channel by channel, reason by reason. A
        stretch masked for two reasons is listed under each."""
        wanted = REASONS if reason is None else (_reason(reason),)
        channels = (range(self.channels) if channel is None
                    else range(self.channels)[self._rows(channel)])
        found = []
        for row in channels:
            for name in wanted:
                for first, stop in runs_of(self.codes[row] & _BIT[name]):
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
        for channel, first, stop, reason in held['runs']:
            mask._rows(channel)
            if not 0 <= first < stop <= mask.samples:
                raise ValueError(f'samples {first} to {stop} are not a run '
                                 f'of a record of {mask.samples}')
            mask.codes[channel, first:stop] |= _BIT[_reason(reason)]
        return mask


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
    flags = np.zeros(values.shape, dtype=bool)
    for row, held in zip(values, flags):
        # a run of equal steps from `first` to `stop` holds one sample more
        every = np.asarray(runs_of(row[1:] == row[:-1]),
                           dtype=np.int64).reshape(-1, 2)
        found = every[every[:, 1] - every[:, 0] + 1 >= least]
        if not len(found):
            continue
        for (a, b), needed in zip(found, _chance_run(row, found, every)):
            if b - a + 1 >= needed:
                held[a:b + 1] = True
    return flags


def _chance_run(row: np.ndarray, found: np.ndarray, every: np.ndarray
                ) -> np.ndarray:
    """How long each run of equal samples in `found` has to be, given what
    the samples beside it do: 0 where they move by more than a few counts.
    Runs are (first, stop) of equal steps, and `every` holds all of them."""
    first, stop = found.T
    lengths = every[:, 1] - every[:, 0]
    with np.errstate(invalid='ignore'):
        size = np.abs(np.diff(row))
    size = np.where(np.isfinite(size), size, np.inf)
    moved = size[(size > 0.0) & np.isfinite(size)]
    if not moved.size:
        return np.zeros(len(first))
    few = DITHER_COUNTS * float(moved.min()) * (1.0 + 1e-6)

    def total(flags: np.ndarray) -> np.ndarray:
        return np.concatenate(([0], np.cumsum(flags)))

    known, equal, small = (total(np.isfinite(size)), total(size == 0.0),
                           total((size > 0.0) & (size <= few)))
    reach = np.maximum(FLAT_REACH, FLAT_REACH_RUNS * (stop - first))
    needed = np.zeros(len(first))
    for low, high in ((np.maximum(first - reach, 0), first),
                      (stop, np.minimum(stop + reach, size.size))):
        steps, same, dither = (t[high] - t[low] for t in (known, equal, small))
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
            chance = np.log(row.size / FLAT_CHANCE) / -np.log(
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
        grid.place(np.real(history.ordinate)),
        **history.record_fields()))
    placed.source = history.source
    return placed, grid.mask(channels)
