"""Shock specifications from measured shocks.

**Finding the events.** `propose_events` reads a long record for the
transients in it and proposes each with why it was picked. It marks
nothing. The rule and its sizes (`FIND_WINDOW` and those after it) are this
project's own:

- the measure is the running rms of each acceleration channel over a short
  window, with the channel's offset and any slow drift taken out: the
  median of every half second, a straight line between them;
- the background is read off that measure over the whole record. Of its
  values in dB under their own median, the background is the middle of the
  closest-lying ones that make a quarter of the record, and its scatter is
  how close they lie. Shocks in less than half of the record are over the
  median, and a level held for less than a quarter of it is not the
  closest, so neither moves it. A stretch in which the samples never change
  is digital silence and no level of the article: it is left out of the
  background, unless no stretch between silences is longer than
  `LONG_EVENT`. Then the shocks themselves are all there is, and silence is
  the background they rise from;
- an event is where the measure rises over the background by 12 dB
  (`shocks.ARM`), or by four times the scatter where that is more, up to
  30 dB, and it lasts until the measure is back under half of that;
- it starts and ends at the first and the last sample larger than the
  samples of the rest of the record;
- stretches nearer than the least separation are one event, and one
  shorter than the least duration is listed as passed over.

A threshold or a background a person states is used as it is stated. A gap
is left out of the measure, a clipped sample is not, and an event that
touches either says so.

One level stands for the background of the whole record, and that is what
the rule cannot see past. Where the level changes for good, the louder part
is one long event, or, where it is most of the record, the background.
Where shocks follow each other so closely that little of the record is
between them, or the level wanders all the time, there is no background to
read. The reading then says that its background is not to be relied on
(`LOUD_SHARE`, `LOOSE_DB`). A drift that turns within a second or so is not
followed, and reads as level. Shocks between which the level does not fall
are one event, and nothing tells that there were several.

A shock specification derived from field data goes through seven steps,
and this module holds each as its own function, so a result can say
what was done at every one:

1. `check_event` reads one event of a record, channel by channel, for
   what makes a measured shock invalid. Each fault is a
   `SpecifyFinding` (`core.specify_findings`).
2. `reduce_event` computes the event's shock response spectra, positive,
   negative and maximax, with their parameters stated, and its effective
   durations (`effective_duration`).
3. `limit_across` takes the statistical limit over events and gauges
   (`core.field_limit`) and the plain envelope beside it.
4. `shape_srs` writes a rising slope, a knee and a plateau over the
   limit, `ShapedShock.with_margin` adds a margin, and
   `ShapedShock.specification` writes the `ShockSpecification` with the
   tolerance named.
5. `pseudo_velocity` and `against_sources` check what was written.
6. `synthesize_pulse` hands it to `core.shock_synthesis` and checks the
   pulse, spread in time to hold the data's duration when that is asked
   for; `replicate` returns the measured pulse conditioned instead.
7. `for_controls` holds one specification per control point, and says
   what such a set does not carry.

**What makes a measured shock invalid.** Each check is one that the
references give, with the value they give where they give one:

- *Missing samples.* Any inside the event's window reject the channel
  for that event. `salvage` fills a gap with a straight line only when
  it is shorter than half a period of the pulse's dominant frequency and
  away from the peak, and only when little is missing in all
  (`MISSING_SHARE`), and labels the record.
- *Clipping.* Any evidence of it rejects a transient. A peak at 95
  percent of the range is suspect. A flat top is looked for whether or
  not the range is known, which finds a signal clipped ahead of the
  recorder and misses one clipped ahead of a filter.
- *Zero shift.* The acceleration integrated once, raw, has to come back
  near zero (`core.shock_check`). A mean velocity larger than the
  peak-to-peak of the velocity's fluctuating part is invalid as well.
  The record is rejected, never corrected.
- *Noise.* An SRS line is valid when it stands 6 dB over the SRS of an
  equal length of the record ahead of the pulse.
- *Polarity.* The positive and the negative SRS of a sound record are
  similar. The references give no number; `POLARITY_DB` is this
  project's own. Agreement does not prove a record sound.

In a pyroshock no gap is filled and no spike replaced, however short:
what a line would be drawn over can be the shock. A high-pass is
allowed, as on any shock, up to the ceiling `highest_high_pass` gives.

**The two durations.** `effective_duration` reads the effective shock
duration Te, from the zero crossing before the record first rises over
its noise floor to the one after it last does, and the duration TE in
which the energy is concentrated, from the first to the last time the
magnitude is over the peak divided by a crest factor, 3 unless it is
stated or measured. The noise floor is read here as the largest
magnitude ahead of the pulse, one sample, so Te runs on to any later
peak of the noise that passes it. No check here holds a pulse to Te.

**The shape.** With the levels in dB over log frequency, the line is
min(P, C + s x): a slope s up to the knee and the plateau P after it.
It is lower everywhere for a lower P and a lower C, so for one slope the
least line that is nowhere under the limit has P at the limit's highest
level and C as low as the slope can touch the limit. A slope left free
is the one whose least line has the least area over the limit.

References
----------
The validity checks follow the second and the durations the first; the
tolerances are the values printed in the document named beside each. The
shaped line is worked out above.

1. MIL-STD-810H (2019), *Environmental Engineering Considerations and
   Laboratory Tests*, Method 516.8, Shock, and Method 517.3, Pyroshock:
   the velocity check, the spectrum's parameters, the effective
   durations and the tolerance on both.
2. Himelblau, H., Wise, J. H., Piersol, A. G., & Grundvig, M. R. (1994).
   *Handbook for Dynamic Data Acquisition and Analysis*, IES-RP 012.1.
   The clipping rules, and in its Appendix A the pyroshock rules on zero shift,
   noise and the high-pass corner.
3. NASA-STD-7003A (2011), *Pyroshock Test Criteria*. The test tolerance.
4. SMC-S-016 (2014), *Test Requirements for Launch, Upper-Stage and
   Space Vehicles*. The test tolerance, the least a shock limit may
   stand over the log mean, and the 50 in/s response velocity under which
   a shock is judged not to be damaging.
5. GSFC-STD-7000B (2021), *General Environmental Verification Standard*.
   The test tolerance.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, replace
from itertools import pairwise
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import ArrayLike

from .decibels import db_ratio
from .field_limit import (
    CONFIDENCE,
    COVERAGE,
    SAME_LEVEL_DB,
    FieldLimit,
    field_limit,
    gather,
    one_level_a_line,
)
from .mission import FREE, Acceptance, Margin, margin, one_preset
from .profile_shape import sourced_limit
from .ranges import as_shown, hertz, lasting
from .screening import finite_mask
from .shock_check import RETURN_SHARE, ShockCheck, check_shock
from .shocks import ARM, MERGE, MIN_DURATION, RELEASE, Shock
from .specify_findings import SpecifyFinding
from .srs import DEFAULT_Q, KINDS, octave_frequencies, peaks, spectra
from .stored_rows import samples, with_row
from .time_mask import TimeMask
from .time_statistics import RAIL_MARGIN
from .wording import Needs, agreeing, count_of

if TYPE_CHECKING:                                    # pragma: no cover
    from .data import ShockSpecification, Srs, TimeHistory, TransientSpecification
    from .shock_synthesis import ShockSynthesis

#: the running rms events are found on, in seconds, and how many steps it
#: moves by in that. This project's own: a few milliseconds of pulse fill
#: enough of it to be seen, and it holds a cycle of 100 Hz
FIND_WINDOW = 0.01
FIND_STEPS = 4

#: the share of the record its background is read from: of the values of the
#: running rms under their median, the closest-lying ones that make this
#: share. This project's own, chosen on synthetic records: a quantile with
#: the distance between two quantiles as its scatter fails where a change of
#: level falls between the two, and a smaller share takes narrow-band
#: vibration for shocks
BACKGROUND_SHARE = 0.25

#: how a background is read, as a step names it: `_background` over the whole
#: record. A step that names none read the quietest unbroken tenth, with the
#: channel's median over the record taken out
CLOSEST_QUARTER, QUIETEST_TENTH = 'closest_quarter', 'quietest_tenth'

#: the offset taken out before the running rms is the median of each stretch
#: this long, in seconds. This project's own: long against a shock, short
#: against a drift
OFFSET_WINDOW = 0.5

#: the share of the record in rises from which its background is said not to
#: be relied on, and the scatter in dB from which it is. This project's own:
#: narrow-band vibration from 20 Hz up scatters by about 7 dB. More than this is no
#: scatter about a level, and raises the threshold no further
LOUD_SHARE = 0.5
LOOSE_DB = 7.5

#: how many times the background's own scatter in dB the threshold is, at
#: least, so that vibration whose level wanders is not a row of shocks.
#: This project's own
SCATTERS = 4.0

#: kept ahead of an event and after it, in seconds. This project's own: a
#: quiet lead for an oscillator to start at rest in, and a cycle of 20 Hz
#: after the end for it to reach its peak in
EVENT_LEAD = 0.02
EVENT_TAIL = 0.05

#: the most rises under the threshold listed one by one for a channel, the
#: largest of them; the rest are counted. This project's own
MOST_PASSED = 50

#: an event's peak is read from the channel's mean over this long ahead of
#: it, in seconds, or from its median over the record where less than the
#: running rms's window is there. This project's own, chosen on synthetic
#: records: the record's own mean is off by a drift and by the shocks in it
OFFSET_LEAD = 0.1

#: an event longer than this, in seconds, is said to be long for a shock.
#: This project's own
LONG_EVENT = 1.0

#: points to an octave an SRS is reduced at: a sixth (reference 3 and 4)
#: or a twelfth (reference 1)
SPACINGS = (6, 12)

#: how far apart the positive and the negative SRS may be, in dB. This
#: project's own: the references ask that they be similar
POLARITY_DB = 6.0

#: how far an SRS line has to stand over the noise's, in dB (reference 2)
NOISE_DB = 6.0

#: the share of the range at which a peak is suspect (reference 2)
SUSPECT_SHARE = 0.95

#: the fewest equal samples at a peak read as a flat top. This project's
#: own: a smooth peak sampled evenly has at most two
FLAT_SAMPLES = 3

#: how far from the peak a gap has to be to be filled, in periods of the
#: dominant frequency. This project's own: the literature says "away
#: from the peak" and that no figure has been established
CLEAR_PERIODS = 2.0

#: the most of an event that may be missing in all and still be filled,
#: as a share of its window and of the pulse in it. This project's own,
#: and small: a gap is judged by its length, and many short ones can be
#: most of a stretch
MISSING_SHARE = 0.05

#: the pulse, for that share, is the stretch over the peak divided by
#: this. This project's own: low enough to hold the ringing that is read
_PULSE_CREST = 10.0

#: the peak over this is the level TE is read at (reference 1)
CREST = 3.0

#: the TE a laboratory pulse may have, as a share of the data's
#: (reference 1)
DURATION_RANGE = (0.8, 1.2)

#: Te when there is no data to read it from is this over the lowest
#: frequency of the spectrum (reference 1)
DEFAULT_PERIODS = 2.5

#: the ceiling on a shock's high-pass corner: this many Hz, or this share
#: of the highest SRS frequency if that is lower (reference 2)
HIGH_PASS_HZ = 20.0
HIGH_PASS_SHARE = 0.001

#: slopes the low end of an SRS is commonly written at, in dB per octave
#: (references 1 and 2 expect a measured one to rise at 6 to 12)
SLOPES = (6.0, 9.0, 12.0)

#: the response velocity under which reference 4 judges a shock not to
#: be damaging, and its unit
VELOCITY_LINE = 50.0
VELOCITY_UNIT = 'in/s'

#: the share of the window tapered at each end of a replicated pulse.
#: This project's own
TAPER = 0.05


@dataclass(frozen=True)
class ShockFloor:
    """The least a shock limit may stand over the log mean of its records.

    Attributes:
        name: What to choose it by.
        over_mean_db: The least, in dB.
        reference: The document that sets it.
    """

    name: str
    over_mean_db: float
    reference: str


#: the lower limits published standards set on a predicted shock, by the
#: name to choose one by. Each is a statistical limit over the log mean of
#: the records and not a workmanship spectrum: no document read here has one
#: for shock. None is applied unless asked for
SHOCK_FLOORS: dict[str, ShockFloor] = {each.name: each for each in (
    ShockFloor('SMC-S-016', 4.9, 'SMC-S-016 (2014), 3.28'),
)}

#: what a set of spectra, one per control point, does not say
SET_STATEMENT = (
    'Each specification is a spectrum at one control point. The timing and '
    'the coherence between control points are not carried: a set of pulses '
    'that meets every one of them can arrive in any order and any polarity. '
    'Replicate the simultaneous records where that matters.')


# ---- findings --------------------------------------------------------------


def timing_open(spec: ShockSpecification, name: str = '') -> list[SpecifyFinding]:
    """The finding that a specification's spectra, one per control channel,
    say nothing of the channels together; none for one channel."""
    channels = list(dict.fromkeys(str(dof) for dof in spec.response_dof))
    if len(channels) < 2:
        return []
    return [SpecifyFinding.of(
        'timing_open', record_name=name, channel_name=', '.join(channels),
        facts={'channels': channels},
        effect='A spectrum for each channel leaves the timing and the polarity between the '
               'channels unspecified. The pulses made here for it are centered on one instant '
               'with one polarity.')]


def _finding(kind: str, dof: str, *,
             where: tuple[float, float, str], size: tuple[float, str, str],
             effect: str, **given: Any) -> SpecifyFinding:
    """A finding on the channel at a DOF: `where` is (from, to, 's' or 'Hz')
    and `size` a value, its unit and what it is of."""
    span = ((float(where[0]), float(where[1])),)
    spans = {'times': span} if where[2] == 's' else {'bands': span}
    return SpecifyFinding.of(
        kind, channel_name=dof, measured=float(size[0]), unit=size[1],
        measure=size[2], effect=effect, **spans, **given)


def _positive(name: str, value: float) -> float:
    value = float(value)
    if not (np.isfinite(value) and value > 0.0):
        raise ValueError(f'{name} has to be a number above zero, not {value:g}')
    return value


def _runs(flags: np.ndarray) -> list[tuple[int, int]]:
    """[(first, last)] of each run of True, last exclusive."""
    edges = np.flatnonzero(np.diff(np.concatenate([[False], flags, [False]])
                                   .astype(int)))
    return [(int(a), int(b)) for a, b in zip(edges[::2], edges[1::2],
                                             strict=True)]


def dominant_frequency(values: ArrayLike, sample_rate: float) -> float:
    """The frequency a gap's length is judged against, in Hz: the peak of
    the amplitude spectrum, or the rms rate of change over 2π times the
    rms if that is higher.

    The second is the tone's own frequency for a tone, and 1/(2D) for a
    half-sine of length D, whose amplitude spectrum peaks at 0 Hz. The
    higher of the two is the shorter period, so the stricter rule.
    Samples that are not finite are left out. 0 for a channel that never
    moves.
    """
    x = np.asarray(values, dtype=float)
    held = np.isfinite(x)
    if held.sum() < 2:
        return 0.0
    filled = np.where(held, x, 0.0)
    power = float(np.mean(x[held] ** 2))
    steps = np.diff(x)
    steps = steps[np.isfinite(steps)]
    if power == 0.0 or not steps.size:
        return 0.0
    amplitude = np.abs(np.fft.rfft(filled))
    peak = float(np.argmax(amplitude)) * sample_rate / x.size
    rate = float(np.sqrt(np.mean(steps ** 2) / power)
                 * sample_rate / (2.0 * np.pi))
    return max(peak, rate)


def _gap_refusal(row: np.ndarray, rate: float, gap: tuple[int, int],
                 pyroshock: bool) -> str | None:
    """Why a gap (first, last sample, last exclusive) may not be filled,
    or None when it may."""
    if pyroshock:
        return 'no gap in a pyroshock is filled'
    first, last = gap
    if first == 0 or last == row.size:
        return 'the gap runs to the edge of the window'
    dominant = dominant_frequency(row, rate)
    if dominant == 0.0:
        return 'the channel never moves'
    # the time between the samples either side, the stretch nothing is
    # known of
    length = (last - first + 1) / rate
    if length >= 0.5 / dominant:
        return (f'the gap is {1e3 * length:.4g} ms and half a period of the '
                f'dominant {hertz(dominant)} is {500.0 / dominant:.4g} ms')
    peak = int(np.nanargmax(np.abs(row)))
    away = min(abs(first - peak), abs(last - 1 - peak)) / rate
    if away < CLEAR_PERIODS / dominant:
        return (f'the gap is {1e3 * away:.4g} ms from the peak, under '
                f'{CLEAR_PERIODS:g} periods of the dominant '
                f'{hertz(dominant)}')
    return None


def _shares(row: np.ndarray) -> tuple[float, float]:
    """The share of the window that is missing, and of the pulse in it."""
    gone = ~np.isfinite(row)
    at = np.arange(row.size)
    if gone.all() or not np.any(row[~gone]):
        return float(gone.mean()), float(gone.mean())
    whole = np.interp(at, at[~gone], row[~gone])
    first, last = effective_duration(whole, 1.0,
                                     crest=_PULSE_CREST).concentrated_span
    pulse = gone[int(np.floor(first)):int(np.ceil(last)) + 1]
    return float(gone.mean()), float(pulse.mean())


def _share_refusal(row: np.ndarray, most: float) -> str | None:
    """Why everything missing from a window is too much to fill, or None
    when it is not."""
    window, pulse = _shares(row)
    if max(window, pulse) <= most:
        return None
    return (f'{100.0 * window:.3g} % of the window and {100.0 * pulse:.3g} % '
            f'of the pulse are missing in all, over the {100.0 * most:g} % '
            'that may be filled')


@dataclass(frozen=True)
class ProposedEvent:
    """A transient found in a record, for a person or a rule to accept
    (`propose_events`).

    Attributes:
        start, stop: The event, in seconds from the record's start.
        lead, tail: What is kept ahead of it and after it, in seconds.
        peak: The largest magnitude in it, in m/s^2, over the channels that
            rose, each with its own offset taken out.
        peak_time: When, in seconds from the record's start.
        channel: The channel the peak is on.
        channels: Every channel that rose over its threshold.
        rise_db: The most the running rms rose over the background.
        why: Why it was picked, in words, and how its peak was read.
        against: What is said against it, each a finding; none for an
            event nothing is said against.
    """

    start: float
    stop: float
    lead: float
    tail: float
    peak: float
    peak_time: float
    channel: str
    channels: tuple[str, ...]
    rise_db: float
    why: str
    against: tuple[SpecifyFinding, ...] = ()
    #: what was taken out of the peak's channel before it was read, in m/s^2
    offset: float = 0.0

    @property
    def shock(self) -> Shock:
        """The window to mark: the event with its lead and its tail."""
        return Shock(self.start - self.lead,
                     self.stop - self.start + self.lead + self.tail)


@dataclass(frozen=True)
class ProposedEvents:
    """What `propose_events` found in a record.

    Attributes:
        events: The events proposed, in time order.
        passed: A sentence for each rise that was not proposed, and why:
            one over the threshold and too short, one that was not over the
            threshold but over the level an event ends at, and for a channel
            with none of those the largest there was. Over `MOST_PASSED` to a
            channel, the smaller are counted together.
        backgrounds: By channel, a dict of the background it was read
            against: `rms` in m/s^2 and `scatter_db`, `rise_db` and
            `release_db` the two thresholds over it, `threshold` the first
            in m/s^2 rms, `largest` the largest magnitude between the rises,
            `share_over` the share of the record over the threshold and
            `share_in_rises` the share in rises that reached it, and
            `floor_stated` and `threshold_stated`, whether each was stated
            and not read.
        notes: What else has to be said of the reading.
        readings: A sentence for each channel: its background, how it was
            read, its threshold and how much of the record is over it.
        findings: What is said against the reading itself, as a background
            not to be relied on.
        window: The length the running rms was read over, in seconds: the
            one asked for, to the nearest `FIND_STEPS` whole steps.
    """

    events: tuple[ProposedEvent, ...]
    passed: tuple[str, ...]
    backgrounds: dict[str, dict[str, Any]]
    notes: tuple[str, ...]
    readings: tuple[str, ...] = ()
    findings: tuple[SpecifyFinding, ...] = ()
    window: float = FIND_WINDOW


@dataclass(frozen=True)
class _Rise:
    """A channel's stretch over its release level, in samples."""

    first: int
    last: int
    top: float
    name: str


