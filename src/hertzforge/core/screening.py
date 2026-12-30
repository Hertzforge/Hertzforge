"""Field data screened before a specification is made from it.

A specification is no better than the records under it, and what is
wrong with a record rarely shows in its spectrum. This module looks, and
says what it found in plain data: a `SpecifyFinding`
(`core.specify_findings`) names the record, the channel, the place in
time or frequency, a measured size, what it would do to the result, and
what can be done about it.

    averaging = Averaging(4096, overlap=0.5)
    result = screen(records, averaging=averaging)
    for finding in result.findings:
        print(finding.describe())
    plan = suggest(result.findings)      # an action each, and a person's list
    record, mask = result.records[0], result.masks[0]
    asd = masked_psds(record, mask,
                      averaging.filled(mask.samples, mask.sample_rate))
    asd.spectrum                         # an ordinary Psd
    asd.quality[0].share_used            # and what it is worth

**What a check does.** It finds and it masks; it changes no sample. Lost,
missing, flat and clipped samples are masked, and an average then leaves
out every frame they touch. A spike, a high kurtosis or an unsteady
level is reported and left alone, because each can be real: a person
settles it. The checks here are for random and periodic data. With
`signal='transient'` the ones that assume a steady level are not run, and
with `signal='waveform'`, a record that is played again sample for sample,
those of an average it is never read by: whether its level holds steady and
how many frames it gives. The result lists what was not run.

**What an average is made of.** `masked_psds` and `masked_cpsds` cut the
frames the mask leaves whole and hand them to `TimeHistory.compute_psds`
and `compute_cpsds`, so window, scaling and the sense of a cross term are
those functions' own, and a record with nothing masked gives their
result. A matrix is averaged over one frame set for all its channels.
Leaving frames out is unbiased when the loss has nothing to do with the
level. A telemetry link that drops out in the loudest moments, or a
channel that clips in them, loses its loudest frames, and the average
reads low.

**What a repair does.** It returns the new samples and a `Repair` that
says exactly what changed. None is applied by the screen.

The steady-level check counts reverse arrangements: with y(1) to y(q) the
mean squares of q pieces of the record in time order, A is the number of
pairs i < j with y(i) > y(j). When order carries no information every
permutation is as likely as another, and piece j has a number of larger
ones before it that is uniform on 0 to j-1 and independent of the other
pieces' numbers. The mean of A is then the sum of (j-1)/2, q(q-1)/4, and
its variance the sum of (j^2-1)/12, q(2q+5)(q-1)/72. A is close to normal
from q = 10 up, and the test is two-sided. It is made at the levels
reference 1 states: 10 % under 20 pieces, 5 % from 20 to 40 and 2 %
above, where more pieces find changes too small to matter
(`reverse_arrangements_limits`).

Those levels are of one test. A derivation makes one on every channel of
every record, and at 5 % each, 36 of them find something in steady data five
times in six. Where the count of them is told, each is made at
1 - (1 - 0.05)^(1/m) for m of them (Sidak's allowance, `steady_together`), so
that steady data raises the finding anywhere in 5 % of derivations. It is
exact for channels that have nothing to do with each other, and channels that
share a motion raise it less often; no level is over the reference's own.

**Two counts of averages.** Frames that overlap share samples, so they
are not independent. `frames` counts them, each one, and is what the
least of 32 is read against: that rule counts the blocks averaged, and
counts overlapped ones (reference 3). `equivalent_frames` is how many
independent frames have the same variance
(`averaging.statistical_dof`): n frames over

    1 + 2 * sum over j of (1 - j/n) * c(j)^2

with c(j) the correlation of the window with itself j hops on. For a
Hann window at half overlap it is about 0.95 n, for one at 7/8 overlap
about 0.26 n. Every statement of scatter, and the coherence threshold of
a reference matrix, is of this count. Reference 1 gives a simpler rule,
(1 - P) n at an overlap P: 0.5 n for that Hann window. It is the safer
of the two and is not used: a coherence threshold set by it is passed
by chance far less often than it states.

Defaults that say so are this project's own: no published value was found
for them, and each is an argument.

References
----------
The limits and the reverse arrangements test follow the first. The count
of independent frames, the random error of a cross spectrum's phase and the
weighting a delay is read with are worked out here. A default taken from one names it where it is defined.

1. Himelblau, H., Wise, J. H., Piersol, A. G., & Grundvig, M. R. (1994).
   *Handbook for Dynamic Data Acquisition and Analysis*, IES-RP 012.1.
   Clipping (4.3.1), spikes beyond four standard deviations (4.3.3), the
   10 dB noise floor (4.5.2), trends (4.6.3), dropouts (4.6.4) and the
   reverse arrangements test (4.8).
2. Bendat, J. S., & Piersol, A. G. (2010). *Random Data: Analysis and
   Measurement Procedures*, 4th ed. Wiley. The reverse arrangements test.
3. Department of Defense (2019). *MIL-STD-810H, Environmental
   Engineering Considerations and Laboratory Tests*. Method 514.8,
   Annex F: at least 32 blocks in an average, half overlap where there
   are fewer, and a kurtosis read block by block.
"""

from __future__ import annotations

import contextvars
import math
import warnings
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Any, NamedTuple

import numpy as np
from numpy.typing import ArrayLike

from ..units import SI
from .averaging import Averaging, line_correlation, statistical_dof
from .channel_health import ChannelHealth
from .decibels import db_ratio
from .kurtosis import frame_kurtosis
from .octave import bands as octave_bands
from .progress import Cancelled, Ticker
from .ranges import (
    BAND_DIFFERS_DB,
    PHASE_LIMIT_DEG,
    SKEW_SCATTER_DEG,
    digits,
    hertz,
    lasting,
)
from .resample import alias_free_span
from .specify_findings import MOST_LISTED, SpecifyFinding, first_few, plain
from .stored_rows import BLOCK, pieces, rows_of, samples, with_row
from .time_mask import (
    FLAT_SAMPLES,
    JUMP,
    REASONS,
    TimeMask,
    coarse_clock,
    flat_in,
    on_time_grid,
    runs_of,
)
from .time_statistics import RAIL_MARGIN
from .wording import Needs, agreeing
from .wording import counted as count_of

if TYPE_CHECKING:                                    # pragma: no cover
    from .data import Psd, TimeHistory

# ---- defaults -----------------------------------------------------------

#: a peak at or above this share of the range is suspected of clipping
#: (reference 1)
SUSPECT_SHARE = 0.95

#: random data clipped closer to its mean than this many of its standard
#: deviations is rejected (reference 1)
CLIP_SIGMAS = 1.5

#: how thin the layer at a record's extreme is, as a share of the
#: extreme, how many samples it takes there, and how many times the
#: fullest layer below it they must be, to be called clipped. This
#: project's own.
PILE_WIDTH = 1e-3
PILE_SAMPLES = 4
PILE_RATIO = 5.0

#: a sample beyond this many standard deviations is reviewed as a spike
#: (reference 1)
SPIKE_SIGMAS = 4.0

#: the chance that Gaussian records with nothing wrong are reviewed for a
#: spike anywhere among the channels screened together. Four standard
#: deviations alone flags six samples of every hundred thousand. This
#: project's own.
SPIKE_CHANCE = 0.01

#: a mean, or a slow trend, is reported from this share of the standard
#: deviation of the rest of the record. This project's own.
OFFSET_SHARE = 0.1

#: the highest order of polynomial taken out as a trend (reference 1)
TREND_ORDER = 3

#: a frame's kurtosis is reviewed above this. This project's own.
KURTOSIS_LIMIT = 5.0

#: the shortest frame a kurtosis is read from, in samples: under it a
#: Gaussian frame is over the limit too often. This project's own.
KURTOSIS_SAMPLES = 256

#: a channel this far in dB from the median level of the record's
#: channels of its quantity is reviewed. This project's own.
LEVEL_OUTLIER_DB = 30.0

#: an autospectrum counts from this many dB above the noise floor
#: (reference 1)
FLOOR_MARGIN_DB = 10.0

#: fewer frames than this is reported (reference 3)
LEAST_FRAMES = 32

#: frames left out this many dB louder than the ones kept are noted, since
#: the average then reads low; and reading this many dB low for them is a
#: finding. This project's own.
LOUDER_DB = 1.0

#: the least coherence, or the least correlation of a shared event, a
#: delay is read from. This project's own.
SKEW_MATCH = 0.5

#: a line is read for a delay where each channel has this many times the
#: power there that the window lets through from its other lines. This
#: project's own.
LEAK_RATIO = 10.0

#: a drift is read from the phase between stretches of the record: from this
#: many up, and at most so many. This project's own.
DRIFT_STRETCHES = (6, 512)

#: a skew is read from so many bands of frequency, which have to agree. This
#: project's own.
SKEW_BANDS = 12

#: what the two channels share repeats itself where it is this much alike far along the
#: record, with what noise takes from it allowed for; or at some lag, and at twice that lag
#: this share of as alike again, as a tone whose pitch wanders is. Another delay then fits
#: as well as the one read. A random signal is not alike far along, and one in a narrow
#: band is alike a cycle later and less so after two. This project's own.
REPEATS_FAR = 0.6
REPEATS_ALIKE = (0.97, 0.95)

#: a shared event repeats itself where another delay leaves at most this share of its
#: power unmatched, or this many times what the best delay leaves. This project's own.
EVENT_LEFT = (0.01, 4.0)

#: why a skew is not determined, by `Skew.skew_unknown`
SKEW_UNKNOWN = {
    'repeats': 'the signal the two share repeats itself, as a steady tone or a block played again '
               'does, so a delay longer or shorter by a whole period fits it as well',
    'not_one_delay': 'the phase between the two follows no one delay, as between two gauges of a '
                     'structure that bends',
    'too_uncertain': 'different bands of frequency, or different parts of the record, give delays '
                     f'that differ by over {PHASE_LIMIT_DEG:g} degrees of phase at the highest '
                     'frequency they were read from',
}

#: why a drift is not determined, by `Skew.drift_unknown`
DRIFT_UNKNOWN = {
    'too_short': 'the record holds too few whole frames to compare one part of it with another',
    'not_steady': 'what the two channels share does not hold steady from one part of the record '
                  'to the next',
    'no_better': 'correcting the pair by the drift read brought the two no closer together than '
                 'the skew alone',
    'event': 'one shared event gives the skew at that instant and says nothing of drift',
}

#: the longest gap `fill_gap` draws a line across, in samples. This
#: project's own.
FILL_SAMPLES = 4

#: more than this share of a channel filled is a finding, however short
#: each gap is. This project's own.
FILLED_SHARE = 0.01

#: what a record can be
SIGNALS = ('random', 'periodic', 'transient', 'waveform')

#: the ones averaged into a spectrum over the whole record, which takes a level that holds and
#: enough frames; a waveform is played as it was, and a transient has no such level
LEVEL_HOLDS = ('random', 'periodic')

#: the bit a clipped sample is masked with
CLIPPED = np.uint8(1 << REASONS.index('clipped'))

# ---- findings -----------------------------------------------------------


class Checked(NamedTuple):
    """What a check returns: its findings, and the mask of the samples it
    says are not data (None for a check that masks nothing)."""

    findings: list[SpecifyFinding]
    mask: TimeMask | None = None


#: called as each block of a record is read, so that a screen of a long one
#: says how far it is and stops when it is told to
_ON_BLOCK: contextvars.ContextVar[Callable[[], None] | None] = contextvars.ContextVar(
    'on_block', default=None)


#: where the kurtosis and the steady-level checks put what they read of each channel, within its
#: limit or not; None where nobody asked
_READINGS: contextvars.ContextVar[list[dict[str, Any]] | None] = contextvars.ContextVar(
    'readings', default=None)


def _was_read(channel: int, **read: Any) -> None:
    held = _READINGS.get()
    if held is not None:
        held.append({'channel': channel, **read})


def _pulse() -> None:
    told = _ON_BLOCK.get()
    if told is not None:
        told()


def _told(over: Iterable[Any]) -> Iterator[Any]:
    """What is gone through, said as each is begun."""
    for each in over:
        _pulse()
        yield each


#: samples of all channels together that are averaged at once: 64 MB of
#: doubles. This project's own.
TOGETHER = 2 ** 23


