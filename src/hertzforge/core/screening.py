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
the result lists them.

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
from q = 10 up, and the test is two-sided.

Defaults that say so are this project's own: no published value was found
for them, and each is an argument.

References
----------
The limits and the reverse arrangements test follow the first; the
estimators and their random errors are standard and are set out in the
others. A default taken from one names it where it is defined.

1. Himelblau, H., Wise, J. H., Piersol, A. G., & Grundvig, M. R. (1994).
   *Handbook for Dynamic Data Acquisition and Analysis*, IES-RP 012.1.
   Clipping (4.3.1), spikes beyond four standard deviations (4.3.3), the
   10 dB noise floor (4.5.2), trends (4.6.3), dropouts (4.6.4) and the
   reverse arrangements test (4.8).
2. Bendat, J. S., & Piersol, A. G. (2010). *Random Data: Analysis and
   Measurement Procedures*, 4th ed. Wiley. The reverse arrangements test,
   and the random error of a cross spectrum's phase.
3. Department of Defense (2019). *MIL-STD-810H, Environmental
   Engineering Considerations and Laboratory Tests*. Method 514.8,
   Annex F: at least 32 blocks in an average, half overlap where there
   are fewer, and a kurtosis read block by block.
4. Knapp, C. H., & Carter, G. C. (1976). "The Generalized Correlation
   Method for Estimation of Time Delay." *IEEE Transactions on Acoustics,
   Speech, and Signal Processing*, 24(4), 320-327.
   [doi:10.1109/TASSP.1976.1162830](https://doi.org/10.1109/TASSP.1976.1162830)
   The coherence weighting the delay between two channels is read with.
"""

from __future__ import annotations

import math
import warnings
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Any, NamedTuple

import numpy as np
from numpy.typing import ArrayLike

from .averaging import Averaging, line_correlation, statistical_dof
from .channel_health import channel_health
from .kurtosis import frame_kurtosis
from .overload import channel_overload
from .resample import alias_free_span
from .specify_findings import MOST_LISTED, SpecifyFinding, plain
from .time_mask import (
    FLAT_SAMPLES,
    JUMP,
    REASONS,
    TimeMask,
    coarse_clock,
    flat_samples,
    missing_samples,
    on_time_grid,
    runs_of,
)
from .time_statistics import RAIL_MARGIN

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

#: the chance that a Gaussian record with nothing wrong is reviewed for a
#: spike. Four standard deviations alone flags six samples of every
#: hundred thousand. This project's own.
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
#: the average then reads low. This project's own.
LOUDER_DB = 1.0

#: a phase error over this many degrees at the top frequency is reported.
#: This project's own.
PHASE_LIMIT_DEG = 5.0

#: the least coherence, or the least correlation of a shared event, a
#: delay is read from. This project's own.
SKEW_MATCH = 0.5

#: the longest gap `fill_gap` draws a line across, in samples. This
#: project's own.
FILL_SAMPLES = 4

#: what a record can be
SIGNALS = ('random', 'periodic', 'transient')

#: the bit a clipped sample is masked with
CLIPPED = np.uint8(1 << REASONS.index('clipped'))

# ---- findings -----------------------------------------------------------


class Checked(NamedTuple):
    """What a check returns: its findings, and the mask of the samples it
    says are not data (None for a check that masks nothing)."""

    findings: list[SpecifyFinding]
    mask: TimeMask | None = None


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
        return cls(history, _mask_for(history, mask), int(record), str(name))

    @property
    def rate(self) -> float:
        return self.mask.sample_rate

    def values(self, channel: int) -> np.ndarray:
        return np.real(np.asarray(self.history.ordinate[channel]))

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

    def not_checked(self, check: str, channel: int | None,
                    why: str) -> SpecifyFinding:
        """The finding that a check judged nothing, so that silence is
        never read as a pass."""
        return self.finding('not_checked', channel,
                            effect=f'The {check} check was not made: {why}.',
                            details={'check': check})


def _mask_for(history: TimeHistory, mask: TimeMask | None) -> TimeMask:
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
    unmarked = missing_samples(history.ordinate) & full.valid
    return full.mark(unmarked, 'missing') if unmarked.any() else full


# ---- checks: what is not data -------------------------------------------


def check_gaps(history: TimeHistory, mask: TimeMask | None = None, *,
               record: int = 0, name: str = '') -> Checked:
    """The gaps in a record already laid on its true time
    (`time_mask.on_time_grid`), whose mask holds them."""
    read = _Read.of(history, mask, record, name)
    gaps = runs_of(np.any(read.mask.codes & 1, axis=0))
    if not gaps:
        return Checked([], None)
    lost = sum(g.length for g in gaps)
    return Checked([read.finding(
        'gap', runs=gaps, measured=100.0 * lost / read.mask.samples,
        unit='%', measure='of the record lost',
        effect='A spectrum taken as if time ran on would hold a step at '
               'each gap, and every later sample at the wrong time.',
        details={'gaps': len(gaps), 'samples_lost': lost,
                 'longest_seconds': max(g.length for g in gaps) / read.rate})],
        read.mask)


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
    ordinate = np.real(np.asarray(history.ordinate))
    known = (np.zeros(ordinate.shape, dtype=bool) if mask is None
             else ~TimeMask.empty(read.mask.samples, read.rate,
                                  history.num_records,
                                  read.mask.start).union(mask).valid)
    health = {h.record: h for h in channel_health(ordinate)}
    out = TimeMask.empty(read.mask.samples, read.rate, history.num_records,
                         read.mask.start)
    found = []
    for i, row in enumerate(ordinate):
        said = health.get(i)
        if said is not None and (said.empty or said.dead):
            kind = 'empty' if said.empty else 'dead'
            found.append(read.finding(
                kind, i, measured=said.constant,
                measure='in SI at every sample' if said.dead else '',
                effect='The channel says nothing about the motion, and in a '
                       'matrix it would cost every frame or make the matrix '
                       'singular.'))
            out = out.mark(np.ones(row.size, dtype=bool),
                           'missing' if said.empty else 'flat', i)
            continue
        gone = ~np.isfinite(row) & ~known[i]
        if gone.any():
            runs = runs_of(gone)
            found.append(read.finding(
                'missing', i, runs=runs,
                measured=float(np.count_nonzero(gone)),
                unit='samples', measure='missing',
                effect='One missing value makes every line of its frame '
                       'missing.', details={'runs': len(runs)}))
            out = out.mark(gone, 'missing', i)
        still = flat_samples(row, flat)[0] & ~known[i]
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
                         'value': float(row[runs[0].first])}))
            out = out.mark(still, 'flat', i)
    return Checked(found, out)


def _piled(values: np.ndarray, width: float, least: int,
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
    center = float(np.median(values))
    found = []
    for sign in (1.0, -1.0):
        side = sign * (values - center)
        side = side[side >= 0.0]
        top = float(side.max()) if side.size else 0.0
        if not top > 0.0:
            continue
        distinct = np.unique(side)
        gaps = np.diff(distinct)
        gaps = gaps[gaps > 1e-9 * top]
        layer = max(width * top, float(gaps.min()) if gaps.size else 0.0)
        # half a count short of the next one down, so rounding cannot
        # move a level into its neighbor's layer
        edge = top - 0.5 * layer
        count = int(np.count_nonzero(side >= edge))
        if count < least:
            continue
        below = side[side < edge]
        layers = np.floor((edge - below) / layer).astype(np.int64)
        fullest = 0
        for reach in (0.2, 0.5, 1.0):
            near = layers[below >= (1.0 - reach) * top]
            if near.size:
                fullest = int(np.bincount(near).max())
                break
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
        row, ok = read.values(i), read.mask.valid[i]
        held = row[ok]
        if held.size < 2 or np.ptp(held) == 0.0:
            continue
        clipped = np.zeros(row.size, dtype=bool)
        scale = float(scales[i])
        details: dict[str, Any] = {}
        # the samples a pile is looked for among: one at the range, or past
        # it, would hide a pile below as the extreme it is not
        within = [ok]
        if np.isfinite(scale):
            over = channel_overload(np.where(ok, row, np.nan), read.rate, scale)
            details = {'full_scale': scale,
                       'peak_share': over.peak / scale}
            size = np.abs(row)
            at = ok & (size >= (1.0 - RAIL_MARGIN) * scale)
            if over.beyond:
                past = at & (size > (1.0 + RAIL_MARGIN) * scale)
                within.append(ok & ~past)
                found.append(read.finding(
                    'beyond_range', i, runs=runs_of(at),
                    measured=100.0 * over.peak / scale,
                    unit='%', measure='of the range at the largest peak',
                    limit=100.0,
                    effect='The range or the sensitivity stated is not the '
                           'one the record was taken with, so its scale is '
                           'in doubt.',
                    details={'samples': int(np.count_nonzero(at)),
                             'samples_past_it': int(np.count_nonzero(past))}))
            elif over.rail:
                clipped = at
            elif over.peak >= suspect * scale:
                near = ok & (size >= suspect * scale)
                found.append(read.finding(
                    'near_range', i, runs=runs_of(near),
                    measured=100.0 * over.peak / scale,
                    unit='%', measure='of the range at the largest peak',
                    limit=100.0 * suspect,
                    effect='If the input clipped, the peaks read low and the '
                           'high frequencies read high.',
                    details={'samples': int(np.count_nonzero(near))}))
            within.append(ok & ~at)
        for some in within:
            if not some.any():
                continue
            for sign, edge, _count in _piled(row[some], pile_width,
                                             pile_samples, pile_ratio):
                clipped |= some & (sign * row >= sign * edge)
        if not clipped.any():
            continue
        mean, std = float(held.mean()), float(held.std())
        level = float(np.min(np.abs(row[clipped] - mean))) / std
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
    block = min(max(int(block), 2), max(x.size, 2))
    count = max(x.size // block, 1)
    center, scale = np.full(count, np.nan), np.full(count, np.nan)
    index = np.minimum(np.arange(x.size) // block, count - 1)
    for k in range(count):
        held = x[k * block:(k + 1) * block if k < count - 1 else x.size]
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
    return center[index], widest[index]


def check_spikes(history: TimeHistory, mask: TimeMask | None = None, *,
                 block: int | None = None, sigmas: float = SPIKE_SIGMAS,
                 chance: float | None = SPIKE_CHANCE,
                 record: int = 0, name: str = '') -> Checked:
    """Samples far outside the record around them, for review.

    Each sample is held against the robust scale of its neighborhood
    (`local_scale`, over `block` samples; one second by default). The
    limit is `sigmas`, raised for a long record to the level a Gaussian
    record of its length passes with a probability of `chance`: a million
    samples hold about 63 beyond four standard deviations with nothing
    wrong. `chance=None` holds every record to `sigmas` as it stands.
    `details` gives the count beyond `sigmas` either way, beside the
    count a Gaussian record would hold.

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
    out = TimeMask.empty(read.mask.samples, read.rate, history.num_records,
                         read.mask.start)
    found = []
    for i in range(history.num_records):
        row, ok = read.values(i), read.mask.valid[i]
        n = int(np.count_nonzero(ok))
        if n < 2:
            continue
        center, scale = local_scale(row, ok, block)
        with np.errstate(divide='ignore', invalid='ignore'):
            far = np.where(ok & (scale > 0.0),
                           np.abs(row - center) / scale, 0.0)
        limit = float(sigmas)
        if chance is not None:
            limit = max(limit, float(norm.isf(float(chance) / (2.0 * n))))
        spikes = far > limit
        if not spikes.any():
            continue
        runs = runs_of(spikes)
        found.append(read.finding(
            'spike', i, runs=runs, measured=float(far.max()),
            unit='local standard deviations', measure='at the largest',
            limit=limit,
            effect='A false spike adds a floor across the whole band and '
                   'raises the kurtosis and the damage; a real one is part '
                   'of the environment.',
            details={'spikes': len(runs),
                     'longest_samples': max(r.length for r in runs),
                     'beyond_sigmas': int(np.count_nonzero(far > sigmas)),
                     'expected_beyond_sigmas':
                         float(2.0 * norm.sf(float(sigmas)) * n)}))
        out = out.mark(spikes, 'spike', i)
    return Checked(found, out)


# ---- checks: what is wrong with the data that are there -----------------


def _trend(values: np.ndarray, valid: np.ndarray, order: int) -> np.ndarray:
    """The least-squares polynomial of `order` through the valid samples,
    at every sample."""
    from numpy.polynomial import legendre

    # Legendre polynomials on -1 to 1 are nearly orthogonal over a
    # record, so the fit is as good at a million samples as at a hundred
    at = np.linspace(-1.0, 1.0, values.size)
    return legendre.legval(
        at, legendre.legfit(at[valid], values[valid], int(order)))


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
        row, ok = read.values(i), read.mask.valid[i]
        if np.count_nonzero(ok) < 10 * (order + 1):
            continue
        mean = float(row[ok].mean())
        curve = _trend(row, ok, order)
        std = float(np.std(row[ok] - curve[ok]))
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
        drift = float(np.std(curve[ok]))
        if drift > share * std:
            if not transient:
                given = {'default_action': 'high_pass' if wide else 'detrend'}
            found.append(read.finding(
                'trend', i, measured=drift / std,
                unit='standard deviations', measure='of slow trend',
                limit=share,
                bands=((0.0, corner),),
                effect='A trend fills the lowest lines and swamps a '
                       'displacement.',
                details={'order': order, 'peak_to_peak': float(np.ptp(curve))},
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
        if not read.mask.valid[i].any():
            continue
        starts = read.mask.frame_starts(length, length, channel=i)
        if not starts.size:
            found.append(read.not_checked(
                'kurtosis', i, f'no frame of {length} samples is whole'))
            continue
        row = read.values(i)
        each = frame_kurtosis(np.stack([row[a:a + length] for a in starts]))
        high = np.flatnonzero(each > limit)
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
        held = read.values(i)[read.mask.valid[i]]
        if held.size < 2 or not held.std() > 0.0:
            continue
        _dof, quantity, hint = history.channel_key(i)
        levels.setdefault((quantity, hint), []).append(
            (i, 20.0 * math.log10(float(held.std()))))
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


def steady_significance(count: int) -> float:
    """The significance the steady-level test is made at: 10 % under 20
    pieces, 5 % from 20 to 40, 2 % above (reference 1)."""
    return 0.10 if count < 20 else 0.05 if count <= 40 else 0.02


def check_steady(history: TimeHistory, mask: TimeMask | None = None, *,
                 piece: float | None = None,
                 significance: float | None = None,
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
    its `significance` says (`steady_significance` by default), so
    `details` gives the change of level in dB from the first third to the
    last, for the person who settles it.
    """
    from scipy.stats import norm

    read = _Read.of(history, mask, record, name)
    seconds = read.mask.samples / read.rate
    if piece is None:
        piece = max(min(1.0, seconds / 20.0), seconds / 100.0)
    length = int(piece * read.rate + 1e-6)
    found = []
    for i in range(history.num_records):
        if not read.mask.valid[i].any():
            continue
        starts = (read.mask.frame_starts(length, length, channel=i)
                  if length >= 2 else np.zeros(0, dtype=int))
        if starts.size < 10:
            found.append(read.not_checked(
                'steady level', i, f'{starts.size} pieces of {piece:.3g} s '
                'are whole, and it needs ten'))
            continue
        row = read.values(i)
        y = np.array([row[a:a + length].var() for a in starts])
        q = y.size
        alpha = (steady_significance(q) if significance is None
                 else float(significance))
        if not 0.0 < alpha < 1.0:
            raise ValueError('a significance is between 0 and 1')
        mean, variance = reverse_arrangements_moments(q)
        z = (reverse_arrangements(y) - mean) / math.sqrt(variance)
        limit = float(norm.isf(alpha / 2.0))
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
                   'part and over the quietest.',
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
        How many frames were averaged.
    frames_unmasked : int
        How many there would have been with nothing masked.
    equivalent_frames : float
        The frames that many independent ones are worth: half the
        statistical degrees of freedom (`averaging.statistical_dof`).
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
        said = (f'{self.frames} frame{"s" * (self.frames != 1)} over '
                f'{100.0 * self.share_used:.3g} % of the record')
        if self.repairs:
            said += (f', {len(self.repairs)} repair'
                     f'{"s" * (len(self.repairs) != 1)}')
        if any(self.bands_not_valid.values()):
            said += ', with bands not valid'
        return said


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


def _framed(history: TimeHistory, mask: TimeMask | None,
            averaging: Averaging | None, channels: Sequence[int] | None,
            together: bool) -> tuple[Any, Averaging, list[dict[str, Any]]]:
    """(a history holding each whole frame as a capture, the averaging
    that reads it, and per channel what it was cut from)."""
    from .data import Psd, TimeHistory

    if history.psd_type() is not Psd:
        raise ValueError('a target is what was asked for and has no gaps; '
                         'compute its spectrum with compute_psds')
    averaging = history.averaging if averaging is None else averaging
    if averaging is None:
        raise ValueError('state an averaging: the frame length, overlap and '
                         'window the spectrum is averaged with')
    rate, samples = history.sample_rate, len(history.abscissa)
    if not averaging.fits(samples, rate):
        raise ValueError(
            f'{averaging.frames} frames of {averaging.frame_length} samples '
            f'from {averaging.start:g} s do not fit in {samples} samples')
    mask = _mask_for(history, mask)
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
    cut: dict[Any, tuple[TimeMask, np.ndarray]] = {}
    rows, sources = [], []
    for k, i in enumerate(wanted):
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
        covered = np.zeros(samples, dtype=bool)
        for a in starts:
            covered[a:a + n] = True
        entry['used'] += int(np.count_nonzero(covered))
        entry['valid'] += int(np.count_nonzero(common.valid[0, first:stop]))
        entry['total'] += stop - first
        entry['longest'] = max([entry['longest'],
                                *(s.length for s in common.segments())])
        every = _spanning(averaging, samples).frames
        entry['available'] += (every if every <= averaging.frames else
                               int(common.frame_starts(n, hop).size))
        entry['more'] |= every > averaging.frames
        row = np.real(np.asarray(history.ordinate[i]))
        if starts.size < averaging.frames:
            laid = np.zeros(samples, dtype=bool)
            for a in first + hop * np.arange(averaging.frames):
                if not common.valid[0, a:a + n].all():
                    laid[a:a + n] = True
            # a clipped sample is there, and reads low
            there = ((mask.codes[k] & ~CLIPPED) == 0) & np.isfinite(row)
            center = float(np.mean(row[there])) if there.any() else 0.0
            for what, where in (('kept', covered), ('dropped',
                                                    laid & ~covered)):
                some = row[where & there] - center
                entry[what][0] += float(np.sum(some ** 2))
                entry[what][1] += int(some.size)
        rows += [row[a:a + n] for a in starts]
        sources += [i] * int(starts.size)
    for entry in held.values():
        if not entry['frames']:
            raise ValueError(
                (f'no frame of {n} samples is whole in every channel at once'
                 if together and len(wanted) > 1 else
                 f'no frame of {n} samples is whole in {entry["label"]}')
                + f': the longest valid stretch is {entry["longest"]}')
    frames = TimeHistory(
        history.abscissa[:n], np.asarray(rows),
        response_dof=[history.response_dof[i] for i in sources],
        ordinate_dim=[history.ordinate_dim[i] for i in sources],
        ordinate_unit=[history.ordinate_unit[i] for i in sources],
        dimension_hint=[history.dimension_hint[i] for i in sources])
    each = replace(averaging, frames=1, start=0.0)
    return frames, each, list(held.values())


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
        said = ', '.join(f'{v:.1f} dB in {name}' for name, v in louder.items())
        said = ('the frames left out were louder than the ones averaged, by '
                f'{said}: the spectrum reads low')
        notes += (said,)
    if head['more'] and head['available'] > head['frames']:
        said = (f'{head["frames"]} of the {head["available"]} whole frames '
                'the record holds were averaged: the averaging states '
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


def masked_psds(history: TimeHistory, mask: TimeMask | None = None,
                averaging: Averaging | None = None, *,
                channels: Sequence[int] | None = None, common: bool = False,
                repairs: Sequence[Repair] = (),
                bands: Mapping[int, Sequence[tuple[float, float]]] | None = None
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
    frames, each, entries = _framed(history, mask, averaging, channels, common)
    out = frames.compute_psds(each)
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


def masked_cpsds(history: TimeHistory, mask: TimeMask | None = None,
                 averaging: Averaging | None = None, *,
                 channels: Sequence[int] | None = None,
                 repairs: Sequence[Repair] = (),
                 bands: Mapping[int, Sequence[tuple[float, float]]] | None = None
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
    frames, each, entries = _framed(history, mask, averaging, channels, True)
    out = frames.compute_cpsds(each)
    used = history.averaging if averaging is None else averaging
    dof, lines = _worth(entries[0]['stretches'], used)
    out.statistical_dof = np.full(out.num_records, dof)
    out.line_correlation = lines
    out.source = history.source
    notes = ()
    if entries[0]['frames'] < len(entries):
        said = (f'{entries[0]["frames"]} frames for {len(entries)} channels: '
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

    def whole(among: Sequence[int], hop: int) -> int:
        return int(read.mask.common(among).frame_starts(
            n, hop, first=first, stop=stop).size)

    frames = whole(rows, averaging.hop)
    if frames >= least:
        return Checked([])
    half = replace(averaging, overlap=0.5).hop
    overlapped = whole(rows, half) if averaging.hop > half else frames
    details: dict[str, Any] = {'frame_length': n, 'half_overlap': overlapped}
    masked = [i for i in rows if not read.mask.valid[i].all()]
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
                else 'Each line of the spectrum scatters by about '
                     f'{100.0 / math.sqrt(frames):.0f} % of itself, and an '
                     'envelope of it reads high.'),
        details=details)])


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
    live = [i for i in range(history.num_records) if read.mask.valid[i].any()]
    if not live:
        return [], {}
    signal_mask, over = read.mask, _spanning(averaging, read.mask.samples)
    if hasattr(quiet, 'ordinate'):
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
    needed = 10.0 ** (margin_db / 10.0)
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
    changes, in seconds a second, where the record is long enough to
    tell, and `drift_error` its standard error; NaN where it is not.
    """

    seconds: float
    error: float
    match: float
    drift: float = float('nan')
    drift_error: float = float('nan')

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


def _phase_fit(first: np.ndarray, second: np.ndarray, valid: np.ndarray,
               rate: float, frame: int, match: float
               ) -> tuple[float, float, float] | None:
    """(delay in samples, its standard error, mean coherence) of the
    second channel against the first by a coherence-weighted fit of the
    cross spectrum's phase, or None where they do not match."""
    from .data import TimeHistory

    averaging = Averaging(frame, overlap=0.5, window='hann',
                          detrend='mean').filled(first.size, rate)
    whole = TimeMask(np.where(valid, 0, 1).astype(np.uint8), rate)
    if whole.frame_starts(frame, averaging.hop).size < 8:
        return None
    pair = TimeHistory(np.arange(first.size) / rate, np.stack([first, second]),
                       response_dof=['1X+', '2X+'])
    result = masked_cpsds(pair, whole, averaging)
    g11, g12, _g21, g22 = np.asarray(result.spectrum.ordinate)
    power = np.real(g11) * np.real(g22)
    with np.errstate(divide='ignore', invalid='ignore'):
        coherence = np.where(power > 0.0, np.abs(g12) ** 2 / power, 0.0)
    used = coherence >= match
    used[0] = False
    if not used.any():
        return None
    held = np.clip(coherence[used], 0.0, 1.0 - 1e-9)
    weights = held / (1.0 - held)
    turn = 2.0 * np.pi * np.asarray(result.spectrum.abscissa)[used] / rate
    # G12 is conj(X1) X2, so a second channel d samples late has a phase
    # of -turn d
    information = float(np.sum(weights * turn ** 2))
    delay = _delay_of(g12[used], turn, weights)
    # var(phase) = (1 - coh) / (2 n coh); the lines of a Hann window are
    # not independent, which widens it by their correlation
    spread = 1.0 + 2.0 * float(np.sum(result.spectrum.line_correlation[1:]))
    frames = result.quality[0].equivalent_frames
    return (delay, math.sqrt(spread / (2.0 * frames * information)),
            float(np.mean(held)))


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
    signal shared throughout, is the slope of the cross spectrum's phase,
    each line weighted by coherence / (1 - coherence), over the lines
    with a coherence of `match` or more. For an `event` it is the slope
    weighted by the size of the cross spectrum, and the two must
    correlate to `match` once aligned. A narrow band can put the peak a
    whole cycle out; share something broad.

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
        return Skew(between + delay / rate, float('nan'), abs(matched))
    a, b = _overlapping(a, b, late)
    valid = (a[1] > 0) & (b[1] > 0)
    if frame_length is None:
        frame_length = 2 ** int(np.clip(
            math.log2(max(a.shape[1] / 8.0, 64.0)), 6, 12))
    sign = np.sign(np.sum((a[0] * b[0])[valid])) or 1.0
    fit = _phase_fit(a[0], sign * b[0], valid, rate, int(frame_length), match)
    if fit is None:
        raise ValueError('the two channels do not share a signal: no line '
                         f'has a coherence of {match:g} over eight frames '
                         f'of {int(frame_length)} samples')
    delay, error, coherence = fit
    drift = drift_error = float('nan')
    third = a.shape[1] // 3
    ends = [_phase_fit(a[0][part], sign * b[0][part], valid[part], rate,
                       int(frame_length), match)
            for part in (slice(0, third), slice(a.shape[1] - third, None))]
    if None not in ends:
        apart = float(a.shape[1] - third)
        drift = (ends[1][0] - ends[0][0]) / apart
        drift_error = math.hypot(ends[0][1], ends[1][1]) / apart
    return Skew(between + (late + delay) / rate, error / rate, coherence,
                drift, drift_error)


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
    put right by a shift, and the default is then to drop the cross
    terms.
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
                first_valid=one.mask.valid[i], second_valid=two.mask.valid[j],
                first_start=one.mask.start, second_start=two.mask.start,
                event=pair.event)
        except ValueError as error:
            found.append(two.not_checked('timing', j, str(error)))
            continue
        top = (alias_free_span(one.rate) if top_frequency is None
               else float(top_frequency))
        phase = abs(skew.phase(top))
        seconds = min(one.mask.samples, two.mask.samples) / one.rate
        turned = 360.0 * top * abs(skew.drift) * seconds
        drifts = (turned > limit
                  and abs(skew.drift) > 4.0 * skew.drift_error)
        if phase <= limit and not drifts and not pair.responses:
            continue
        effect = ('Phase and coherence between the two are wrong by an '
                  'amount that grows with frequency; the levels are not '
                  'touched.')
        given: dict[str, Any] = {}
        if drifts:
            effect += (' The skew changes along the record, so no one shift '
                       'puts it right.')
            given['default_action'] = 'drop_cross_terms'
        if pair.responses:
            effect += (' It was read from the responses themselves, so it '
                       'can hold a real delay through the structure, and '
                       'aligning by it would take that delay out.')
            given.update(default_action='review', person_only=True)
        found.append(two.finding(
            'skew', j, measured=phase,
            unit='degrees', measure=f'of phase at {top:.4g} Hz', limit=limit,
            effect=effect, bands=((min(top * limit / phase, top)
                                   if phase > 0.0 else top, top),),
            details={**against, 'skew_seconds': skew.seconds,
                     'error_seconds': skew.error, 'match': skew.match,
                     'drift': skew.drift, 'drift_phase_degrees': turned,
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
        raise ValueError(f'{valid.size} flags for {values.size} samples')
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
    about half the reciprocal of the gap's length. `longest` is this
    project's own default. No gap in a `pyroshock` is filled.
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
                f'a pyroshock read to {highest:g} Hz is high-passed at '
                f'{most:g} Hz or lower, not {corner:g} Hz: a higher corner '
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
            raise ValueError(f'a record of {x.size} samples is too short to '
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

    full = _mask_for(history, mask)
    full._rows(channel)
    rows = np.array(np.real(history.ordinate), dtype=float)
    rows[channel] = repaired.values
    out = carrying_marks(history, TimeHistory(
        history.abscissa, rows, **history.record_fields()))
    out.source = history.source
    repair, held = repaired.repair, full.codes[channel].copy()
    if repair.kind == 'align':
        full = _moved(full, channel, repair.settings)
    elif repair.kind == 'interpolate':
        filled = np.zeros(full.samples, dtype=bool)
        for first, stop in repair.runs:
            filled[first:stop] = True
        full = full.clear(filled, channel, ('spike',) if repair.settings.get(
            'of') == 'spikes' else ('gap', 'missing'))
    full = full.mark(full.valid[channel] & ~repaired.valid, 'gap', channel)
    now = full.codes[channel]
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
    record's own ('record'), or the 'default'.
    """

    findings: tuple[SpecifyFinding, ...]
    records: tuple[Any, ...]
    masks: tuple[TimeMask | None, ...]
    bands: tuple[dict[int, tuple[tuple[float, float], ...]], ...]
    skipped: tuple[str, ...] = ()
    averagings: tuple[Averaging | None, ...] = ()
    averaging_from: tuple[str | None, ...] = ()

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
        raise ValueError(f'{len(given)} {what} for {count} records: give one '
                         'each, None where there is none')
    return given


def _not_screened(error: Exception, record: int, name: str) -> SpecifyFinding:
    """The finding that a check failed on a record."""
    return SpecifyFinding.of(
        'not_screened', record=record, record_name=name,
        effect=f'A check failed: {str(error).rstrip(".")}. Nothing about '
               'this record is known, and none of its channels is used.',
        details={'error': type(error).__name__})


def _screened(history: TimeHistory, mask: TimeMask, *, known: TimeMask | None,
              averaging: Averaging | None, signal: str, full_scale: Any,
              quiet: Any, lowest_frequency: float | None, flat: int,
              record: int, name: str
              ) -> tuple[list[SpecifyFinding], TimeMask, dict[int, Any],
                         Averaging]:
    """(findings, mask, bands not valid, the averaging used) of one record
    on its true time."""
    where = {'record': record, 'name': name}
    found: list[SpecifyFinding] = []
    if known is not None:
        mask = mask.union(known)
    stretch = (quiet if quiet is not None
               and not hasattr(quiet, 'ordinate') else None)
    floor = {}
    found += check_gaps(history, mask, **where).findings
    clipped = check_clipping(history, mask, full_scale=full_scale,
                             signal=signal, **where)
    # clipping first, so a flat top is not called a held value
    missing = check_missing(history, mask.union(clipped.mask), flat=flat,
                            **where)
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
    found += check_offset(history, event, signal=signal,
                          lowest_frequency=lowest_frequency,
                          **where).findings
    if signal != 'transient':
        for check in (check_spikes, check_kurtosis, check_steady):
            found += check(history, event, **where).findings
        rejected = {f.channel for f in found
                    if f.default_action == 'reject_channel'}
        usable = [i for i in range(history.num_records) if i not in rejected]
        if fits:
            found += check_averages(history, event, used, channels=usable,
                                    **where).findings
        else:
            found.append(_Read.of(history, event, record, name).not_checked(
                'averages', None, f'the record holds {mask.samples} '
                f'samples and a frame {used.frame_length}'))
    return found, event, floor, used


def screen(records: TimeHistory | Sequence[TimeHistory], *,
           averaging: Averaging | None = None, signal: str = 'random',
           names: Sequence[str] | None = None,
           full_scales: Sequence[ArrayLike | None] | None = None,
           losses: Sequence[Iterable[Sequence[int]] | None] | None = None,
           quiet: Sequence[Any] | None = None,
           masks: Sequence[TimeMask | None] | None = None,
           shared: Iterable[SharedSignal] = (),
           lowest_frequency: float | None = None,
           top_frequency: float | None = None,
           flat: int = FLAT_SAMPLES, jump: float = JUMP) -> Screening:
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
        and average checks are not run.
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
    flat, jump : optional
        As `check_missing` and `time_mask.grid_from_times` take them.

    Returns
    -------
    Screening
        The findings in record order, those of timing last.
    """
    _signal(signal)
    records = ([records] if hasattr(records, 'ordinate') else list(records))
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
    placed, made, bands, averagings = [], [], [], []
    for k, history in enumerate(records):
        said, mask, floor, used = [], None, {}, None
        try:
            history, mask = on_time_grid(history, losses=losses[k], jump=jump)
        except ValueError as error:
            said.append(SpecifyFinding.of(
                'time_order', record=k, record_name=names[k],
                effect=f'{str(error).rstrip(".")}. '
                'Nothing else about this record was checked.'))
        except Exception as error:   # noqa: BLE001
            # whatever is wrong with one record, the others' findings stand
            said.append(_not_screened(error, k, names[k]))
        else:
            try:
                said, mask, floor, used = _screened(
                    history, mask, known=masks[k], averaging=averaging,
                    signal=signal, full_scale=full_scales[k], quiet=quiet[k],
                    lowest_frequency=lowest_frequency, flat=flat, record=k,
                    name=names[k])
            except Exception as error:   # noqa: BLE001
                said, mask = [_not_screened(error, k, names[k])], None
        found += said
        placed.append(history)
        made.append(mask)
        bands.append(floor)
        averagings.append(used)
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
                f'{names[two]} at {made[two].sample_rate:g}'))
            continue
        found += check_timing(placed, [pair], made, names=names,
                              top_frequency=top_frequency)
    skipped = []
    if signal == 'transient':
        skipped.append('spikes, kurtosis, steady level and averages: they '
                       'assume a level that holds, and a transient has none')
    if not any(q is not None for q in quiet):
        skipped.append('noise floor: no quiet stretch was named')
    if not shared:
        skipped.append('timing between channels: no shared signal was named')
    origin = [None if used is None else 'given' if averaging is not None
              else 'default' if record.averaging is None else 'record'
              for used, record in zip(averagings, placed)]
    return Screening(tuple(found), tuple(placed), tuple(made), tuple(bands),
                     tuple(skipped), tuple(averagings), tuple(origin))