def _running_db(row: np.ndarray, held: np.ndarray, step: int) -> np.ndarray:
    """The running rms in dB over 1 m/s^2, a value every `step` samples
    over `FIND_STEPS` steps; NaN where under half of it is held."""
    count = -(-row.size // step)
    power, held_in = np.zeros(count * step), np.zeros(count * step)
    power[:row.size], held_in[:row.size] = np.where(held, row, 0.0) ** 2, held
    sums, counts = (np.convolve(each.reshape(count, step).sum(axis=1),
                                np.ones(FIND_STEPS))[FIND_STEPS - 1:]
                    for each in (power, held_in))
    enough = counts >= 0.5 * FIND_STEPS * step
    out = np.full(count, np.nan)
    # a hundred and twenty dB under the peak is silence, not a background
    least = max(float(np.max(np.abs(row[held]), initial=0.0)) ** 2 * 1e-12,
                np.finfo(float).tiny)
    out[enough] = 10.0 * np.log10(np.maximum(sums[enough] / counts[enough],
                                             least))
    return out


def _without_offset(row: np.ndarray, held: np.ndarray, rate: float
                    ) -> np.ndarray:
    """A channel with its offset and slow drift out: the median of each
    `OFFSET_WINDOW`, a straight line between their middles."""
    pieces = max(round(row.size / (OFFSET_WINDOW * rate)), 1)
    edges = np.linspace(0, row.size, pieces + 1).astype(int)
    at, middle = [], []
    for a, b in pairwise(edges):
        # a piece with little left of it would say little of the offset
        if 2 * np.count_nonzero(held[a:b]) >= b - a:
            at.append((a + b) / 2.0)
            middle.append(float(np.median(row[a:b][held[a:b]])))
    if not at:
        return row - np.median(row[held])
    return row - np.interp(np.arange(row.size), at, middle)


def _background(level: np.ndarray) -> tuple[float, float]:
    """The background in a running level in dB, and its scatter: of the
    values under the median, the closest-lying ones that make
    `BACKGROUND_SHARE` of them all, their median and their width. For a
    normal scatter those are the quarter between the first quartile and the
    median, 0.6745 standard deviations wide."""
    good = np.sort(level[np.isfinite(level)])
    low = good[:max(good.size // 2, 2)]
    count = min(max(int(np.ceil(BACKGROUND_SHARE * good.size)), 2), low.size)
    wide = low[count - 1:] - low[:low.size - count + 1]
    at = int(np.argmin(wide))
    return float(np.median(low[at:at + count])), float(wide[at] / 0.6745)


def _silence(row: np.ndarray, held: np.ndarray, step: int
             ) -> np.ndarray:
    """Which values of a channel's running level (`_running_db`) are of digital
    silence: samples that never change."""
    count = -(-row.size // step)
    most, least = np.full(count * step, -np.inf), np.full(count * step, np.inf)
    most[:row.size] = np.where(held, row, -np.inf)
    least[:row.size] = np.where(held, row, np.inf)
    most = np.concatenate([most.reshape(count, step).max(axis=1),
                           np.full(FIND_STEPS - 1, -np.inf)])
    least = np.concatenate([least.reshape(count, step).min(axis=1),
                            np.full(FIND_STEPS - 1, np.inf)])
    view = np.lib.stride_tricks.sliding_window_view
    # a window with no data at all is neither: its level is not a number
    return view(most, FIND_STEPS).max(axis=1) == view(least, FIND_STEPS).min(axis=1)


@dataclass(frozen=True)
class _Stated:
    """What was stated of the threshold and the background; None for each
    that is left to the rule."""

    rise_db: float | None
    threshold: float | None
    floor: float | None
    #: by channel, the backgrounds a step resolved, in place of all of it
    resolved: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    estimator: str = CLOSEST_QUARTER


def _rises(row: np.ndarray, held: np.ndarray, step: int, rate: float,
           name: str, stated: _Stated
           ) -> tuple[list[_Rise], dict[str, Any], list[_Rise]]:
    """The stretches of one channel over its threshold, its background, and
    each rise that was not over it: the largest there was, where none was
    over the release level."""
    older = stated.estimator == QUIETEST_TENTH
    silent = _silence(row, held, step)
    row = (row - np.median(row[held]) if older
           else _without_offset(row, held, rate))
    level = _running_db(row, held, step)
    if not np.isfinite(level).any():
        raise ValueError(f'{name} has no stretch of data to read')
    known = stated.resolved.get(name)
    # what is left between silences holds a background where it lasts
    lasts = any((b - a) * step > LONG_EVENT * rate
                for a, b in _runs(np.isfinite(level) & ~silent))
    middle, scatter = _background(np.where(silent, np.nan, level) if lasts else level)
    if known is not None:
        middle = 20.0 * float(np.log10(known['rms']))
        scatter = float(known['scatter_db'])
    elif stated.floor is not None:
        middle = 20.0 * float(np.log10(stated.floor))
    if known is not None:
        rise = float(known['rise_db'])
    elif stated.threshold is not None:
        rise = 20.0 * float(np.log10(stated.threshold)) - middle
    elif stated.rise_db is not None:
        rise = stated.rise_db
    else:
        # the scatter is the record's, and says nothing of a stated background
        rise = ARM if stated.floor is not None else max(
            ARM, SCATTERS * min(scatter, LOOSE_DB))
    release = (min(rise * RELEASE / ARM, rise) if known is None
               else float(known['release_db']))
    over = np.nan_to_num(level - middle, nan=-np.inf)
    runs = _runs(over > release)
    largest = (_largest_between(row, held, runs, np.where(silent & lasts, np.nan, level),
                                step) if known is None
               else float(known['largest']))
    out, missed = [], []
    rest, loud_windows = over.copy(), 0
    for a, b in runs:
        top = float(np.max(over[a:b]))
        begin, end = a * step, min((b - 1 + FIND_STEPS) * step, row.size)
        if top <= rise:
            missed.append(_Rise(begin, end, top, name))
            continue
        rest[a:b] = -np.inf
        loud_windows += b - a
        loud = begin + np.flatnonzero(held[begin:end]
                                      & (np.abs(row[begin:end]) > largest))
        if loud.size:
            # one that is up within a step of the record's first or last
            # sample is not known to begin or to end there
            opens, shuts = ((a == 0, b == level.size) if older else
                            (loud[0] < step, loud[-1] >= row.size - step))
            begin = 0 if opens else int(loud[0])
            end = row.size if shuts else int(loud[-1]) + 1
        out.append(_Rise(begin, end, top, name))
    if not missed and np.isfinite(rest).any():
        at = int(np.argmax(rest))
        missed.append(_Rise(at * step, (at + FIND_STEPS) * step,
                            float(rest[at]), name))
    searched = int(np.isfinite(level).sum())
    return out, {
        'rms': float(10.0 ** (middle / 20.0)), 'scatter_db': scatter,
        'rise_db': rise, 'release_db': release, 'largest': largest,
        'threshold': float(10.0 ** ((middle + rise) / 20.0)),
        'share_over': float(np.count_nonzero(over > rise) / searched),
        'share_in_rises': loud_windows / searched,
        'floor_stated': stated.floor is not None,
        'threshold_stated': (stated.threshold is not None
                             or stated.rise_db is not None),
        # said only of a record that has any
        **({'share_silent': float(np.count_nonzero(silent) / searched),
            'silence_is_background': not lasts} if silent.any() else {})}, missed


def _largest_between(row: np.ndarray, held: np.ndarray,
                     runs: Sequence[tuple[int, int]], level: np.ndarray,
                     step: int) -> float:
    """The largest magnitude the record has between its rises: what a sample
    of an event is told from the background by. One window in a thousand may
    hold a larger one, so that a lone spike does not cut every event short.
    Windows that share samples with a rise are not between them."""
    quiet = np.isfinite(level)
    for a, b in runs:
        quiet[max(a - FIND_STEPS, 0):b + FIND_STEPS] = False
    if not quiet.any():
        return 0.0                 # nothing to tell an event's ends by
    padded = np.zeros((level.size + FIND_STEPS - 1) * step)
    padded[:row.size] = np.where(held, np.abs(row), 0.0)[:padded.size]
    most = np.lib.stride_tricks.sliding_window_view(
        padded.reshape(-1, step).max(axis=1), FIND_STEPS).max(axis=1)
    return float(np.quantile(most[quiet], 0.999))


#: what a mask's reasons are called of an event
_NOT_DATA = {'gap': 'samples of time lost', 'missing': 'missing samples',
             'flat': 'samples in a flat run', 'clipped': 'clipped samples',
             'spike': 'samples in a spike', 'user': 'samples a person marked'}


def _read_as(name: str, background: Mapping[str, Any]) -> str:
    """How a channel's background and threshold were come by, in numbers."""
    said = f'{name}: background {background["rms"]:.4g} m/s² rms, '
    said += ('as stated' if background['floor_stated'] else
             f'scattered {background["scatter_db"]:.2f} dB, read from the running '
             'rms of the whole record as the closest-lying values under its '
             f'median that make {100.0 * BACKGROUND_SHARE:g} % of it')
    if background.get('share_silent') and not background['floor_stated']:
        said += (f', with {100.0 * background["share_silent"]:.3g} % of it digital silence, '
                 + ('which is its background' if background['silence_is_background']
                    else 'left out'))
    said += (f'; threshold {background["rise_db"]:.3g} dB over it, '
             f'{background["threshold"]:.4g} m/s² rms, ')
    if background['threshold_stated']:
        said += 'as stated'
    elif background['rise_db'] > ARM:
        said += (f'{SCATTERS:g} times the scatter'
                 if background['scatter_db'] <= LOOSE_DB else
                 'the most a scatter raises it to')
    else:
        said += "the rule's own"
    return (said + f'; {100.0 * background["share_over"]:.3g} % of the record is '
            'over the threshold')


def _not_steady(name: str, background: Mapping[str, Any],
                seconds: float) -> SpecifyFinding | None:
    """The finding that a background the rule read is not to be relied on,
    or None."""
    if background['floor_stated']:
        return None
    if background['share_in_rises'] >= LOUD_SHARE:
        size = (100.0 * background['share_in_rises'], '%', 'of the record, in rises')
        limit, why = 100.0 * LOUD_SHARE, 'Most of this record is over the threshold'
    elif background['scatter_db'] >= LOOSE_DB:
        size = (background['scatter_db'], 'dB', 'of scatter in the background')
        limit, why = LOOSE_DB, 'The level of this record holds steady nowhere'
    else:
        return None
    return _finding(
        'background_unsteady', name, where=(0.0, seconds, 's'), size=size,
        limit=limit, effect=f'{why}: the background is not to be relied on, and '
        'shocks may be missing or run together. State a background or a '
        'threshold, as an rms acceleration.')


def propose_events(history: TimeHistory, mask: TimeMask | None = None, *,
                   dofs: Sequence[str] | None = None,
                   rise_db: float | None = None, threshold: float | None = None,
                   floor: float | None = None,
                   separation: float = MERGE, shortest: float = MIN_DURATION,
                   longest: float = LONG_EVENT, lead: float = EVENT_LEAD,
                   tail: float = EVENT_TAIL, window: float = FIND_WINDOW,
                   resolved: Mapping[str, Mapping[str, Any]] | None = None,
                   estimator: str = CLOSEST_QUARTER
                   ) -> ProposedEvents:
    """The transients of a long record, each proposed with why.

    Nothing is marked and nothing is left out in silence: a rise too short
    is listed as passed over, and an event that touches samples that are
    not data is proposed with that said. The rule is in the module's
    notes; every default is this project's own.

    Parameters
    ----------
    history : TimeHistory
        The record, evenly sampled. Its acceleration channels are read.
    mask : TimeMask, optional
        Which samples are not data and why, a row per channel
        (`core.time_mask`). Samples that are not numbers are always out.
    dofs : sequence of str, optional
        Only the channels at these DOFs.
    rise_db : float, optional
        How far over the background an event rises, in dB. It ends when it
        is back under half of that. One stated is used as it is; left out it
        is 12 dB, or four times the background's scatter where that is more,
        up to 30 dB.
    threshold : float, optional
        The same as a level, in m/s^2 rms, in place of `rise_db`.
    floor : float, optional
        The background in m/s^2 rms, in place of the one read from the
        record. The scatter then raises no threshold.
    separation : float
        Events nearer than this, in seconds, are one.
    shortest, longest : float
        One shorter is passed over, and one longer is proposed with that
        said, both in seconds.
    lead, tail : float
        What is kept ahead of an event and after it, in seconds. Neither
        reaches into the next event or past the record.
    window : float
        The running rms's length in seconds. It is made of `FIND_STEPS`
        steps of whole samples, and the length used is in the result.
    resolved : mapping, optional
        `ProposedEvents.backgrounds` of an earlier reading. Its levels and
        thresholds are used as they are, whatever is stated: how a step run
        again gives what it gave.
    estimator : str
        What that reading was made with, `CLOSEST_QUARTER` or
        `QUIETEST_TENTH`. The second is only for a reading `resolved`.

    Returns
    -------
    ProposedEvents

    Raises
    ------
    ValueError
        For a record not evenly sampled or shorter than ten windows, one
        with no acceleration channel, a size that is not above zero, and a
        threshold stated both ways.
    """
    for what, value in (('rise', rise_db), ('threshold', threshold),
                        ('background', floor), ('separation', separation),
                        ('least duration', shortest),
                        ('longest duration', longest), ('window', window)):
        if value is not None:
            _positive(f'the {what}', value)
    if rise_db is not None and threshold is not None:
        raise Needs('the threshold is stated twice, in dB over the '
                    'background and as an rms level; state one', 'rise_db', 'threshold')
    if estimator not in (CLOSEST_QUARTER, QUIETEST_TENTH) or (
            estimator == QUIETEST_TENTH and not resolved):
        raise ValueError(f'no background is read by {estimator!r} here')
    stated = _Stated(rise_db, threshold, floor, resolved or {}, estimator)
    if not (np.isfinite(lead) and np.isfinite(tail) and min(lead, tail) >= 0.0):
        raise ValueError('the lead and the tail are seconds, zero or more')
    # its own check, in its own words: a record with jumps is refused
    rate = float(history.sample_rate)
    chosen = [i for i, dim in enumerate(history.ordinate_dim)
              if dim == 'acceleration'
              and (not dofs or str(history.response_dof[i]) in dofs)]
    if not chosen:
        raise ValueError('the record has no acceleration channel to read')
    # an event says its channel by name, so two of one name are refused
    _channels(history, [str(history.response_dof[i]) for i in chosen])
    size = len(history.abscissa)
    step = max(round(window * rate / FIND_STEPS), 1)
    if size < 10 * FIND_STEPS * step:
        # the most the running rms may be over here, cut to a hundredth of a millisecond
        most = int(1e4 * size / rate) / 1e5
        raise ValueError(
            f'the record is {lasting(size / rate)} long, too short: there is no background to '
            f'tell a '
            f'shock from. That takes at least {lasting(10 * FIND_STEPS * step / rate)}, ten times '
            f'the '
            f'{lasting(FIND_STEPS * step / rate)} the running rms is over. '
            + (f'Put {1e3 * most:.4g} ms or less under "Running rms over", or, if '
               if most >= 5e-4 and size >= 10 * FIND_STEPS else 'If ')
            + 'the record is one shock, mark it by hand with Shock Window')
    if mask is not None and (mask.samples != size
                             or mask.channels not in (1, history.num_records)):
        raise ValueError('the mask is not of this record')
    # on the record's own clock, whatever the mask's start
    known = finite_mask(history, None if mask is None
                        else mask.starting(float(history.abscissa[0])))
    names = [str(each) for each in history.response_dof]
    rises: list[_Rise] = []
    backgrounds, notes, passed = {}, [], []
    used = FIND_STEPS * step / rate
    if abs(used - window) > 0.05 * window:
        notes.append(
            f'The running rms is over {1e3 * used:.4g} ms and not the '
            f'{1e3 * window:.4g} ms asked for: it takes {FIND_STEPS} steps of '
            f'whole samples, and at {hertz(rate)} that is the nearest')
    under: list[list[_Rise]] = []
    lost_all = np.ones(size, dtype=bool)
    data: dict[int, np.ndarray] = {}
    quiet: set[int] = set()
    for i in chosen:
        # what was clipped or spiked was loud; what is lost or stuck is not
        # a level
        out = np.zeros(size, dtype=bool)
        for run in known.runs(i):
            if run.reason in ('gap', 'missing', 'flat'):
                out[run.first:run.stop] = True
        clipped = np.zeros(size, dtype=bool)
        for run in known.runs(i, 'clipped'):
            clipped[run.first:run.stop] = True
        row = samples(history, i)
        held = np.isfinite(row) & (~out | clipped)
        if held.sum() < 10 * FIND_STEPS * step:
            # a pulse calculated, or cleaned outside its event, is zero there: that is quiet
            still = np.zeros(size, dtype=bool)
            for run in known.runs(i, 'flat'):
                still[run.first:run.stop] = not np.any(row[run.first:run.stop])
            if (held | still).sum() >= 10 * FIND_STEPS * step:
                held |= still
                quiet.add(i)
                notes.append(f'{names[i]} is exactly zero over {lasting(int(still.sum()) / rate)}, '
                             'as a calculated or a cleaned record is. That is taken as quiet, '
                             'not as lost data')
        lost_all &= ~held
        data[i] = held
        if held.sum() < 10 * FIND_STEPS * step:
            notes.append(f'{names[i]} has too little data to read and was '
                         'not searched')
            continue
        found, background, missed = _rises(row, held, step, rate,
                                           names[i], stated)
        rises += found
        backgrounds[names[i]] = background
        under.append(missed)
        if background['rise_db'] > ARM and not background['threshold_stated']:
            notes.append(
                f'{names[i]}: the background scatters {background["scatter_db"]:.3g} '
                f'dB, so an event has to rise {background["rise_db"]:.3g} dB, '
                + (f'{SCATTERS:g} times that'
                   if background['scatter_db'] <= LOOSE_DB else
                   'the most a scatter raises it to')
                + f', and not {ARM:g} dB')
        if background['rise_db'] <= 0.0:
            notes.append(
                f'{names[i]}: the threshold stated is not over its background of '
                f'{background["rms"]:.4g} m/s² rms, so the background is in the '
                'events')
    if not backgrounds:
        longest_held = max(int(held.sum()) for held in data.values()) / rate
        most_held = int(1e4 * longest_held) / 1e5
        raise ValueError(
            f'the record is {lasting(size / rate)} long and {lasting(longest_held)} of it is data: '
            'the rest is flat or missing. Finding a shock against its background takes at least '
            f'{lasting(10 * FIND_STEPS * step / rate)} of data, ten times the '
            'stretch the running rms is over. '
            + (f'Put {1e3 * most_held:.4g} ms or less under "Running rms over", or mark'
               if most_held >= 5e-4 else 'Mark')
            + ' it by hand with Shock Window')
    lost = _runs(lost_all)
    if lost:
        notes.append(f'{lasting(sum(b - a for a, b in lost) / rate)} hold no data '
                     'on any channel and were not searched')
    groups: list[list[_Rise]] = []
    end = 0
    for each in sorted(rises, key=lambda r: (r.first, r.last)):
        between = lost_all[end:each.first]
        apart = (each.first - end) / rate
        if groups and (apart < separation or (between.size and
                                              between.mean() > 0.9)):
            groups[-1].append(each)
        else:
            groups.append([each])
        end = max(end, each.last)
    found_all, groups = groups, []
    for group in found_all:
        first, last = min(r.first for r in group), max(r.last for r in group)
        if (last - first) / rate < shortest:
            passed.append(
                f'{first / rate:.4f} s: {max(r.top for r in group):.2f} dB over '
                f'the background for {1e3 * (last - first) / rate:.3g} ms, '
                f'under the least duration of {1e3 * shortest:g} ms')
        else:
            groups.append(group)
    spans = [(min(r.first for r in group), max(r.last for r in group))
             for group in groups]
    events = []
    for k, (group, (first, last)) in enumerate(zip(groups, spans, strict=True)):
        before = (first - (spans[k - 1][1] if k else 0)) / rate
        after = ((spans[k + 1][0] if k + 1 < len(spans) else size) - last) / rate
        events.append(_proposed(
            lambda i: samples(history, i), names, data, known, backgrounds, group, first, last, rate,
            min(lead, before),
            min(tail, max(after - lead, 0.0) if k + 1 < len(spans) else after), longest,
            (lead, separation, FIND_STEPS * step, tail), size,
            spans[k - 1][1] if k else 0, quiet))
    windows = [(each.shock.start * rate, each.shock.stop * rate)
               for each in events]
    for missed in under:
        passed += _under_threshold(missed, windows, backgrounds, rate)
    if not events:
        notes.insert(0, 'No shock was found: the running level never rose '
                     'over its threshold for long enough')
    lowest = min(each['rise_db'] for each in backgrounds.values())
    notes.append(f'A shock whose running rms rises less than {lowest:.3g} dB over '
                 'the background is not proposed. Its rms over the window is '
                 'under its peak, so its peak stands further over')
    against = (_not_steady(name, each, size / rate)
               for name, each in backgrounds.items())
    return ProposedEvents(
        tuple(events), tuple(passed), backgrounds, tuple(notes),
        tuple(_read_as(name, each) for name, each in backgrounds.items()),
        tuple(each for each in against if each is not None), used)


def _offset_ahead(row: np.ndarray, held: np.ndarray, first: int, before: int,
                  least: int, rate: float) -> tuple[float, str]:
    """A channel's offset at an event that starts at sample `first`, the one
    before it over at `before`, and how it was read (`OFFSET_LEAD`)."""
    opens = max(first - round(OFFSET_LEAD * rate), before)
    ahead = row[opens:first][held[opens:first]]
    if ahead.size >= least:
        return float(np.mean(ahead)), (
            f'its mean over the {1e3 * (first - opens) / rate:.3g} ms ahead')
    return float(np.median(row[held])), 'its median over the record'


def _under_threshold(missed: Sequence[_Rise],
                     windows: Sequence[tuple[float, float]],
                     backgrounds: Mapping[str, Mapping[str, Any]], rate: float
                     ) -> list[str]:
    """A sentence for each rise of a channel that was under its threshold and
    is in no event another channel gave, in time order, the largest said to
    be that."""
    apart = [each for each in missed
             if not any(each.first < stop and each.last > start
                        for start, stop in windows)]
    largest = sorted(apart, key=lambda each: -each.top)
    out = [f'{(each.first + each.last) / 2.0 / rate:.4f} s: {each.name} rose '
           f'{each.top:.2f} dB, '
           + ('the largest rise under' if each is largest[0] else 'under')
           + f' its threshold of {backgrounds[each.name]["rise_db"]:.3g} dB'
           for each in sorted(largest[:MOST_PASSED], key=lambda each: each.first)]
    more = largest[MOST_PASSED:]
    if more:
        out.append(f'{more[0].name} rose {count_of(len(more), "more time")}, by '
                   f'{more[0].top:.2f} dB at most, under its threshold')
    return out


def _proposed(channel_of: Callable[[int], np.ndarray], names: Sequence[str],
              data: Mapping[int, np.ndarray],
              known: TimeMask, backgrounds: Mapping[str, Mapping[str, float]],
              group: Sequence[_Rise], first: int, last: int, rate: float,
              lead: float, tail: float, longest: float,
              asked: tuple[float, float, int, float], size: int, before: int,
              quiet: AbstractSet[int] = frozenset()) -> ProposedEvent:
    """One event with its peak, why it was picked and what is against it. `quiet` are the
    channels whose flat runs are read as quiet and not as lost."""
    chosen = list(data)
    at, channel, offset, read = first, chosen[0], 0.0, ''
    peak = -1.0
    # a channel that did not rise has no peak of this event
    risen = {each.name for each in group}
    for i in chosen:
        if names[i] not in risen:
            continue
        row = channel_of(i)
        level, how = _offset_ahead(row, data[i], first, before, asked[2], rate)
        piece = np.where(np.isfinite(row[first:last]),
                         np.abs(row[first:last] - level), -1.0)
        if piece.max() > peak:
            peak, at, channel = float(piece.max()), first + int(piece.argmax()), i
            offset, read = level, how
    top = max(group, key=lambda r: r.top)
    background = backgrounds[top.name]
    channels = tuple(dict.fromkeys(
        r.name for r in sorted(group, key=lambda r: names.index(r.name))))
    why = (f'The running rms of {top.name} rose {top.top:.2f} dB over its '
           f'background of {background["rms"]:.3g} m/s² rms, against '
           f'{background["rise_db"]:.3g} dB. Its peak is on {names[channel]}, read '
           f'with {offset:.4g} m/s² taken out, {read}')
    joined = [r for r in group if r.name == top.name]
    if len(joined) > 1:
        why += (f'. {count_of(len(joined), "rise")} nearer than {lasting(asked[1])}, or parted '
                'only by lost samples, are taken as one')
    if lead < asked[0]:
        why += (f'. Only {1e3 * lead:.3g} ms is kept ahead of it: the record or '
                'the event before is there')
    if tail < asked[3]:
        why += (f'. Only {1e3 * tail:.3g} ms is kept after it, of the '
                f'{1e3 * asked[3]:.3g} ms asked for: the record ends or the '
                'next event begins there. The low end of its spectrum may '
                'read low')
    against = []
    opens, shuts = max(round(first - lead * rate), 0), min(
        round(last + tail * rate), size)
    for i in chosen:
        for reason, said in _NOT_DATA.items():
            runs = [r for r in known.runs(i, reason)
                    if r.first < shuts and r.stop > opens]
            if not runs or (reason == 'flat' and i in quiet):
                continue
            count = sum(min(r.stop, shuts) - max(r.first, opens) for r in runs)
            against.append(SpecifyFinding.of(
                'event_cut', channel_name=names[i],
                times=tuple((max(r.first, opens) / rate, min(r.stop, shuts) / rate)
                            for r in runs[:20]),
                measured=float(count), measure=said,
                effect='The peak, the start or the end may be in them, so the '
                       'event as measured may not be the event as it was.',
                details={'reason': reason, 'runs': len(runs)}))
    if first <= 0 or last >= size:
        edge = 'begins' if first <= 0 else 'ends'
        against.append(_finding(
            'event_cut', names[channel], where=(first / rate, last / rate, 's'),
            size=(0.0, 's', f'between the event and where the record {edge}'),
            effect='The record does not hold all of it.'))
    length = (last - first) / rate
    if length <= longest and last - first > 0.5 * size:
        against.append(_finding(
            'event_fills', names[channel], where=(first / rate, last / rate, 's'),
            size=(length, 's', f'of the {lasting(size / rate)} recorded'),
            effect='Little of the record is beside it to read the background from, and shocks '
                   'that ride on it are not told apart.'))
    if length > longest:
        against.append(_finding(
            'event_long', names[channel], where=(first / rate, last / rate, 's'),
            size=(length, 's', f'of the {lasting(size / rate)} recorded'),
            limit=longest,
            effect='It is one long transient or a change of level, not a '
                   'short shock. Shocks that ride on it are not told apart. '
                   'Cut the record to that part to look for them.'))
    return ProposedEvent(
        start=first / rate, stop=last / rate, lead=lead, tail=tail, peak=peak,
        peak_time=at / rate, channel=names[channel], channels=channels,
        rise_db=top.top, why=why, against=tuple(against), offset=offset)


def find_gaps(values: ArrayLike, sample_rate: float, *, channel: str = '',
              start: float = 0.0, valid: ArrayLike | None = None,
              pyroshock: bool = False) -> list[SpecifyFinding]:
    """A finding for each run of missing samples in an event's window: a
    sample `valid` says is not data, or one that is not finite."""
    row, _held = _masked(values, valid)
    out = []
    missing = _runs(~np.isfinite(row))
    much = _share_refusal(row, MISSING_SHARE) if missing else None
    for gap in missing:
        first, last = gap
        why = ('no sample in the window is data'
               if last - first == row.size
               else _gap_refusal(row, sample_rate, gap, pyroshock) or much)
        out.append(_finding(
            'gap_in_pulse', channel,
            where=(start + first / sample_rate, start + last / sample_rate,
                   's'),
            size=((last - first) / sample_rate, 's', 'missing'),
            effect=f'{last - first} samples are missing inside the event, and the '
            'peak response may have been in them. '
            + (f'It cannot be filled: {why}.' if why else
               'It is short and away from the peak, so a straight line may '
               'be drawn across it and the record labeled.'),
            facts={'can_be_filled': not why}, actions=() if why else ('interpolate',)))
    return out


def _masked(values: ArrayLike, valid: ArrayLike | None
            ) -> tuple[np.ndarray, np.ndarray]:
    """(the samples with NaN where there is no data, which are data)."""
    row = np.array(np.real(np.asarray(values)), dtype=float).ravel()
    held = np.isfinite(row)
    if valid is not None:
        given = np.asarray(valid)
        if given.dtype != bool or given.shape != row.shape:
            raise ValueError(f'the validity is one boolean per sample: '
                             f'{given.dtype} of shape {given.shape} for '
                             f'{count_of(row.size, "sample")}')
        held &= given
    row[~held] = np.nan
    return row, held


def find_clipping(values: ArrayLike, sample_rate: float, *,
                  full_scale: float | None = None, channel: str = '',
                  start: float = 0.0, offset: float = 0.0
                  ) -> list[SpecifyFinding]:
    """Whether an event reached its range, or was cut off under it.

    With `full_scale`, the range either way in the units of `values`: a
    sample on it (within `time_statistics.RAIL_MARGIN`) is `clipped`,
    and a peak past `SUSPECT_SHARE` of it `near_range`. With or without
    one, since a signal can be clipped ahead of the recorder,
    `FLAT_SAMPLES` equal samples or more at a peak are a `flat_top`,
    unless they are the rounded top of a smooth peak: the top of a
    parabola that a converter's step holds level for n samples falls a
    few steps in the next n/2, and a clipped one falls at the slope it
    was cut at. A peak is read either way from `offset`, on a side that
    reaches at least half the larger side's excursion.
    """
    x = np.asarray(values, dtype=float)
    size = np.abs(x)
    if not x.size or not size.max() > 0.0:
        return []
    rejects = ('No data is recovered from a clipped signal: the peak is lost '
               'and false high-frequency content is added.')
    out = []
    ranged = full_scale is not None and bool(np.isfinite(full_scale))
    if ranged:
        full_scale = _positive('a full scale', full_scale)
        rail = np.flatnonzero(size >= (1.0 - RAIL_MARGIN) * full_scale)
        if rail.size:
            return [_finding(
                'clipped', channel,
                where=(start + rail[0] / sample_rate,
                       start + rail[-1] / sample_rate, 's'),
                size=(rail.size, 'samples', 'on the range'),
                effect=f'{count_of(rail.size, "sample", verb="are")} on the range. {rejects}',
                default_action='reject_channel', actions=())]
        share = float(size.max() / full_scale)
        if share >= SUSPECT_SHARE:
            at = start + int(np.argmax(size)) / sample_rate
            out.append(_finding(
                'near_range', channel, where=(at, at, 's'),
                size=(100.0 * share, '%', 'of the range at the largest peak'),
                limit=100.0 * SUSPECT_SHARE,
                effect=f'The peak is {100.0 * share:.1f} % of the range, close '
                'enough that it may have been limited.'))
    known = ('It is under the stated range, so it was cut off ahead of the '
             'recorder or the range is not the one stated.' if ranged else
             'The range is not known, so this is a sign and not a measurement '
             'of it.')
    moved = x - offset
    steps = np.abs(np.diff(x))
    if not np.any(steps > 0.0):
        return out
    step = float(steps[steps > 0.0].min())
    top = float(np.abs(moved).max())
    for sign in (1.0, -1.0):
        y = sign * moved
        if y.max() < 0.5 * top:
            continue
        for first, last in _runs(y == y.max()):
            count = last - first
            if count < FLAT_SAMPLES:
                continue
            half = (count - 1) / 2.0
            reach = round(half) + 1
            before, after = first - reach, last - 1 + reach
            if before < 0 or after >= y.size:
                continue
            fall = float(y.max() - max(y[before], y[after]))
            # half the run is under a step down; `reach` past its end is
            # (half + reach)/half times as far from the middle
            if fall <= step * (((half + reach) / half) ** 2 + 1.0):
                continue
            out.append(_finding(
                'flat_top', channel,
                where=(start + first / sample_rate,
                       start + (last - 1) / sample_rate, 's'),
                size=(count, 'samples', 'equal at the peak'),
                effect=f'{count_of(count, "equal sample")} at the peak, as a clipped signal has. '
                f'{known} {rejects}', facts={'range_stated': ranged}))
    return out


def _piece(row: np.ndarray, rate: float, channel: str) -> TimeHistory:
    from .data import TimeHistory

    return TimeHistory(np.arange(row.size) / rate, row[None, :],
                       response_dof=[channel or '1X+'],
                       ordinate_dim=['acceleration'])


def _swings_about(velocity: np.ndarray) -> float | None:
    """The velocity a record's last whole cycles swing about, or None when it
    does not swing at its end.

    The last quarter is read, and the last half when that holds no whole
    cycle. A drift crosses its own mean once and a held level hardly moves,
    so neither has a whole cycle in it.
    """
    for part in (4, 2):
        tail = velocity[-(velocity.size // part):]
        above = tail > tail.mean()
        ups = np.flatnonzero(above[1:] & ~above[:-1])
        if ups.size > 1:
            return float(tail[ups[0]:ups[-1]].mean())
    return None


def _ends_ringing(channel: str, found: Mapping[str, Any], end: float, about: float
                  ) -> SpecifyFinding:
    """The finding for a record cut while the structure still rings."""
    return _finding(
        'ends_ringing', channel, **found,
        effect='The record ends too soon: the structure is still ringing, so the velocity ends '
        f'at {end:.4g} m/s where it swings about {0.0 if abs(about) < 1e-3 * abs(end) else about:.4g}'
        ' m/s. Nothing shifted. What the record cuts off is missing from the spectrum, most at '
        'its low end: take a longer window, or a longer record.', facts={'swings_about': about})


def find_zero_shift(values: ArrayLike, sample_rate: float, *,
                    channel: str = '', start: float = 0.0,
                    known_change: float | None = None,
                    tolerance: float = RETURN_SHARE
                    ) -> tuple[list[SpecifyFinding], ShockCheck]:
    """Whether an event's velocity comes back, and the velocity check it
    was read from (`core.shock_check`).

    `values` is the acceleration in m/s² with the offset ahead of the
    pulse removed. Two readings, either of which is a finding:

    - The velocity ends further from zero than `tolerance` of its peak.
      The tolerance is `shock_check.RETURN_SHARE`, this project's own.
    - The mean velocity is larger than the peak-to-peak of the velocity's
      fluctuating part (the pyroshock rule of reference 2). The
      fluctuating part is read here as what a straight line fitted to the
      velocity leaves, since the slow trend of integrated noise is no
      part of it.

    A velocity still changing at the end is a `zero_shift`. One that
    holds a level is `net_velocity`: a drop's pulse does it and so does a
    shift that recovered, and only someone who knows the event can say
    which. `known_change`, the event's real velocity change in m/s,
    settles that: the end velocity is then invalid when it is more than
    two to one from it.

    A record that is cut while the structure still rings ends at whatever
    velocity the ringing had there. When the velocity the ringing swings
    about does come back (`_swings_about`), nothing shifted, and it is
    `ends_ringing`.
    """
    x = np.asarray(values, dtype=float)
    check = check_shock(_piece(x, sample_rate, channel),
                        shocks=[Shock(0.0, x.size / sample_rate)],
                        tolerance=tolerance)[0]
    v = check.velocity
    end = check.end_velocity
    found = {'where': (start, start + (x.size - 1) / sample_rate, 's'),
             'size': (end, 'm/s', 'at the end')}
    false_low = ('The spectrum is false at its low end, and imposing a zero '
                 'velocity does not correct it.')
    if known_change is not None:
        known_change = float(known_change)
        if not np.isfinite(known_change) or known_change == 0.0:
            raise ValueError('a known velocity change is a number other than '
                             'zero; leave it out when the event ends at rest')
        if 0.5 <= end / known_change <= 2.0:
            return [], check
        about = _swings_about(v)
        if about is not None and 0.5 <= about / known_change <= 2.0:
            return [_ends_ringing(channel, found, end, about)], check
        return [_finding(
            'zero_shift', channel, **found,
            effect=f'The velocity ends at {end:.4g} m/s and the event\'s own change '
            f'is {known_change:.4g} m/s, more than two to one apart. '
            f'{false_low}', facts={'known_change': known_change})], check
    t = np.arange(v.size) - (v.size - 1) / 2.0
    line = v.mean() + t * (t @ v) / (t @ t)
    swing = float(np.ptp(v - line))
    offset = abs(float(v.mean())) > swing * (1.0 + 1e-9)
    if not (check.flagged or offset):
        return [], check
    about = _swings_about(v)
    if check.flagged and about is not None and abs(about) <= tolerance * check.peak_velocity:
        return [_ends_ringing(channel, found, end, about)], check
    said = (f'The velocity ends at {end:.4g} m/s, '
            f'{100.0 * check.end_velocity_share:.0f} % of its peak')
    if check.drifting or offset:
        return [_finding(
            'zero_shift', channel, **found,
            effect=f'{said}'
            + (', and is still changing' if check.drifting else '')
            + (', and its mean is larger than its swing' if offset else '')
            + f'. {false_low}', facts={'share_of_peak': check.end_velocity_share,
                                       'drifting': check.drifting, 'offset': offset})], check
    return [_finding(
        'net_velocity', channel, **found,
        effect=f'{said}, and holds there. Either the event had that velocity change '
        'or the sensor shifted and came back; the record alone does not say.',
        facts={'share_of_peak': check.end_velocity_share})], check


def find_polarity_gap(positive: ArrayLike, negative: ArrayLike,
                      frequencies: ArrayLike, *, channel: str = '',
                      apart_db: float = POLARITY_DB,
                      valid: ArrayLike | None = None) -> list[SpecifyFinding]:
    """Whether the positive and the negative SRS are more than `apart_db`
    apart at any valid line, a sign of a zero shift or of a one-sided
    pulse, which the maximax SRS hides.

    It is a sign and not a verdict. Far below a pulse's own frequency an
    oscillator is driven through its damper by the base's velocity, which
    swings further one way than the other when the pulse decays fast, so
    a sound pulse can pass 6 dB there too. The finding is to be read with
    the frequency it is at and with the velocity.
    """
    apart_db = _positive('the dB apart', apart_db)
    f = np.asarray(frequencies, dtype=float)
    up, down = (np.asarray(v, dtype=float) for v in (positive, negative))
    top = max(float(up.max()), float(down.max()))
    if top <= 0.0:
        return []
    # an oscillator that never went one way has a level of zero there; a
    # floor 200 dB down keeps the difference a number
    floor = 1e-10 * top
    db = 20.0 * np.log10(np.maximum(up, floor) / np.maximum(down, floor))
    judged = np.ones(f.size, bool) if valid is None else np.asarray(valid, bool)
    over = judged & (np.abs(db) > apart_db)
    if not over.any():
        return []
    worst = int(np.argmax(np.where(over, np.abs(db), -np.inf)))
    lines = f[over]
    return [_finding(
        'polarity', channel, where=(lines[0], lines[-1], 'Hz'),
        size=(abs(db[worst]), 'dB', 'between the two spectra'), limit=apart_db,
        effect=f'The {"positive" if db[worst] > 0 else "negative"} SRS is '
        f'{abs(db[worst]):.2f} dB over the other at {hertz(f[worst])}, and '
        f'{int(over.sum())} of {count_of(int(judged.sum()), "line")} '
        f'{agreeing(int(over.sum()), "are")} more than {apart_db:g} dB apart. A zero shift does '
        f'this, and so does a '
        'one-sided pulse; read it with the velocity.',
        facts={'positive_over': bool(db[worst] > 0), 'at_hz': float(f[worst]),
               'lines': [int(over.sum()), int(judged.sum())]})]


def noise_valid(spectrum: ArrayLike, noise: ArrayLike,
                margin_db: float = NOISE_DB) -> np.ndarray:
    """Which SRS lines stand at least `margin_db` over the noise's."""
    shock, floor = (np.asarray(v, dtype=float) for v in (spectrum, noise))
    return (shock > 0.0) & (shock >= floor * db_ratio(margin_db, 20.0, 'the margin over the noise'))


# ---- durations -------------------------------------------------------------


@dataclass(frozen=True)
class EffectiveDuration:
    """An event's two effective durations, in seconds.

    Attributes:
        effective: Te, the whole of the shock over its noise floor. It
            changes with the noise: the floor is one stretch's largest
            sample, and any later peak of the noise over it lengthens Te.
            Read it as a rough length, and compare pulses by TE.
        concentrated: TE, the stretch over the peak divided by `crest`.
        effective_span, concentrated_span: Where each begins and ends, in
            seconds from the first sample read.
        peak: The largest magnitude.
        crest: The crest factor TE was read at.
        noise: The noise floor Te was read over.
        cut: Whether either runs to the edge of the samples read, so the
            real one is longer.
    """

    effective: float
    concentrated: float
    effective_span: tuple[float, float]
    concentrated_span: tuple[float, float]
    peak: float
    crest: float
    noise: float
    cut: bool

    def widest(self, lowest: float) -> float:
        """The longest TE reference 1 allows a pulse for a spectrum that
        starts at `lowest` Hz: TE and half a period of it."""
        return self.concentrated + 0.5 / _positive('the lowest frequency',
                                                   lowest)


def default_effective_duration(lowest: float) -> float:
    """Te where there is no record to read it from: 2.5 periods of the
    spectrum's lowest frequency."""
    return DEFAULT_PERIODS / _positive('the lowest frequency', lowest)


def effective_duration(values: ArrayLike, sample_rate: float, *,
                       noise: float = 0.0,
                       crest: float | str = CREST) -> EffectiveDuration:
    """Te and TE of one event (the module's text says how each is read).
    Te changes with the noise, by two or three to one on one pulse, and TE
    hardly does.

    Parameters
    ----------
    values : array-like
        The event, one channel, its offset removed.
    sample_rate : float
        Samples per second.
    noise : float, default 0
        The largest magnitude the record reaches without the shock.
    crest : float or 'measured', default `CREST`
        The crest factor. 'measured' reads it from the record, the peak
        over the rms within Te.

    Raises
    ------
    ValueError
        When no sample is over the noise, one is not finite, or the crest
        factor is not over 1.
    """
    from .shaker import finite

    x = finite(values, 'the event', 'a duration is not read across one')
    size = np.abs(x)
    noise = float(noise)
    over = np.flatnonzero(size > noise)
    if not over.size:
        raise ValueError('the event never rises over its noise floor, so it '
                         'has no duration')
    cut = False

    def crossing(at: int, step: int) -> float:
        """The zero crossing next to sample `at`, looking `step` way."""
        nonlocal cut
        while 0 <= at + step < x.size:
            a, b = x[at], x[at + step]
            if a == 0.0:
                return float(at)
            if a * b <= 0.0:
                return at + step * float(a / (a - b))
            at += step
        cut = cut or x[at] != 0.0
        return float(at)

    span = (crossing(int(over[0]), -1), crossing(int(over[-1]), 1))
    peak = float(size.max())
    if crest == 'measured':
        first, last = int(np.ceil(span[0])), int(np.floor(span[1]))
        crest = peak / float(np.sqrt(np.mean(x[first:last + 1] ** 2)))
    crest = float(crest)
    if not (np.isfinite(crest) and crest > 1.0):
        raise ValueError(f'a crest factor is over 1, not {crest:g}')
    level = peak / crest
    held = np.flatnonzero(size > level)

    def edge(at: int, step: int) -> float:
        """Where the magnitude passes `level` next to sample `at`."""
        nonlocal cut
        if not 0 <= at + step < x.size:
            cut = True
            return float(at)
        a, b = size[at], size[at + step]
        return at + step * float((a - level) / (a - b))

    core = (edge(int(held[0]), -1), edge(int(held[-1]), 1))
    return EffectiveDuration(
        effective=(span[1] - span[0]) / sample_rate,
        concentrated=(core[1] - core[0]) / sample_rate,
        effective_span=(span[0] / sample_rate, span[1] / sample_rate),
        concentrated_span=(core[0] / sample_rate, core[1] / sample_rate),
        peak=peak, crest=crest, noise=noise, cut=cut)


# ---- one event -------------------------------------------------------------


@dataclass(eq=False)
class ShockEvent:
    """One event of a record, checked and reduced.

    Attributes:
        name: What the event is called in a message and on its spectra.
        shock: Its window, or None for a table (`table_event`).
        dofs: The acceleration channels read.
        spectra: 'positive', 'negative' and 'maximax' `Srs`, a record per
            channel; NaN for a channel that could not be read.
        valid: Which lines stand over the noise, a row per channel.
        noise: The noise's maximax SRS, or None when there was no stretch
            ahead of the pulse to read.
        findings: Every fault found. `channel` is the record of the
            history, `channel_name` its DOF and `record_name` this event.
        durations: Te and TE per DOF, None for a channel not read.
        velocity: The velocity check per DOF, None the same and where it was
            not kept.
        settings: The parameters it was read with.
        not_judged: What could not be checked, in words, with why.
    """

    name: str
    shock: Shock | None
    dofs: list[str]
    spectra: dict[str, Srs]
    valid: np.ndarray
    noise: np.ndarray | None
    findings: list[SpecifyFinding]
    durations: dict[str, EffectiveDuration | None]
    velocity: dict[str, ShockCheck | None]
    settings: dict[str, Any]
    not_judged: list[str] = field(default_factory=list)

    @property
    def rejected(self) -> list[str]:
        """The channels with a finding whose default is to reject."""
        named = {f.channel_name for f in self.findings
                 if f.default_action == 'reject_channel'}
        return [d for d in self.dofs if d in named]

    def describe(self) -> str:
        """The spectra's parameters and the count of findings."""
        s = self.settings
        return (f'{self.name}: absolute acceleration SRS at Q = {s["q"]:g}, '
                f'1/{s["per_octave"]} octave from '
                f'{hertz(s["low"], s["high"])}; {count_of(len(self.dofs), "channel")}, '
                f'{len(self.rejected)} rejected, {count_of(len(self.findings), "finding")}')


def _validity(valid: ArrayLike | None, shape: tuple[int, int]) -> np.ndarray:
    if valid is None:
        return np.ones(shape, bool)
    given = np.asarray(valid)
    if given.dtype != bool or given.shape not in (shape, shape[1:]):
        raise ValueError('the validity is boolean, one per sample or one per '
                         f'channel and sample {shape}, not {given.dtype} '
                         f'{given.shape}')
    return np.broadcast_to(given, shape)


def _channels(history: TimeHistory,
              dofs: Sequence[str] | None) -> list[int]:
    """The acceleration records to read, one to a DOF."""
    from .shaker import acceleration_channel

    if dofs is not None:
        if not len(dofs):
            raise ValueError('name at least one DOF')
        chosen = [acceleration_channel(history, str(d)) for d in dofs]
    else:
        acceleration_channel(history)
        chosen = [i for i in range(history.num_records)
                  if history.ordinate_dim[i] == 'acceleration']
    named = [str(history.response_dof[i]) for i in chosen]
    # over every record, or a DOF asked for by name reads the first of two
    held = [str(history.response_dof[i]) for i in range(history.num_records)
            if history.ordinate_dim[i] == 'acceleration']
    twice = sorted({d for d in named if max(named.count(d),
                                            held.count(d)) > 1})
    if twice:
        raise ValueError(f'{", ".join(twice)} names more than one '
                         'acceleration channel; an event is read one to a '
                         'DOF. Give each a DOF of its own with Rename DOF')
    return chosen


def _window(history: TimeHistory, shock: Shock) -> tuple[int, int]:
    samples = len(history.abscissa)
    first, last = shock.bounds(history.sample_rate)
    if last > samples:
        raise ValueError(f'the event ends at {shock.stop:g} s and the record '
                         f'at {samples / history.sample_rate:g} s')
    return first, last


def _quiet(history: TimeHistory, shock: Shock,
           noise: Shock | None) -> tuple[int, int]:
    """The stretch ahead of the event read as noise: the one given, or as
    much as the event is long, no further back than the event before."""
    first, last = _window(history, shock)
    if noise is not None:
        low, high = _window(history, noise)
        if high > first:
            raise ValueError('the noise stretch has to end before the event '
                             'begins')
        return low, high
    rate = history.sample_rate
    earlier = [s.bounds(rate)[1] for s in (history.shocks or ())
               if s.bounds(rate)[1] <= first]
    return max(first - (last - first), max(earlier, default=0), 0), first


#: the findings that say a peak was lost
CUT_OFF = ('clipped', 'flat_top')


def _own(label: str, given: Any, names: Sequence[str]) -> dict[str, Any]:
    """What is given for each DOF of `names`: one value for all of them,
    or a mapping, None for one it does not name."""
    if not isinstance(given, Mapping):
        return dict.fromkeys(names, given)
    if set(given) - set(names):
        raise ValueError(f'a {label} is given for '
                         f'{", ".join(sorted(set(given) - set(names)))}, '
                         'which is not a channel read here')
    return {name: given.get(name) for name in names}


def _checked_acceptance(acceptance: Any) -> Acceptance | None:
    if acceptance is None or isinstance(acceptance, Acceptance):
        return acceptance
    raise ValueError('an acceptance is an Acceptance naming who accepted, '
                     f'not {acceptance!r}')


#: samples ahead of the pulse needed to read a noise floor from. This
#: project's own
_FEWEST_QUIET = 16


#: the bytes a sample of an event takes while one channel of it is checked and its spectra are
#: read, and those its velocity check keeps for each channel. The first is rounded up from
#: events of 4 to 12 million samples of 1 to 12 channels, which took 80 to 123; this project's own
BYTES_READ, BYTES_KEPT = 130.0, 16.0


def memory_to_reduce(samples: int, channels: int, events: Sequence[int],
                     curves: bool = True) -> float:
    """About what `reduce_event` takes over the events of a record, in bytes,
    without what the record itself does.

    Parameters
    ----------
    samples : int
        The samples of the record, one channel's.
    channels : int
        The channels read.
    events : sequence of int
        The samples of each event.
    curves : bool, default True
        Whether every event's velocity checks are kept.

    Returns
    -------
    float
    """
    held = BYTES_KEPT * channels * sum(events) if curves else 0.0
    return 2.0 ** 30 + samples * (8.0 + channels) + BYTES_READ * max(events, default=0) + held


def reduce_event(history: TimeHistory, shock: Shock, *, per_octave: int,
                 q: float = DEFAULT_Q, low: float | None = None,
                 high: float | None = None, name: str = 'shock',
                 dofs: Sequence[str] | None = None,
                 valid: ArrayLike | TimeMask | None = None,
                 noise: Shock | None = None,
                 full_scale: float | Mapping[str, float] | None = None,
                 known_change: float | Mapping[str, float] | None = None,
                 polarity_db: float = POLARITY_DB,
                 noise_db: float = NOISE_DB,
                 return_share: float = RETURN_SHARE,
                 crest: float | str = CREST,
                 pyroshock: bool = False,
                 curves: bool = True) -> ShockEvent:
    """Check one event of a record and compute its spectra.

    The mean of the stretch ahead of the pulse is each channel's zero,
    taken off before the velocity and the spectra are read; nothing else
    is done to the data.

    Parameters
    ----------
    history : TimeHistory
        The record; its declared acceleration channels are read.
    shock : Shock
        The event's window (`shocks.find`).
    per_octave : int
        6 or 12 lines to an octave (`SPACINGS`).
    q : float, default 10
        The oscillator's amplification.
    low, high : float, optional
        The band in Hz. One over the window's length (at least 1 Hz), and
        a tenth of the sample rate, when omitted. Give the same band for
        every event a limit is to be taken over.
    name : str
        What to call the event.
    dofs : sequence of str, optional
        The channels to read; every one when omitted.
    valid : array-like of bool or TimeMask, optional
        Which samples are data, one per sample or per channel and sample.
        A sample that is not finite never is.
    noise : Shock, optional
        The quiet stretch; as much as the event is long, right ahead of
        it, when omitted.
    full_scale : float or mapping, optional
        The range either way in m/s², or one per DOF.
    known_change : float or mapping, optional
        The event's own velocity change in m/s, or one per DOF.
    polarity_db, noise_db, return_share, crest
        The settings of `find_polarity_gap`, `noise_valid`,
        `find_zero_shift` and `effective_duration`.
    pyroshock : bool, default False
        No fill is offered for a gap.
    curves : bool, default True
        Whether each channel's velocity check is kept. It holds the velocity
        and the displacement at every sample, so that of a long event of
        many channels is most of the memory the event takes.

    Returns
    -------
    ShockEvent
    """
    if isinstance(per_octave, bool) or per_octave not in SPACINGS:
        raise ValueError(f'an SRS is reduced at 1/6 or 1/12 octave, not '
                         f'{per_octave!r} points to the octave')
    from .data import Srs

    q = _positive('Q', q)
    rate = float(history.sample_rate)
    first, last = _window(history, shock)
    low = max(rate / (last - first), 1.0) if low is None else float(low)
    high = rate / 10.0 if high is None else float(high)
    if high > rate / 5.0 * (1.0 + 1e-9):
        raise ValueError(f'a spectrum is computed here to a fifth of the '
                         f'sample rate, {hertz(rate / 5.0)}, and {hertz(high)} '
                         'was asked for')
    lines = octave_frequencies(low, high, per_octave)
    chosen = _channels(history, dofs)
    shape = history.num_records, len(history.abscissa)
    held = None if isinstance(valid, TimeMask) else _validity(valid, shape)

    def piece(channel: int, a: int, b: int) -> tuple[np.ndarray, np.ndarray]:
        # the event alone is read, however long its record is
        return samples(history, channel, a, b), (
            valid.valid_of(channel, a, b) if held is None else held[channel, a:b])

    quiet = _quiet(history, shock, noise)
    origin = float(history.abscissa[0])
    start = origin + first / rate
    names = [str(history.response_dof[i]) for i in chosen]
    scales = _own('full scale', full_scale, names)
    changes = _own('known velocity change', known_change, names)
    rows = {kind: np.full((len(chosen), lines.size), np.nan) for kind in KINDS}
    usable = np.zeros((len(chosen), lines.size), bool)
    floors = np.full((len(chosen), lines.size), np.nan)
    findings: list[SpecifyFinding] = []
    not_judged: list[str] = []
    durations: dict[str, EffectiveDuration | None] = {}
    velocity: dict[str, ShockCheck | None] = {}
    for k, (i, dof) in enumerate(zip(chosen, names, strict=True)):
        durations[dof] = velocity[dof] = None
        said = {'channel': dof, 'start': start}
        cut, there = piece(i, first, last)
        missing = find_gaps(cut, rate, valid=there, pyroshock=pyroshock, **said)
        if missing:
            findings += missing
            not_judged.append(f'{dof}: nothing past the missing samples was '
                              'checked, and no spectrum was read across them')
            continue
        ahead, _held = _masked(*piece(i, *quiet))
        read = ahead.size >= _FEWEST_QUIET and bool(np.isfinite(ahead).all())
        offset = float(ahead.mean()) if read else 0.0
        x = cut - offset
        if not np.any(x):
            findings.append(_finding(
                'dead', dof, where=(start, origin + last / rate, 's'),
                size=(0.0, 'm/s**2', 'at every sample'),
                effect='The channel never moves during the event: it is not '
                'a measurement.', actions=()))
            continue
        findings += find_clipping(cut, rate, full_scale=scales[dof],
                                  offset=offset, **said)
        found, velocity[dof] = find_zero_shift(
            x, rate, known_change=changes[dof], tolerance=return_share,
            **said)
        if not curves:
            velocity[dof] = None
        findings += found
        for kind, values in spectra(*peaks(x, lines, rate, q=q)).items():
            rows[kind][k] = values
        usable[k] = rows['maximax'][k] > 0.0
        if read:
            floors[k] = spectra(*peaks(ahead - offset, lines, rate,
                                       q=q))['maximax']
            usable[k] = noise_valid(rows['maximax'][k], floors[k], noise_db)
            if ahead.size < last - first:
                not_judged.append(
                    f'{dof}: the noise was read from {lasting(ahead.size / rate)} '
                    f'and the event lasts {lasting((last - first) / rate)}, so '
                    'its margin at the low end is overstated')
            under = ~usable[k]
            if under.any():
                every = bool(under.all())
                with np.errstate(divide='ignore'):
                    margin = 20.0 * np.log10(rows['maximax'][k] / np.where(
                        floors[k] > 0.0, floors[k], np.nan))
                findings.append(_finding(
                    'noise_floor', dof,
                    where=(lines[under][0], lines[under][-1], 'Hz'),
                    size=(float(np.nanmin(margin)), 'dB',
                          'over the noise at the lowest line'), limit=noise_db,
                    effect=f'{int(under.sum())} of {count_of(lines.size, "line")} '
                           f'{agreeing(int(under.sum()), "stand")} less '
                    f'than {noise_db:g} dB over the noise ahead of the pulse '
                    f'and {agreeing(int(under.sum()), "are")} not valid.',
                    facts={'lines': [int(under.sum()), int(lines.size)]},
                    default_action=('reject_channel' if every
                                    else 'limit_band'),
                    actions=() if every else ('reject_channel',)))
        else:
            findings.append(_finding(
                'no_noise_reference', dof,
                where=(origin + quiet[0] / rate, start, 's'),
                size=(ahead.size / rate, 's', 'ahead of the pulse'),
                effect='There is no quiet stretch ahead of the pulse to read, so no '
                'line was checked against the noise and no offset removed.'))
            not_judged.append(f'{dof}: signal to noise, for want of a quiet '
                              'stretch ahead of the pulse')
        apart = find_polarity_gap(
            rows['positive'][k], rows['negative'][k], lines, channel=dof,
            apart_db=polarity_db, valid=usable[k])
        if apart and changes[dof] is not None and not found:
            # the event moved one way, by what was stated of it and as measured
            not_judged.append(f'{dof}: whether the positive and the negative spectrum stand '
                              'together, since the event had a velocity change of its own')
        else:
            findings += apart
        floor = float(np.abs(ahead - offset).max()) if read else 0.0
        if np.abs(x).max() > floor:
            durations[dof] = effective_duration(x, rate, noise=floor,
                                                crest=crest)
    # the checks above know a channel by its DOF alone
    record_of = dict(zip(names, chosen, strict=True))
    findings = [replace(f, record_name=name, channel=record_of[f.channel_name])
                for f in findings]
    settings = {'q': q, 'per_octave': int(per_octave), 'low': low,
                'high': high, 'noise_db': noise_db,
                'polarity_db': polarity_db, 'return_share': return_share,
                'crest': crest, 'pyroshock': bool(pyroshock)}

    def spectrum(kind: str) -> Srs:
        made = Srs(lines, rows[kind], response_dof=names,
                   ordinate_dim=['acceleration'] * len(names),
                   ordinate_unit=[history.ordinate_unit[i] for i in chosen],
                   comment=[f'{history.comment[i]} {kind} SRS at Q={q:g}, '
                            f'1/{per_octave} octave'.strip() for i in chosen],
                   block=[name] * len(names), q=q, kind=kind)
        made.source = history.source
        return made

    lowest = rate / (last - first)
    if low < lowest * (1.0 - 2.0 / (last - first)):
        # of the event and not of a channel: every one of them was read over it
        findings.append(SpecifyFinding.of(
            'event_short', record_name=name, times=((start, origin + last / rate),),
            bands=((low, lowest),), measured=(last - first) / rate, unit='s', measure='long',
            limit=1.0 / low,
            effect=f'A line under {hertz(lowest)} has less than one period in it, so the '
            f'spectrum from {hertz(low)} up to there may read low. Ask from {hertz(lowest)}, or '
            'keep more of the record after the event.'))

    return ShockEvent(
        name=name, shock=shock, dofs=names,
        spectra={kind: spectrum(kind) for kind in KINDS}, valid=usable,
        noise=floors if np.isfinite(floors).any() else None,
        findings=findings, durations=durations, velocity=velocity,
        settings=settings, not_judged=not_judged)


def check_event(history: TimeHistory, shock: Shock, *, per_octave: int,
                **settings: Any) -> list[SpecifyFinding]:
    """The findings of `reduce_event`, for a caller that wants no more."""
    return reduce_event(history, shock, per_octave=per_octave,
                        **settings).findings


# ---- repairs ---------------------------------------------------------------


def table_event(table: Srs, *, per_octave: int, q: float, low: float,
                high: float, name: str,
                dofs: Sequence[str] | None = None) -> ShockEvent:
    """A spectrum handed down as a table, for `limit_across` to take with
    measured events' spectra.

    The table is read onto the lines `reduce_event` has over the same band,
    where it has levels, as straight lines on log axes. There is no record
    behind it, so nothing `check_event` looks for can be looked for and it
    has no duration: `not_judged` says so, and no finding is made.

    Parameters
    ----------
    table : Srs
        Of acceleration and the kind maximax, at `q`.
    per_octave, q, low, high
        As the measured events were reduced.
    name : str
        What to call it.
    dofs : sequence of str, optional
        The records of the table to read, by DOF; every one when omitted.
    """
    from .compliance import log_interpolate
    from .data import Srs

    if table.kind != 'maximax':
        raise ValueError(f'{name} is a {table.kind} SRS; a limit is taken over '
                         'maximax spectra')
    if float(table.q) != float(q):
        raise ValueError(f'{name} is at Q = {table.q:g} and the events are '
                         f'read at Q = {q:g}; spectra at different Q are '
                         'different curves')
    named = [str(d) for d in table.response_dof]
    rows = [i for i, d in enumerate(named) if dofs is None or d in dofs]
    if not rows:
        raise ValueError(f'{name} has none of the channels named')
    if len({named[i] for i in rows}) != len(rows):
        raise ValueError(f'{name} has two records at one DOF')
    if any(table.ordinate_dim[i] != 'acceleration' for i in rows):
        raise ValueError(f'{name} is not an SRS of acceleration with its unit '
                         'declared')
    own = np.asarray(table.abscissa, dtype=float)
    lines = octave_frequencies(low, high, per_octave)
    lines = lines[(lines >= own.min() * (1 - 1e-9))
                  & (lines <= own.max() * (1 + 1e-9))]
    if lines.size < 2:
        raise ValueError(f'{name} has levels from '
                         f'{hertz(own.min(), own.max())}, outside the band the events '
                         'are read over')
    for i in rows:
        one_level_a_line(own, np.real(table.ordinate[i]), f'{name} ({named[i]})')
    held = np.clip(lines, own.min(), own.max())
    levels = np.array([log_interpolate(held, own, np.real(table.ordinate[i]))
                       for i in rows])
    if not (np.isfinite(levels).all() and (levels > 0.0).all()):
        raise ValueError(f'{name} has a line with no level above zero')
    chosen = [named[i] for i in rows]
    spectrum = Srs(lines, levels, response_dof=chosen,
                   ordinate_dim=['acceleration'] * len(rows),
                   ordinate_unit=[table.ordinate_unit[i] for i in rows],
                   comment=[f'{name}, a table'] * len(rows), q=q,
                   kind='maximax')
    spectrum.source = table.source
    return ShockEvent(
        name=name, shock=None, dofs=chosen, spectra={'maximax': spectrum},
        valid=np.ones(levels.shape, dtype=bool), noise=None, findings=[],
        durations=dict.fromkeys(chosen), velocity=dict.fromkeys(chosen),
        settings={'q': float(q), 'per_octave': int(per_octave),
                  'low': float(lines[0]), 'high': float(lines[-1])},
        not_judged=[
            ('validity: a table has no record behind it, so lost samples, '
            'clipping, zero shift, velocity, polarity and noise cannot be '
            'checked'),
            ('duration: a table states none, so the durations are the measured '
            "events' alone"),
            ('population: each of its records is counted as one more event, '
            'though how many events or what margin its levels hold is not '
            'known')])


def salvage(history: TimeHistory, shock: Shock, dof: str, valid: ArrayLike,
            *, pyroshock: bool = False, most_missing: float = MISSING_SHARE
            ) -> tuple[TimeHistory, np.ndarray]:
    """One channel's gaps inside an event filled with straight lines.

    Each gap is held to the rule of the module's text, and all of them
    together to `most_missing`, a share of the window and of the pulse
    (the stretch over a tenth of its peak). Its default, 5 percent, is
    this project's own.

    Returns the record, a copy whose channel says in its comment that it
    was salvaged and the share that was filled, and the validity with the
    filled samples marked as data. The comment is carried onto the
    channel's spectra.

    Raises
    ------
    ValueError
        For a gap the rule does not allow to be filled, saying why, more
        missing in all than `most_missing`, a pyroshock, or an event with
        nothing missing.
    """
    from .data import TimeHistory

    most_missing = float(most_missing)
    if not 0.0 < most_missing < 1.0:
        raise ValueError('the share that may be missing is between 0 and 1, '
                         f'not {most_missing:g}')
    i = _channels(history, [dof])[0]
    first, last = _window(history, shock)
    rate = history.sample_rate
    held = np.array(_validity(valid, (history.num_records, len(history.abscissa))))
    row, _held = _masked(samples(history, i, first, last), held[i, first:last])
    missing = _runs(~np.isfinite(row))
    if not missing:
        raise ValueError(f'{dof} is missing nothing inside the event')
    for gap in missing:
        why = ('no sample is data' if gap[1] - gap[0] == row.size
               else _gap_refusal(row, rate, gap, pyroshock))
        if why:
            raise ValueError(f'{dof} is not salvaged: {why}')
    why = _share_refusal(row, most_missing)
    if why:
        raise ValueError(f'{dof} is not salvaged: {why}')
    window, pulse = _shares(row)
    here = np.isfinite(row)
    at = np.arange(row.size)
    filled = np.array(samples(history, i))
    filled[first:last] = np.interp(at, at[here], row[here])
    held[i, first:last] = True
    described = history.record_fields()
    count = int((~here).sum())
    described['comment'][i] = (
        f'{described["comment"][i]} salvaged: {count_of(count, "missing sample")} '
        f'({100.0 * window:.3g} % of the window, {100.0 * pulse:.3g} % of the '
        'pulse) filled with straight lines;').strip()
    made = TimeHistory(history.abscissa, with_row(history, i, filled), **described)
    made.source = history.source
    made.shocks = history.shocks
    return made, held


def highest_high_pass(highest: float) -> float:
    """The highest corner a shock may be high-passed at, in Hz, for a
    spectrum that runs to `highest` Hz: 20 Hz or 0.1 percent of it,
    whichever is lower."""
    return min(HIGH_PASS_HZ, HIGH_PASS_SHARE
               * _positive('the highest SRS frequency', highest))


def _checked_corner(corner: float, highest: float) -> float:
    corner = _positive('a high-pass corner', corner)
    most = highest_high_pass(highest)
    if corner > most * (1.0 + 1e-9):
        raise ValueError(
            f'a shock whose spectrum runs to {hertz(highest)} is high-passed at '
            f'{hertz(most)} or lower, not {hertz(corner)}: a higher corner can '
            'hide a zero shift')
    return corner


# ---- across events and gauges ----------------------------------------------


@dataclass(eq=False)
class ShockLimit:
    """The limit over a set of events and gauges.

    Attributes:
        limit: The statistic asked for.
        envelope: The largest of the records at each line.
        used: (event, DOF) of each record in the set.
        left_out: (event, DOF, why) of each one not in it.
        band: The band read, in Hz.
        source: 'SIM' when any record is simulated, 'HARDWARE' when all
            are measured, or None.
        notes: What was done to read the set.
        restored: (event, DOF) of each record used against a finding that
            rejects it, by an acceptance.
        floor: The floor the limit is held to, or None.
        floor_governs: The bands, in Hz, where the floor is the limit.
    """

    limit: FieldLimit
    envelope: FieldLimit
    used: list[tuple[str, str]]
    left_out: list[tuple[str, str, str]]
    band: tuple[float, float]
    source: str | None
    notes: list[str] = field(default_factory=list)
    restored: list[tuple[str, str]] = field(default_factory=list)
    floor: ShockFloor | None = None
    floor_governs: list[tuple[float, float]] = field(default_factory=list)


def under_floor(limit: FieldLimit, floor: ShockFloor) -> np.ndarray:
    """Whether each line of a limit is under the least a standard accepts over the log mean of
    its records."""
    return limit.levels_db < limit.mean_db + floor.over_mean_db - SAME_LEVEL_DB


def _floored(limit: FieldLimit, floor: ShockFloor | None
             ) -> tuple[FieldLimit, list[tuple[float, float]], list[str]]:
    """A limit held to a floor over its log mean, the bands where the
    floor governs, and what the notes say. With no floor, whether the
    limit is under one that a standard sets."""
    said = floor or SHOCK_FLOORS['SMC-S-016']
    f = limit.frequencies
    low = under_floor(limit, said)
    where = (f'{int(low.sum())} of {count_of(f.size, "line")} from '
             + hertz(f[low][0], f[low][-1])) if low.any() else ''
    if floor is None:
        note = (f'the limit is under {said.over_mean_db:g} dB over the log '
                f'mean at {where}, the least {said.reference} accepts for a '
                'shock; no floor was asked for')
        return limit, [], [note] if low.any() else []
    called = (f'the lower limit of {said.over_mean_db:g} dB over the log mean '
              f'({said.reference}), a statistic of the records and not a '
              'workmanship spectrum,')
    if not low.any():
        note = f'{called} governs nowhere'
        return limit, [], [note]
    lowest = 10.0 ** ((limit.mean_db + said.over_mean_db)
                      / limit.fieldset.db_scale)
    note = f'{called} governs at {where}'
    return (replace(limit, levels=np.where(low, lowest, limit.levels),
                    notes=[*limit.notes, note]),
            [(float(f[a]), float(f[b - 1])) for a, b in _runs(low)], [])


def at_dof(name: str, dof: str, between: str = ', ') -> str:
    """A record of an event by its channel; an event whose table names no
    channel by its own name alone."""
    return f'{name}{between}{dof}' if dof else name


def limit_across(events: Sequence[ShockEvent], statistic: str = 'tolerance',
                 *, dofs: Sequence[str] | None = None, kind: str = 'maximax',
                 reject: Sequence[tuple[str, str]] | None = None,
                 restore: Sequence[tuple[str, str]] | None = None,
                 acceptance: Acceptance | None = None,
                 floor: str | ShockFloor | None = None,
                 band: tuple[float, float] | None = None,
                 coverage: float = COVERAGE, confidence: float = CONFIDENCE,
                 k: float | None = None,
                 sigma_db: float | None = None,
                 weight: Mapping[str, float] | None = None,
                 adder_db: Mapping[str, float] | None = None) -> ShockLimit:
    """The limit over every event and gauge given, by
    `core.field_limit`'s statistics, and the plain envelope.

    Parameters
    ----------
    events : sequence of ShockEvent
        The events, each under its own name.
    statistic, coverage, confidence, k, sigma_db
        As for `field_limit.field_limit`.
    dofs : sequence of str, optional
        The gauges to read; all when omitted.
    kind : str, default 'maximax'
        Which of the three spectra.
    reject : sequence of (event, DOF), optional
        Records to leave out as well as those a finding rejects.
    restore : sequence of (event, DOF), optional
        Records to use although a finding rejects them, each named. A
        channel with no spectrum cannot be.
    acceptance : Acceptance, optional
        Who accepted what `restore` names, which it takes. The notes list
        each with its findings and the name.
    floor : str or ShockFloor, optional
        One of `SHOCK_FLOORS`, or one of your own: the least the limit
        stands over the log mean at every line. None is applied when
        omitted, and the notes say when the limit is under the published
        one.
    band : (float, float), optional
        The band in Hz. The widest band in which every record is valid
        when omitted. A band given has to be valid in every record.
    weight, adder_db : mapping of str to float, optional
        The weight of an event's records, and the decibels of uncertainty
        added to them, by the event's name, as
        `profile_shape.sourced_limit` applies them. A floor is over the log
        mean of the records so raised.
    """
    if kind not in KINDS:
        raise ValueError(f'{kind!r} is not one of {", ".join(KINDS)}')
    names = [e.name for e in events]
    if len(set(names)) != len(names):
        raise ValueError('two events have one name; name each its own')
    known = {(e.name, d) for e in events for d in e.dofs}
    if dofs is not None:
        absent = sorted(set(dofs) - {d for _e, d in known})
        if absent:
            raise ValueError(f'no event has a channel at {", ".join(absent)}')
    reject, restore = ([(str(a), str(b)) for a, b in given or ()]
                       for given in (reject, restore))
    for given, verb in ((reject, 'reject'), (restore, 'restore')):
        for name, dof in given:
            if (name, dof) not in known:
                raise ValueError(f'there is no {dof} in {name} to {verb}')
            if verb == 'restore' and dofs is not None and dof not in dofs:
                raise ValueError(f'{at_dof(name, dof, ' ')} is restored and is not among '
                                 'the DOFs read')
    both = sorted(set(reject) & set(restore))
    if both:
        raise ValueError(f'{both[0][0]} {both[0][1]} is both rejected and '
                         'restored')
    acceptance = _checked_acceptance(acceptance)
    if restore and acceptance is None:
        raise ValueError('a record that a finding rejects takes an acceptance '
                         'naming who accepted to be restored')
    if acceptance is not None and not restore:
        raise ValueError('no record is restored, so there is nothing to accept')
    if isinstance(floor, str):
        if floor not in SHOCK_FLOORS:
            raise ValueError(f'floor {floor!r} is not one of '
                             f'{", ".join(SHOCK_FLOORS)}')
        floor = SHOCK_FLOORS[floor]
    pairs, used, left_out, masks = [], [], [], []
    accepted = []
    for event in events:
        for i, dof in enumerate(event.dofs):
            if dofs is not None and dof not in dofs:
                continue
            why = sorted({f.kind for f in event.findings
                          if f.channel_name == dof
                          and f.default_action == 'reject_channel'})
            if not np.isfinite(event.spectra[kind].ordinate[i]).all():
                if (event.name, dof) in restore:
                    raise ValueError(f'{at_dof(event.name, dof, ' ')} has no spectrum to '
                                     'restore')
                left_out.append((event.name, dof, ', '.join(why)
                                 or 'no spectrum'))
                continue
            if (event.name, dof) in restore:
                if not why:
                    raise ValueError(f'{at_dof(event.name, dof, ' ')} is not rejected, so '
                                     'there is nothing to restore')
                assert acceptance is not None
                accepted.append(
                    f'{at_dof(event.name, dof, ' ')} is used although rejected for '
                    f'{", ".join(why)}, accepted by {acceptance.by}'
                    + (f' ({acceptance.reason})' if acceptance.reason else ''))
            elif why:
                left_out.append((event.name, dof, ', '.join(why)))
                continue
            elif (event.name, dof) in reject:
                left_out.append((event.name, dof, 'rejected by choice'))
                continue
            pairs.append((event.spectra[kind], i))
            used.append((event.name, dof))
            masks.append((np.asarray(event.spectra[kind].abscissa),
                          event.valid[i]))
    if not pairs:
        raise ValueError('every record was left out: '
                         + '; '.join(f'{at_dof(e, d, ' ')} ({w})' for e, d, w in left_out)
                         if left_out else 'no records to take a limit over')
    notes = [f'{at_dof(e, d, ' ')} left out: {w}' for e, d, w in left_out] + accepted
    if band is None:
        lows, highs = [], []
        for (name, dof), (f, good) in zip(used, masks, strict=True):
            runs = _runs(good)
            if not runs:
                raise ValueError(f'{at_dof(name, dof, ' ')} has no valid line; reject it')
            a, b = max(runs, key=lambda r: r[1] - r[0])
            lows.append(f[a])
            highs.append(f[b - 1])
            if b - a < f.size:
                notes.append(f'{at_dof(name, dof, ' ')} is valid from '
                             f'{hertz(f[a], f[b - 1])}')
        band = (float(max(lows)), float(min(highs)))
        if not band[0] < band[1]:
            raise ValueError('the records share no band in which every one is '
                             'valid: ' + '; '.join(notes))
    else:
        for (name, dof), (f, good) in zip(used, masks, strict=True):
            bad = f[(f >= band[0]) & (f <= band[1]) & ~good]
            if bad.size:
                raise ValueError(
                    f'{at_dof(name, dof, ' ')} is not valid at {hertz(bad[0])}, inside the '
                    'band asked for: it does not stand over its noise there')
    fieldset = gather(pairs, band=band)
    sources = [name for name, _dof in used]
    limit = sourced_limit(
        fieldset, statistic, sources=sources, coverage=coverage,
        confidence=confidence, k=k, sigma_db=sigma_db,
        **{key: {name: value for name, value in given.items()
                 if name in sources}
           for key, given in (('weight', weight), ('adder_db', adder_db))
           if given})
    limit, governs, said = _floored(limit, floor)
    return ShockLimit(
        limit=limit,
        envelope=field_limit(limit.fieldset, 'envelope', coverage=coverage),
        used=used, left_out=left_out,
        band=(float(limit.frequencies[0]), float(limit.frequencies[-1])),
        source=limit.source, notes=notes + limit.notes + said,
        restored=restore, floor=floor, floor_governs=governs)


def data_duration(events: Sequence[ShockEvent],
                  used: Sequence[tuple[str, str]] | None = None
                  ) -> dict[str, Any]:
    """The events' TE, for the pulse to be held to: the 'median', and the
    'shortest', 'longest' and 'count' it was taken over. `used` names the
    (event, DOF) records to read, as `ShockLimit.used` does; every one
    not rejected when omitted. The median is this project's own choice.
    """
    found = [e.durations[d].concentrated for e in events for d in e.dofs
             if (d not in e.rejected if used is None
                 else (e.name, d) in used) and e.durations[d] is not None]
    if not found:
        raise ValueError('no event left has a duration to read')
    return {'median': float(np.median(found)), 'shortest': min(found),
            'longest': max(found), 'count': len(found)}


# ---- the shape -------------------------------------------------------------


@dataclass(frozen=True)
class ShockTolerance:
    """How far a test's SRS may stand from its specification.

    Attributes:
        name: What to call it.
        inner: (dB below, dB above) that `percent` of the points hold.
        percent: The share of the points inside `inner`.
        outer: The band the rest hold, or None.
        above: (Hz, dB): over that frequency the upper edge is this.
        nominal_percent: The share of the points at or over the
            specification itself.
        stated: Where it is from, and what it says of its own reach.
    """

    name: str
    inner: tuple[float, float]
    percent: float = 100.0
    outer: tuple[float, float] | None = None
    above: tuple[float, float] | None = None
    nominal_percent: float = 0.0
    stated: str = ''

    def tightest(self) -> ShockTolerance:
        """This tolerance at its tightest at every frequency: the band a
        module that holds one over the whole target is given."""
        return self if self.above is None else replace(
            self, inner=(self.inner[0], min(self.inner[1], self.above[1])), above=None)


def _split(name: str, stated: str) -> ShockTolerance:
    return ShockTolerance(name, (-6.0, 6.0), above=(3000.0, 9.0),
                          nominal_percent=50.0, stated=stated)


#: the tolerances published standards give, by the name to choose one by.
#: None is a default
TOLERANCES: dict[str, ShockTolerance] = {
    'MIL-STD-810H': ShockTolerance(
        'MIL-STD-810H', (-1.5, 3.0), percent=90.0, outer=(-3.0, 6.0),
        stated='Method 516.8, 4.2.2.2: a maximax SRS at 1/12 octave and '
               'Q = 10, from 10 to 2000 Hz'),
    'NASA-STD-7003A': _split(
        'NASA-STD-7003A', '4.8: at 1/6 octave or finer'),
    'SMC-S-016': _split(
        'SMC-S-016', 'Table 4.7-1: at 1/6 octave and Q = 10'),
    'GSFC-STD-7000B': _split(
        'GSFC-STD-7000B', '1.13'),
}


def _tolerance(value: str | ShockTolerance) -> ShockTolerance:
    if isinstance(value, ShockTolerance):
        return value
    if value not in TOLERANCES:
        raise Needs(f'choose a tolerance: one of {", ".join(TOLERANCES)}, '
                    f'or a ShockTolerance of your own, not {value!r}', 'tolerance')
    return TOLERANCES[value]


@dataclass(frozen=True, eq=False)
class ShapedShock:
    """A slope, a knee and a plateau over a limit, or straight lines over
    it.

    Attributes:
        frequencies: The breakpoints in Hz: the low end, the knee and the
            high end, or the two ends when the knee is at one of them.
        fitted: The level at each, in m/s², before any margin.
        slope: The low end's slope in dB per octave; the first line's of
            a shape of straight lines.
        slope_free: Whether the slope was fitted rather than chosen.
        limit: The limit under it.
        overshoot_db: How far the line stands over the limit at each of
            the limit's lines, before any margin.
        margins: Each margin added, (dB, why), in order.
        source: As `ShockLimit.source`.
        presets: The margins among them that a document sets, one at most.
        floor: What the limit's floor says of itself where it governs, or
            ''.
        points: The most breakpoints asked for of a shape of straight
            lines; None for a slope, a knee and a plateau.
        lines: Which of the limit's lines it covers, the first and one
            past the last; None for every one.
    """

    frequencies: np.ndarray
    fitted: np.ndarray
    slope: float
    slope_free: bool
    limit: FieldLimit
    overshoot_db: np.ndarray
    margins: tuple[tuple[float, str], ...] = ()
    source: str | None = None
    presets: tuple[Margin, ...] = ()
    floor: str = ''
    points: int | None = None
    lines: tuple[int, int] | None = None

    @property
    def knee(self) -> float | None:
        """The knee in Hz, or None when the line has none."""
        return (float(self.frequencies[1])
                if self.points is None and self.frequencies.size == 3 else None)

    @property
    def covered(self) -> np.ndarray:
        """The limit's lines it covers, in Hz, as `overshoot_db` has them."""
        return np.asarray(self.limit.frequencies)[slice(*(self.lines or (None, None)))]

    @property
    def slopes(self) -> np.ndarray:
        """The slope of each line between two breakpoints, in dB per octave."""
        return np.diff(20.0 * np.log10(self.fitted)) / np.diff(np.log2(self.frequencies))

    @property
    def margin_db(self) -> float:
        """Every margin added, in dB."""
        return float(sum(db for db, _why in self.margins))

    @property
    def levels(self) -> np.ndarray:
        """The level at each breakpoint, in m/s², margins included."""
        return self.fitted * db_ratio(self.margin_db, 20.0, 'a margin')

    @property
    def mean_overshoot_db(self) -> float:
        """The area over the limit divided by the band's width in
        octaves: the average overshoot, before any margin."""
        x = np.log2(self.covered)
        return float(np.trapezoid(self.overshoot_db, x) / (x[-1] - x[0]))

    def with_margin(self, margin_db: float | Margin, why: str = '', *,
                    acceptance: Acceptance | None = None) -> ShapedShock:
        """This shape with a margin added to every level: decibels of your
        own, or a `mission.Margin` with the document it is from. The rules
        are `mission.with_margin`'s: one below zero takes an acceptance,
        and a second one from a document is refused."""
        if isinstance(margin_db, str):
            raise TypeError('the margins kept by name are for random '
                            'vibration; give a shock margin in decibels, or '
                            'as a Margin with its own reference')
        chosen = margin(margin_db, _checked_acceptance(acceptance))
        one_preset(self.presets, chosen)
        preset = chosen.name != FREE
        said = [str(why)] if why else []
        if preset or chosen.decibels < 0.0:
            said.append(f'{chosen.name}, {chosen.reference}' if preset
                        else chosen.reference)
        return replace(
            self, margins=(*self.margins,
                           (float(chosen.decibels), '; '.join(said))),
            presets=(*self.presets, chosen) if preset else self.presets)

    def describe(self) -> str:
        """The shape in a line."""
        said = (f'{self.slope:.3g} dB per octave '
                f'({"fitted" if self.slope_free else "chosen"})')
        if self.knee is not None:
            said += f' to a knee at {hertz(self.knee)} and a plateau'
        elif self.slope == 0.0 or self.fitted[0] == self.fitted[-1]:
            said = 'a plateau'
        if self.points is not None:
            count = self.frequencies.size
            said = (f'straight lines through {count_of(count, "point")}, of the {self.points} '
                    f'allowed'
                    if count > 2 else 'one straight line')
        said += (f', {self.mean_overshoot_db:.2f} dB over the limit on average '
                 f'and at most {self.overshoot_db.max():.2f} dB')
        if self.floor:
            said += f'; {self.floor}'
        return said + ''.join(f'; {db:+g} dB margin' + (f' ({why})' if why
                                                        else '')
                              for db, why in self.margins)

    def specification(self, tolerance: str | ShockTolerance,
                      dof: str | None = None) -> ShockSpecification:
        """The shape written on the limit's lines, at the data's Q.

        `tolerance` names one of `TOLERANCES`, or is a `ShockTolerance`;
        there is no default. Its inner band becomes the warning limits
        and its outer band the abort limits. `dof` is where it is
        written, the gauges' one DOF when omitted.
        """
        from .data import ShockSpecification
        from .octave import per_octave_of

        chosen = _tolerance(tolerance)
        fieldset = self.limit.fieldset
        if fieldset.dim != 'acceleration':
            raise ValueError('a shock specification is written in '
                             f'acceleration; the limit is of {fieldset.dim}')
        if dof is None:
            measured = sorted({d for d in fieldset.dofs if d}) or ['']
            if len(measured) != 1:
                raise Needs(f'the set spans {", ".join(measured)}; name '
                            'the DOF the specification is written at', 'dof')
            dof = measured[0]
        spec = ShockSpecification.from_breakpoints(
            self.frequencies, self.levels, dof,
            per_octave=per_octave_of(fieldset.frequencies), q=fieldset.q,
            kind=str(fieldset.srs_kind), warning=chosen.inner,
            abort=chosen.outer)
        if chosen.above is not None:
            over = np.asarray(spec.abscissa) > chosen.above[0]
            spec.limits['warning_upper'][:, over] = (
                spec.ordinate[:, over] * db_ratio(chosen.above[1], 20.0, 'a tolerance'))
        spec.comment = [
            f'{spec.comment[0]}; {self.limit.describe()}; {self.describe()}; '
            f'tolerance {chosen.name}'
            + (f' ({chosen.stated})' if chosen.stated else '')]
        spec.source = self.source
        return spec


def _band_lines(f: np.ndarray, band: tuple[float, float]) -> tuple[int, int]:
    """The lines of a limit around a band, the first and one past the last:
    from the last at or under its low end to the first at or over its high
    one, so that all of the band is covered."""
    low, high = (float(each) for each in band)
    if not 0.0 < low < high:
        raise ValueError('a band goes up from a frequency above zero')
    low = as_shown(low, f[0]) if low < f[0] else low
    high = as_shown(high, f[-1]) if high > f[-1] else high
    if low < f[0] * (1.0 - 1e-6) or high > f[-1] * (1.0 + 1e-6):
        raise ValueError(f'the limit holds {hertz(f[0], f[-1])}, and a profile '
                         f'cannot cover {hertz(low, high)} over it')
    first = int(np.searchsorted(f, low * (1.0 + 1e-6), side='right')) - 1
    last = int(np.searchsorted(f, high * (1.0 - 1e-6), side='left'))
    if last - first < 1:                             # pragma: no cover
        raise ValueError('the band holds no two lines of the limit')
    return first, last + 1


def _straight_lines(x: np.ndarray, y: np.ndarray, most: int) -> tuple[list[int], np.ndarray]:
    """The points and levels of straight lines through at most `most` of the
    points `x`, nowhere under `y` and as little over it on average as was
    found, where one point more never puts them higher over it, at the worst
    line or on average: the counts are taken in turn, each held to the one
    before."""
    from .field_limit import cover
    from .profile_shape import SLACK_DB, _levels_free, _settled

    def settled(points: list[int], levels: np.ndarray, allowed: float
                ) -> tuple[list[int], np.ndarray, float, float]:
        points, levels = _settled(x, y, allowed, points, levels, lambda at: _levels_free(
            x, y, allowed, at, [False] * (len(at) - 1)))
        over = np.interp(x, x[points], levels) - y
        return points, levels, float(over.max()), float(np.trapezoid(over, x))

    # any height over the limit is allowed: the least area is what is sought
    free = 10.0 * (float(np.ptp(y)) + 100.0)
    best = settled(*cover(x, y, 0.0, 2), free)
    for count in range(3, min(most, len(x)) + 1):
        made = settled(*cover(x, y, 0.0, count), free)
        if made[2] > best[2] + SLACK_DB or made[3] > best[3] + SLACK_DB:
            # the lines before it, with a point where they stand highest over the limit
            points, levels = best[:2]
            over = np.interp(x, x[points], levels) - y
            over[points] = -np.inf
            more = sorted({*points, int(np.argmax(over))})
            made = settled(more, np.interp(x[more], x[points], levels), best[2])
        if made[2] <= best[2] + SLACK_DB and made[3] <= best[3] + SLACK_DB:
            best = made
    return best[:2]


def shape_srs(limit: ShockLimit | FieldLimit,
              slope: float | None = None, *, points: int | None = None,
              band: tuple[float, float] | None = None) -> ShapedShock:
    """The rising slope, knee and plateau with the least area over a
    limit that is nowhere under it, or straight lines through a number of
    points.

    Parameters
    ----------
    limit : ShockLimit or FieldLimit
        The limit, of SRSs.
    slope : float, optional
        The slope of the low end in dB per octave; `SLOPES` are common.
        When omitted it is free, and the one that leaves the least area.
        One steeper than about 12 may have no pulse: `synthesize_pulse`
        then refuses it, naming the point it cannot meet.
    points : int, optional
        Shape it with straight lines of any slope in place of a slope, a
        knee and a plateau, through no more than this many points, on log
        axes. They are at the limit's lines and moved while the area over
        the limit falls. More points allowed never stand higher over the
        limit, at the worst line or on average.
    band : (float, float), optional
        The band in Hz the shape covers, inside the limit's; all of it
        when omitted. It reaches to the limit's lines at or past both ends.

    Returns
    -------
    ShapedShock
    """
    if points is not None:
        if slope is not None:
            raise ValueError('a slope has a knee and a plateau, and straight lines have '
                             'points: give one or the other')
        if isinstance(points, bool) or int(points) != points or points < 2:
            raise ValueError('straight lines go through two points or more, the two ends')
    source, floor = limit.source, ''
    if isinstance(limit, ShockLimit):
        if limit.floor is not None and limit.floor_governs:
            floor = (f'held to {limit.floor.over_mean_db:g} dB over the log '
                     f'mean ({limit.floor.reference})')
        limit = limit.limit
    if limit.kind != 'srs':
        raise ValueError('a slope, a knee and a plateau are written over a '
                         'limit of SRSs, not of PSDs')
    lines = None if band is None else _band_lines(np.asarray(limit.frequencies), band)
    held = slice(*(lines or (None, None)))
    x = np.log2(limit.frequencies[held])
    y = limit.levels_db[held]
    if points is not None:
        at, line_db = _straight_lines(x, y, int(points))
        fitted = 10.0 ** (line_db / 20.0)
        return ShapedShock(
            frequencies=np.asarray(limit.frequencies[held])[at], fitted=fitted,
            slope=float((line_db[1] - line_db[0]) / (x[at[1]] - x[at[0]])), slope_free=True,
            limit=limit, overshoot_db=np.maximum(np.interp(x, x[at], line_db) - y, 0.0),
            source=source, floor=floor, points=int(points), lines=lines)
    top = float(y.max())

    def ramp(s: float) -> np.ndarray:
        """The line at `x`: the least C + s x that covers, under `top`."""
        return np.minimum(top, float(np.max(y - s * x)) + s * x)

    def area(s: float) -> float:
        return float(np.trapezoid(ramp(s) - y, x))

    free = slope is None
    if free:
        slope = _least_slope(x, y, area)
    else:
        slope = float(slope)
        if not (np.isfinite(slope) and slope > 0.0):
            raise ValueError('the slope is a number of dB per octave above '
                             'zero, or left out to be fitted')
    line = ramp(slope)
    base = float(np.max(y - slope * x))
    knee = (top - base) / slope if slope > 0.0 else x[0]
    corners = [x[0], x[-1]]
    # a knee on an end is that end
    if x[0] + 1e-9 < knee < x[-1] - 1e-9:
        corners.insert(1, knee)
    at = np.asarray(corners)
    levels = np.minimum(top, base + slope * at)
    # the ends are the limit's own lines, to the bit: 2**log2 can round
    # past the band, where nothing is written
    f = 2.0 ** at
    f[0], f[-1] = limit.frequencies[held][0], limit.frequencies[held][-1]
    return ShapedShock(
        frequencies=f, fitted=10.0 ** (levels / 20.0), slope=float(slope),
        slope_free=free, limit=limit,
        overshoot_db=np.maximum(line - y, 0.0), source=source, floor=floor, lines=lines)


def _least_slope(x: np.ndarray, y: np.ndarray,
                 area: Callable[[float], float]) -> float:
    """The slope of least area. The ramp touches the limit's upper hull:
    past the hull's steepest edge it turns about the first point and only
    rises, so the slope is sought from zero to there, between each pair
    of edges, over which it turns about one point and the area is
    smooth."""
    from scipy.optimize import minimize_scalar

    hull: list[int] = []
    for i in range(int(np.argmax(y)) + 1):
        while len(hull) > 1 and (
                (y[hull[-1]] - y[hull[-2]]) * (x[i] - x[hull[-2]])
                <= (y[i] - y[hull[-2]]) * (x[hull[-1]] - x[hull[-2]])):
            hull.pop()
        hull.append(i)
    edges = sorted({0.0, *(float((y[b] - y[a]) / (x[b] - x[a]))
                           for a, b in pairwise(hull))})
    tried = list(edges)
    for low, high in pairwise(edges):
        tried.append(float(minimize_scalar(area, bounds=(low, high),
                                           method='bounded').x))
    return min(tried, key=area)


# ---- checks on the specification -------------------------------------------


def pseudo_velocity(specification: Srs, record: int = 0, *,
                    line: float = VELOCITY_LINE,
                    unit: str = VELOCITY_UNIT) -> dict[str, Any]:
    """An acceleration SRS as pseudo-velocity, S / (2πf), read against a
    severity line.

    The line is a report and not a limit: reference 4 judges a response
    velocity under 50 in/s not to be damaging, and says nothing of one
    over it.

    Returns
    -------
    dict
        'frequencies' (Hz), 'velocity' and 'line' (m/s), 'peak' (m/s)
        and 'peak_frequency', 'over' (which lines are past it), and
        'findings', one when any is.
    """
    from ..units import from_si, to_si

    if specification.ordinate_dim[record] != 'acceleration':
        raise ValueError('a pseudo-velocity is read from an acceleration SRS '
                         'in declared units, not one of '
                         f'{specification.ordinate_dim[record]}')
    f = np.asarray(specification.abscissa, dtype=float)
    velocity = np.real(specification.ordinate[record]) / (2.0 * np.pi * f)
    if not np.isfinite(velocity).any():
        raise ValueError('the spectrum has no level at any line')
    held = float(to_si(_positive('the severity line', line), unit, 'velocity'))
    worst = int(np.nanargmax(velocity))
    over = np.nan_to_num(velocity) > held * (1.0 + 1e-9)
    findings = []
    if over.any():
        peak = float(from_si(velocity[worst], unit, 'velocity'))
        findings.append(_finding(
            'pseudo_velocity', str(specification.response_dof[record]),
            where=(f[over][0], f[over][-1], 'Hz'),
            size=(velocity[worst], 'm/s', 'at the highest line'), limit=held,
            channel=int(record),
            effect=f'The pseudo-velocity reaches {peak:.4g} {unit} at '
            f'{hertz(f[worst])}, over the {line:g} {unit} under which a shock '
            'is judged not to be damaging. This is a report of severity, not '
            'a limit.', facts={'at_hz': float(f[worst])}))
    return {'frequencies': f, 'velocity': velocity, 'line': held,
            'peak': float(velocity[worst]), 'peak_frequency': float(f[worst]),
            'over': over, 'findings': findings}


def against_sources(specification: ShockSpecification,
                    events: Sequence[ShockEvent],
                    record: int = 0) -> list[dict[str, Any]]:
    """The specification against every source spectrum of its kind,
    rejected ones included and marked.

    One dict per event and channel: 'event', 'dof', 'rejected', 'points'
    judged, 'over_count' (the lines at which the source stands over the
    specification), 'closest_db' (the least the specification stands over
    the source, negative where it is under) and 'closest_frequency',
    'not_judged' (the source's valid lines the specification does not
    reach), and 'refused', why the two cannot be compared, or None. Only
    valid lines are read. With nothing judged, 'points' is 0 and
    'covered' None.
    """
    from .compliance import srs_tolerance

    out = []
    for event in events:
        source = event.spectra[specification.kind]
        for i, dof in enumerate(event.dofs):
            row = np.where(event.valid[i], source.ordinate[i], np.nan)
            read = type(source)(
                source.abscissa, row[None, :], response_dof=[dof],
                ordinate_dim=[source.ordinate_dim[i]], q=source.q,
                kind=source.kind)
            # the source judged against the specification with no floor and
            # a ceiling at the specification itself
            result = srs_tolerance(specification, read, record,
                                   inner=(-np.inf, SAME_LEVEL_DB), limits=False,
                                   percent=100.0, whole_band=False)
            points = int(result['points'])
            entry = {'event': event.name, 'dof': dof,
                     'rejected': dof in event.rejected, 'points': points,
                     'over_count': 0, 'closest_db': None,
                     'closest_frequency': None,
                     'not_judged': int(event.valid[i].sum()) - points,
                     'covered': None, 'refused': result.get('refused')}
            if points:
                over = np.where(result['judged'], result['db'], -np.inf)
                at = int(np.argmax(over))
                entry.update(
                    over_count=int(result['over_count']),
                    closest_db=-float(over[at]),
                    closest_frequency=float(source.abscissa[at]),
                    covered=not result['over_count'])
            out.append(entry)
    return out


# ---- hand-off --------------------------------------------------------------


@dataclass(eq=False)
class PulseCheck:
    """A synthesized pulse and its two checks, one entry per DOF.

    `spectrum` holds what `compliance.srs_tolerance` returns, with
    'nominal_percent', the share of the points at or over the
    specification, 'nominal_needed', and 'met', whether both hold.
    `duration` holds 'concentrated' (TE, s), 'effective' (Te, s),
    'data' (the TE it is held to), 'allowed' (s) and 'met'. A pulse that
    misses either is returned, not refused.

    The synthesis centers every wavelet on one instant unless it is told
    to hold the duration, so its energy is concentrated there and its TE
    is far shorter than a record that rings. More half cycles lengthen the
    event and not its TE. With `hold_duration` the wavelets are spread in
    time to reach the data's TE. The measured pulse itself is kept by
    `replicate`.
    """

    synthesis: ShockSynthesis
    spectrum: dict[str, dict[str, Any]]
    duration: dict[str, dict[str, Any]]

    @property
    def met(self) -> bool:
        """Whether every channel meets both."""
        return all(c['met'] for check in (self.spectrum, self.duration)
                   for c in check.values())


def synthesize_pulse(specification: ShockSpecification, *, sample_rate: float,
                     tolerance: str | ShockTolerance,
                     duration: float | Mapping[str, float],
                     duration_range: tuple[float, float] = DURATION_RANGE,
                     crest: float = CREST,
                     hold_duration: bool = False,
                     **settings: Any) -> PulseCheck:
    """A pulse for a specification (`shock_synthesis.synthesize`), its SRS
    checked against the specification's bands and its duration against
    the data's.

    Parameters
    ----------
    specification : ShockSpecification
        With limits (`ShapedShock.specification`). One without them is
        refused, since the synthesis would hold it to a band nobody
        chose.
    sample_rate : float
        Samples per second.
    tolerance : str or ShockTolerance
        The one it was written with, for the shares it asks for.
    duration : float or mapping
        The TE of the data in seconds (`data_duration`), or one per DOF.
    duration_range : (float, float), default `DURATION_RANGE`
        The pulse's TE allowed, as shares of the data's.
    crest : float, default `CREST`
        The crest factor both TE are read at.
    hold_duration : bool, default False
        Spread the wavelets in time so the pulse's TE is in the range
        allowed (`shock_synthesis.synthesize`, its `duration`). A pulse
        that cannot meet the spectrum and the duration together is then
        returned with what it misses (`ShockSynthesis.met`, and each
        channel's `shortfalls`) where one held to the spectrum alone is
        refused.
    **settings
        For `synthesize`: rating, half_cycles, dofs, progress.
    """
    from .compliance import srs_tolerance
    from .data import SIM, Srs
    from .shock_synthesis import synthesize

    chosen = _tolerance(tolerance)
    if 'warning_lower' not in specification.limits:
        raise ValueError('the specification has no tolerance band; write it '
                         'with one before a pulse is made to it')
    shortest, longest = (float(v) for v in duration_range)
    if not 0.0 < shortest < longest:
        raise ValueError('the durations allowed are two shares of the '
                         'data\'s, the lower first')
    wanted = settings.get('dofs')
    wanted = [str(d) for d in (specification.response_dof if wanted is None
                               else wanted)]
    held = (dict(duration) if isinstance(duration, Mapping)
            else dict.fromkeys(wanted, duration))
    absent = [d for d in wanted if d not in held]
    if absent:
        raise ValueError(f'no duration is given for {", ".join(absent)}')
    held = {d: _positive('a duration', held[d]) for d in wanted}
    if hold_duration:
        settings.update(duration=held, crest=crest,
                        duration_range=(shortest, longest))
    made = synthesize(specification, sample_rate=sample_rate, **settings)
    if specification.source == SIM:
        made.history.source = SIM
    own = [str(d) for d in specification.response_dof]
    points = np.asarray(specification.abscissa, dtype=float)
    spectrum, length = {}, {}
    for i, dof in enumerate(made.history.response_dof):
        row = np.real(made.history.ordinate[i])
        # read again from the record as it stands, not from the
        # synthesis's own account of it
        got = spectra(*peaks(row, points, sample_rate,
                             q=specification.q))[specification.kind]
        srs = Srs(points, got[None, :], response_dof=[dof],
                  ordinate_dim=['acceleration'], q=specification.q,
                  kind=specification.kind)
        result = srs_tolerance(specification, srs, own.index(dof),
                               percent=chosen.percent)
        over = 100.0 * float(np.mean(result['db'][result['judged']] >= 0.0))
        spectrum[dof] = {**result, 'nominal_percent': over,
                         'nominal_needed': chosen.nominal_percent,
                         'met': bool(result['passed']
                                     and over >= chosen.nominal_percent)}
        read = effective_duration(row, sample_rate, crest=crest)
        allowed = (shortest * held[dof], longest * held[dof])
        length[dof] = {
            'concentrated': read.concentrated, 'effective': read.effective,
            'data': held[dof], 'allowed': allowed,
            'met': bool(allowed[0] <= read.concentrated <= allowed[1])}
    return PulseCheck(made, spectrum, length)


@dataclass(eq=False)
class ReplicatedPulse:
    """A measured pulse conditioned to be played as it was.

    Attributes:
        specification: The waveform, from 0 s, every channel on one clock.
        shock: The window it was cut from.
        taper: The seconds tapered at each end.
        high_pass: The corner in Hz, or None.
        velocity: The conditioned pulse's velocity check per DOF. A
            velocity that does not end at rest is reported and not
            corrected.
        change_db: The largest change the conditioning made to each
            channel's maximax SRS, in dB, over the lines in `change_band`.
        change_band: (low, high) in Hz.
        findings: What the measured pulse has that a specification should
            not: clipping, which only an acceptance lets through, and a
            velocity that does not come back.
        acceptance: Who accepted a clipped pulse, when one was.
    """

    specification: TransientSpecification
    shock: Shock
    taper: float
    high_pass: float | None
    velocity: dict[str, ShockCheck]
    change_db: dict[str, float]
    change_band: tuple[float, float]
    findings: list[SpecifyFinding] = field(default_factory=list)
    acceptance: Acceptance | None = None


def replicate(history: TimeHistory, shock: Shock, *,
              dofs: Sequence[str] | None = None,
              valid: ArrayLike | None = None, taper: float = TAPER,
              high_pass: float | None = None, highest: float | None = None,
              noise: Shock | None = None,
              full_scale: float | Mapping[str, float] | None = None,
              known_change: float | Mapping[str, float] | None = None,
              acceptance: Acceptance | None = None) -> ReplicatedPulse:
    """The measured pulse, trimmed to its window and tapered to rest at
    both ends, for time waveform replication.

    The channels share one window and one taper, so the timing between
    them is as it was measured. Each one's offset ahead of the pulse is
    taken off. Nothing is scaled. Each is checked for clipping
    (`find_clipping`) and for a velocity that does not come back
    (`find_zero_shift`) before it is conditioned, and what is found is in
    `ReplicatedPulse.findings` and in the channel's comment.

    Parameters
    ----------
    history : TimeHistory
        The record.
    shock : Shock
        The window to keep.
    dofs, valid, noise, full_scale, known_change
        As for `reduce_event`.
    taper : float, default `TAPER`
        The share of the window under a cosine taper at each end, from 0
        to half. One that reaches into any channel's TE is refused.
    high_pass : float, optional
        A corner in Hz, no higher than `highest_high_pass` allows, for a
        pyroshock as for any shock. The filter runs over the record around
        the window before it is cut.
    highest : float, optional
        The highest SRS frequency, which sets that ceiling; a tenth of
        the sample rate when omitted.
    acceptance : Acceptance, optional
        Who accepted a clipped pulse.

    Raises
    ------
    ValueError
        For missing samples inside the window (a gap makes a pulse
        unusable, not repairable), a clipped channel with no acceptance,
        a taper that reaches the pulse, a
        corner over the ceiling, or a high-pass asked of a record with a
        zero shift.
    """
    from .data import TimeHistory, TransientSpecification
    from .filters import Filtering, filtered

    taper = float(taper)
    if not 0.0 <= taper <= 0.5:
        raise ValueError(f'the taper is a share of the window from 0 to 0.5, '
                         f'not {taper:g}')
    rate = float(history.sample_rate)
    highest = rate / 10.0 if highest is None else float(highest)
    if high_pass is not None:
        high_pass = _checked_corner(high_pass, highest)
    chosen = _channels(history, dofs)
    first, last = _window(history, shock)
    quiet = _quiet(history, shock, noise)
    data = np.real(np.asarray(history.ordinate))
    held = _validity(valid, data.shape) & np.isfinite(data)
    size = last - first
    ramp = round(taper * size)
    shape = np.ones(size)
    if ramp:
        rise = 0.5 * (1.0 - np.cos(np.pi * np.arange(ramp) / ramp))
        shape[:ramp] = rise
        shape[size - ramp:] = rise[::-1]
    band = (max(rate / size, 1.0), rate / 10.0)
    if not band[0] < band[1]:
        raise ValueError(f'the window is {count_of(size, "sample")}, too short to read a '
                         'spectrum of')
    lines = octave_frequencies(*band)
    acceptance = _checked_acceptance(acceptance)
    names = [str(history.response_dof[i]) for i in chosen]
    scales = _own('full scale', full_scale, names)
    changes = _own('known velocity change', known_change, names)
    start = float(history.abscissa[0]) + first / rate
    findings: list[SpecifyFinding] = []
    faults: list[str] = []
    rows, velocity, change = [], {}, {}
    for i, dof in zip(chosen, names, strict=True):
        if not held[i, first:last].all():
            raise ValueError(f'{dof} is missing samples inside the window; a '
                             'pulse with a gap is not replicated')
        ahead = data[i, quiet[0]:quiet[1]][held[i, quiet[0]:quiet[1]]]
        offset = float(ahead.mean()) if ahead.size >= _FEWEST_QUIET else 0.0
        x = data[i, first:last] - offset
        if not np.any(x):
            raise ValueError(f'{dof} never moves during the event')
        found = find_clipping(data[i, first:last], rate, channel=dof,
                              full_scale=scales[dof], start=start,
                              offset=offset)
        fault = ''
        if any(f.kind in CUT_OFF for f in found):
            if acceptance is None:
                raise ValueError(
                    f'{dof} is clipped, so what would be replicated is not '
                    'what happened; leave it out, or give an acceptance naming '
                    'who accepted')
            fault = ('; clipped, accepted by ' + acceptance.by
                     + (f' ({acceptance.reason})' if acceptance.reason else ''))
        shifted, _check = find_zero_shift(x, rate, channel=dof, start=start,
                                          known_change=changes[dof])
        if shifted:
            fault += (f'; {shifted[0].title.lower()}: '
                      f'{shifted[0].measured:.4g} m/s at the end')
        faults.append(fault)
        findings += [replace(f, channel=i) for f in (*found, *shifted)]
        made = x
        if high_pass is not None:
            if any(f.kind == 'zero_shift' for f in shifted):
                raise ValueError(f'{dof} has a zero shift, which a high-pass '
                                 'hides and does not correct; reject it')
            a, b = next(run for run in _runs(held[i])
                        if run[0] <= first and last <= run[1])
            around = filtered(_piece(data[i, a:b] - offset, rate, dof),
                              Filtering(low=high_pass))
            made = np.real(around.ordinate[0])[first - a:last - a]
        core = effective_duration(made, rate).concentrated_span
        if ramp and (core[0] * rate < ramp or core[1] * rate > size - 1 - ramp):
            raise ValueError(
                f'the taper reaches into {dof}\'s pulse: it is '
                f'{1e3 * ramp / rate:.4g} ms and the pulse runs from '
                f'{1e3 * core[0]:.4g} to {1e3 * core[1]:.4g} ms of a '
                f'{1e3 * size / rate:.4g} ms window; widen the window or '
                'shorten the taper')
        made = made * shape
        rows.append(made)
        velocity[dof] = check_shock(_piece(made, rate, dof))[0]
        before, after = (spectra(*peaks(v, lines, rate))['maximax']
                         for v in (x, made))
        change[dof] = float(np.max(np.abs(20.0 * np.log10(after / before))))
    said = (f'measured pulse from {start:g} s, {1e3 * ramp / rate:.4g} ms '
            'taper at each end'
            + ('' if high_pass is None else f', high-pass at {hertz(high_pass)}'))
    fields = TimeHistory.record_fields(history)
    spec = TransientSpecification(
        np.arange(size) / rate, np.asarray(rows),
        response_dof=names,
        ordinate_dim=['acceleration'] * len(chosen),
        ordinate_unit=[fields['ordinate_unit'][i] for i in chosen],
        comment=[f'{fields["comment"][i]} {said}{fault}'.strip()
                 for i, fault in zip(chosen, faults, strict=True)])
    spec.source = history.source
    return ReplicatedPulse(
        specification=spec, shock=shock, taper=ramp / rate,
        high_pass=high_pass, velocity=velocity, change_db=change,
        change_band=(float(lines[0]), float(lines[-1])), findings=findings,
        acceptance=acceptance if any(
            f.kind in CUT_OFF for f in findings) else None)


# ---- several controls ------------------------------------------------------


@dataclass(frozen=True, eq=False)
class ShockSpecificationSet:
    """One shock specification per control point.

    `carries_timing` and `carries_coherence` are False, and `statement`
    says so in words for a report.
    """

    specifications: dict[str, ShockSpecification]
    carries_timing: bool = False
    carries_coherence: bool = False
    statement: str = SET_STATEMENT

    @property
    def dofs(self) -> list[str]:
        """The control points, in order."""
        return list(self.specifications)


def at_controls(specifications: Sequence[ShockSpecification]) -> ShockSpecification:
    """One specification with a line for each control, from one written at
    each: what a test controlled at several takes. They share their lines,
    Q and kind, and each keeps its own limits."""
    from .data import ShockSpecification

    held = list(for_controls(specifications).specifications.values())
    if len(held) == 1:
        return held[0]
    first = held[0]
    if any(each.abscissa.shape != first.abscissa.shape
           or not np.allclose(each.abscissa, first.abscissa, rtol=1e-9) for each in held):
        raise ValueError('the specifications are on different lines; shape them over one band')
    made = ShockSpecification(
        first.abscissa, np.vstack([each.ordinate for each in held]),
        response_dof=[str(each.response_dof[0]) for each in held],
        ordinate_dim=[each.ordinate_dim[0] for each in held],
        ordinate_unit=[each.ordinate_unit[0] for each in held],
        comment=[each.comment[0] for each in held], q=first.q, kind=first.kind)
    made.limits = {key: np.vstack([each.limits[key] for each in held]) for key in first.limits}
    made.source = first.source
    return made


def for_controls(specifications: Sequence[ShockSpecification]
                 ) -> ShockSpecificationSet:
    """A set of specifications, one per control point. Each is written at
    one DOF, no DOF twice, and all at one Q and of one kind."""
    held: dict[str, ShockSpecification] = {}
    for spec in specifications:
        if len(spec.response_dof) != 1:
            raise ValueError('each specification of a set is written at one '
                             f'control; this one names {len(spec.response_dof)}')
        dof = str(spec.response_dof[0])
        if dof in held:
            raise ValueError(f'{dof} has two specifications; keep one')
        held[dof] = spec
    if not held:
        raise ValueError('a set needs at least one specification')
    if len({(s.q, s.kind) for s in held.values()}) > 1:
        raise ValueError('the specifications are at different Q or of '
                         'different kinds; one run is controlled to one')
    return ShockSpecificationSet(held)