class _Held(NamedTuple):
    """The samples of a channel, in blocks, and what their first pass gave.
    A channel of one block is read as numpy reads the whole of it."""

    blocks: Callable[[], Iterable[np.ndarray]]
    size: int
    low: float
    high: float
    mean: float

    @classmethod
    def of(cls, blocks: Callable[[], Iterable[np.ndarray]]) -> _Held:
        size, low, high, total = 0, math.inf, -math.inf, 0.0
        for some in blocks():
            if some.size:
                size += some.size
                low, high = min(low, float(some.min())), max(high, float(some.max()))
                total += float(some.sum())
        return cls(blocks, size, low, high, total / size if size else math.nan)

    @property
    def spread(self) -> float:
        """The largest less the smallest."""
        return self.high - self.low

    def std(self) -> float:
        """The standard deviation."""
        total = 0.0
        for some in self.blocks():
            total += float(((some - self.mean) ** 2).sum())
        return math.sqrt(total / self.size)

    def median(self) -> float:
        """The median, exact: only the samples near the middle are sorted,
        and a few of them say where that is."""
        if self.size <= BLOCK:
            return float(np.median(np.concatenate(list(self.blocks()))))
        middle = [(self.size - 1) // 2, self.size // 2]
        few = np.concatenate([some[::NEAR] for some in self.blocks()])
        low, high = np.quantile(few, (0.49, 0.51))
        under, near, count = 0, [], 0
        for some in self.blocks():
            under += int(np.count_nonzero(some < low))
            inside = some[(some >= low) & (some <= high)]
            count += inside.size
            if count > BLOCK:
                break
            near.append(inside)
        else:
            ranks = [rank - under for rank in middle]
            if 0 <= ranks[0] and ranks[1] < count:
                return float(np.mean(np.partition(np.concatenate(near), ranks)[ranks]))
        # many equal samples, or a few that did not speak for the rest
        return float(np.mean([self._ranked(rank) for rank in middle]))

    def _ranked(self, rank: int) -> float:
        """The sample of one rank: all are counted into cells, those of the
        cell that holds it into finer ones, until few enough are left to sort."""
        low, high = self.low, self.high
        while True:
            edges = np.linspace(low, high, CELLS + 1)
            counts = np.zeros(CELLS + 2, dtype=np.int64)
            for some in self.blocks():
                # cell k holds edges[k - 1] < x <= edges[k]; the first, what
                # is at the lowest edge or under it
                counts += np.bincount(np.searchsorted(edges, some, side='left'),
                                      minlength=CELLS + 2)
            reached = np.cumsum(counts)
            k = int(np.searchsorted(reached, rank, side='right'))
            if k == 0:
                return low
            low, high = float(edges[k - 1]), float(edges[k])
            if counts[k] <= BLOCK or np.nextafter(low, high) >= high:
                break
        inside = np.sort(np.concatenate([
            some[(some > low) & (some <= high)][:BLOCK + 1] for some in self.blocks()]))
        return float(inside[min(rank - int(reached[k - 1]), inside.size - 1)])


#: one in so many samples of a long channel says where its median lies.
#: This project's own.
NEAR = 64

#: the cells the samples of a long channel are counted into to find its
#: median. This project's own.
CELLS = 4096


@dataclass(frozen=True, eq=False)
class _Read:
    """A record as a check reads it: evenly spaced, with its mask."""

    history: Any
    mask: TimeMask
    index: int = 0
    name: str = ''

    @classmethod
    def of(cls, history: TimeHistory, mask: TimeMask | None,
           record: int, name: str) -> _Read:
        return cls(history, finite_mask(history, mask), int(record), str(name))

    @property
    def rate(self) -> float:
        return self.mask.sample_rate

    def values(self, channel: int, first: int = 0,
               stop: int | None = None) -> np.ndarray:
        return samples(self.history, channel, first, stop)

    def blocks(self, channel: int, ok: np.ndarray | None = None
               ) -> Iterator[tuple[int, int, np.ndarray, np.ndarray]]:
        """(first, stop, the samples, which are data) of each block of a
        channel. `ok` says which are data in place of the mask."""
        _pulse()
        for first, stop in pieces(self.mask.samples):
            yield (first, stop, self.values(channel, first, stop),
                   self.mask.valid_of(channel, first, stop) if ok is None
                   else ok[first:stop])

    def held(self, channel: int, ok: np.ndarray | None = None) -> _Held:
        """What the valid samples of a channel are, read a block at a time."""
        return _Held.of(lambda: (row[there] for _first, _stop, row, there
                                 in self.blocks(channel, ok)))

    def finding(self, kind: str, channel: int | None = None, *,
                runs: Sequence[Sequence[int]] = (), **given: Any) -> SpecifyFinding:
        """A finding here, with the kind's own actions unless `given`."""
        details = dict(given.pop('details', {}))
        if len(runs) > MOST_LISTED:
            details['times_found'] = len(runs)
        return SpecifyFinding.of(
            kind, record=self.index, record_name=self.name,
            channel=channel,
            channel_name=('' if channel is None
                          else self.history.record_label(channel)),
            times=tuple((self.mask.time_of(a), self.mask.time_of(b))
                        for a, b in list(runs)[:MOST_LISTED]),
            details=details, **given)

    def on_all(self, same: Sequence[SpecifyFinding]) -> SpecifyFinding:
        """One finding of the channels that have the same fact, naming them all."""
        first = same[0]
        return first if len(same) == 1 else replace(
            first, channel=None, channel_name=', '.join(each.channel_name for each in same),
            details={**first.details, 'alike': [each.channel for each in same]})

    def not_checked(self, check: str, channel: int | None,
                    why: str, **facts: Any) -> SpecifyFinding:
        """The finding that a check judged nothing, so that silence is
        never read as a pass. `facts` are the numbers `why` says."""
        return self.finding('not_checked', channel, actions=('keep', 'reject_channel'),
                            effect=f'The {check} check was not made: {why}.',
                            details={'check': check}, facts={'check': check, **facts})


def finite_mask(history: TimeHistory, mask: TimeMask | None) -> TimeMask:
    """`mask` with a row per record of the history, or a new one with
    every sample that is not a number masked."""
    rate = history.sample_rate
    start = float(history.abscissa[0])
    if mask is not None and start == 0.0 and coarse_clock(
            abs(mask.start) + len(history.abscissa) / rate, rate):
        # `on_time_grid` counts such a record's times from its own start,
        # and the mask keeps the clock
        start = mask.start
    empty = TimeMask.empty(len(history.abscissa), rate, history.num_records,
                           start)
    full = empty if mask is None else empty.union(mask)
    # whatever the mask says, NaN is not data: one would make a whole
    # spectrum NaN
    rows = rows_of(history)
    for channel in range(history.num_records):
        _pulse()
        unmarked = None
        for first, stop in pieces(full.samples):
            gone = ~np.isfinite(rows.stored(channel, first, stop))
            if gone.any() and (gone := gone & full.valid_of(channel, first, stop)).any():
                if unmarked is None:
                    unmarked = np.zeros(full.samples, dtype=bool)
                unmarked[first:stop] = gone
        if unmarked is not None:
            full = full.mark(unmarked, 'missing', channel)
    return full


# ---- checks: what is not data -------------------------------------------


def _fillable(runs: Sequence[Any], samples: int) -> dict[str, Any]:
    """The actions of a finding on lost samples: none where every run is longer than a straight
    line may fill or has data on one side alone, since that repair could only be refused."""
    return {} if any(r.length <= FILL_SAMPLES and r.first > 0 and r.stop < samples
                     for r in runs) else {'actions': ()}


def check_gaps(history: TimeHistory, mask: TimeMask | None = None, *,
               record: int = 0, name: str = '') -> Checked:
    """The gaps in a record already laid on its true time
    (`time_mask.on_time_grid`), whose mask holds them."""
    read = _Read.of(history, mask, record, name)
    gaps = runs_of(read.mask.common().codes_of(0) & 1)
    if not gaps:
        return Checked([], None)
    lost = sum(g.length for g in gaps)
    return Checked([read.finding(
        'gap', runs=gaps, measured=100.0 * lost / read.mask.samples,
        unit='%', measure='of the record lost',
        effect='A spectrum taken as if time ran on would hold a step at '
               'each gap, and every later sample at the wrong time.',
        details={'gaps': len(gaps), 'samples_lost': lost,
                 'longest_seconds': max(g.length for g in gaps) / read.rate},
        **_fillable(gaps, read.mask.samples))],
        read.mask)


def _health(read: _Read, channel: int) -> ChannelHealth:
    """What `core.channel_health.channel_health` says of a channel."""
    missing, first_missing, low, high = 0, None, math.inf, -math.inf
    for first, _stop, row, _ok in read.blocks(channel):
        good = np.isfinite(row)
        lost = row.size - int(np.count_nonzero(good))
        if lost:
            if first_missing is None:
                first_missing = first + int(np.argmin(good))
            missing, row = missing + lost, row[good]
        if row.size:
            low, high = min(low, float(row.min())), max(high, float(row.max()))
    size = read.mask.samples
    return ChannelHealth(channel, size, missing, first_missing,
                         low if size - missing > 1 and low == high else None)


def check_missing(history: TimeHistory, mask: TimeMask | None = None, *,
                  flat: int = FLAT_SAMPLES, record: int = 0,
                  name: str = '') -> Checked:
    """Missing values, flat runs, and channels that hold nothing or never
    move (`core.channel_health`).

    A flat run is `flat` equal samples (`time_mask.FLAT_SAMPLES`, this
    project's own default), and more in a stretch that dithers over a few
    counts of the record's resolution (`time_mask.flat_samples`). Samples the mask holds already are not
    reported again, so a clipped flat top is reported as clipping when
    that check ran first.
    """
    read = _Read.of(history, mask, record, name)
    size = read.mask.samples
    out = TimeMask.empty(size, read.rate, history.num_records, read.mask.start)
    found, lost = [], {}
    for i in range(history.num_records):
        said = _health(read, i)
        if said.empty or said.dead:
            kind = 'empty' if said.empty else 'dead'
            found.append(read.finding(
                kind, i, measured=said.constant,
                measure=(f'{SI.label_text(str(history.ordinate_dim[i])) or ""} at every '
                         'sample').strip() if said.dead else '',
                effect='The channel says nothing about the motion, and in a '
                       'matrix it would cost every frame or make the matrix '
                       'singular.'))
            out = out.mark(np.ones(size, dtype=bool),
                           'missing' if said.empty else 'flat', i)
            continue
        new = (np.ones(size, dtype=bool) if mask is None else mask.valid_of(i))
        if said.missing:
            gone = np.zeros(size, dtype=bool)
            for first, stop, row, _ok in read.blocks(i):
                gone[first:stop] = ~np.isfinite(row) & new[first:stop]
            if gone.any():
                runs = runs_of(gone)
                lost.setdefault(tuple(runs), []).append(read.finding(
                    'missing', i, runs=runs,
                    measured=float(np.count_nonzero(gone)),
                    unit='samples', measure='missing',
                    effect='One missing value makes every line of its frame '
                           'missing.', details={'runs': len(runs)}, **_fillable(runs, size)))
                out = out.mark(gone, 'missing', i)
        still = flat_in(lambda first, stop, i=i: read.values(i, first, stop), size, flat) & new
        if still.any():
            runs = runs_of(still)
            longest = max(r.length for r in runs)
            found.append(read.finding(
                'flat', i, runs=runs, measured=float(longest),
                unit='samples', measure='equal in the longest run',
                limit=float(flat),
                effect='A held value is not motion: it lowers the level, and '
                       'its ends add content across the band.',
                details={'runs': len(runs),
                         'samples': int(np.count_nonzero(still)),
                         'value': float(read.values(i, runs[0].first, runs[0].first + 1)[0])}))
            out = out.mark(still, 'flat', i)
    return Checked([*map(read.on_all, lost.values()), *found], out)


def _count_of(sides: Callable[[], Iterable[np.ndarray]], top: float,
              thin: float) -> float:
    """The smallest step between the values of one side of a record that is
    over rounding, which is one count of its converter; 0 with none. A step of
    `thin` or less is as good as the smallest to whoever takes the larger of
    the two, and nearly every record shows one among its smallest values, which
    spares a long record a sort of all it holds. One that shows none holds few
    different values, and only those are kept from one block to the next."""
    least = math.inf
    for most in (0.01 * top, math.inf):
        seen = np.zeros(0)
        for side in sides():
            held = np.unique(side[side <= most])
            seen = held if not seen.size else np.unique(np.concatenate((seen, held)))
            steps = np.diff(seen)
            steps = steps[steps > 1e-9 * top]
            least = float(steps.min()) if steps.size else math.inf
            if least <= thin:
                return least
    return least if math.isfinite(least) else 0.0


def _piled(held: _Held, width: float, least: int,
           ratio: float) -> list[tuple[float, float, int]]:
    """The sides of a record where samples pile up at the extreme, as
    (sign, edge, count): the samples at or past `edge` on that side.

    The layer at the extreme is `width` of it thick, or one count of a
    coarse converter. A smooth distribution thins toward its extreme, and
    even a sine, which does not, holds only one and a half times as many
    samples in its outermost half layer as in the next whole one. A clipped one holds a spike there.
    The comparison is with the fullest layer in the outer fifth, then the
    outer half, then the whole side, whichever first holds a sample: a
    tone sampled a whole number of times a cycle has nothing between its
    top value and the next, which is as full.
    """
    center = held.median()
    found = []
    for sign in (1.0, -1.0):
        def sides(sign: float = sign) -> Iterator[np.ndarray]:
            for some in held.blocks():
                side = sign * (some - center)
                yield side[side >= 0.0]

        top = max((float(side.max()) for side in sides() if side.size), default=0.0)
        if not top > 0.0:
            continue
        layer = max(width * top, _count_of(sides, top, width * top))
        # half a count short of the next one down, so rounding cannot
        # move a level into its neighbor's layer
        edge = top - 0.5 * layer
        count = 0
        # how many each layer holds, of the outer fifth, the outer half and all
        full = np.zeros((3, int(edge / layer) + 2), dtype=np.int64)
        for side in sides():
            below = side[side < edge]
            count += side.size - below.size
            layers = np.floor((edge - below) / layer).astype(np.int64)
            for k, reach in enumerate((0.2, 0.5, 1.0)):
                full[k] += np.bincount(layers[below >= (1.0 - reach) * top],
                                       minlength=full.shape[1])
        if count < least:
            continue
        fullest = next((int(each.max()) for each in full if each.any()), 0)
        if fullest and count > ratio * fullest:
            found.append((sign, center + sign * edge, count))
    return found


def check_clipping(history: TimeHistory, mask: TimeMask | None = None, *,
                   full_scale: ArrayLike | None = None,
                   signal: str = 'random', suspect: float = SUSPECT_SHARE,
                   clip_sigmas: float = CLIP_SIGMAS,
                   pile_width: float = PILE_WIDTH,
                   pile_samples: int = PILE_SAMPLES,
                   pile_ratio: float = PILE_RATIO,
                   record: int = 0, name: str = '') -> Checked:
    """Clipping, against each channel's range where it is known and from
    the shape of the record otherwise.

    With a range (`full_scale` in SI, one for all channels or one each,
    NaN for none; `core.overload.table_full_scales` reads them from a
    channel table), `core.overload.channel_overload` counts the samples
    on it. Those are clipped, and masked, unless others lie beyond it: the
    range stated is then in doubt, every sample at it or beyond is counted
    in the finding, and the ones at it are clipped only if they pile up
    there. A peak from `suspect` of the
    range up that does not reach it is reported and not masked: leaving
    out the loudest frames of a record that did not clip would read low.

    Whatever the range says, a record is also read for a pile of samples at
    its own extreme, and at the extreme of what lies inside the range, which
    finds an input that saturated below it. `pile_width`,
    `pile_samples` and `pile_ratio` set that reading and are this
    project's own. Clipping that a later filter has rounded off leaves no
    pile, and neither reading sees it. Nor does this one see a clipped tone
    sampled a whole number of times a cycle: every one of its values
    repeats, as a tone's do in a few counts. State the range for that.

    Random data clipped within `clip_sigmas` standard deviations of the
    mean, and periodic or transient data clipped at all, default to
    rejecting the channel. Nothing here restores a clipped peak.
    """
    _signal(signal)
    read = _Read.of(history, mask, record, name)
    count = history.num_records
    scales = np.full(count, np.nan)
    if full_scale is not None:
        scales[:] = np.asarray([np.nan if v is None else v for v in
                                np.atleast_1d(np.asarray(full_scale,
                                                         dtype=object))],
                               dtype=float)
    out = TimeMask.empty(read.mask.samples, read.rate, count, read.mask.start)
    found = []
    for i in range(count):
        ok = read.mask.valid_of(i)
        held = read.held(i)
        if held.size < 2 or held.spread == 0.0:
            continue
        clipped = np.zeros(ok.size, dtype=bool)
        scale = float(scales[i])
        details: dict[str, Any] = {}
        # the samples a pile is looked for among: one at the range, or past
        # it, would hide a pile below as the extreme it is not
        within = [ok]
        if np.isfinite(scale):
            if not scale > 0.0:
                raise ValueError('the range is how far either way the channel '
                                 'reads, and has to be above zero')
            # what `core.overload.channel_overload` counts
            peak = max(-held.low, held.high)
            details = {'full_scale': scale, 'peak_share': peak / scale}

            def reaching(level: float, above: bool = False, i: int = i) -> np.ndarray:
                out = np.zeros(read.mask.samples, dtype=bool)
                for first, stop, row, there in read.blocks(i):
                    size = np.abs(row)
                    out[first:stop] = there & (size > level if above else size >= level)
                return out

            at = reaching((1.0 - RAIL_MARGIN) * scale)
            if peak > (1.0 + RAIL_MARGIN) * scale:
                past = reaching((1.0 + RAIL_MARGIN) * scale, above=True)
                within.append(ok & ~past)
                found.append(read.finding(
                    'beyond_range', i, runs=runs_of(at),
                    measured=100.0 * peak / scale,
                    unit='%', measure='of the range at the largest peak',
                    limit=100.0,
                    effect='The range or the sensitivity stated is not the '
                           'one the record was taken with, so its scale is '
                           'in doubt.',
                    details={'samples': int(np.count_nonzero(at)),
                             'samples_past_it': int(np.count_nonzero(past))}))
            elif at.any():
                clipped = at.copy()
            elif peak >= suspect * scale:
                near = reaching(suspect * scale)
                found.append(read.finding(
                    'near_range', i, runs=runs_of(near),
                    measured=100.0 * peak / scale,
                    unit='%', measure='of the range at the largest peak',
                    limit=100.0 * suspect,
                    effect='If the input clipped, the peaks read low and the '
                           'high frequencies read high.',
                    details={'samples': int(np.count_nonzero(near))}))
            within.append(ok & ~at)
        for some in within:
            if not some.any():
                continue
            for sign, edge, _count in _piled(
                    held if some is ok else read.held(i, some), pile_width,
                    pile_samples, pile_ratio):
                for first, stop, row, there in read.blocks(i, some):
                    clipped[first:stop] |= there & (sign * row >= sign * edge)
        if not clipped.any():
            continue
        level = min(float(np.min(np.abs(row[there] - held.mean)))
                    for _first, _stop, row, there in read.blocks(i, clipped)
                    if there.any()) / held.std()
        deep = signal != 'random' or level < clip_sigmas
        samples = int(np.count_nonzero(clipped))
        found.append(read.finding(
            'clipped', i, runs=runs_of(clipped), measured=level,
            unit='standard deviations', measure='from the mean, where it clips',
            limit=clip_sigmas if signal == 'random' else None,
            default_action='reject_channel' if deep else 'mask',
            effect='The peaks are cut off and their energy is spread over '
                   'the band. The frames left out are the loudest, so the '
                   'average of the rest reads low.',
            details={**details, 'samples': samples,
                     'share': samples / held.size}))
        out = out.mark(clipped, 'clipped', i)
    return Checked(found, out)


def _signal(signal: str) -> str:
    if signal not in SIGNALS:
        raise ValueError(f'unknown signal {signal!r}; a record is '
                         + ', '.join(SIGNALS))
    return signal


def local_scale(values: ArrayLike, valid: ArrayLike,
                block: int) -> tuple[np.ndarray, np.ndarray]:
    """(center, scale) at every sample: the median of its block of
    `block` samples, and 1.4826 times the median distance from it, which
    is the standard deviation of Gaussian data and barely moves for a
    spike.

    The scale is the largest of the block's own and its two neighbors',
    so a step in level is not read as spikes on its loud side. A block
    where more than half the samples are equal has no median distance and
    takes its standard deviation; one with no valid sample takes its
    neighbors'.
    """
    x = np.where(np.asarray(valid, dtype=bool), values, np.nan)
    block, center, scale = _scales(lambda first, stop: x[first:stop], x.size, block)
    index = np.minimum(np.arange(x.size) // block, center.size - 1)
    return center[index], scale[index]


def _scales(read: Callable[[int, int], np.ndarray], size: int, block: int
            ) -> tuple[int, np.ndarray, np.ndarray]:
    """(samples to a block, center, scale) of `local_scale`, a value to each
    block of the `size` samples `read` gives a piece of, NaN where they are
    not data."""
    block = min(max(int(block), 2), max(size, 2))
    count = max(size // block, 1)
    center, scale = np.full(count, np.nan), np.full(count, np.nan)
    for k in range(count):
        held = read(k * block, (k + 1) * block if k < count - 1 else size)
        held = held[np.isfinite(held)]
        if held.size:
            center[k] = np.median(held)
            scale[k] = 1.4826 * np.median(np.abs(held - center[k]))
            if scale[k] == 0.0:
                scale[k] = held.std()
    padded = np.concatenate(([np.nan], scale, [np.nan]))
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', RuntimeWarning)   # all-NaN blocks
        widest = np.nanmax([padded[:-2], padded[1:-1], padded[2:]], axis=0)
    return block, center, widest


def check_spikes(history: TimeHistory, mask: TimeMask | None = None, *,
                 block: int | None = None, sigmas: float = SPIKE_SIGMAS,
                 chance: float | None = SPIKE_CHANCE, tests: int | None = None,
                 record: int = 0, name: str = '') -> Checked:
    """Samples far outside the record around them, for review.

    Each sample is held against the robust scale of its neighborhood
    (`local_scale`, over `block` samples; one second by default). The
    limit is `sigmas`, raised to the level that `tests` Gaussian channels
    of its length, screened together with this one's among them, pass
    anywhere with a probability of `chance`: a million samples hold about
    63 beyond four standard deviations with nothing wrong, and a chance
    given to each channel would flag one in twelve clean records of 18
    channels. `tests` is the channels of `history` by default.
    `chance=None` holds every record to `sigmas` as it stands. `details`
    gives the count beyond `sigmas` either way, beside the count a
    Gaussian record would hold.

    The mask returned marks the spikes; `screen` does not apply it. A
    spike may be real, and only a person can say.
    """
    from scipy.stats import norm

    read = _Read.of(history, mask, record, name)
    block = round(read.rate) if block is None else int(block)
    if not float(sigmas) > 0.0:
        raise ValueError('the spike limit is above zero')
    if chance is not None and not 0.0 < float(chance) < 1.0:
        raise ValueError('a chance is between 0 and 1')
    tests = history.num_records if tests is None else int(tests)
    if tests < 1:
        raise ValueError('at least one channel is tested')
    out = TimeMask.empty(read.mask.samples, read.rate, history.num_records,
                         read.mask.start)
    found = []
    for i in range(history.num_records):
        _pulse()
        n = int(np.count_nonzero(read.mask.valid_of(i)))
        if n < 2:
            continue
        length, center, scale = _scales(
            lambda first, stop, i=i: samples(history, i, first, stop, read.mask),
            read.mask.samples, block)
        limit = float(sigmas)
        if chance is not None:
            limit = max(limit, float(norm.isf(float(chance) / (2.0 * n * tests))))
        spikes, largest, beyond = None, 0.0, 0
        for first, stop, row, ok in read.blocks(i):
            index = np.minimum(np.arange(first, stop) // length, center.size - 1)
            of = scale[index]
            with np.errstate(divide='ignore', invalid='ignore'):
                far = np.where(ok & (of > 0.0), np.abs(row - center[index]) / of, 0.0)
            largest = max(largest, float(far.max()))
            beyond += int(np.count_nonzero(far > sigmas))
            over = far > limit
            if over.any():
                if spikes is None:
                    spikes = np.zeros(read.mask.samples, dtype=bool)
                spikes[first:stop] = over
        if spikes is None:
            continue
        runs = runs_of(spikes)
        found.append(read.finding(
            'spike', i, runs=runs, measured=largest,
            unit='local standard deviations', measure='at the largest',
            limit=limit,
            effect='A false spike adds a floor across the whole band and '
                   'raises the kurtosis and the damage; a real one is part '
                   'of the environment.',
            details={'spikes': len(runs),
                     'longest_samples': max(r.length for r in runs),
                     'beyond_sigmas': beyond,
                     'expected_beyond_sigmas':
                         float(2.0 * norm.sf(float(sigmas)) * n)}))
        out = out.mark(spikes, 'spike', i)
    return Checked(found, out)


# ---- checks: what is wrong with the data that are there -----------------


def _along(first: int, stop: int, size: int) -> np.ndarray:
    """Where samples lie in a record that runs from -1 to 1."""
    if (first, stop) == (0, size):
        return np.linspace(-1.0, 1.0, size)
    return -1.0 + np.arange(first, stop) * (2.0 / (size - 1))


def _trend_of(blocks: Callable[[], Iterable[tuple[int, int, np.ndarray, np.ndarray]]],
              size: int, order: int) -> Callable[[int, int], np.ndarray]:
    """The least-squares polynomial of `order` through the valid samples of
    a channel's blocks, as what gives it at the samples of a piece."""
    from numpy.polynomial import legendre

    # Legendre polynomials on -1 to 1 are nearly orthogonal over a
    # record, so the fit is as good at a million samples as at a hundred,
    # and the normal equations of a long one lose nothing
    if size <= BLOCK:
        (_first, _stop, row, ok), = blocks()
        fit = legendre.legfit(_along(0, size, size)[ok], row[ok], int(order))
    else:
        left, right = np.zeros((order + 1, order + 1)), np.zeros(order + 1)
        for first, stop, row, ok in blocks():
            terms = legendre.legvander(_along(first, stop, size)[ok], int(order))
            left += terms.T @ terms
            right += terms.T @ row[ok]
        fit = np.linalg.lstsq(left, right, rcond=None)[0]
    return lambda first, stop: legendre.legval(_along(first, stop, size), fit)


def _trend(values: np.ndarray, valid: np.ndarray, order: int) -> np.ndarray:
    """That polynomial at every sample of a channel held in memory."""
    curve = _trend_of(lambda: ((a, b, values[a:b], valid[a:b])
                               for a, b in pieces(values.size)), values.size, order)
    return np.concatenate([curve(a, b) for a, b in pieces(values.size)])


def check_offset(history: TimeHistory, mask: TimeMask | None = None, *,
                 share: float = OFFSET_SHARE, order: int = TREND_ORDER,
                 lowest_frequency: float | None = None,
                 signal: str = 'random', record: int = 0,
                 name: str = '') -> Checked:
    """An offset, and a slow trend.

    Either is reported from `share` of the standard deviation of what is
    left once a polynomial of `order` is taken out (this project's own
    default). A trend defaults to the polynomial, which touches the
    lowest lines least, and to a high-pass when `lowest_frequency`, the
    lowest of interest in Hz, is above ten over the record's length.

    On transient data both are left as they are, for a person: a shifted
    zero there is a sign the record is not valid, and taking it out would
    hide that.
    """
    _signal(signal)
    _order(order)
    read = _Read.of(history, mask, record, name)
    found = []
    corner = 10.0 * read.rate / read.mask.samples
    wide = lowest_frequency is not None and lowest_frequency > corner
    transient = signal == 'transient'
    for i in range(history.num_records):
        held = read.held(i)
        if held.size < 10 * (order + 1):
            continue
        mean = held.mean
        curve = _trend_of(lambda i=i: read.blocks(i), read.mask.samples, order)
        std = _Held.of(lambda i=i, curve=curve: (
            row[ok] - curve(a, b)[ok] for a, b, row, ok in read.blocks(i))).std()
        if not std > 0.0:
            continue
        given: dict[str, Any] = (
            {'default_action': 'review', 'person_only': True}
            if transient else {})
        if abs(mean) > share * std:
            found.append(read.finding(
                'offset', i, measured=abs(mean) / std,
                unit='standard deviations', measure='of offset', limit=share,
                effect='An offset fills the lowest lines, and integrates to '
                       'a velocity and displacement that never happened.',
                details={'mean': mean}, **given))
        trend = _Held.of(lambda i=i, curve=curve: (
            curve(a, b)[read.mask.valid_of(i, a, b)] for a, b in pieces(read.mask.samples)))
        drift = trend.std()
        if drift > share * std:
            if not transient:
                given = {'default_action': 'high_pass' if wide else 'detrend'}
            whole = _Held.of(lambda curve=curve: (
                curve(a, b) for a, b in pieces(read.mask.samples)))
            found.append(read.finding(
                'trend', i, measured=drift / std,
                unit='standard deviations', measure='of slow trend',
                limit=share,
                bands=((0.0, corner),),
                effect='A trend fills the lowest lines and swamps a '
                       'displacement.',
                details={'order': order, 'peak_to_peak': whole.spread},
                **given))
    return Checked(found)


def check_kurtosis(history: TimeHistory, mask: TimeMask | None = None, *,
                   frame_length: int | None = None,
                   limit: float = KURTOSIS_LIMIT, record: int = 0,
                   name: str = '') -> Checked:
    """Frames with a kurtosis over `limit` (this project's own default),
    read by `core.kurtosis.frame_kurtosis` over disjoint frames of
    `frame_length` samples (one second by default, at least
    `KURTOSIS_SAMPLES`) that hold no masked sample.

    A lightly damped resonance holds few independent peaks in a second,
    and a frame of one passes the limit by chance now and then; a longer
    frame settles it."""
    read = _Read.of(history, mask, record, name)
    length = max(round(read.rate) if frame_length is None
                 else int(frame_length), KURTOSIS_SAMPLES)
    found = []
    for i in range(history.num_records):
        if not read.mask.valid_of(i).any():
            continue
        starts = read.mask.frame_starts(length, length, channel=i)
        if not starts.size:
            found.append(read.not_checked(
                'kurtosis', i, f'no frame of {count_of(length, "sample")} is whole', samples=length))
            continue
        together = max(BLOCK // length, 1)
        each = np.concatenate([
            frame_kurtosis(np.stack([read.values(i, a, a + length)
                                     for a in starts[k:k + together]]))
            for k in _told(range(0, starts.size, together))])
        high = np.flatnonzero(each > limit)
        if np.isfinite(each).any():                 # a channel that never moves has none
            _was_read(i, kurtosis=float(np.nanmax(each)), frames=int(each.size),
                      kurtosis_median=float(np.nanmedian(each)), kurtosis_limit=limit)
        if not high.size:
            continue
        found.append(read.finding(
            'kurtosis', i,
            runs=[(int(a), int(a) + length) for a in starts[high]],
            measured=float(np.nanmax(each)), measure='kurtosis, highest frame',
            limit=limit,
            effect='A Gaussian test at this level would have fewer high '
                   'peaks than the environment, and less damage.',
            details={'frames_over': int(high.size), 'frames': int(each.size),
                     'median': float(np.nanmedian(each))}))
    return Checked(found)


def check_levels(history: TimeHistory, mask: TimeMask | None = None, *,
                 apart_db: float = LEVEL_OUTLIER_DB, record: int = 0,
                 name: str = '') -> Checked:
    """Channels whose level is far from the others of their quantity.

    `core.channel_health` calls dead only a channel that never moves. One
    that failed usually still shows a few counts of noise, or a great
    deal of it, and that shows against its neighbors: `apart_db` from the
    median level of three channels or more (this project's own default).
    """
    read = _Read.of(history, mask, record, name)
    levels: dict[Any, list[tuple[int, float]]] = {}
    for i in range(history.num_records):
        held = read.held(i)
        if held.size < 2 or not (std := held.std()) > 0.0:
            continue
        _dof, quantity, hint = history.channel_key(i)
        levels.setdefault((quantity, hint), []).append(
            (i, 20.0 * math.log10(std)))
    found = []
    for rows in levels.values():
        if len(rows) < 3:
            continue
        median = float(np.median([level for _i, level in rows]))
        for i, level in rows:
            if abs(level - median) > apart_db:
                found.append(read.finding(
                    'level_outlier', i, measured=level - median,
                    unit='dB', measure='from the median of its quantity',
                    limit=apart_db,
                    effect='A failed sensor or a wrong sensitivity would put '
                           'a level in the specification that the structure '
                           'never saw.'))
    return Checked(sorted(found, key=lambda f: f.channel))


def reverse_arrangements(values: ArrayLike) -> float:
    """The pairs i < j with values[i] > values[j]; a tie counts a half,
    which keeps the mean where it belongs for coarse data."""
    y = np.asarray(values, dtype=float).ravel()
    signs = np.sign(y[:, None] - y[None, :])[np.triu_indices(y.size, 1)]
    return float(np.sum(signs + 1.0) / 2.0)


def reverse_arrangements_moments(count: int) -> tuple[float, float]:
    """(mean, variance) of the reverse arrangements of `count` values in
    random order: q(q-1)/4 and q(2q+5)(q-1)/72. The module docstring
    derives them."""
    q = int(count)
    return q * (q - 1) / 4.0, q * (2 * q + 5) * (q - 1) / 72.0


def reverse_arrangements_limits(count: int, significance: float | None = None
                                ) -> tuple[float, float]:
    """(low, high): the reverse arrangements of `count` values that a
    record holding steady stays between, but for the share `significance`
    of them, half on each side. By default the level is
    `steady_significance`'s, so 2 % above 40 values."""
    from scipy.stats import norm

    alpha = (steady_significance(count) if significance is None
             else float(significance))
    if not 0.0 < alpha < 1.0:
        raise ValueError('a significance is between 0 and 1')
    mean, variance = reverse_arrangements_moments(count)
    reach = float(norm.isf(alpha / 2.0)) * math.sqrt(variance)
    return mean - reach, mean + reach


def steady_significance(count: int) -> float:
    """The significance the steady-level test is made at: 10 % under 20
    pieces, 5 % from 20 to 40, 2 % above (reference 1)."""
    return 0.10 if count < 20 else 0.05 if count <= 40 else 0.02


#: how often steady data raises the steady-level finding anywhere among the channels tested
#: together. This project's own, at the level reference 1 states for 20 to 40 pieces of one
STEADY_TOGETHER = 0.05

#: how the note of a spectrum that reads low for what was left out of it begins
LOUDER_LEFT_OUT = 'the frames left out were louder than the ones averaged'


def steady_together(count: int, tests: int) -> float:
    """The significance each of `tests` steady-level tests, of `count` pieces, is made at so
    that steady data fails any of them `STEADY_TOGETHER` of the time (Sidak), and no more than
    `steady_significance`."""
    if tests < 1:
        raise ValueError('at least one channel is tested')
    return min(steady_significance(count), 1.0 - (1.0 - STEADY_TOGETHER) ** (1.0 / tests))


def check_steady(history: TimeHistory, mask: TimeMask | None = None, *,
                 piece: float | None = None,
                 significance: float | None = None, tests: int | None = None,
                 record: int = 0, name: str = '') -> Checked:
    """Whether the level holds steady, by the reverse arrangements of the
    mean squares of short pieces of the record in time order.

    `piece` is a piece's length in seconds. By default it is one second,
    shorter for a record under 20 seconds so that there are 20 pieces,
    and longer above 100 seconds so that there are 100. Each piece's own
    mean is taken out, so an offset that drifts is not read as a level.
    Pieces that hold a masked sample are left out; the test needs the
    order of the rest and not their spacing. Under ten pieces nothing is
    judged, and a finding says so.

    The test sees a steady rise or fall best and can miss a level that
    goes up and comes back. A record that is steady fails it as often as
    its `significance` says (`steady_significance` by default, and
    `steady_together` where `tests` says how many channels are tested with
    this one's, itself among them), so
    `details` gives the change of level in dB from the first third to the
    last, for the person who settles it.
    """
    read = _Read.of(history, mask, record, name)
    seconds = read.mask.samples / read.rate
    if piece is None:
        piece = max(min(1.0, seconds / 20.0), seconds / 100.0)
    length = int(piece * read.rate + 1e-6)
    found = []
    for i in range(history.num_records):
        if not read.mask.valid_of(i).any():
            continue
        starts = (read.mask.frame_starts(length, length, channel=i)
                  if length >= 2 else np.zeros(0, dtype=int))
        if starts.size < 10:
            found.append(read.not_checked(
                'steady level', i, f'{count_of(starts.size, "piece")} of {lasting(piece)} '
                f'{agreeing(starts.size, "are")} whole, and it needs ten', whole=starts.size,
                seconds=float(piece)))
            continue
        y = np.array([read.values(i, a, a + length).var() for a in _told(starts)])
        q = y.size
        alpha = (float(significance) if significance is not None else
                 steady_significance(q) if tests is None else steady_together(q, tests))
        mean, variance = reverse_arrangements_moments(q)
        z = (reverse_arrangements(y) - mean) / math.sqrt(variance)
        limit = (reverse_arrangements_limits(q, alpha)[1] - mean) / math.sqrt(variance)
        _was_read(i, steady=abs(z), steady_limit=limit, pieces=int(q))
        if abs(z) <= limit:
            continue
        third = max(q // 3, 1)
        with np.errstate(divide='ignore'):
            change = 10.0 * float(np.log10(y[-third:].mean())
                                  - np.log10(y[:third].mean()))
        found.append(read.finding(
            'unsteady', i, measured=abs(z),
            unit='standard deviations', measure='of reverse arrangements',
            limit=limit,
            runs=[(int(starts[0]), int(starts[-1]) + length)],
            effect='One average over a level that '
                   f'{"rises" if z < 0 else "falls"} is under the loudest '
                   'part and over the quietest. '
                   f'Read from {count_of(q, "piece")} at the {digits(100.0 * alpha)} % level'
                   + ('.' if tests is None or tests < 2 else
                      f': {count_of(tests, "channel record", verb="were")} tested, and steady '
                      f'data raises this in any of them {100.0 * STEADY_TOGETHER:g} % of the '
                      'time.'),
            facts={'rises': z < 0, 'pieces': q, 'significance': alpha,
                   **({} if tests is None else {'tests': tests})},
            details={'pieces': q, 'piece_seconds': length / read.rate,
                     'significance': alpha, 'change_db': change}))
    return Checked(found)


# ---- averages the gaps are left out of ----------------------------------


@dataclass(frozen=True)
class Repair:
    """What one repair changed, for the record of how a result was made.

    `kind` is the action (`ACTIONS`), `runs` the (first, stop) samples it
    replaced, empty when it changed the whole channel, `samples` how many
    changed, `largest_change` the most any one did, in the channel's own
    units (0 where a masked sample was filled, since nothing was there),
    and `settings` what it was done with. `cleared` and `marked` are what
    `with_repair` changed in the mask, {reason: (first, stop) runs}: marks
    taken off and marks put on. `channel` names the channel and `key` is
    what it is told from every other by (`TimeHistory.channel_key`: the DOF,
    the quantity and its hint), which a spectrum's quality goes by; a repair
    without one goes by its name, and one without either to every channel.
    """

    kind: str
    samples: int
    largest_change: float = 0.0
    runs: tuple[tuple[int, int], ...] = ()
    settings: dict[str, Any] = field(default_factory=dict)
    channel: str = ''
    cleared: dict[str, Any] = field(default_factory=dict)
    marked: dict[str, Any] = field(default_factory=dict)
    key: tuple[str | None, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        """The repair as JSON holds it."""
        return plain(asdict(self))

    @property
    def said(self) -> str:
        """What it changed, in words: a sample that had no value was filled, and no size is given
        for it."""
        if self.kind == 'interpolate' and not self.largest_change:
            return f'{count_of(self.samples, "missing sample")} filled'
        return (f'{count_of(self.samples, "sample")} changed, by '
                f'{digits(self.largest_change)} at most')


@dataclass(frozen=True)
class SpectrumQuality:
    """What a spectrum made from imperfect data is worth.

    Attributes
    ----------
    channels : tuple of str
        The channels it speaks for: one for an autospectrum, all of them
        for a matrix.
    share_used : float
        The share of the time analyzed that is inside a frame averaged.
    share_valid : float
        The share of it that is not masked.
    frames : int
        How many frames were averaged, nothing masked in any of them,
        overlapped ones counted each.
    frames_unmasked : int
        How many were available: those there would have been to average
        had nothing been masked.
    equivalent_frames : float
        How many independent frames those are worth:
        half the statistical degrees of freedom
        (`averaging.statistical_dof`). What a statement of scatter or of
        chance is made from.
    repairs : tuple of dict
        Each `Repair` made to these channels, as plain data.
    bands_not_valid : dict
        {channel: ((low, high), ...)} in Hz, as the noise floor marks
        them. A channel is named by its DOF, and by its quantity as well
        where the record holds two quantities at that DOF. One recorded in
        several captures has the bands of all of them.
    notes : tuple of str
        Anything else a reader needs.
    source : str or None
        The record's source, 'SIM' for a simulated one.
    frames_available : int
        How many whole frames the record holds, laid from its beginning,
        whatever part of it the averaging states.
    dropped_level_db : float or None
        The mean square of the frames the mask left out over that of the
        ones averaged, in dB, and the highest of its channels' for a matrix.
        It is read from the samples that hold a value: those not masked, and
        the clipped ones, which read low. None where nothing was left out,
        or nothing left out holds a value.
    """

    channels: tuple[str, ...]
    share_used: float
    share_valid: float
    frames: int
    frames_unmasked: int
    equivalent_frames: float
    repairs: tuple[dict[str, Any], ...] = ()
    bands_not_valid: dict[str, Any] = field(default_factory=dict)
    notes: tuple[str, ...] = ()
    source: str | None = None
    frames_available: int = 0
    dropped_level_db: float | None = None

    def as_dict(self) -> dict[str, Any]:
        """The quality as JSON holds it."""
        return plain(asdict(self))

    def describe(self) -> str:
        """The quality in a sentence, for a caption."""
        said = (f'{frames_said(self.frames, self.equivalent_frames)}, over '
                f'{100.0 * self.share_used:.3g} % of the record')
        if self.repairs:
            said += (f', {len(self.repairs)} repair'
                     f'{"s" * (len(self.repairs) != 1)}')
        if any(self.bands_not_valid.values()):
            said += ', with bands not valid'
        return said


def frames_said(frames: int, equivalent: float) -> str:
    """Both counts of an average in words: the frames, and how many
    independent ones they are worth."""
    return (f'{count_of(frames, "frame")}, worth {equivalent:.3g} '
            f'independent one{"s" * (f"{equivalent:.3g}" != "1")}')


def scatter_said(frames: int, equivalent: float) -> str:
    """What an average of few frames does to a spectrum, from the
    independent frames it is worth."""
    return (f'{frames_said(frames, equivalent)}: each line of the spectrum '
            f'scatters by about {100.0 / math.sqrt(equivalent):.0f} % of '
            'itself, and an envelope of it reads high.')


class MaskedSpectrum(NamedTuple):
    """A spectrum and what it is worth. `quality` holds one entry per
    channel for autospectra, in the spectrum's order, and one for a whole
    matrix."""

    spectrum: Psd
    quality: tuple[SpectrumQuality, ...]


def _spanning(averaging: Averaging, samples: int) -> Averaging:
    """The averaging laid over a whole record of `samples` samples."""
    return replace(averaging, start=0.0, frames=1).filled(samples, 1.0)


def _pieces(starts: np.ndarray, hop: int) -> list[int]:
    """How many frames follow on from each other in each stretch."""
    cuts = np.flatnonzero(np.diff(starts) != hop) + 1
    return [len(p) for p in np.split(starts, cuts)]


def _worth(stretches: Sequence[int], averaging: Averaging
           ) -> tuple[float, np.ndarray]:
    """(statistical degrees of freedom, line correlation) of frames in
    several stretches. Frames of two stretches share no sample, so each
    stretch adds its covariance to the average's and none is crossed."""
    shape, hop = averaging.shape(), averaging.hop
    each = {n: (statistical_dof(n, shape, hop).equivalent,
                line_correlation(shape, hop, n)) for n in set(stretches)}
    if len(each) == 1:
        (n, (dof, lines)), = each.items()
        return dof * len(stretches), lines
    # n frames of dof d have the variance of 2n/d times independent ones,
    # so the sum over a stretch has a covariance of n times that
    weights = [n * 2.0 * n / each[n][0] for n in stretches]
    dof = 2.0 * sum(stretches) ** 2 / sum(weights)
    lines = np.zeros(max(len(each[n][1]) for n in each))
    for n, weight in zip(stretches, weights):
        held = each[n][1]
        lines[:len(held)] += weight * held
    return dof, lines / lines[0]


#: the frames one channel is averaged over: the records they are cut from
#: and the first sample of each
_Cuts = list[tuple[int, np.ndarray]]


def _framed(history: TimeHistory, mask: TimeMask | None,
            averaging: Averaging | None, channels: Sequence[int] | None,
            together: bool) -> tuple[dict[Any, _Cuts], Averaging, list[dict[str, Any]]]:
    """(the whole frames of each channel, the averaging that reads one, and
    per channel what they were cut from)."""
    from .data import Psd

    if history.psd_type() is not Psd:
        raise ValueError('a target is what was asked for and has no gaps; '
                         'compute its spectrum with compute_psds')
    averaging = history.averaging if averaging is None else averaging
    if averaging is None:
        raise ValueError('state an averaging: the frame length, overlap and '
                         'window the spectrum is averaged with')
    rate, count = history.sample_rate, len(history.abscissa)
    if not averaging.fits(count, rate):
        raise ValueError(
            f'{count_of(averaging.frames, "frame")} of '
            f'{count_of(averaging.frame_length, "sample")} '
            f'from {averaging.start:g} s do not fit in {count_of(count, "sample")}')
    mask = finite_mask(history, mask)
    wanted = (list(range(history.num_records)) if channels is None
              else [int(c) for c in channels])
    mask = mask.take(wanted)
    n, hop = averaging.frame_length, averaging.hop
    first = averaging.start_sample(rate)
    stop = first + averaging.span
    # a channel recorded in several captures is several records, and a
    # cross term pairs the n-th capture of one with the n-th of another
    captures = [history.capture_indices()[i] for i in wanted]
    held: dict[Any, dict[str, Any]] = {}
    cuts: dict[Any, _Cuts] = {}
    cut: dict[Any, tuple[TimeMask, np.ndarray]] = {}
    for k, i in enumerate(wanted):
        _pulse()
        group = captures[k] if together else -1 - k
        if group not in cut:
            among = ([j for j, c in enumerate(captures) if c == group]
                     if together else [k])
            one = mask.common(among)
            cut[group] = one, one.frame_starts(n, hop, first=first, stop=stop)
        common, starts = cut[group]
        entry = held.setdefault(history.channel_key(i), {
            'label': history.response_dof[i], 'records': [], 'stretches': [],
            'frames': 0, 'whole': 0, 'used': 0, 'valid': 0, 'total': 0,
            'longest': 0, 'available': 0, 'more': False, 'stated': averaging.frames,
            'kept': [0.0, 0], 'dropped': [0.0, 0]})
        entry['records'].append(i)
        entry['stretches'] += _pieces(starts, hop) if starts.size else []
        entry['frames'] += int(starts.size)
        entry['whole'] += averaging.frames
        entry['used'] += int(np.sum(np.minimum(np.diff(starts), n))) + n if starts.size else 0
        entry['valid'] += int(np.count_nonzero(common.valid_of(0, first, stop)))
        entry['total'] += stop - first
        entry['longest'] = max([entry['longest'],
                                *(s.length for s in common.segments())])
        every = _spanning(averaging, count).frames
        entry['available'] += (every if every <= averaging.frames else
                               int(common.frame_starts(n, hop).size))
        entry['more'] |= every > averaging.frames
        if starts.size < averaging.frames:
            covered, laid = np.zeros((2, count), dtype=bool)
            for a in starts:
                covered[a:a + n] = True
            for a in first + hop * np.arange(averaging.frames):
                if not common.valid_of(0, a, a + n).all():
                    laid[a:a + n] = True
            _add_powers(entry, history, i, mask, k, covered, laid)
        if starts.size:
            cuts.setdefault(history.channel_key(i), []).append((i, starts))
    for entry in held.values():
        if not entry['frames']:
            raise Needs(
                (f'no frame of {count_of(n, "sample")} is whole in every channel at once'
                 if together and len(wanted) > 1 else
                 f'no frame of {count_of(n, "sample")} is whole in {entry["label"]}')
                + f': the longest valid stretch is {count_of(entry["longest"], "sample")}, '
                  f'{entry["longest"] / mask.sample_rate:.4g} s; a frame no longer than that fits in it'
                + (f'.{said}' if (said := short_gaps(mask, [
                    k for k, i in enumerate(wanted)
                    if together or history.channel_key(i) == history.channel_key(
                        entry['records'][0])], averaging, 0)[1].rstrip('.')) else ''), 'frame_s')
    each = replace(averaging, frames=1, start=0.0)
    return cuts, each, list(held.values())


def _add_powers(entry: dict[str, Any], history: TimeHistory, record: int, mask: TimeMask,
                row: int, covered: np.ndarray, laid: np.ndarray) -> None:
    """Add to `entry` the squares of a record about its mean, and their
    number, in the frames averaged and in those left out."""
    def there() -> Iterator[tuple[int, int, np.ndarray, np.ndarray]]:
        for first, stop in _told(pieces(mask.samples)):
            values = samples(history, record, first, stop)
            # a clipped sample is there, and reads low
            yield first, stop, values, (
                (mask.codes_of(row, first, stop) & ~CLIPPED) == 0) & np.isfinite(values)

    center = _Held.of(lambda: (values[good] for _a, _b, values, good in there())).mean
    for first, stop, values, good in there():
        kept = covered[first:stop]
        for what, where in (('kept', kept), ('dropped', laid[first:stop] & ~kept)):
            some = values[where & good] - center
            entry[what][0] += float(np.sum(some ** 2))
            entry[what][1] += int(some.size)


def _averaged(history: TimeHistory, cuts: Mapping[Any, _Cuts], each: Averaging,
              cross: bool = False,
              progress: Callable[[int, int], None] | None = None) -> Psd:
    """The spectra of the frames cut from each channel, or the matrix of
    them, averaged. `TimeHistory.compute_psds` and `compute_cpsds` read
    `TOGETHER` samples of frames at a time, and the averages of the parts
    are weighted by the frames in each, so a record of any length takes the
    memory of one part."""
    from .data import TimeHistory

    n = each.frame_length
    frames = {key: [(i, int(a)) for i, starts in cut for a in starts]
              for key, cut in cuts.items()}
    if cross:
        TimeHistory._equal_captures(frames, replace(each, frames=1), 'a CPSD')
    most = max(map(len, frames.values()))
    together = max(TOGETHER // (n * len(frames)), 1)
    out, total, counts = None, None, {key: len(each) for key, each in frames.items()}
    begins = range(0, most, together)
    for done, at in enumerate(_told(begins)):
        if progress is not None:
            progress(done, len(begins))
        part = {key: some for key, held in frames.items() if (some := held[at:at + together])}
        sources = [i for some in part.values() for i, _a in some]
        rows = np.empty((len(sources), n))
        for row, (i, a) in zip(rows, (cut for some in part.values() for cut in some),
                               strict=True):
            row[:] = samples(history, i, a, a + n)
        held_apart = TimeHistory(
            history.abscissa[:n], rows,
            response_dof=[history.response_dof[i] for i in sources],
            ordinate_dim=[history.ordinate_dim[i] for i in sources],
            ordinate_unit=[history.ordinate_unit[i] for i in sources],
            dimension_hint=[history.dimension_hint[i] for i in sources])
        one = held_apart.compute_cpsds(each) if cross else held_apart.compute_psds(each)
        if out is None:
            out = one
            if len(begins) == 1:
                break
            total = np.zeros_like(one.ordinate)
            places = {key: k for k, key in enumerate(frames)}
        if cross:
            total += one.ordinate * len(next(iter(part.values())))
        else:
            for k, (key, some) in enumerate(part.items()):
                total[places[key]] += one.ordinate[k] * len(some)
    if total is not None:
        out.ordinate = total / (next(iter(counts.values())) if cross else
                                np.array(list(counts.values()))[:, None])
    return out


def _channel_names(history: TimeHistory) -> list[str]:
    """What to call each record's channel: its label, with the quantity
    where the label alone would name two channels."""
    keys = [history.channel_key(i) for i in range(history.num_records)]
    labels = [history.record_label(i) for i in range(history.num_records)]

    def shared(names: list[str]) -> set[str]:
        held: dict[str, set[Any]] = {}
        for name, key in zip(names, keys):
            held.setdefault(name, set()).add(key)
        return {name for name, those in held.items() if len(those) > 1}

    for part in (1, 2):
        twice = shared(labels)
        labels = [f'{label} {key[part]}' if label in twice and key[part]
                  else label for label, key in zip(labels, keys)]
    return labels


def told_apart(history: TimeHistory, records: Sequence[int] | None = None,
               name: str = '') -> None:
    """Refuse records of one name, which an estimate would average as one
    channel: two sensors given one name by mistake have a mean that is the
    level of neither.

    A controller that saved each average as a record of its own says so by
    its averaging (`TimeHistory.split_into_frames`), and those are one
    channel. `records` are the ones to be read, all by default.
    """
    if history.split_into_frames:
        return
    held: dict[Any, list[int]] = {}
    for i in range(history.num_records) if records is None else records:
        held.setdefault(history.channel_key(int(i)), []).append(int(i))
    twice = [rows for rows in held.values() if len(rows) > 1]
    if not twice:
        return
    said = '; '.join(
        f'records {", ".join(str(i + 1) for i in rows)} are all named '
        f'{history.record_label(rows[0])}' for rows in twice)
    raise ValueError(
        f'{name or "the record"}: {said}. Channels of one name are not '
        'averaged into one. Give each a DOF of its own with Rename DOF, or '
        'pick one by its record number where the form takes them (Records)')


def _dropped_level(entry: Mapping[str, Any]) -> float | None:
    """The frames left out against the ones averaged, dB."""
    (kept, many), (dropped, few) = entry['kept'], entry['dropped']
    if not (many and few and kept > 0.0 and dropped > 0.0):
        return None
    return 10.0 * math.log10((dropped / few) / (kept / many))


def _joined(spans: Iterable[Sequence[float]]) -> tuple[tuple[float, float], ...]:
    """Spans in order, those that touch as one."""
    out: list[tuple[float, float]] = []
    for low, high in sorted((float(a), float(b)) for a, b in spans):
        if out and low <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], high))
        else:
            out.append((low, high))
    return tuple(out)


def _quality(entries: Sequence[Mapping[str, Any]], dof: float,
             history: TimeHistory, repairs: Sequence[Repair],
             bands: Mapping[int, Any] | None,
             notes: tuple[str, ...] = ()) -> SpectrumQuality:
    records = [i for entry in entries for i in entry['records']]
    called = _channel_names(history)
    keys = {history.channel_key(i) for i in records}
    names = {history.record_label(i) for i in records} | {
        called[i] for i in records} | {''}
    head = entries[0]
    marked: dict[str, Any] = {}
    for i in records:
        if bands and i in bands:
            marked[called[i]] = _joined((*marked.get(called[i], ()), *bands[i]))
    levels = {called[entry['records'][0]]: level for entry in entries
              if (level := _dropped_level(entry)) is not None}
    louder = {name: v for name, v in levels.items() if v > LOUDER_DB}
    if louder:
        said = ', '.join(f'{v:.2f} dB in {name}' for name, v in louder.items())
        said = (f'{LOUDER_LEFT_OUT}, by '
                f'{said}: the spectrum reads low')
        notes += (said,)
    if head['more'] and head['available'] > head['frames']:
        said = (f'{head["frames"]} of the {count_of(head["available"], "whole frame")} '
                f'the record holds {agreeing(head["frames"], "were")} averaged: the averaging '
                f'states '
                f'{head["stated"]}, and Averaging.filled lays it over the '
                'whole record')
        notes += (said,)
    return SpectrumQuality(
        channels=tuple(called[entry['records'][0]] for entry in entries),
        share_used=head['used'] / head['total'],
        share_valid=head['valid'] / head['total'], frames=head['frames'],
        frames_unmasked=head['whole'], equivalent_frames=dof / 2.0,
        repairs=tuple(r.as_dict() for r in repairs if (
            tuple(r.key) in keys if r.key else r.channel in names)),
        bands_not_valid=marked, notes=notes, source=history.source,
        frames_available=max(head['available'], head['frames']),
        dropped_level_db=max(levels.values(), default=None))


def check_losses(quality: Sequence[Mapping[str, Any]], mask: TimeMask,
                 channels: Sequence[int], name: str = '') -> SpecifyFinding | None:
    """Whether what was left out of spectra was the loud part: a finding
    where they read more than `LOUDER_DB` low for it, else None.

    `quality` holds what each spectrum is worth (`SpectrumQuality.as_dict`),
    and `mask` and `channels` what they were made with. An average has no
    bias where the losses have nothing to do with the level, and reads low
    where they follow it: by the share of the time that is in no frame
    averaged and how much louder the samples left there are. The lost
    samples themselves are not known, so it can be more. A few frames that
    chance made louder move the average by next to nothing, and are none.
    """
    low = []
    for each in quality:
        louder = each.get('dropped_level_db')
        if louder is not None:
            out = 1.0 - each['share_used']
            low.append((10.0 * math.log10(1.0 + out * (10.0 ** (louder / 10.0) - 1.0)),
                        louder, out, each['channels']))
    low = [each for each in low if each[0] > LOUDER_DB]
    if not low:
        return None
    names = list(dict.fromkeys(name for each in low for name in each[3]))
    most, louder, out, _of = max(low, key=lambda each: each[0])
    held = mask.take(channels)
    together = held.channels > 1 and len({
        held.common().share_valid(), *(held.share_valid(k) for k in range(held.channels))}) == 1
    return SpecifyFinding.of(
        'losses_follow_level', record_name=name, channel_name=first_few(names),
        measured=most, unit='dB', measure='low over the whole band, or more', limit=LOUDER_DB,
        facts={'channels': names, 'share_left_out': out, 'louder_db': louder,
               'every_channel_at_once': together},
        effect=(f'{digits(100.0 * out)} % of the time is in no frame averaged, and what is left '
                f'of it is {louder:.1f} dB louder than the rest, so the spectrum reads low. The '
                'samples lost can have been louder still. '
                + ('Every channel lost the same samples, so no other channel tells what was '
                   'lost. ' if together else '')
                + 'More records, or shorter frames, do not bring that back: leave the record '
                'out, or accept by name that it reads low. In simulation, records that lost 20 % of their samples where they were loud, '
                'on every channel at once, read about 3 dB low.'))


def masked_psds(history: TimeHistory, mask: TimeMask | None = None,
                averaging: Averaging | None = None, *,
                channels: Sequence[int] | None = None, common: bool = False,
                repairs: Sequence[Repair] = (),
                bands: Mapping[int, Sequence[tuple[float, float]]] | None = None,
                progress: Callable[[int, int], None] | None = None
                ) -> MaskedSpectrum:
    """Each channel's autospectrum, averaged over the frames a mask
    leaves whole.

    `TimeHistory.compute_psds` does the averaging, so a record with
    nothing masked gives its result. The frames lie inside the span the
    averaging states (`Averaging.filled` lays it over a whole record) and
    restart after each gap (`TimeMask.frame_starts`). The degrees of
    freedom on the result count the frames there are, with the overlap of
    those that do follow on.

    The quality says what a reader would miss: frames left out that were
    louder than the ones kept (over `LOUDER_DB`), and a record that holds
    more whole frames than the averaging states.

    Parameters
    ----------
    history : TimeHistory
        The record, evenly spaced (`time_mask.on_time_grid`).
    mask : TimeMask, optional
        What is not data. Samples that are not numbers are left out
        whether it names them or not.
    averaging : Averaging, optional
        The record's own by default.
    channels : sequence of int, optional
        Which records of the history; all by default.
    common : bool, default False
        Average every channel over the frames whole in all of them, as
        the matrix does, and not over its own.
    repairs : sequence of Repair, optional
        What was done to the samples before, carried on the quality of
        the channel each names.
    bands : mapping, optional
        {channel: bands not valid} as `noise_floor` gives them.
    progress : callable, optional
        Told ``(done, total)`` as each part of the frames is averaged
        (`core.progress`).

    Returns
    -------
    MaskedSpectrum
        The `Psd`, and one `SpectrumQuality` per channel.

    Raises
    ------
    ValueError
        If the samples are not evenly spaced, no averaging is stated, it
        does not fit the record, or no frame of a channel is whole.
    """
    cuts, each, entries = _framed(history, mask, averaging, channels, common)
    out = _averaged(history, cuts, each, progress=progress)
    used = history.averaging if averaging is None else averaging
    worth = [_worth(entry['stretches'], used) for entry in entries]
    out.statistical_dof = np.array([dof for dof, _lines in worth])
    # one curve serves the whole object: the average over every frame's
    out.line_correlation = _worth(
        [n for entry in entries for n in entry['stretches']], used)[1]
    out.source = history.source
    return MaskedSpectrum(out, tuple(
        _quality([entry], dof, history, repairs, bands)
        for entry, (dof, _lines) in zip(entries, worth)))


class Highest(NamedTuple):
    """What `highest_psd` reads of one record."""

    #: the highest estimate at each line, one-sided, SI
    values: np.ndarray
    #: the fewest degrees of freedom of a stretch
    dof: float
    #: the fewest whole frames in a stretch, and how many stretches were read
    frames: int
    stretches: int


def highest_psd(history: TimeHistory, mask: TimeMask, averaging: Averaging,
                size: int, starts: Sequence[int], channel: int, *,
                least: int = 1) -> Highest | None:
    """The highest, at each line, of one record's autospectra over
    stretches of `size` samples that begin at `starts`.

    Each stretch is averaged as `masked_psds` averages it, over the frames
    `averaging` lays from its start and the mask leaves whole. A stretch
    with fewer than `least` whole frames is passed over; None when every
    one is. The record and its mask are read once and each stretch only in
    its own samples, so the time taken grows with the record and not with
    its square.
    """
    good = np.empty(mask.samples, dtype=bool)
    for low, high in pieces(mask.samples):
        good[low:high] = mask.valid_of(channel, low, high) & np.isfinite(
            samples(history, channel, low, high))
    valid = runs_of(good)
    ends = np.array([run.stop for run in valid], dtype=int)
    n, hop = averaging.frame_length, averaging.hop
    each = replace(averaging, frames=1, start=0.0)
    worth: dict[tuple[int, ...], float] = {}
    top, dof, fewest, count = None, math.inf, 0, 0
    for first in starts:
        lying = []
        for run in valid[int(np.searchsorted(ends, first, side='right')):]:
            if run.first >= first + size:
                break
            a, b = max(run.first, first), min(run.stop, first + size)
            if b - a >= n:
                lying.append(np.arange(a, b - n + 1, hop))
        there = sum(each.size for each in lying)
        if there < least:
            continue
        begins = np.concatenate(lying)
        begins = begins[begins + n <= first + averaging.span]
        if not begins.size:
            continue
        cuts = {history.channel_key(channel): [(channel, begins)]}
        one = np.real(_averaged(history, cuts, each).ordinate[0])
        top = one if top is None else np.maximum(top, one)
        lengths = tuple(_pieces(begins, hop))
        if lengths not in worth:
            worth[lengths] = float(_worth(list(lengths), averaging)[0])
        dof = min(dof, worth[lengths])
        fewest = there if not count else min(fewest, there)
        count += 1
    return None if top is None else Highest(top, dof, fewest, count)


def masked_cpsds(history: TimeHistory, mask: TimeMask | None = None,
                 averaging: Averaging | None = None, *,
                 channels: Sequence[int] | None = None,
                 repairs: Sequence[Repair] = (),
                 bands: Mapping[int, Sequence[tuple[float, float]]] | None = None,
                 progress: Callable[[int, int], None] | None = None
                 ) -> MaskedSpectrum:
    """The full cross-spectral matrix over one frame set: the frames
    whole in every channel at once.

    `TimeHistory.compute_cpsds` does the averaging. Levels and cross
    terms average the same frames, so the matrix is a sum of outer
    products and stays positive semi-definite. It takes at least as many
    independent frames as channels to have full rank, and the quality
    notes a matrix with fewer. Arguments are as `masked_psds` takes them;
    `channels` leaves out the ones that would cost the frames.
    """
    cuts, each, entries = _framed(history, mask, averaging, channels, True)
    out = _averaged(history, cuts, each, True, progress)
    used = history.averaging if averaging is None else averaging
    dof, lines = _worth(entries[0]['stretches'], used)
    out.statistical_dof = np.full(out.num_records, dof)
    out.line_correlation = lines
    out.source = history.source
    notes = ()
    if entries[0]['frames'] < len(entries):
        said = (f'{count_of(entries[0]["frames"], "frame")} for '
                f'{count_of(len(entries), "channel")}: '
                'the matrix is not of full rank')
        notes = (said,)
    return MaskedSpectrum(out, (_quality(entries, dof, history, repairs,
                                         bands, notes),))


def check_averages(history: TimeHistory, mask: TimeMask | None = None,
                   averaging: Averaging | None = None, *,
                   least: int = LEAST_FRAMES,
                   channels: Sequence[int] | None = None, record: int = 0,
                   name: str = '') -> Checked:
    """Whether the frames whole in every channel at once are at least
    `least`.

    The default is half overlap when the frames have less and it would be
    enough, and shorter frames otherwise. `details` names the channel
    whose masked samples cost the most frames, and how many there would
    be without it.
    """
    read = _Read.of(history, mask, record, name)
    averaging = history.averaging if averaging is None else averaging
    if averaging is None:
        raise ValueError('state an averaging to count the frames of')
    rows = (list(range(history.num_records)) if channels is None
            else [int(c) for c in channels])
    if not rows:
        return Checked([read.not_checked('averages', None,
                                         'no channel is usable')])
    first = averaging.start_sample(read.rate)
    stop = first + averaging.span
    n = averaging.frame_length

    def lying(among: Sequence[int], hop: int) -> np.ndarray:
        return read.mask.common(among).frame_starts(
            n, hop, first=first, stop=stop)

    def whole(among: Sequence[int], hop: int) -> int:
        return int(lying(among, hop).size)

    starts = lying(rows, averaging.hop)
    frames = int(starts.size)
    if frames >= least:
        return Checked([])
    short, fill = short_gaps(read.mask, rows, averaging, frames)
    half = replace(averaging, overlap=0.5).hop
    overlapped = whole(rows, half) if averaging.hop > half else frames
    worth = (_worth(_pieces(starts, averaging.hop), averaging)[0] / 2.0
             if frames else 0.0)
    details: dict[str, Any] = {'frame_length': n, 'half_overlap': overlapped,
                               'equivalent_frames': worth}
    masked = [i for i in rows if not read.mask.valid_of(i).all()]
    if len(rows) > 1 and masked:
        without = {i: whole([j for j in rows if j != i], averaging.hop)
                   for i in masked}
        worst = max(without, key=without.__getitem__)
        if without[worst] > frames:
            details.update(costliest_channel=worst,
                           costliest_name=history.record_label(worst),
                           frames_without_it=without[worst])
    return Checked([read.finding(
        'few_averages', measured=float(frames), unit='frames',
        measure='averaged',
        limit=float(least),
        default_action='overlap' if overlapped >= least else 'shorten_frames',
        effect=('No frame is whole, so there is no spectrum.' if not frames
                else scatter_said(frames, worth)) + fill,
        facts={'equivalent_frames': worth, **short}, details=details)])


def short_gaps(mask: TimeMask, channels: Sequence[int], averaging: Averaging,
               frames: int) -> tuple[dict[str, int], str]:
    """(facts, words) of the gaps short enough for `fill_gap` that cost the
    frames whole in every one of `channels` at once: how many there are and
    how many frames there would be with them filled. Both empty where
    filling them gives no more than the `frames` there are."""
    # a sample lost in every channel at once is one gap
    short, good = set(), np.ones(mask.samples, dtype=bool)
    other = np.uint8(0xFF & ~(1 << REASONS.index('gap') | 1 << REASONS.index('missing')))
    for channel in channels:
        codes = mask.codes_of(channel)
        bad = codes != 0
        for run in runs_of(bad):
            if (run.length <= FILL_SAMPLES and run.first > 0 and run.stop < codes.size
                    and not np.any(codes[run.first:run.stop] & other)):
                bad[run.first:run.stop] = False
                short.add((run.first, run.stop))
        good &= ~bad
    count = len(short)
    first = averaging.start_sample(mask.sample_rate)
    there = int(TimeMask(np.where(good, 0, 1).astype(np.uint8), mask.sample_rate).frame_starts(
        averaging.frame_length, averaging.hop, first=first,
        stop=min(first + averaging.span, mask.samples)).size) if count else 0
    if there <= frames:
        return {}, ''
    return {'short_gaps': count, 'frames_filled': there}, (
        f' {count:,} of its gaps {agreeing(count, "are")} of {FILL_SAMPLES} samples or fewer, '
        'which a straight line drawn at Screen is for: with those filled, '
        f'{count_of(there, "frame")} would be whole.')


def noise_floor(history: TimeHistory,
                quiet: Sequence[float] | TimeHistory,
                mask: TimeMask | None = None,
                averaging: Averaging | None = None, *,
                margin_db: float = FLOOR_MARGIN_DB, record: int = 0,
                name: str = '') -> tuple[
                    list[SpecifyFinding], dict[int, tuple[tuple[float, float], ...]]]:
    """The bands where a channel is not clear of its own noise.

    The floor is the autospectrum of a quiet stretch at the same gain:
    `quiet` is (start, stop) in seconds on the record's clock, or another
    record that holds the same channels. The stretch is left out of the
    signal's average. A line counts when it is at least `margin_db` above
    the floor; the lines below run together into bands, each reaching
    half a line past its ends. The line at zero is not judged, since the
    offset is there. The averaging is laid over the whole of each record.

    Returns
    -------
    (list of SpecifyFinding, dict)
        A finding per channel with a band not valid, and {channel: bands}
        as `masked_psds` takes them.
    """
    read = _Read.of(history, mask, record, name)
    averaging = history.averaging if averaging is None else averaging
    if averaging is None:
        raise ValueError('state an averaging to read the noise floor with')
    live = [i for i in range(history.num_records) if read.mask.valid_of(i).any()]
    if not live:
        return [], {}
    signal_mask, over = read.mask, _spanning(averaging, read.mask.samples)
    if hasattr(quiet, 'abscissa'):
        quiet, gone = on_time_grid(quiet)
        keys = [quiet.channel_key(i) for i in range(quiet.num_records)]
        lacking = [history.record_label(i) for i in live
                   if history.channel_key(i) not in keys]
        if lacking:
            raise ValueError('the quiet record does not hold '
                             + ', '.join(lacking))
        if not np.isclose(quiet.sample_rate, read.rate, rtol=1e-6):
            raise ValueError(
                f'the quiet record is at {quiet.sample_rate:g} samples a '
                f'second and the record at {read.rate:g}')
        rows = [keys.index(history.channel_key(i)) for i in live]
        floor = masked_psds(quiet, gone,
                            _spanning(averaging, len(quiet.abscissa)),
                            channels=rows)
    else:
        low, high = quiet
        only = TimeMask.empty(read.mask.samples, read.rate, 1,
                              read.mask.start).mark_times([(low, high)])
        signal_mask = read.mask.union(only)
        floor = masked_psds(history, read.mask.mark(only.valid, 'user'), over,
                            channels=live)
    signal = masked_psds(history, signal_mask, over, channels=live)
    lines = np.asarray(signal.spectrum.abscissa)
    half = 0.5 * (lines[1] - lines[0])
    needed = db_ratio(margin_db, what='the margin over the noise floor')
    found, bands = [], {}
    # a channel recorded in captures is one row of a spectrum
    rows_of: dict[Any, int] = {}
    for i in live:
        k = rows_of.setdefault(history.channel_key(i), len(rows_of))
        level = np.real(np.asarray(signal.spectrum.ordinate[k]))
        under = np.asarray(floor.spectrum.ordinate[k]).real
        below = ~((level > 0.0) & (level >= needed * under))
        below[0] = False
        if not below.any():
            continue
        bands[i] = tuple((float(lines[a] - half), float(lines[b - 1] + half))
                         for a, b in runs_of(below))
        share = float(np.mean(below[1:]))
        found.append(read.finding(
            'noise_floor', i, bands=bands[i][:MOST_LISTED],
            measured=100.0 * share,
            unit='%',
            measure=f'of the lines within {margin_db:g} dB of the floor',
            default_action='reject_channel' if share == 1.0 else 'limit_band',
            effect='In these bands the spectrum is partly the '
                   'instrumentation, and reads high.',
            details={'margin_db': margin_db, 'bands_found': len(bands[i]),
                     'quiet_frames': floor.quality[k].frames}))
    return found, bands


# ---- timing between channels --------------------------------------------


@dataclass(frozen=True)
class SharedSignal:
    """Two channels that hold the same thing, for reading the skew
    between them.

    `first` and `second` are (record, channel). `event`, (start, stop) in
    seconds on the first record's clock, names a shared event; without it
    the two hold a shared signal throughout. `responses` says the two are
    responses of the structure and not one signal recorded twice: the
    delay read is then whatever the structure puts between them as well,
    and the finding warns of it.
    """

    first: tuple[int, int]
    second: tuple[int, int]
    event: tuple[float, float] | None = None
    responses: bool = False


@dataclass(frozen=True)
class Skew:
    """How late a second channel is against a first.

    `seconds` is positive when the second channel records the same thing
    later on its clock, and `error` is its standard error, NaN for an
    event. `match` is the mean coherence of the lines it was read from,
    or an event's correlation once aligned. `drift` is how fast it
    changes, in seconds a second, and `drift_error` its standard error.
    Both are NaN where the drift is not determined, and `drift_unknown`
    then says why, one of `DRIFT_UNKNOWN`; it is '' where there is a drift.
    A NaN is not a drift of nothing: no correction for drift may be made
    from it. `seconds` and `error` are NaN where the skew is not determined,
    `skew_unknown` then says why, one of `SKEW_UNKNOWN`, and no channel may be
    shifted by it. Under a drift `seconds` is the lateness at the middle of
    what the two records share.
    """

    seconds: float
    error: float
    match: float
    drift: float = float('nan')
    drift_error: float = float('nan')
    drift_unknown: str = ''
    skew_unknown: str = ''

    def phase(self, frequency: float) -> float:
        """The phase error at `frequency`, in degrees: 360 f tau."""
        return 360.0 * float(frequency) * self.seconds


def _delay_of(cross: np.ndarray, turn: np.ndarray,
              weights: np.ndarray) -> float:
    """The delay in samples whose phase, -turn times it, fits the cross
    spectrum's by weighted least squares. The phase left is fitted again
    a few times: near the Nyquist frequency a delay over half a sample
    wraps, and the first fit is short of it."""
    delay = 0.0
    for _ in range(8):
        left = np.angle(cross * np.exp(1j * turn * delay))
        step = -float(np.sum(weights * turn * left)
                      / np.sum(weights * turn ** 2))
        delay += step
        if abs(step) < 1e-9:
            break
    return delay


def _pair_spectra(first: np.ndarray, second: np.ndarray, valid: np.ndarray,
                  rate: float, frame: int, least: int = 1) -> MaskedSpectrum | None:
    """The cross-spectral matrix of two channels over their whole frames,
    None where there are fewer than `least`."""
    from .data import TimeHistory

    averaging = Averaging(frame, overlap=0.5, window='hann',
                          detrend='mean').filled(first.size, rate)
    whole = TimeMask(np.where(valid, 0, 1).astype(np.uint8), rate)
    if whole.frame_starts(frame, averaging.hop).size < least:
        return None
    pair = TimeHistory(np.arange(first.size) / rate, np.stack([first, second]),
                       response_dof=['1X+', '2X+'])
    return masked_cpsds(pair, whole, averaging)


def _clear_of_leakage(power: np.ndarray) -> np.ndarray:
    """The lines of a Hann window's autospectrum that hold a signal of their
    own: `LEAK_RATIO` times what the window's side lobes bring there from
    the lines beyond its main lobe, or more.

    Where a filtered record has nothing, what leaks in is coherent between
    two channels of one signal, and its phase turns with the delay at the
    frequency it came from. Read at the line it is found at, a delay from
    it is too short, and a fit weighted by frequency squared is made mostly
    of such lines.
    """
    lines = power.size
    size = 2 * (lines - 1)
    both = np.concatenate([power, power[-2:0:-1]])
    away = np.minimum(np.arange(size), size - np.arange(size)).astype(float)
    lobes = np.zeros(size)
    out = away >= 2.0
    # the envelope of the side lobes of a Hann window, x lines from a tone
    lobes[out] = (np.pi * away[out] * (away[out] ** 2 - 1.0)) ** -2.0
    # summed term by term, each of them positive. A product of transforms is right to a part
    # in 1e16 of the largest line, and far from a strong tone what leaks is less than that:
    # the sum then came out as nothing, or under nothing, and a line that holds only what
    # leaked was read as holding a signal of its own
    leaked = np.correlate(np.concatenate([both, both]), lobes, 'valid')[:lines]
    return power > LEAK_RATIO * leaked


def _coherence(cross: np.ndarray, one: np.ndarray, two: np.ndarray) -> np.ndarray:
    power = one * two
    with np.errstate(divide='ignore', invalid='ignore'):
        return np.where(power > 0.0, np.abs(cross) ** 2 / power, 0.0)


def _weights(coherence: np.ndarray) -> np.ndarray:
    held = np.clip(coherence, 0.0, 1.0 - 1e-9)
    return held / (1.0 - held)


class _Stretches(NamedTuple):
    """The spectra of two channels in stretches of the record, one row each."""

    #: the middle of each stretch's frames, in samples from the first
    at: np.ndarray
    #: how many frames each has, and how far apart the stretches are, in samples
    frames: np.ndarray
    apart: int
    #: which stretch of the record each is, counting from 0
    number: np.ndarray
    one: np.ndarray
    two: np.ndarray
    cross: np.ndarray
    #: the phase a sample of delay turns each line by, and how far the scatter of
    #: a sum over lines is widened by the correlation of neighbors
    turn: np.ndarray
    spread: float


def _stretched(first: np.ndarray, second: np.ndarray, valid: np.ndarray,
               rate: float, frame: int, drift: float = 0.0) -> _Stretches | None:
    """The two channels' spectra stretch by stretch, the second channel read
    later by the whole samples `drift` puts it late there; None where there
    are too few stretches."""
    least, most = DRIFT_STRETCHES
    size = first.size
    apart = max(2 * frame, math.ceil(size / most))
    held = []
    spread = 1.0
    for number in range(size // apart):
        a = number * apart
        moved = round(drift * (a + (apart - size) / 2.0))
        low = max(a, -moved, 0)
        high = min(a + apart, size - max(moved, 0))
        if high - low < frame:
            continue
        good = valid[low:high] & valid[low + moved:high + moved]
        starts = TimeMask(np.where(good, 0, 1).astype(np.uint8), rate).frame_starts(
            frame, frame // 2)
        result = (None if not starts.size else _pair_spectra(
            first[low:high], second[low + moved:high + moved], good, rate, frame))
        if result is None:
            continue
        g11, g12, _g21, g22 = np.asarray(result.spectrum.ordinate)
        turn = 2.0 * np.pi * np.asarray(result.spectrum.abscissa) / rate
        spread = 1.0 + 2.0 * float(np.sum(result.spectrum.line_correlation[1:]))
        # what is left of the lateness once the samples were read that much later
        held.append((low + float(np.mean(starts)) + frame / 2.0, starts.size, number,
                     np.real(g11), np.real(g22), g12 * np.exp(-1j * turn * moved)))
    if len(held) < least:
        return None
    at, frames, numbers, one, two, cross = (np.array(each) for each in zip(*held, strict=True))
    return _Stretches(at, frames, apart, numbers, one, two, cross, turn, spread)


def _together(held: _Stretches, drift: float) -> tuple[np.ndarray, np.ndarray]:
    """(the cross spectra with the lateness `drift` gives each stretch taken
    out, the coherence of their sum at each line)."""
    middle = np.average(held.at, weights=held.frames)
    cross = held.cross * np.exp(1j * drift * np.outer(held.at - middle, held.turn))
    share = held.frames[:, None]
    return cross, _coherence((share * cross).sum(0), (share * held.one).sum(0),
                             (share * held.two).sum(0))


def _drift_of(held: _Stretches, match: float,
              start: float | None = None) -> tuple[float, float, np.ndarray] | None:
    """(drift, its standard error, the lines it was read from), or None where
    no line agrees from one stretch to the next.

    The phase each line has between the channels is the structure's and the
    skew's, and stays as it is along the record; what a drift does is turn
    it, in proportion to the frequency and the time. So the drift is read
    from the change of phase between stretches, and no phase of a line by
    itself comes into it. Neighbors give a first value whose phase does not
    wrap; stretches twice as far apart, and twice again, then narrow it, and
    a fit over all of them gives the last. `start` is a drift to begin that
    fit from.
    """
    share = held.frames[:, None]
    clear = (_clear_of_leakage((share * held.one).sum(0))
             & _clear_of_leakage((share * held.two).sum(0)))
    clear[0] = False
    if start is None:
        size = np.sqrt(held.one * held.two)

        def change(steps: int) -> tuple[np.ndarray, np.ndarray]:
            """The change of phase over so many stretches, and how steady."""
            after = np.searchsorted(held.number, held.number + steps)
            there = np.flatnonzero(after < held.number.size)
            there = there[held.number[after[there]] == held.number[there] + steps]
            after = after[there]
            turned = (held.cross[after] * np.conj(held.cross[there])).sum(0)
            most = (size[after] * size[there]).sum(0)
            return turned, np.where(most > 0.0, np.abs(turned) / np.where(most > 0.0, most, 1.0),
                                    0.0)

        turned, steady = change(1)
        used = clear & (steady >= match)
        if not used.any():
            return None
        # the whole samples a stretch is later than the one before, by the peak of the
        # correlation those phases have, and then the part of one
        weights = np.where(used, _weights(steady), 0.0)
        line = np.where(used, weights * np.exp(1j * np.angle(turned)), 0.0)
        peak = np.fft.irfft(line)
        late = int(np.argmax(peak))
        late -= peak.size if late > peak.size // 2 else 0
        late += _delay_of((turned * np.exp(1j * held.turn * late))[used], held.turn[used],
                          weights[used])
        start, steps = late / held.apart, 2
        while steps <= held.at.size // 2:
            turned, steady = change(steps)
            used = clear & (steady >= match)
            if used.any():
                over = steps * held.apart
                start += _delay_of((turned * np.exp(1j * held.turn * start * over))[used],
                                   held.turn[used], _weights(steady[used])) / over
            steps *= 2
    drift = start
    time = held.at - np.average(held.at, weights=held.frames)
    for _ in range(4):
        cross, coherence = _together(held, drift)
        used = clear & (coherence >= match)
        if not used.any():
            return None
        turn, weights = held.turn[used], _weights(coherence[used]) * held.turn[used] ** 2
        mean = (share * cross[:, used]).sum(0)
        left = np.angle(cross[:, used] * np.conj(mean))
        # each line's own slope against time, as a drift, and the weighted mean of them
        slopes = -(share * time[:, None] * left).sum(0) / (
            float(np.sum(held.frames * time ** 2)) * turn)
        step = float(np.sum(weights * slopes) / np.sum(weights))
        drift += step
        if abs(step) * float(np.ptp(held.at)) < 1e-9:
            break
    # The scatter that is there, not the one a model gives: between the lines, whose
    # neighbors are not independent, and between the stretches, which a clock that wanders
    # moves together. The greater of the two, and never under a millionth of a sample
    apart = slopes - step
    lines = math.sqrt(held.spread * float(np.sum((weights * apart) ** 2))
                      * turn.size / max(turn.size - 1, 1)) / float(np.sum(weights))
    of_all = -(left + np.outer(time, step * turn)) @ (weights / turn) / np.sum(weights)
    pull = held.frames * time
    count = held.at.size
    stretches = math.sqrt(float(np.sum((pull * of_all) ** 2)) * count / (count - 2)
                          ) / float(np.sum(pull * time))
    least = 1e-6 / float(np.ptp(held.at))
    return drift, max(lines, stretches, least), used


class _Delay(NamedTuple):
    """One delay read from the phase between two channels."""

    #: in samples, with its standard error
    delay: float
    error: float
    match: float
    #: how far the lines' phases stand from the delay's, beyond what noise gives, in degrees
    scatter: float
    #: its error as phase at the highest line it was read from, in degrees
    at_top: float
    #: at each line of the frame, the weight it was read with (0 where it was not) and
    #: the coherence there
    weights: np.ndarray
    coherence: np.ndarray


def _parts_apart(pulls: np.ndarray, information: np.ndarray) -> float:
    """The standard error of a mean by how far its parts are from agreeing,
    each with what it pulls the mean by and the information it holds."""
    held = int(np.count_nonzero(information))
    if held < 2:
        return 0.0
    return math.sqrt(float(np.sum(pulls ** 2)) * held / (held - 1)) / float(np.sum(information))


def _read_delay(crosses: np.ndarray, one: np.ndarray, two: np.ndarray, turn: np.ndarray,
                frames: float, spread: float, match: float) -> _Delay | None:
    """The one delay the phase between two channels follows, or None where
    they do not match.

    `crosses` holds the cross spectrum of each stretch of the record, a row
    each that adds up to the whole; `one` and `two` are the channels' own
    spectra, and `frames` what the whole is worth in independent frames.

    Two gauges move together in one mode and against each other in the next,
    so their phase steps by a half turn between bands. That is no delay, and
    a slope fitted across it reads as one. So the phase is read to within a
    half turn, which also takes a channel wired backward. What the structure
    leaves beside the half turns is scatter: each line's weight allows for it
    beside the noise, so that no few lines of high coherence decide alone.

    The error is the greatest of what the weights give and of how far bands
    of frequency, and stretches of the record, are from agreeing; and where a
    phase that need not pass through zero would give another delay, that
    difference is added.
    """
    cross = crosses.sum(0)
    coherence = _coherence(cross, one, two)
    used = (coherence >= match) & _clear_of_leakage(one) & _clear_of_leakage(two)
    used[0] = False
    if not used.any():
        return None
    x = turn[used]
    # var(phase) = (1 - coh) / (2 n coh); the lines of a Hann window are not
    # independent, which widens it by their correlation
    noise = spread / (2.0 * frames * _weights(coherence[used]))
    twice = np.exp(2j * np.angle(cross[used]))
    # a first value, by the peak of the correlation that phase has, to an eighth of a sample
    weights = np.minimum(1.0 / noise, 10.0 * float(np.median(1.0 / noise)))
    line = np.zeros(used.size, complex)
    line[used] = weights * twice
    read_with = np.abs(line)
    peak = np.fft.irfft(line, 16 * (used.size - 1))
    at = int(np.argmax(peak))
    delay = (at - peak.size * (at > peak.size // 2)) / 16.0
    beyond = 0.0
    for _ in range(12):
        weights = 1.0 / (noise + beyond + 1e-12)
        # G12 is conj(X1) X2, so a second channel d samples late has a phase of -turn d
        delay += _delay_of(twice * np.exp(2j * x * delay), 2.0 * x, weights)
        left = np.angle(twice * np.exp(2j * x * delay)) / 2.0
        was, beyond = beyond, max(
            float(np.sum(weights * (left ** 2 - noise)) / np.sum(weights)), 0.0)
        if abs(beyond - was) <= 1e-3 * beyond:
            break
    held = weights * x ** 2
    information = float(held.sum())
    # bands of as much information each, and stretches of as many frames
    band = np.minimum((np.cumsum(held) - held / 2.0) * SKEW_BANDS / information,
                      SKEW_BANDS - 1).astype(int)
    bands = _parts_apart(np.bincount(band, weights * x * left, SKEW_BANDS),
                         np.bincount(band, held, SKEW_BANDS))
    parts = np.array_split(crosses[:, used], min(len(crosses), DRIFT_STRETCHES[0]))
    turned = np.array([-np.sum(held / x * np.angle(part.sum(0) * np.conj(cross[used])))
                       for part in parts])
    share = np.array([len(part) for part in parts]) / len(crosses)
    stretches = _parts_apart(share * turned, share * information)
    lines = math.sqrt(max(spread * float(np.sum((weights * x * left) ** 2)), information)
                      ) / information
    # the delay were the phase at 0 Hz free, less the one read
    total, first = float(weights.sum()), float(np.sum(weights * x))
    spare = total * information - first ** 2
    free = 0.0 if spare <= 1e-9 * total * information else float(
        total * np.sum(weights * x * left) - first * np.sum(weights * left)) / spare
    error = math.hypot(max(bands, stretches, lines), free)
    return _Delay(delay, error, float(np.mean(coherence[used])),
                  math.degrees(math.sqrt(beyond)), math.degrees(error * float(x.max())),
                  read_with, coherence)


def _own_correlation(x: np.ndarray, valid: np.ndarray, weights: np.ndarray,
                     noise_free: float) -> np.ndarray:
    """How alike what a channel shares is to itself some samples later, by the
    lag: over the lines `weights` counts, each frame's line made as strong as its
    weight says whatever its level, and over the share `noise_free` of it."""
    from scipy.signal.windows import tukey

    size = 2 * x.size
    window = valid * tukey(x.size, 0.1)
    mean = float(np.sum(window * x)) / max(float(window.sum()), 1.0)
    power = np.abs(np.fft.rfft(window * (x - mean), size)) ** 2
    near = np.rint(np.arange(power.size) * ((weights.size - 1) / (power.size - 1))).astype(int)
    held = np.bincount(near, power, weights.size)
    gain = np.divide(weights, held, out=np.zeros(weights.size), where=held > 0.0)
    alike = np.fft.irfft(power * gain[near], size)[:x.size // 2]
    shared = np.fft.irfft(np.abs(np.fft.rfft(window, size)) ** 2, size)[:x.size // 2]
    # past here too little of the record is compared with itself
    enough = shared >= 0.2 * shared[0]
    out = np.zeros(alike.size)
    out[enough] = alike[enough] / shared[enough]
    return out * shared[0] / (alike[0] * noise_free)


def _repeats(first: np.ndarray, second: np.ndarray, valid: np.ndarray, read: _Delay) -> bool:
    """Whether what the two share is the same again some lag later, either way up.

    The phase between two channels tells their delay only to a whole period of
    what they share: at that lag the lines it was read from have the phase they
    had. So each channel is held against itself over those lines. Noise is not
    the same again, so what the coherence says of it is allowed for. The second
    is read about each lag, for its clock may run at another rate.
    """
    from scipy.ndimage import maximum_filter1d
    from scipy.signal import resample_poly

    share = math.sqrt(float(np.sum(read.weights * read.coherence) / np.sum(read.weights)))
    one, two = (_own_correlation(x, valid, read.weights, share) for x in (first, second))
    # away from no lag at all, where anything is like itself
    apart = np.flatnonzero(np.abs(one) < 0.5)
    if not apart.size:
        return True
    near = 2 + int(2e-4 * one.size)
    both = np.sqrt(np.abs(one) * maximum_filter1d(np.abs(two), 2 * near + 1))
    if both[one.size // 4:].max(initial=0.0) >= REPEATS_FAR:
        return True

    def alike(at: float) -> tuple[float, float]:
        """How alike at about this lag, and the lag: a peak between two samples stands
        lower at both of them."""
        middle, peaks = round(at), []
        low = max(middle - near - 32, 0)
        # the two clocks may differ by this much of the lag
        for x, wide in ((one, 1), (two, 2 + int(2e-4 * middle))):
            fine = np.abs(resample_poly(x[low:middle + near + 33], 8, 1))
            first = 8 * (max(middle - wide, int(apart[0])) - low)
            held = fine[first:8 * (middle - low + wide) + 1]
            peaks.append((float(held.max(initial=0.0)), low + (first + int(held.argmax())) / 8.0))
        return math.sqrt(peaks[0][0] * peaks[1][0]), peaks[0][1]

    both[:apart[0]] = 0.0
    least, again = REPEATS_ALIKE
    lags = np.argsort(both)[::-1][:32]
    for at in lags[both[lags] >= 0.6 * least]:
        once, lag = alike(int(at))
        if once >= least and alike(2 * lag)[0] >= again * once:
            return True
    return False


def _event_repeats(a: np.ndarray, b: np.ndarray, late: int) -> bool:
    """Whether a shared event fits as well at another delay, either way up: with
    the size the best delay gives one channel against the other, what is left of
    it over the samples both then have. A steady tone in the window does; a ring
    that starts in it does not, for its start is matched at one delay alone."""
    a, b = _overlapping(a, b, late)
    a, b = a - a.mean(), b - b.mean()
    n, fine = a.size, 8
    power = float(np.sum(a ** 2)), float(np.sum(b ** 2))
    if n < 16 or not min(power) > 0.0:
        return False
    a, b = a / math.sqrt(power[0]), b / math.sqrt(power[1])
    cross = np.conj(np.fft.rfft(a, 2 * n)) * np.fft.rfft(b, 2 * n)
    alike = np.abs(np.fft.irfft(cross, 2 * n * fine)) * fine
    most = n // 2 * fine
    lags = np.arange(-most, most + 1)
    whole = np.arange(n + 1)
    of_a, of_b = (np.concatenate([[0.0], np.cumsum(x ** 2)]) for x in (a, b))
    by = np.abs(lags) / fine
    # a lag of L leaves the first n - L of the one and the last n - L of the other
    ends = {True: np.interp(n - by, whole, of_a) + 1.0 - np.interp(by, whole, of_b),
            False: 1.0 - np.interp(by, whole, of_a) + np.interp(n - by, whole, of_b)}
    held = np.where(lags >= 0, ends[True], ends[False])
    left = np.where(held > 0.5, 2.0 * (held - 2.0 * alike[lags]) / np.maximum(held, 0.5), 2.0)
    least = float(left[most - fine:most + fine + 1].min())
    apart = left > 0.5
    before = np.flatnonzero(apart[:most])
    after = np.flatnonzero(apart[most:])
    others = np.concatenate([left[:before[-1]] if before.size else left[:0],
                             left[most + after[0]:] if after.size else left[:0]])
    return bool(others.min(initial=2.0) <= max(EVENT_LEFT[0], EVENT_LEFT[1] * least))


def _drift_checked(first: np.ndarray, second: np.ndarray, valid: np.ndarray,
                   rate: float, frame: int, match: float) -> tuple[float, float, str]:
    """(drift, its standard error, '') or (NaN, NaN, why not), one of
    `DRIFT_UNKNOWN`.

    The answer is tried before it is given. The second channel is read again
    later by the drift found, and the coherence of the two over the whole
    record, a mean over the lines the drift was read from, is held against
    what the skew alone leaves. `Skew.match` would not do: it is a mean over
    whichever lines pass, and those change with the correction.
    """
    nan = float('nan')
    held = _stretched(first, second, valid, rate, frame)
    if held is None:
        return nan, nan, 'too_short'
    found = _drift_of(held, match)
    if found is None:
        return nan, nan, 'not_steady'
    alone = _together(held, 0.0)[1]
    again = _stretched(first, second, valid, rate, frame, found[0])
    closer = None if again is None else _drift_of(again, match, found[0])
    if closer is None:
        return nan, nan, 'no_better'
    drift, error, used = closer
    before = float(np.mean(alone[used]))
    after = float(np.mean(_together(again, drift)[1][used]))
    # a drift within its error of none has nothing to improve, and may not make it worse
    if after < before - 1e-6 or (abs(drift) > 4.0 * error and not after > before):
        return nan, nan, 'no_better'
    # read against the first channel's clock, and given against the second's own, on which
    # what the two share is `drift` t late at the time t
    return drift / (1.0 + drift), error, ''


def _skew_of(first: np.ndarray, second: np.ndarray, valid: np.ndarray, rate: float,
             frame: int, match: float) -> tuple[_Delay, float, float, str] | None:
    """(the delay in samples at the middle of the record, and `_drift_checked`'s
    answer), or None where the two do not match over eight frames.

    Under a drift the frames of a record do not agree on one delay. So where
    one was found it is taken out of each stretch first, about the record's
    middle, and all the stretches then hold the lateness there.
    """
    whole = _pair_spectra(first, second, valid, rate, frame, 8)
    if whole is None:
        return None
    drift, drift_error, unknown = _drift_checked(first, second, valid, rate, frame, match)
    slope = 0.0 if unknown else drift / (1.0 - drift)
    held = _stretched(first, second, valid, rate, frame, slope)
    worth = whole.quality[0].equivalent_frames
    if held is None:
        g11, g12, _g21, g22 = np.asarray(whole.spectrum.ordinate)
        read = _read_delay(
            g12[None, :], np.real(g11), np.real(g22),
            2.0 * np.pi * np.asarray(whole.spectrum.abscissa) / rate, worth,
            1.0 + 2.0 * float(np.sum(whole.spectrum.line_correlation[1:])), match)
    else:
        share = held.frames[:, None] / held.frames.sum()
        read = _read_delay(share * _together(held, slope)[0], (share * held.one).sum(0),
                           (share * held.two).sum(0), held.turn,
                           worth * held.frames.sum() / whole.quality[0].frames, held.spread,
                           match)
        if read is not None:
            middle = float(np.average(held.at, weights=held.frames))
            read = read._replace(delay=read.delay - slope * (middle - first.size / 2.0))
    return None if read is None else (read, drift, drift_error, unknown)


def _coarse(first: np.ndarray, second: np.ndarray,
            valid: np.ndarray) -> int:
    """The whole number of samples the second channel is late, by the
    peak of their correlation, either sign."""
    from scipy.signal import correlate

    a = np.where(valid[0], first, 0.0)
    b = np.where(valid[1], second, 0.0)
    a = np.where(valid[0], a - a.sum() / max(valid[0].sum(), 1), 0.0)
    b = np.where(valid[1], b - b.sum() / max(valid[1].sum(), 1), 0.0)
    return int(np.argmax(np.abs(correlate(b, a, method='fft')))) - (a.size - 1)


def _overlapping(a: np.ndarray, b: np.ndarray, late: int
                 ) -> tuple[np.ndarray, np.ndarray]:
    """`a` and `b` (samples last) cut to where they overlap once `b` is
    moved `late` samples earlier."""
    if late >= 0:
        b = b[..., late:]
    else:
        a = a[..., -late:]
    n = min(a.shape[-1], b.shape[-1])
    return a[..., :n], b[..., :n]


def estimate_skew(first: ArrayLike, second: ArrayLike, sample_rate: float, *,
                  first_valid: ArrayLike | None = None,
                  second_valid: ArrayLike | None = None,
                  first_start: float = 0.0, second_start: float = 0.0,
                  event: Sequence[float] | None = None,
                  frame_length: int | None = None,
                  match: float = SKEW_MATCH) -> Skew:
    """How late the second channel is against the first, from what they
    share, to a small part of a sample.

    The correlation's peak gives the whole samples. The rest, for a
    signal shared throughout, is the slope of the cross spectrum's phase
    over the lines with a coherence of `match` or more, each weighted by
    its noise and by how far the phases stand from one delay. Phase is
    read to within a half turn, since two gauges on a structure move
    together in one mode and against each other in the next. The error
    allows for bands of frequency, and stretches of the record, that give
    different delays. Where they differ by too much, or the phases follow no
    one delay, `Skew.seconds` is NaN and `Skew.skew_unknown` says why. So it is
    where the signal repeats itself, a tone or a block played again: its delay
    is known only to a whole number of periods. What a
    structure puts between two gauges as one steady delay cannot be told from
    a skew of their clocks. For an `event` it is the slope
    weighted by the size of the cross spectrum, and the two must
    correlate to `match` once aligned. Share something broad. Neither fit reads a line where
    a channel holds less than `LEAK_RATIO` times what its window lets
    through from the other lines.

    The drift is how fast the second channel falls behind, on its own
    clock: the skew is the lateness at the middle of what the two share,
    and the lateness at the ends is drift times half that length either
    side of it. It is read from how the phase of each line changes along the
    record, so two gauges with a fixed phase between them can be compared.
    It is tried on the samples before it is given. Where correcting for it
    does not bring the two closer than the skew alone, in coherence over
    the whole record, `Skew.drift` is NaN and `Skew.drift_unknown` says so.

    A small drift costs little. In simulation, over 32 s at 16,384 samples
    a second, leaving it alone lost under 0.001 of coherence at a drift of
    1e-6 and about 0.01 at 5e-6. That is one length of record, and not a
    rule for others.

    Parameters
    ----------
    first, second : array_like
        One channel each, at the same rate.
    sample_rate : float
        Samples per second.
    first_valid, second_valid : array_like, optional
        True where each is data.
    first_start, second_start : float
        Each one's first sample, in seconds on its own clock. The skew is
        between the clocks.
    event : (float, float), optional
        The shared event, in seconds on the first's clock. It must be
        inside the window in both records, and free of masked samples.
    frame_length : int, optional
        The frame of the phase reading; by default a power of two that
        gives 16 frames or more, from 64 up to 4096.
    match : float, default `SKEW_MATCH`
        This project's own default.

    Raises
    ------
    ValueError
        If the two do not share enough to read a delay from.
    """
    rate = float(sample_rate)
    a = np.asarray(first, dtype=float).ravel()
    b = np.asarray(second, dtype=float).ravel()
    va = np.isfinite(a) if first_valid is None else (
        np.isfinite(a) & np.asarray(first_valid, dtype=bool))
    vb = np.isfinite(b) if second_valid is None else (
        np.isfinite(b) & np.asarray(second_valid, dtype=bool))
    # laid side by side by their clocks, so what is measured is what the
    # clocks do not account for
    offset = round((float(second_start) - float(first_start)) * rate)
    a, b = _overlapping(np.stack([a, va]), np.stack([b, vb]), -offset)
    origin = float(first_start) + max(offset, 0) / rate
    between = (float(second_start) - float(first_start)) - offset / rate
    if a.shape[1] < 64:
        raise ValueError('the two channels do not overlap in time')
    if event is not None:
        low, high = (round((float(t) - origin) * rate) for t in event)
        if not 0 <= low < high <= a.shape[1]:
            raise ValueError(f'the event at {event[0]:g} to {event[1]:g} s is '
                             'not inside both records')
        a, b = a[:, low:high], b[:, low:high]
        if not (a[1].all() and b[1].all()):
            raise ValueError('the shared event holds masked samples')
    a[0][a[1] == 0] = 0.0
    b[0][b[1] == 0] = 0.0
    late = _coarse(a[0], b[0], np.stack([a[1], b[1]]) > 0)
    if event is not None:
        delay, matched = _event_delay(a[0], b[0], late)
        if not abs(matched) >= match:
            raise ValueError(f'the event correlates to {abs(matched):.2f} '
                             f'between the two channels, under {match:g}')
        if _event_repeats(a[0], b[0], late):
            return Skew(float('nan'), float('nan'), abs(matched), drift_unknown='event',
                        skew_unknown='repeats')
        return Skew(between + delay / rate, float('nan'), abs(matched),
                    drift_unknown='event')
    if frame_length is None:
        frame_length = 2 ** int(np.clip(
            math.log2(max((a.shape[1] - abs(late)) / 8.0, 64.0)), 6, 12))
    for _again in range(3):
        one, two = _overlapping(a, b, late)
        read = _skew_of(one[0], two[0], (one[1] > 0) & (two[1] > 0), rate,
                        int(frame_length), match)
        # the correlation of two gauges can peak well off the delay their phases have
        moved = 0 if read is None else round(read[0].delay)
        if abs(moved) < 4 or a.shape[1] - abs(late + moved) < 8 * int(frame_length):
            break
        late += moved
    if read is None:
        raise ValueError('the two channels do not share a signal: no line '
                         f'has a coherence of {match:g} over eight frames '
                         f'of {count_of(int(frame_length), "sample")}')
    found, drift, drift_error, unknown = read
    why = ('repeats' if _repeats(one[0], two[0], (one[1] > 0) & (two[1] > 0), found) else
           'not_one_delay' if found.scatter > SKEW_SCATTER_DEG else
           'too_uncertain' if found.at_top > PHASE_LIMIT_DEG else '')
    seconds, error = ((float('nan'), float('nan')) if why else
                      (between + (late + found.delay) / rate, found.error / rate))
    return Skew(seconds, error, found.match, drift, drift_error, unknown, why)


def _event_delay(a: np.ndarray, b: np.ndarray,
                 late: int) -> tuple[float, float]:
    """(delay in samples, correlation once aligned) of one shared event."""
    a, b = _overlapping(a, b, late)
    a, b = a - a.mean(), b - b.mean()
    size = math.sqrt(float(np.sum(a ** 2) * np.sum(b ** 2)))
    if not size > 0.0:
        return float(late), 0.0
    matched = float(np.sum(a * b)) / size
    cross = np.conj(np.fft.rfft(a)) * np.fft.rfft(math.copysign(1.0, matched) * b)
    turn = 2.0 * np.pi * np.fft.rfftfreq(a.size)
    return late + _delay_of(cross, turn, np.abs(cross)), matched


def check_timing(histories: Sequence[TimeHistory],
                 shared: Iterable[SharedSignal],
                 masks: Sequence[TimeMask | None] | None = None, *,
                 top_frequency: float | None = None,
                 limit: float = PHASE_LIMIT_DEG,
                 names: Sequence[str] | None = None) -> list[SpecifyFinding]:
    """The skew between channels, wherever a shared signal is named.

    Nothing about two channels says they should agree, so a skew is read
    only between the two a `SharedSignal` names. It is reported when its
    phase error at `top_frequency` (the alias-free span of the rate by
    default, `core.resample.alias_free_span`) is over `limit` degrees,
    this project's own default. A skew read from the responses themselves
    is reported whatever its size, and only a person can settle it. A
    clock that drifts by more than the limit over the record cannot be
    put right by a shift, and is a finding of its own (`drift`), whose
    default is to drop the cross terms: aligning takes out the mean skew
    and leaves it open. A drift that was read and did not hold up on the samples, or
    that does not hold steady (`Skew.drift_unknown`), is a finding of its
    own, and no other finding is made from it. So is a skew that is not
    determined (`Skew.skew_unknown`), which offers no shift. A record too short to
    compare one part of it with another is said in the finding of its skew.
    """
    histories = list(histories)
    masks = [None] * len(histories) if masks is None else list(masks)
    names = [''] * len(histories) if names is None else list(names)
    found = []
    for pair in shared:
        reads = []
        for record, channel in (pair.first, pair.second):
            if not 0 <= record < len(histories):
                raise ValueError(f'there is no record {record}')
            if not 0 <= channel < histories[record].num_records:
                raise ValueError(f'record {record} has no channel {channel}')
            reads.append(_Read.of(histories[record], masks[record], record,
                                  names[record]))
        (one, i), (two, j) = (reads[0], pair.first[1]), (reads[1],
                                                         pair.second[1])
        if not np.isclose(one.rate, two.rate, rtol=1e-6):
            raise ValueError(
                f'the records are at {one.rate:g} and {two.rate:g} samples a '
                'second; resample them to one rate first')
        against = {'against_record': pair.first[0], 'against_channel': i,
                   'against_name': one.history.record_label(i),
                   'from_responses': pair.responses}
        try:
            skew = estimate_skew(
                one.values(i), two.values(j), one.rate,
                first_valid=one.mask.valid_of(i), second_valid=two.mask.valid_of(j),
                first_start=one.mask.start, second_start=two.mask.start,
                event=pair.event)
        except ValueError as error:
            # neither channel is at fault: it is the pair that tells nothing
            found.append(replace(two.not_checked(
                'timing', j, f'{str(error).rstrip(".")}. Name another pair', other=one.name,
                against=one.history.record_label(i)),
                actions=('name_another_pair', 'keep')))
            continue
        top = (alias_free_span(one.rate) if top_frequency is None
               else float(top_frequency))
        phase = abs(skew.phase(top))
        seconds = min(one.mask.samples, two.mask.samples) / one.rate
        turned = 360.0 * top * abs(skew.drift) * seconds
        # where it is not determined it is NaN, which is over no limit: nothing is made of it
        if skew.drift_unknown in ('no_better', 'not_steady'):
            found.append(two.finding(
                'drift_not_determined', j,
                effect=(f'How fast the time between the two changes could not be told: '
                        f'{DRIFT_UNKNOWN[skew.drift_unknown]}. No drift is corrected'
                        + ('' if skew.skew_unknown else
                           ', and aligning takes out the skew alone')
                        + '. A small drift costs little: in simulation, '
                        'over 32 s, leaving it alone lost under 0.001 of coherence '
                        'at 1 microsecond a second and about 0.01 at 5.'),
                facts={'why': skew.drift_unknown, 'against': one.history.record_label(i),
                       'from_responses': pair.responses},
                details={**against, 'skew_seconds': skew.seconds,
                         'error_seconds': skew.error, 'match': skew.match}))
        drifts = (turned > limit
                  and abs(skew.drift) > 4.0 * skew.drift_error)
        if phase <= limit and not drifts and not pair.responses:
            continue
        ours, theirs = two.history.record_label(j), one.history.record_label(i)
        if drifts:
            late = abs(skew.drift) * seconds
            found.append(two.finding(
                'drift', j, measured=1e3 * late, unit='ms',
                measure=f'more between {theirs} and {ours} at one end of the record than at the '
                        'other', limit=1e3 * limit / (360.0 * top),
                effect='No one shift puts right a time that changes along the record: over a '
                       f'steady one this much leaves {np.sinc(top * late) ** 2:.2f} of the '
                       f'coherence between the two at {hertz(top)}. Aligning takes out the mean '
                       'and leaves this. Read the two recorders as independent, with no cross '
                       'terms between them.',
                facts={'against': theirs, 'from_responses': pair.responses},
                details={**against, 'drift': skew.drift, 'drift_error': skew.drift_error,
                         'drift_phase_degrees': turned, 'top_frequency': top}))
        if skew.skew_unknown:
            found.append(two.finding(
                'skew_not_determined', j,
                effect=('How late one is against the other could not be told: '
                        f'{SKEW_UNKNOWN[skew.skew_unknown]}. Neither channel is shifted. Phase '
                        'and coherence between the two hold whatever skew there is; the levels '
                        'are not touched. Two recordings of one signal, or a shared event, '
                        'would tell.'),
                facts={'why': skew.skew_unknown, 'against': theirs,
                       'from_responses': pair.responses},
                details={**against, 'match': skew.match, 'drift': skew.drift,
                         'drift_error': skew.drift_error, 'drift_unknown': skew.drift_unknown}))
            continue
        if phase <= limit and not pair.responses:
            continue
        effect = ('Phase and coherence between the two are wrong by an '
                  'amount that grows with frequency; the levels are not '
                  'touched.')
        given: dict[str, Any] = {}
        facts = {'from_responses': pair.responses}
        if skew.drift_unknown == 'too_short':
            effect += (' Whether it changes along the record is not known: '
                       f'{DRIFT_UNKNOWN["too_short"]}.')
            facts['drift_unknown'] = skew.drift_unknown
        if pair.responses:
            effect += (' It was read from the responses themselves, so it '
                       'can hold a real delay through the structure, and '
                       'aligning by it would take that delay out.')
            given.update(default_action='review', person_only=True)
        found.append(two.finding(
            'skew', j, measured=phase,
            unit='degrees', measure=f'of phase at {hertz(top)}', limit=limit,
            effect=effect, bands=((min(top * limit / phase, top)
                                   if phase > 0.0 else top, top),),
            facts=facts,
            details={**against, 'in_short': (
                f'{ours if skew.seconds > 0.0 else theirs} is late by '
                f'{digits(1e3 * abs(skew.seconds))} ms against '
                f'{theirs if skew.seconds > 0.0 else ours}, give or take '
                + (f'{1e3 * skew.error:.2g} ms' if skew.error >= 1e-6 else
                   'less than 0.001 ms')), 'skew_seconds': skew.seconds,
                     'error_seconds': skew.error, 'match': skew.match,
                     'drift': skew.drift, 'drift_error': skew.drift_error,
                     'drift_unknown': skew.drift_unknown, 'drift_phase_degrees': turned,
                     'top_frequency': top}, **given))
    return found


# ---- repairs ------------------------------------------------------------


class Repaired(NamedTuple):
    """One channel after a repair: its samples, which of them are data,
    and what was changed."""

    values: np.ndarray
    valid: np.ndarray
    repair: Repair


def _channel(values: ArrayLike, valid: ArrayLike | None
             ) -> tuple[np.ndarray, np.ndarray]:
    values = np.array(values, dtype=float).ravel()
    finite = np.isfinite(values)
    if valid is None:
        return values, finite
    valid = np.asarray(valid, dtype=bool).ravel()
    if valid.size != values.size:
        raise ValueError(f'{count_of(valid.size, "flag")} for {count_of(values.size, "sample")}')
    return values, finite & valid


def _change(before: np.ndarray, after: np.ndarray,
            valid: np.ndarray) -> float:
    return float(np.max(np.abs(after[valid] - before[valid]), initial=0.0))


def _bridge(values: np.ndarray, valid: np.ndarray,
            runs: Sequence[Sequence[int]]) -> np.ndarray:
    """`values` with a straight line across each run, from the last
    sample before it to the first after it."""
    out = values.copy()
    for first, stop in runs:
        if not 0 <= first < stop <= values.size:
            raise ValueError(f'samples {first} to {stop} are not a run of the '
                             'record')
        if first == 0 or stop == values.size:
            raise ValueError(f'samples {first} to {stop} reach the end of the '
                             'record, so there is no line to draw across them')
        if not (valid[first - 1] and valid[stop]):
            raise ValueError(f'samples {first} to {stop} do not lie between '
                             'two valid samples')
        out[first:stop] = np.interp(np.arange(first, stop),
                                    [first - 1, stop],
                                    [values[first - 1], values[stop]])
    return out


def fill_gap(values: ArrayLike, valid: ArrayLike | None = None, *,
             method: str = 'leave', longest: int = FILL_SAMPLES,
             pyroshock: bool = False) -> Repaired:
    """A channel's short gaps filled, or left.

    'leave', the default, changes nothing: a gap costs the frames it
    touches and that is all. 'linear' draws a straight line across each
    gap of `longest` samples or fewer that has data on both sides, and
    leaves the others masked. The line holds nothing of the motion above
    about half the reciprocal of the gap's length, and below that it adds
    slow motion the record did not have. Bands well below the record's
    strongest then read high, and so do damage and shock spectra at low
    frequency. In simulation, filling 0.1 % of a record in gaps of 1 ms
    raised its damage spectrum by about 3 dB; how much it is depends on the
    record, and `check_fill` measures it. For a spectrum of any kind leave
    the gaps. The line is for single samples lost here and there, which
    leave no frame whole. `longest` is this project's own default. No gap in
    a `pyroshock` is filled.
    """
    x, ok = _channel(values, valid)
    settings = {'method': method, 'longest': int(longest)}
    if method == 'leave':
        return Repaired(x, ok, Repair('interpolate', 0, settings=settings))
    if method != 'linear':
        raise ValueError(f'unknown fill {method!r}; a gap is filled by '
                         "'linear' or left by 'leave'")
    if pyroshock:
        raise ValueError('no gap in a pyroshock is filled')
    gaps = [g for g in runs_of(~ok) if g.length <= int(longest)
            and g.first > 0 and g.stop < x.size]
    out = _bridge(x, ok, gaps)
    good = ok.copy()
    for first, stop in gaps:
        good[first:stop] = True
    return Repaired(out, good, Repair(
        'interpolate', sum(g.length for g in gaps),
        runs=tuple((g.first, g.stop) for g in gaps), settings=settings))


def lines_drawn(repairs: Iterable[Repair], key: Sequence[str | None],
                samples: int) -> tuple[tuple[int, int], ...]:
    """The (first, stop) samples of one channel that straight lines stand in
    for after `repairs`, in the order they were made, where the channel is
    now: `align` moved those drawn before it. `key` is the channel's
    (`TimeHistory.channel_key`)."""
    runs: list[tuple[int, int]] = []
    for each in repairs:
        if tuple(each.key) != tuple(key):
            continue
        if each.kind == 'align':
            moved = int(each.settings['whole_samples'])
            runs = [(max(a - moved, 0), min(b - moved, samples)) for a, b in runs]
            runs = [(a, b) for a, b in runs if a < b]
        elif each.kind == 'interpolate':
            runs += [(int(a), int(b)) for a, b in each.runs]
    out: list[tuple[int, int]] = []
    for a, b in sorted(runs):
        if out and a < out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return tuple(out)


class FilledBands(NamedTuple):
    """What filling gaps did to a channel's autospectrum, band by band."""

    #: the (low, high) of each third octave, in Hz, and its level against the
    #: same channel without the frames filled, in dB
    bands: np.ndarray
    change_db: np.ndarray
    #: which changed by more than `BAND_DIFFERS_DB`, and more than twice as
    #: much as the frames left out would scatter it
    beyond: np.ndarray


def filled_bands(history: TimeHistory, mask: TimeMask, channel: int,
                 runs: Sequence[Sequence[int]], averaging: Averaging, *,
                 high: float | None = None) -> FilledBands | None:
    """A channel's autospectrum with `runs` filled against the one with the
    frames they touch left out, in third octaves from three lines up to
    `high` Hz (half the sample rate by default); None where fewer than
    `LEAST_FRAMES` whole frames are left. Both are averaged as `masked_psds`
    does, which reads the record a part at a time."""
    rate = mask.sample_rate
    used = replace(averaging, start=0.0, frames=1).filled(mask.samples, rate)
    without = mask.mark_runs(runs, 'gap', channel)
    if without.frame_starts(used.frame_length, used.hop, channel=channel).size < LEAST_FRAMES:
        return None
    (full, (as_filled,)), (part, (left,)) = (
        masked_psds(history, each, used, channels=[channel]) for each in (mask, without))
    lines = np.asarray(full.abscissa, dtype=float)
    space = float(lines[1])
    low, top = 3.0 * space, min(high or rate / 2.0, rate / 2.0)
    if not low < top:
        return None
    edges = octave_bands(low, top, 3)[2]
    at = np.searchsorted(edges, lines, side='right') - 1
    inside = (at >= 0) & (at < edges.size - 1) & (lines >= low) & (lines <= top)
    size = edges.size - 1
    count = np.bincount(at[inside], minlength=size)
    one, two = (np.bincount(at[inside], np.real(np.asarray(each.ordinate))[0][inside],
                            minlength=size) for each in (full, part))
    there = (count > 0) & (one > 0.0) & (two > 0.0)
    change = 10.0 * np.log10(one[there] / two[there])
    # the two averages share their whole frames, so only the frames between them scatter it
    fewer = max(1.0 / left.equivalent_frames - 1.0 / as_filled.equivalent_frames, 0.0)
    scatter = 10.0 / math.log(10.0) * np.sqrt(fewer / count[there])
    return FilledBands(np.stack([edges[:-1], edges[1:]], axis=1)[there], change,
                       (np.abs(change) > BAND_DIFFERS_DB) & (np.abs(change) > 2.0 * scatter))


def check_fill(history: TimeHistory, mask: TimeMask, channel: int,
               runs: Sequence[Sequence[int]], averaging: Averaging | None = None, *,
               high: float | None = None, record: int = 0, name: str = '',
               frames: bool = True) -> SpecifyFinding | None:
    """What straight lines across `runs`, the (first, stop) samples filled in
    a channel, did to it: a finding where one is longer than `FILL_SAMPLES`
    or they are more than `FILLED_SHARE` of the channel, else None.

    `history` and `mask` are as they are with the runs filled. The effect is
    measured on the record itself (`filled_bands`), up to `high` Hz. With
    `frames` False, or without an `averaging`, it is not: a shock has no
    frame without its gap to hold it against.
    """
    runs = [(int(first), int(stop)) for first, stop in runs]
    if not runs:
        return None
    rate = mask.sample_rate
    longest = max(stop - first for first, stop in runs)
    share = sum(stop - first for first, stop in runs) / mask.samples
    if longest <= FILL_SAMPLES and share <= FILLED_SHARE:
        return None
    facts: dict[str, Any] = {'gaps': len(runs), 'longest_s': longest / rate}
    effect = (f'A straight line stands in for {count_of(len(runs), "gap")}, '
              f'{digits(100.0 * share)} % of the channel, the longest '
              f'{digits(1e3 * longest / rate)} ms. It adds slow motion that the record did not '
              'have, so bands well below the strongest, and damage and shock spectra at low '
              'frequency, can read high. ')
    said = (filled_bands(history, mask, channel, runs, averaging, high=high)
            if frames and averaging is not None else None)
    where: tuple[tuple[float, float], ...] = ()
    if said is None:
        effect += ('What it did to this record is not known: too few whole frames remain to '
                   'measure it.')
    else:
        facts['compared_hz'] = [float(said.bands[0, 0]), float(said.bands[-1, 1])]
        effect += ('Against the spectrum of this channel with those frames left out, over '
                   f'{count_of(len(said.bands), "third octave")} from {hertz(*facts["compared_hz"])}, ')
        if said.beyond.any():
            most = int(np.argmax(np.where(said.beyond, np.abs(said.change_db), 0.0)))
            facts['largest_db'] = float(said.change_db[most])
            facts['largest_at_hz'] = math.sqrt(math.prod(said.bands[most]))
            where = _joined(said.bands[said.beyond])
            count = int(said.beyond.sum())
            effect += (f'{count} {agreeing(count, "differ")} by more than {BAND_DIFFERS_DB:g} dB, '
                       'this project\'s own mark and no standard\'s: '
                       f'{first_few([hertz(*each) for each in where], "stretches")}. The largest '
                       f'is {facts["largest_db"]:+.1f} dB at {hertz(facts["largest_at_hz"])}.')
        else:
            effect += (f'none differs by more than {BAND_DIFFERS_DB:g} dB, this project\'s own '
                       'mark and no standard\'s.')
    return SpecifyFinding.of(
        'gaps_filled', record=record, record_name=name, channel=channel,
        channel_name=_channel_names(history)[channel], measured=100.0 * share, unit='%',
        measure='of it filled', bands=where, effect=effect, facts=facts)


def replace_spikes(values: ArrayLike, runs: Sequence[Sequence[int]],
                   valid: ArrayLike | None = None, *,
                   widen: int = 0, pyroshock: bool = False) -> Repaired:
    """The (first, stop) `runs` a person has called spikes, replaced by a
    straight line between the samples either side. `widen` takes that
    many more samples each side, for a spike an anti-alias filter has
    spread. No spike in a `pyroshock` is replaced: what looks like one can
    be the shock."""
    if pyroshock:
        raise ValueError('no spike in a pyroshock is replaced')
    x, ok = _channel(values, valid)
    flags = np.zeros(x.size, dtype=bool)
    for first, stop in runs:
        if not 0 <= int(first) < int(stop) <= x.size:
            raise ValueError(f'samples {first} to {stop} are not a run of the '
                             'record')
        flags[max(int(first) - int(widen), 0):int(stop) + int(widen)] = True
    joined = runs_of(flags)
    out = _bridge(x, ok, joined)
    had = ok & flags
    return Repaired(out, ok | flags, Repair(
        'interpolate', int(np.count_nonzero(flags)), _change(x, out, had),
        tuple((r.first, r.stop) for r in joined),
        {'method': 'linear', 'widen': int(widen), 'of': 'spikes'}))


def _order(order: int) -> int:
    if not 0 <= int(order) <= TREND_ORDER:
        raise ValueError(f'a trend is a polynomial of order 0 to '
                         f'{TREND_ORDER}; a higher one starts to take out '
                         'motion')
    return int(order)


def remove_trend(values: ArrayLike, valid: ArrayLike | None = None, *,
                 order: int = 0) -> Repaired:
    """The mean (`order` 0, the default) or a least-squares polynomial of
    order up to 3 taken out of a channel, fitted to its valid samples."""
    x, ok = _channel(values, valid)
    order = _order(order)
    if np.count_nonzero(ok) <= order:
        raise ValueError(f'a trend of order {order} needs more than {order} '
                         'valid samples')
    curve = (np.full(x.size, x[ok].mean()) if order == 0
             else _trend(x, ok, order))
    out = x - curve
    return Repaired(out, ok, Repair(
        'detrend' if order else 'remove_mean', int(np.count_nonzero(ok)),
        _change(x, out, ok),
        settings={'order': order, 'mean': float(curve[ok].mean()),
                  'peak_to_peak': float(np.ptp(curve))}))


def high_pass(values: ArrayLike, sample_rate: float,
              valid: ArrayLike | None = None, *,
              corner: float | None = None, order: int = 4,
              pyroshock: bool = False, highest: float | None = None
              ) -> Repaired:
    """A channel high-passed with no phase shift, by the design of
    `core.filters`, near ten over the record's length unless `corner` is
    given in Hz.

    Across a gap the filter runs over a straight line, so that the slow
    drift it takes out carries through; the gap stays masked.

    A corner too high can hide a pyroshock's zero shift, which says the
    record is not to be used. With `pyroshock`, a corner over
    `core.shock_environment.highest_high_pass` is refused: 20 Hz or 0.1
    percent of `highest`, the highest frequency of interest in Hz,
    whichever is lower. The corner taken by default is held to it too.
    """
    from .filters import Filtering, design, threaded_sosfiltfilt

    x, ok = _channel(values, valid)
    rate = float(sample_rate)
    if np.count_nonzero(ok) < 2:
        raise ValueError('a channel with no valid samples has no trend to '
                         'filter')
    corner = 10.0 * rate / x.size if corner is None else float(corner)
    if pyroshock:
        from .shock_environment import highest_high_pass

        if highest is None:
            raise ValueError('state the highest frequency of interest: a '
                             'pyroshock\'s corner is held to a share of it')
        most = highest_high_pass(highest)
        if corner > most * (1.0 + 1e-9):
            raise ValueError(
                f'a shock read to {hertz(highest)} is high-passed at '
                f'{hertz(most)} or lower, not {hertz(corner)}: a higher corner '
                'can hide a zero shift')
    filtering = Filtering(low=corner, order=order)
    at = np.arange(x.size)
    bridged = np.interp(at, at[ok], x[ok])
    out = threaded_sosfiltfilt(design(filtering, rate), bridged[None, :])[0]
    out[~ok] = np.nan
    return Repaired(out, ok, Repair(
        'high_pass', int(np.count_nonzero(ok)), _change(x, out, ok),
        settings={'corner': corner, 'order': int(order),
                  'filter': filtering.describe()}))


def align(values: ArrayLike, skew: float, sample_rate: float,
          valid: ArrayLike | None = None, *, half_width: int = 32) -> Repaired:
    """A channel moved earlier by `skew` seconds, to line up with the one
    `estimate_skew` read it against. Move every channel of the late
    recorder alike.

    The whole samples are a shift; the rest is a windowed-sinc
    interpolation over `half_width` samples each side, flat in gain to
    about nine tenths of the Nyquist frequency at the default (this
    project's own). Samples within its reach of a masked one, or of the
    record's ends, are not valid after.
    """
    x, ok = _channel(values, valid)
    late = float(skew) * float(sample_rate)
    if not math.isfinite(late):
        raise ValueError('the skew is a number of seconds')
    whole = round(late)
    part = late - whole
    if abs(whole) >= x.size:
        raise ValueError('the skew is longer than the record')
    out, good = np.where(ok, x, 0.0), ok
    if abs(part) > 1e-6:
        reach = int(half_width)
        if reach < 4:
            raise ValueError('the interpolation needs four samples each side')
        if x.size <= 2 * reach + 1:
            raise ValueError(f'a record of {count_of(x.size, "sample")} is too short to '
                             f'interpolate over {reach} each side')
        taps = np.arange(-reach, reach + 1)
        shape = np.i0(8.0 * np.sqrt(np.clip(
            1.0 - ((taps + part) / (reach + 1)) ** 2, 0.0, None)))
        kernel = np.sinc(taps + part) * shape
        kernel /= kernel.sum()
        # out[n] = sum of x[n - k] kernel[k], which is x at n + part
        out = np.convolve(out, kernel, mode='same')
        good = np.convolve(ok.astype(float), np.ones(taps.size),
                           mode='same') > taps.size - 0.5
    moved, held = np.full(x.size, np.nan), np.zeros(x.size, dtype=bool)
    if whole >= 0:
        moved[:x.size - whole], held[:x.size - whole] = out[whole:], good[whole:]
    else:
        moved[-whole:], held[-whole:] = out[:whole], good[:whole]
    moved[~held] = np.nan
    both = ok & held
    return Repaired(moved, held, Repair(
        'align', int(np.count_nonzero(held)), _change(x, moved, both),
        settings={'skew_seconds': float(skew), 'whole_samples': whole,
                  'part_sample': part, 'half_width': int(half_width)}))


def with_repair(history: TimeHistory, mask: TimeMask | None, channel: int,
                repaired: Repaired) -> tuple[TimeHistory, TimeMask, Repair]:
    """(history, mask, repair) with one channel's repair put in: a new
    history, its mask, and the repair naming its channel and what it
    changed in the mask, for `masked_psds` to carry.

    Only the marks a repair answers come off, and only at the samples it
    replaced (`Repair.runs`): 'gap' and 'missing' where a gap was filled,
    'spike' where a spike was replaced. A sample that is also clipped, or
    that a person marked, stays masked. `align` moves the channel's marks
    with its samples. A sample the repair could not reach is masked as a
    gap.
    """
    from .data import TimeHistory
    from .filters import carrying_marks

    full = finite_mask(history, mask)
    full._rows(channel)
    out = carrying_marks(history, TimeHistory(
        history.abscissa, with_row(history, channel, repaired.values), **history.record_fields()))
    out.source = history.source
    repair, held = repaired.repair, full.codes_of(channel)
    if repair.kind == 'align':
        full = _moved(full, channel, repair.settings)
    elif repair.kind == 'interpolate':
        filled = np.zeros(full.samples, dtype=bool)
        for first, stop in repair.runs:
            filled[first:stop] = True
        full = full.clear(filled, channel, ('spike',) if repair.settings.get(
            'of') == 'spikes' else ('gap', 'missing'))
    full = full.mark(full.valid_of(channel) & ~repaired.valid, 'gap', channel)
    now = full.codes_of(channel)
    changed = {'cleared': held & ~now, 'marked': now & ~held}
    return out, full, replace(
        repair, channel=_channel_names(history)[channel],
        key=history.channel_key(channel),
        **{what: {reason: tuple((r.first, r.stop) for r in found)
                  for k, reason in enumerate(REASONS)
                  if (found := runs_of(codes & (1 << k)))}
           for what, codes in changed.items()})


def _moved(mask: TimeMask, channel: int, settings: Mapping[str, Any]
           ) -> TimeMask:
    """The mask with one channel's marks where `align` moved its samples,
    each spread over the reach of the interpolation."""
    whole, size = int(settings['whole_samples']), mask.samples
    reach = (int(settings['half_width'])
             if abs(settings['part_sample']) > 1e-6 else 0)
    out = mask.clear(np.ones(size, dtype=bool), channel)
    for reason in REASONS:
        runs = [(max(r.first - whole - reach, 0),
                 min(r.stop - whole + reach, size))
                for r in mask.runs(channel, reason)]
        out = out.mark_runs([r for r in runs if r[0] < r[1]], reason, channel)
    return out


# ---- the whole screen ---------------------------------------------------


@dataclass(frozen=True, eq=False)
class Screening:
    """What `screen` found.

    `records` are the records on their true time, with NaN where samples
    were lost: the ones to compute from, and the ones `masks` fit.
    A record whose times cannot be read, or that a check failed on, has
    None for its mask and no usable channel. `bands` holds each record's {channel: bands not valid}.
    `skipped` says which checks were not run, and why.
    `averagings` holds the averaging each record's checks were made with,
    laid over the whole of it (None for a record not screened), and
    `averaging_from` where it came from: 'given' to the screen, the
    record's own ('record'), or the 'default'. `readings` holds what each
    record's kurtosis and steady-level checks read of each channel.
    """

    findings: tuple[SpecifyFinding, ...]
    records: tuple[Any, ...]
    masks: tuple[TimeMask | None, ...]
    bands: tuple[dict[int, tuple[tuple[float, float], ...]], ...]
    skipped: tuple[str, ...] = ()
    averagings: tuple[Averaging | None, ...] = ()
    averaging_from: tuple[str | None, ...] = ()
    readings: tuple[tuple[dict[str, Any], ...], ...] = ()

    def usable(self, record: int = 0) -> list[int]:
        """The channels of a record that no finding rejects by default:
        what to pass `masked_cpsds` as its channels."""
        if self.masks[record] is None:
            return []
        out = {f.channel for f in self.findings if f.record == record
               and f.default_action == 'reject_channel'}
        return [i for i in range(self.records[record].num_records)
                if i not in out]

    def as_dict(self) -> dict[str, Any]:
        """The findings and the masks as JSON holds them, without the
        samples."""
        return {'findings': [f.as_dict() for f in self.findings],
                'masks': [None if m is None else m.as_dict()
                          for m in self.masks],
                'bands': [plain(b) for b in self.bands],
                'sources': [r.source for r in self.records],
                'skipped': list(self.skipped),
                'averagings': [None if a is None else {**plain(asdict(a)),
                                                       'from': source}
                               for a, source in zip(self.averagings,
                                                    self.averaging_from)]}


def _per_record(given: Any, count: int, what: str) -> list[Any]:
    """`given` as one entry per record."""
    if given is None:
        return [None] * count
    given = list(given)
    if len(given) != count:
        raise ValueError(f'{len(given)} {what} for {count_of(count, "record")}: give one '
                         'each, None where there is none')
    return given


def _not_screened(error: Exception, record: int, name: str) -> SpecifyFinding:
    """The finding that a check failed on a record."""
    return SpecifyFinding.of(
        'not_screened', record=record, record_name=name,
        effect=f'A check failed: {str(error).rstrip(".")}. Nothing about '
               'this record is known, and none of its channels is used.',
        details={'error': type(error).__name__},
        facts={'error': type(error).__name__})


#: the largest number a record can hold and be screened: the fourth power a kurtosis sums is of
#: any number of samples still a number under it. This project's own.
LARGEST = 1e60


def too_large(history: TimeHistory) -> str:
    """In words, the first sample of a record over `LARGEST` in size, which its statistics
    cannot be read with; '' where there is none."""
    for channel, first, values in rows_of(history).blocks():
        over = np.isfinite(values) & (np.abs(values) > LARGEST)
        if over.any():
            at = first + int(np.argmax(over))
            return (f'{history.response_dof[channel]} holds {digits(values[at - first])} at '
                    f'{digits(history.abscissa[at])} s, sample {at + 1:,}, and nothing over '
                    f'{LARGEST:.0e} in size can be screened')
    return ''


def _of_one_cause(found: Sequence[SpecifyFinding]) -> list[SpecifyFinding]:
    """Findings with the checks no piece of a channel is whole enough for as one, naming the
    channels and the checks: one cause, a sample lost in every frame, is one thing to settle."""
    short = [each for each in found if each.kind == 'not_checked'
             and each.details['check'] in ('kurtosis', 'steady level')]
    if len(short) < 2:
        return list(found)
    of_channel: dict[int | None, list[SpecifyFinding]] = {}
    for each in short:
        of_channel.setdefault(each.channel, []).append(each)
    alike: dict[tuple[str, ...], list[list[SpecifyFinding]]] = {}
    for own in of_channel.values():
        alike.setdefault(tuple(each.effect for each in own), []).append(own)
    made = []
    for of in alike.values():
        checks = ', '.join(each.details['check'] for each in of[0])
        facts = {key: value for each in of[0] for key, value in each.details['facts'].items()}
        channels = [own[0].channel for own in of]
        made.append(replace(
            of[0][0], channel=channels[0] if len(of) == 1 else None,
            channel_name=', '.join(own[0].channel_name for own in of),
            effect=' '.join(each.effect for each in of[0]),
            details={**of[0][0].details, 'check': checks, 'facts': {**facts, 'check': checks},
                     **({'alike': channels} if len(of) > 1 else {})}))
    at = next(k for k, each in enumerate(found) if each is short[0])
    kept = [each for each in found if not any(each is one for one in short)]
    return [*kept[:at], *made, *kept[at:]]


#: the checks `_screened` counts as it goes
CHECKS = 7


def _screened(history: TimeHistory, mask: TimeMask, *, known: TimeMask | None,
              averaging: Averaging | None, signal: str, full_scale: Any,
              quiet: Any, lowest_frequency: float | None, flat: int,
              record: int, name: str, ticker: Ticker, tests: int | None
              ) -> tuple[list[SpecifyFinding], TimeMask, dict[int, Any],
                         Averaging]:
    """(findings, mask, bands not valid, the averaging used) of one record
    on its true time."""
    where = {'record': record, 'name': name}
    found: list[SpecifyFinding] = []
    if known is not None:
        mask = mask.union(known)
    stretch = (quiet if quiet is not None
               and not hasattr(quiet, 'abscissa') else None)
    floor = {}
    found += check_gaps(history, mask, **where).findings
    clipped = check_clipping(history, mask, full_scale=full_scale,
                             signal='random' if signal == 'waveform' else signal, **where)
    ticker.tick()
    # clipping first, so a flat top is not called a held value
    missing = check_missing(history, mask.union(clipped.mask), flat=flat,
                            **where)
    ticker.tick()
    found += missing.findings + clipped.findings
    mask = mask.union(clipped.mask).union(missing.mask)
    event = mask if stretch is None else mask.mark_times([stretch])
    used = averaging if averaging is not None else history.averaging
    if used is None:
        used = Averaging(max(min(round(mask.sample_rate), mask.samples), 2),
                         overlap=0.5, window='hann')
    fits = used.frame_length <= mask.samples
    if fits:
        used = _spanning(used, mask.samples)
    if quiet is not None:
        try:
            said, floor = noise_floor(history, quiet, mask, used, **where)
        except ValueError as error:
            said = [_Read.of(history, mask, record, name).not_checked(
                'noise floor', None, str(error))]
        found += said
    found += check_levels(history, event, **where).findings
    ticker.tick()
    found += check_offset(history, event, signal=signal,
                          lowest_frequency=lowest_frequency,
                          **where).findings
    ticker.tick()
    if signal != 'transient':
        found += check_spikes(history, event, tests=tests, **where).findings
        ticker.tick()
        found += check_kurtosis(history, event, **where).findings
        ticker.tick()
    if signal in LEVEL_HOLDS:
        found += check_steady(history, event, tests=tests, **where).findings
        found = _of_one_cause(found)
        ticker.tick()
        rejected = {f.channel for f in found
                    if f.default_action == 'reject_channel'}
        usable = [i for i in range(history.num_records) if i not in rejected]
        if fits:
            found += check_averages(history, event, used, channels=usable,
                                    **where).findings
        else:
            found.append(_Read.of(history, event, record, name).not_checked(
                'averages', None, f'the record holds {count_of(mask.samples, "sample")} '
                f'and a frame {used.frame_length:,}', samples=mask.samples,
                frame=used.frame_length))
    return found, event, floor, used


def memory_to_screen(samples: int, channels: int, shared: int = 0) -> float:
    """About the most memory `screen` takes for a record, in bytes: the
    blocks it reads, and for each sample its time, the flags and codes of
    the channel at hand and the mask of every channel. A pair of channels
    asked about for a `shared` signal is held whole. Measured on records of
    40 s to 30 minutes and rounded up; this project's own."""
    return 2.0 ** 30 + samples * (24.0 + channels + (64.0 if shared else 0.0))


def memory_to_average(samples: int, channels: int, frame_length: int = 0,
                      cross: bool = False) -> float:
    """The same of `masked_psds`, or of `masked_cpsds` where `cross`: its
    matrix is held several times while it is averaged."""
    matrix = 16.0 * channels ** 2 * (frame_length // 2 + 1) if cross else 0.0
    return 2.0 ** 30 + samples * (16.0 + channels) + 6.0 * matrix


def screen(records: TimeHistory | Sequence[TimeHistory], *,
           averaging: Averaging | None = None, signal: str = 'random',
           names: Sequence[str] | None = None,
           full_scales: Sequence[ArrayLike | None] | None = None,
           losses: Sequence[Iterable[Sequence[int]] | None] | None = None,
           quiet: Sequence[Any] | None = None,
           masks: Sequence[TimeMask | None] | None = None,
           shared: Iterable[SharedSignal] = (),
           lowest_frequency: float | None = None,
           top_frequency: float | None = None, tests: int | None = None,
           flat: int = FLAT_SAMPLES, jump: float = JUMP,
           progress: Callable[[int, int], None] | None = None) -> Screening:
    """Every check, with its defaults, on every record.

    Lost, missing, flat and clipped samples go into the mask; spikes do
    not, since a person settles them. The checks that follow read only
    what is left. Every per-record argument is a list with an entry for
    each record, None where there is none. A record that cannot be screened
    is a finding only a person can settle, and the others are screened all
    the same.

    Parameters
    ----------
    records : TimeHistory or sequence of TimeHistory
        The records, each with its channels.
    averaging : Averaging, optional
        The frames the spectra will be averaged over, laid over the whole
        of each record. By default the record's own, or a second to a
        frame, Hann, half overlapped.
    signal : str, default 'random'
        One of `SIGNALS`. On transient data the spike, kurtosis, level
        and average checks are not run, and on a waveform to be played
        again the last two.
    names : sequence of str, optional
        What each record is called.
    full_scales : sequence, optional
        Per record, its channels' ranges as `check_clipping` takes them.
    losses : sequence, optional
        Per record, what its recorder says it lost, as
        `time_mask.grid_from_losses` takes it.
    quiet : sequence, optional
        Per record, its quiet stretch or a quiet record, as `noise_floor`
        takes it. A stretch is masked in the record for the reason
        'user': it is not the event.
    masks : sequence of TimeMask, optional
        Per record, samples already known not to be data, on the record's
        true time.
    shared : iterable of SharedSignal, optional
        The channels whose skew is to be read.
    lowest_frequency, top_frequency : float, optional
        The band of interest, in Hz.
    tests : int, optional
        How many channel records are tested for spikes and for a steady level
        together, of which these are some; by default the channels of these.
        `check_spikes` and `check_steady` allow for the number.
    flat, jump : optional
        As `check_missing` and `time_mask.grid_from_times` take them.
    progress : callable, optional
        Told ``(done, total)`` as the checks of each record are done
        (`core.progress`).

    Returns
    -------
    Screening
        The findings in record order, those of timing last.
    """
    _signal(signal)
    records = ([records] if hasattr(records, 'abscissa') else list(records))
    if not records:
        raise ValueError('no record to screen')
    count = len(records)
    names = ([f'record {k + 1}' for k in range(count)] if names is None
             else [str(n) for n in _per_record(names, count, 'names')])
    full_scales = _per_record(full_scales, count, 'sets of ranges')
    losses = _per_record(losses, count, 'lists of losses')
    quiet = _per_record(quiet, count, 'quiet stretches')
    masks = _per_record(masks, count, 'masks')
    found: list[SpecifyFinding] = []
    placed, made, bands, averagings, readings = [], [], [], [], []
    tests = sum(each.num_records for each in records) if tests is None else tests
    ticker = Ticker(progress)
    ticker.add(CHECKS * count)
    for k, history in enumerate(records):
        ticker.tick(CHECKS * k - ticker.done)
        said, mask, floor, used, read = [], None, {}, None, []
        try:
            if large := too_large(history):
                raise ValueError(large)
            history, mask = on_time_grid(history, losses=losses[k], jump=jump)
        except ValueError as error:
            said.append(SpecifyFinding.of(
                'time_order', record=k, record_name=names[k],
                effect=f'{str(error).rstrip(".")}. '
                'Nothing else about this record was checked.',
                facts={'error': type(error).__name__}))
        except Exception as error:   # noqa: BLE001
            # whatever is wrong with one record, the others' findings stand
            said.append(_not_screened(error, k, names[k]))
        else:
            telling, reading = _ON_BLOCK.set(lambda: ticker.tick(0)), _READINGS.set(read)
            try:
                said, mask, floor, used = _screened(
                    history, mask, known=masks[k], averaging=averaging,
                    signal=signal, full_scale=full_scales[k], quiet=quiet[k],
                    lowest_frequency=lowest_frequency, flat=flat, record=k,
                    name=names[k], ticker=ticker, tests=tests)
            except Cancelled:
                raise
            except Exception as error:   # noqa: BLE001
                said, mask = [_not_screened(error, k, names[k])], None
            finally:
                _ON_BLOCK.reset(telling)
                _READINGS.reset(reading)
        found += said
        placed.append(history)
        made.append(mask)
        bands.append(floor)
        averagings.append(used)
        readings.append(tuple(read))
    shared = list(shared)
    # a record that could not be read has a finding that says so
    unread = {k for k, mask in enumerate(made) if mask is None}
    for pair in shared:
        one, two = pair.first[0], pair.second[0]
        if {one, two} & unread:
            continue
        if (max(one, two) < count and min(one, two) >= 0 and not np.isclose(
                made[one].sample_rate, made[two].sample_rate, rtol=1e-6)):
            found.append(_Read.of(
                placed[two], made[two], two, names[two]).not_checked(
                'timing', None, f'{names[one]} is at '
                f'{made[one].sample_rate:g} samples a second and '
                f'{names[two]} at {made[two].sample_rate:g}', other=names[one],
                rates=[made[one].sample_rate, made[two].sample_rate]))
            continue
        found += check_timing(placed, [pair], made, names=names,
                              top_frequency=top_frequency)
    skipped = []
    if signal == 'transient':
        skipped.append('spikes, kurtosis, steady level and averages: they '
                       'assume a level that holds, and a transient has none')
    if signal == 'waveform':
        skipped.append('steady level and averages: the record is played as it was measured, '
                       'and nothing is averaged over it')
    if not any(q is not None for q in quiet):
        skipped.append('noise floor: no quiet stretch was named')
    if not shared:
        skipped.append('timing between channels: no shared signal was named')
    origin = [None if used is None else 'given' if averaging is not None
              else 'default' if record.averaging is None else 'record'
              for used, record in zip(averagings, placed)]
    return Screening(tuple(found), tuple(placed), tuple(made), tuple(bands),
                     tuple(skipped), tuple(averagings), tuple(origin), tuple(readings))
