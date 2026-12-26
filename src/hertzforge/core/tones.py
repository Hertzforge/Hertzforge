"""Sines and narrow bands of random found in a record, and taken off its
broadband floor.

A record from a vehicle with rotating machinery is a broadband floor with
tones on it, and a specification has to be written for the two apart: the
floor as a density, a sine as a peak amplitude, a narrow band of random as
a density over its width. A tone left in an autospectrum and enveloped with
it is written as a density it never had, one that moves with the line
spacing. This module does the separation in steps, each its own function:

1. `usable_band` finds where the spectrum rolls off toward either end, as
   at an anti-alias filter, and only the band between is read.
   `broadband_floor` estimates the floor under it: at every line,
   a straight line (on log density) through the medians of the two halves
   of a window about it, with the lines that stand over the floor left out
   and the estimate repeated.
2. `find_candidates` takes every group of lines that rises a stated number
   of decibels over the floor, and never less than chance would lift one
   line of a clean record at the spectrum's degrees of freedom. The rise is
   a local one, over the lines on both its sides, so an edge is none.
3. `read_evidence` puts each one through the published tests that tell a
   sine from narrowband random (below) and returns the numbers, with a
   suggestion and whether the tests agree.
4. The level is read: a sine through `core.tone_readout.read_tone`, which
   sums its lines and so does not move with the resolution, and a narrow
   band as its mean square over the floor and its width.
5. `harmonic_families` groups the frequencies that are whole multiples of
   one fundamental.

`find_tones` runs these on one record and returns a `ToneFinding`.
`lift_tones` takes the tones off the floor, `track_tone` follows one that
drifts, `match_tones` puts the tones of several records together, and
`tone_floor_specification` and `tone_specification` write the result as
the objects a mixed-mode or a sine test already takes.

**Sine or narrowband random.** No numeric threshold for this was found
published, and field tones are rarely purely either, so the class is
suggested here and confirmed by the user (`FoundTone.confirm`). The
specification functions refuse a tone nobody confirmed. The three tests:

- *Width.* A sine is as wide as the window's leakage makes it, a narrow
  band as wide as it is. The width used is the statistical bandwidth,
  (∫G df)²/∫G² df of the lines above the floor, as a ratio to the same
  number for a pure sine under the same window: 1 for a sine.
  In a harmonic family a sine's width is the same at every order and a
  narrow band's grows with it (`ToneFamily.width_growth`: 0 and 1). A sine
  whose speed wanders also widens with order.
- *Kurtosis.* The band-passed signal of a sine has a kurtosis of 1.5, of
  Gaussian random 3. Floor passed with a sine raises its kurtosis: with a
  share s of the passed mean square in the sine, 3 - 1.5 s² is expected,
  and the reading is compared with that. The histogram is returned too.
- *Spread.* The rms of the passed band from block to block (one block is
  one frame of the analysis) is constant for a steady sine. Its coefficient
  of variation is compared with what a steady sine in this much floor would
  give, and with what random of this width would.

Each test reads on a scale from its sine value (0) to its random value (1)
and says 'sine' in the lowest third, 'narrowband' in the highest, and
'undecided' between: that division is this project's own.

**What cannot be told.** A band narrower than about one over the record's
length is a sine for as long as the record lasts. A resonance of the
structure standing over the floor is a narrow band of random by every one
of these tests: whether it belongs in a specification is not a question the
record answers. Two sines nearer than the resolution stand as one spike;
`read_evidence` looks for them at the resolution of the whole record and
reports the parts (`Evidence.parts`), and when they are nearer than that
too, the tests disagree and say so.

Everything is in the units the record is stored in (SI).

References
----------
The signs a sine is told by, and the way its amplitude and its floor are
read, follow this one. The statistics each test is held against, the
statistical bandwidth, the random error of a mean square read over a band
and the noise bandwidth of a window, are standard and are worked out here.

1. MIL-STD-810H (2019). *Environmental Engineering Considerations and
   Laboratory Tests*, Method 514.8, Annex F. The width of harmonics and the
   band-passed histogram as signs of a sine, the block-to-block deviation at
   a spike, the logarithmic interpolation of the floor across a spike, the
   sine's peak as root two times the spike's rms, and a narrow band's
   density as its mean square over its width.
"""

from __future__ import annotations

import copy
import itertools
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from .averaging import Averaging
from .data import SIM, Psd, TimeHistory, _even_steps, source_of
from .decibels import db_ratio
from .field_limit import CONFIDENCE, COVERAGE, FieldSet, field_limit
from .kurtosis import kurtosis
from .mixed_mode import MixedSpecification, Narrowband, Tone
from .ranges import digits, hertz
from .sine import (
    BASE_CYCLES,
    LINEAR,
    LOG,
    SineSweepSpecification,
    SineTone,
    vold_kalman,
)
from .tone_readout import ToneReading, leakage, line_spacing, read_tone
from .wording import agreeing, count_of

SINE = 'sine'
NARROWBAND = 'narrowband'
UNDECIDED = 'undecided'
#: two or more sines the analysis reads as one spike
UNRESOLVED = 'unresolved'

# None of the numbers below has a published source: each is this project's
# own default, and each that changes an answer is a parameter.

#: how far over the floor a line stands to be a candidate, dB
RISE_DB = 6.0

#: the chance that a clean record of broadband noise yields a candidate at
#: all; it raises the threshold over `RISE_DB` on a lightly averaged spectrum
CHANCE = 1e-3

#: how far over the floor the lines beside a candidate still belong to it, dB
EDGE_DB = 3.0

#: the lines the floor is read over, about each line
FLOOR_LINES = 129

#: lines this far under the tallest hold nothing (rounding, not a floor), dB
RANGE_DB = 120.0

#: how deep the valley between two peaks is before they are two, dB
VALLEY_DB = 6.0

#: the width ratios at which a line reads as a sine's and as a band's
SINE_WIDTH, BAND_WIDTH = 1.0, 2.5

#: the part of the way from a test's sine value to its random value within
#: which it says neither
UNDECIDED_FROM, UNDECIDED_TO = 1.0 / 3.0, 2.0 / 3.0

#: the fewest blocks the kurtosis and the spread are judged on
LEAST_BLOCKS = 8

#: the share of a candidate's mean square its separate lines hold, at the
#: whole record's resolution, before it is called several sines
PARTS_SHARE = 0.95

#: how far a frequency may be off a whole multiple of a fundamental, lines
ORDER_LINES = 0.25
#: the highest order looked for
MAX_ORDER = 20

#: how far floor plus tones may be from the record's mean square, as a share
BALANCE = 0.05

#: how far apart one tone's frequency may be between records, as a share: the
#: width of the band a nominally constant rotor speed is given
MATCH_SHARE = 0.025
#: how far apart one family's fundamental may be between records, as a share
SPEED_SHARE = 0.10
#: what a tracked tone's level is in a record: the highest along its track,
#: or that of the whole record
HIGHEST, RECORD = 'highest', 'record'


#: a roll-off: the level falls this many dB within this many octaves and
#: does not come back. That is 22 dB an octave, between a filter of third
#: order and one of fourth; the response past a resonance falls at 12
ROLL_DB, ROLL_OCTAVES = 15.0, 0.68
#: and, where it falls this far at all, within this many. The flank of a
#: resonance is as steep as a filter over the first part, and then is not
FAR_DB, FAR_OCTAVES = 24.0, 1.22
#: a level this far down past a roll-off is a stop band's, dB
STOP_DB = 30.0
#: how far under the pass band the usable band ends, dB
BAND_END_DB = 2.5
#: the lines a median smooths the level over before its rises are cut off,
#: more than a tone fills under Hann
SMOOTHED_LINES = 9


# ---- the usable band --------------------------------------------------------

@dataclass(frozen=True)
class UsableBand:
    """The part of a spectrum its tones and floor are read in: what
    `usable_band` returns.

    `low` and `high` are its ends in Hz and `first` and `last` the lines
    there. `rolls_low` and `rolls_high` say that the end is a filter's
    roll-off, and not the end of the spectrum.
    """

    low: float
    high: float
    first: int
    last: int
    rolls_low: bool = False
    rolls_high: bool = False

    @property
    def lines(self) -> slice:
        """The band's lines, to index a spectrum with."""
        return slice(self.first, self.last + 1)

    def describe(self) -> str:
        """The band in words, each end that is a roll-off named."""
        ends = [word for word, there in (('below', self.rolls_low),
                                         ('above', self.rolls_high)) if there]
        said = f'read from {hertz(self.low, self.high)}'
        if ends:
            said += f'; the spectrum rolls off {" and ".join(ends)}'
        return said


def _log_level(g: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(log10 of the density, which lines hold any); NaN at the others."""
    with np.errstate(invalid='ignore'):
        written = np.isfinite(g) & (g > 0.0)
    if written.any():
        written &= g > np.max(g[written]) * 10.0 ** (-RANGE_DB / 10.0)
    level = np.full(g.shape, np.nan)
    level[written] = np.log10(g[written])
    return level, written


def _smoothed(level: np.ndarray) -> np.ndarray:
    """The running median of a level, empty lines as low as a line can be.
    A median leaves an edge where it is."""
    from scipy.ndimage import median_filter

    held = np.isfinite(level)
    if not held.any():
        return np.zeros(len(level))
    lowest = np.max(level[held]) - RANGE_DB / 10.0
    return median_filter(np.where(held, level, lowest), SMOOTHED_LINES,
                         mode='nearest')


def _two_sided(level: np.ndarray, width: int) -> np.ndarray:
    """A level with every rise narrower than `width` lines cut off at the
    higher of its two sides. An edge, which has one side only, is left as it
    is, and so is a level that ends where the spectrum does."""
    from scipy.ndimage import maximum_filter1d, minimum_filter1d

    width = max(int(width), 1)
    padded = np.pad(level, width, constant_values=np.inf)
    least = minimum_filter1d(padded, width, mode='nearest')
    # the second pass looks the other way, which an even width needs
    return maximum_filter1d(least, width, mode='nearest',
                            origin=0 if width % 2 else -1)[width:-width]


def _octave_wide(level: np.ndarray, lines: int) -> np.ndarray:
    """`_two_sided` on evenly spaced lines from the first up, over an octave
    or `lines`, whichever is wider: a resonance and a narrow band are gone
    from it at any resolution, and a pass band is not."""
    n = len(level)
    first = np.arange(n)
    # line i is at i + 1 spacings, so an octave from it ends at 2i + 1
    last = np.minimum(np.maximum(first + lines - 1, 2 * first + 1), n - 1)
    # the least over every such stretch, then the most over the stretches a
    # line is in, each from a table of powers of two
    least = _over(level, first, last, np.minimum)
    begins = np.searchsorted(last, first)
    held = _over(least, begins, first, np.maximum)
    start = min(lines, n)
    held[:start] = np.maximum(held[:start],
                              np.minimum.accumulate(level[:start]))
    return held


def _over(values: np.ndarray, first: np.ndarray, last: np.ndarray,
          of: np.ufunc) -> np.ndarray:
    """`of` over each stretch from `first` to `last`, both ends in it."""
    table = [values]
    while 2 ** len(table) <= len(values):
        step = 2 ** (len(table) - 1)
        table.append(of(table[-1][:-step], table[-1][step:]))
    out = np.empty(len(first))
    power = np.floor(np.log2(last - first + 1)).astype(int)
    for k in np.unique(power):
        at = power == k
        out[at] = of(table[k][first[at]], table[k][last[at] - 2 ** k + 1])
    return out


def _within(octaves: np.ndarray, down: np.ndarray, most: float,
            never: bool) -> np.ndarray:
    """Whether each line's `down` is no more than `most` octaves on; `never`
    where there is no such line."""
    there = down < len(octaves)
    return np.where(there, octaves[np.minimum(down, len(octaves) - 1)]
                    - octaves <= most, never)


def _roll_off(octaves: np.ndarray, level: np.ndarray) -> int | None:
    """The last line before a level rolls off toward its end, or None.
    `octaves` goes up outward; `level` is in dB."""
    # the highest level from each line outward: what comes back is not down
    left = np.maximum.accumulate(level[::-1])[::-1]
    down = np.searchsorted(-left, -(left - ROLL_DB), side='left')
    falls = _within(octaves, down, ROLL_OCTAVES, False)
    falls &= _within(octaves, np.searchsorted(
        -left, -(left - FAR_DB), side='left'), FAR_OCTAVES, True)
    runs = _groups(falls, 0)
    if not runs:
        return None
    # a step down to a level that still carries the record is inside the
    # band; the first to reach a stop band ends it, or else the outermost
    steep, _ = next(
        (run for run in runs
         if left[run[0]] - left[down[run[1]]] >= STOP_DB), runs[-1])
    first = steep
    # a gentle filter falls that fast only well past its corner: back to
    # where the level begins to bend, at half the rate, and not an octave
    bends = np.searchsorted(octaves, octaves + ROLL_OCTAVES / 2.0)
    bends = left - left[np.minimum(bends, len(left) - 1)] >= ROLL_DB / 4.0
    while (first > 0 and bends[first - 1]
           and octaves[steep] - octaves[first - 1] <= 0.75):
        first -= 1
    inside = (octaves >= octaves[first] - 1.0) & (octaves <= octaves[first])
    slope = 0.0
    if inside.sum() >= 8:
        slope = float(np.clip(np.polyfit(octaves[inside], level[inside], 1)[0],
                              -12.0, 0.0))
    held = (left[first] - BAND_END_DB
            + slope * (octaves[first:] - octaves[first]))
    under = np.flatnonzero(left[first:] < held)
    return first + int(under[0]) - 1 if len(under) else None


def usable_band(frequencies: Any, density: Any, *,
                lines: int = FLOOR_LINES) -> UsableBand:
    """The band of a spectrum between its filters' roll-offs.

    Nearly every recorded signal ends in an anti-alias filter's roll-off,
    and many begin at a high-pass corner. Past either the lines hold what
    the filter left, and an edge has a floor on one side only, so nothing
    there can be judged against its surroundings. An end is a roll-off where
    the level falls `ROLL_DB` within `ROLL_OCTAVES`, and `FAR_DB` within
    `FAR_OCTAVES` if that far, and does not come back before the spectrum
    ends; the band stops where the level is
    `BAND_END_DB` under the pass band. Rises narrower than an octave (or
    half of `lines`) are cut off first, so a tone, a narrow band and the
    fall past a resonance are not taken for one. A gentler fall is left in
    the band, and the floor follows it. These numbers are this project's own.

    A structure whose response falls as steeply as a filter, as two stages
    of isolation do, reads as one: state the band then
    (`find_tones(band=...)`).

    Parameters
    ----------
    frequencies, density : array-like
        The autospectrum and its evenly spaced lines, Hz.
    lines : int, default `FLOOR_LINES`
        As `broadband_floor` takes it.

    Returns
    -------
    UsableBand
        All the lines above 0 Hz where neither end rolls off.
    """
    f = np.asarray(frequencies, dtype=np.float64).ravel()
    g = np.asarray(density, dtype=np.float64).ravel()
    start = int(np.searchsorted(f, 0.0, side='right'))
    f, end = f[start:], len(f) - 1
    whole = UsableBand(float(f[0]), float(f[-1]), start, end)
    level, written = _log_level(g[start:])
    if written.sum() < 9 or abs(f[0] / (f[1] - f[0]) - 1.0) > 1e-3:
        # an octave is counted in lines, so they start one spacing from 0
        return whole
    level = 10.0 * _octave_wide(_smoothed(level), max(int(lines) // 2, 1))
    octaves = np.log2(f)
    top = _roll_off(octaves, level)
    bottom = _roll_off(-octaves[::-1], level[::-1])
    first = 0 if bottom is None else len(f) - 1 - bottom
    last = len(f) - 1 if top is None else top
    if last - first < 8:
        return whole
    return UsableBand(float(f[first]), float(f[last]), start + first,
                      start + last, bottom is not None, top is not None)


def _band_of(f: np.ndarray, g: np.ndarray, lines: int,
             band: UsableBand | Sequence[float] | None) -> UsableBand:
    """The band given, as lines of this spectrum, or the one it has."""
    if band is None:
        return usable_band(f, g, lines=lines)
    low, high = ((band.low, band.high) if isinstance(band, UsableBand)
                 else (float(v) for v in band))
    at = np.flatnonzero((f > 0.0) & (f >= low * (1.0 - 1e-9))
                        & (f <= high * (1.0 + 1e-9)))
    if len(at) < 9:
        raise ValueError(f'the band from {hertz(low, high)} holds '
                         f'{count_of(len(at), "line")}; a floor is read over nine or more')
    rolls = ((band.rolls_low, band.rolls_high)
             if isinstance(band, UsableBand) else (False, False))
    return UsableBand(float(f[at[0]]), float(f[at[-1]]), int(at[0]),
                      int(at[-1]), *rolls)


# ---- the floor -------------------------------------------------------------

def _medians_line(level: np.ndarray, use: np.ndarray, half: int) -> np.ndarray:
    """At every line, the straight line through the medians of the `half`
    used lines below it and the `half` above; NaN with fewer than two."""
    where = np.flatnonzero(use)
    half = min(half, len(where) // 2)
    if half < 1:
        return np.full(len(level), np.nan)
    blocks = np.lib.stride_tricks.sliding_window_view
    middle = np.median(blocks(level[where], half), axis=1)
    center = np.mean(blocks(where.astype(float), half), axis=1)
    i = np.arange(len(level))
    # near an end the two blocks stop at it, and the line runs on through
    first = np.clip(np.searchsorted(where, i) - half, 0,
                    len(where) - 2 * half)
    x1, x2 = center[first], center[first + half]
    y1, y2 = middle[first], middle[first + half]
    # no farther than half a span past the blocks' centers, so a steep
    # slope is not run off the end of the spectrum
    x = np.clip(i, x1 - 0.5 * (x2 - x1), x2 + 0.5 * (x2 - x1))
    return y1 + (y2 - y1) * (x - x1) / (x2 - x1)


def _median_ratio(dof: float) -> float:
    """The median of an averaged line over its mean."""
    from scipy.stats import chi2

    return float(chi2.ppf(0.5, dof) / dof)


def _edge(dof: float | None) -> float:
    """The ratio to the floor past which a line is not the floor's:
    `EDGE_DB`, or what one line in a hundred passes by chance if that is
    more, so a lightly averaged floor is not pared down to its low lines."""
    ratio = 10.0 ** (EDGE_DB / 10.0)
    if dof is None:
        return ratio
    from scipy.stats import chi2

    return max(ratio, float(chi2.isf(0.01, dof) / dof))


def broadband_floor(density: Any, *, dof: float | None = None,
                    lines: int = FLOOR_LINES,
                    band: UsableBand | None = None) -> np.ndarray:
    """The broadband floor under an autospectrum, at every line of it.

    A tone fills a few lines of any window, so a median passes over it. The
    window is read as two halves, whose medians set a level and a slope, so a
    floor that climbs or falls is followed, to the ends of the spectrum.
    Lines more than `EDGE_DB` over the estimate (more, where `dof` says that
    chance lifts them that far) are left out and it is read again, until the
    lines left out stop changing. A line is left out only where it also
    stands over the lines on both its sides: the edge of a pass band does
    not, and leaving it out would let the stop band set the floor under the
    pass band.

    Parameters
    ----------
    density : array-like
        The autospectrum on evenly spaced lines. Lines that are zero or not
        finite are passed over.
    dof : float, optional
        The spectrum's degrees of freedom. The median of an averaged line is
        under its mean, by 1.6 dB for one frame; given, that is put back.
        Give it for a spectrum of few frames.
    lines : int, default `FLOOR_LINES`
        The window, in lines. Features narrower than about a quarter of it
        are passed over, wider ones are followed; the default is this
        project's own.
    band : UsableBand, optional
        The lines to read it in (`usable_band`). No line outside is used,
        and the floor there is NaN. Every line when omitted.

    Returns
    -------
    ndarray
        The floor, in the density's units. Where only tones hold anything it
        is `RANGE_DB` under the tallest line, the least that is read.
    """
    if int(lines) < 9:
        raise ValueError('the floor is read over at least nine lines')
    g = np.asarray(density, dtype=np.float64).ravel()
    out = np.full(g.shape, np.nan)
    inside = slice(None) if band is None else band.lines
    level, written = _log_level(g[inside])
    half = int(lines) // 2
    smooth = _smoothed(level)
    sides = _two_sided(smooth, int(lines))
    alone = _alone(written, half // 2)
    if alone.any():
        # a sine on a line of its own over nothing leaves the lines between
        # empty: its lines are no floor, and where no others hold anything
        # the floor is as low as a line can be read
        written &= ~alone
        if written.sum() < 2:
            out[inside] = 10.0 ** (np.nanmax(level) - RANGE_DB / 10.0)
            return out
    use = written.copy()
    over = np.log10(_edge(dof))
    if dof is not None:
        over -= np.log10(_median_ratio(float(dof)))
    floor = _medians_line(level, use, half)
    for _ in range(8):
        with np.errstate(invalid='ignore'):
            kept = written & ~((level > floor + over) & (level > sides + over))
        if kept.sum() < 8 or np.array_equal(kept, use):
            break
        use = kept
        floor = _medians_line(level, use, half)
    floor = _to_the_knee(floor, _two_sided(smooth, half), half,
                         band is not None and band.rolls_high)
    out[inside] = 10.0 ** floor
    return out if dof is None else out / _median_ratio(float(dof))


def _alone(written: np.ndarray, width: int) -> np.ndarray:
    """The lines that hold something in runs of `width` or fewer, where most
    lines hold nothing; none where most of them do."""
    out = np.zeros(written.shape, dtype=bool)
    if 2 * int(written.sum()) < written.size:
        for first, last in _groups(written, 0):
            if last - first < width:
                out[first:last + 1] = True
    return out


def _sides(g: np.ndarray, lines: int, dof: float,
           band: UsableBand | None = None) -> np.ndarray:
    """The density at every line with each rise narrower than `lines` cut off
    at the higher of its two sides; NaN outside the band."""
    inside = slice(None) if band is None else band.lines
    out = np.full(g.shape, np.nan)
    out[inside] = 10.0 ** _two_sided(_smoothed(_log_level(g[inside])[0]),
                                     int(lines)) / _median_ratio(dof)
    return out


def _to_the_knee(floor: np.ndarray, sides: np.ndarray, half: int,
                 rolls_high: bool) -> np.ndarray:
    """The floor brought down to the level itself over the first `half`
    lines, and the last where the band ends in a roll-off: a level that
    begins to roll off bends faster than a straight line through two medians
    follows. The line at half the sample rate holds half a density, so an
    end that is the spectrum's own is left."""
    off = floor - sides
    middle = off[half:-half] if len(off) > 4 * half else off
    if not np.isfinite(middle).any():
        return floor
    # the level cut at its lower side is under its median by chance, by this
    # much, and scatters about that
    under = float(np.nanmedian(middle))
    scatter = 1.4826 * float(np.nanmedian(np.abs(middle - under)))
    most = sides + under + 2.0 * scatter
    ends = np.arange(len(floor)) < half
    if rolls_high:
        ends |= ends[::-1]
    return np.where(ends, np.fmin(floor, most), floor)


# ---- candidates -------------------------------------------------------------

@dataclass(frozen=True)
class Candidate:
    """A group of lines standing over the floor.

    `first`, `last` and `top` are line numbers: the group's ends and its
    tallest line. `low` and `high` are the group's edges in Hz, the outer
    sides of its end lines; `peak` the tallest line's density, `floor` the
    floor under it and `rise_db` the one over the other. `spacing` is the
    line spacing. The rise is a density's and goes with the spacing: a sine
    stands 3 dB higher over its floor at half the spacing. `floor_lines` and
    `band` are the floor's window and the band it was found with, kept so
    that a later step reads the same floor.
    """

    frequency: float
    first: int
    last: int
    top: int
    low: float
    high: float
    peak: float
    floor: float
    rise_db: float
    spacing: float
    floor_lines: int = FLOOR_LINES
    band: UsableBand | None = None


def _dof_of(psd: Psd, record: int, averaging: Averaging) -> float:
    stated = getattr(psd, 'statistical_dof', None)
    if stated is not None:
        value = float(np.atleast_1d(np.asarray(stated, dtype=float))[record])
        if np.isfinite(value) and value > 0.0:
            return value
    return float(averaging.statistical_dof().equivalent)


def _density_of(psd: Psd, record: int) -> tuple[np.ndarray, np.ndarray]:
    """(frequencies, density), or a refusal that names what is wrong."""
    refusal = psd.tone_refusal(record)
    if refusal is not None:
        raise ValueError(refusal)
    f = np.asarray(psd.abscissa, dtype=np.float64)
    g = np.asarray(np.real(psd.ordinate[record]), dtype=np.float64)
    bad = np.flatnonzero(~np.isfinite(g))
    name = psd.response_dof[record]
    if len(bad):
        raise ValueError(f'{name}: the line at {hertz(f[bad[0]])} holds no '
                         'number; tones are found on an intact spectrum')
    if not np.any(g[f > 0.0] > 0.0):
        raise ValueError(f'{name}: the spectrum is zero at every line above '
                         '0 Hz: a dead channel holds no tone and no floor')
    return f, g


def _threshold(rise_db: float, chance: float, dof: float, lines: int) -> float:
    """The ratio to the floor a line has to pass to be a candidate."""
    from scipy.stats import chi2

    if not float(rise_db) > 0.0:
        raise ValueError('a candidate rises more than 0 dB over the floor')
    if not 0.0 < float(chance) < 1.0:
        raise ValueError('the chance of a false candidate is between 0 and 1')
    by_chance = chi2.isf(float(chance) / max(lines, 1), dof) / dof
    return max(db_ratio(rise_db, what='a rise over the floor'), float(by_chance))


def smallest_sine(psd: Psd, record: int = 0, *, averaging: Averaging,
                  rise_db: float = RISE_DB, chance: float = CHANCE,
                  floor_lines: int = FLOOR_LINES,
                  band: UsableBand | Sequence[float] | None = None
                  ) -> np.ndarray:
    """The peak amplitude of the smallest sine `find_candidates` would see
    at each line.

    A sine narrower than the resolution is spread over the window's noise
    bandwidth, so it reads low in density: it stands (A²/2)/(B_w Δf) over
    the floor on a line, and less between two. This is that relation turned
    round, for a sine midway between lines, the worst place. A record with
    nothing found holds no sine larger than this, scatter aside.

    Parameters are those of `find_candidates`. Returns one amplitude per
    line, in the record's units; NaN outside the usable band, where no tone
    is looked for.
    """
    f, g = _density_of(psd, record)
    dof = _dof_of(psd, record, averaging)
    ratio = _threshold(rise_db, chance, dof, len(f))
    floor = broadband_floor(g, dof=dof, lines=floor_lines,
                            band=_band_of(f, g, floor_lines, band))
    share = leakage(averaging).peak_share(0.5)
    return np.sqrt(2.0 * (ratio - 1.0) * floor * line_spacing(f) / share)


def _groups(over: np.ndarray, gap: int) -> list[tuple[int, int]]:
    """Runs of true lines, those `gap` or fewer lines apart joined."""
    where = np.flatnonzero(over)
    if not len(where):
        return []
    cut = np.flatnonzero(np.diff(where) > gap + 1)
    starts = np.concatenate([[0], cut + 1])
    ends = np.concatenate([cut, [len(where) - 1]])
    return [(int(where[a]), int(where[b])) for a, b in zip(starts, ends)]


def _split(g: np.ndarray, first: int, last: int, ratio: float, tall: np.ndarray
           ) -> list[tuple[int, int]]:
    """A group cut at each valley `ratio` under the lower peak beside it,
    where both peaks are candidates of their own (`tall`)."""
    top = first + int(np.argmax(g[first:last + 1]))
    for side in (range(top + 1, last + 1), range(top - 1, first - 1, -1)):
        low = top
        for i in side:
            if g[i] < g[low]:
                low = i
            elif tall[i] and g[i] > ratio * g[low]:
                # the valley's floor line goes with neither peak's top
                a, b = sorted((top, i))
                valley = a + int(np.argmin(g[a:b + 1]))
                return (_split(g, first, valley, ratio, tall)
                        + _split(g, valley + 1, last, ratio, tall))
    return [(first, last)]


def find_candidates(psd: Psd, record: int = 0, *, averaging: Averaging,
                    rise_db: float = RISE_DB, chance: float = CHANCE,
                    floor_lines: int = FLOOR_LINES,
                    low: float | None = None, high: float | None = None,
                    band: UsableBand | Sequence[float] | None = None
                    ) -> list[Candidate]:
    """The groups of lines that stand over the broadband floor.

    A candidate is a rise with floor on both its sides, narrower than the
    floor's window. The edge of a pass band has it on one side only, and is
    never one, however far it stands over the stop band.

    Parameters
    ----------
    psd : Psd
        An averaged autospectrum on evenly spaced lines.
    record : int, default 0
        Which record of it.
    averaging : Averaging
        What it was averaged with. The window says how far a sine leaks and
        what noise bandwidth it is read through, and without it no line's
        width means anything.
    rise_db : float, default `RISE_DB`
        How far over the floor a line stands to be a candidate, dB. The
        default is this project's own. See `smallest_sine` for the amplitude
        this comes to.
    chance : float, default `CHANCE`
        The chance that broadband noise alone yields a candidate, over all
        the lines; the threshold is raised over `rise_db` to keep it. This
        project's own.
    floor_lines : int, default `FLOOR_LINES`
        As `broadband_floor`'s `lines`.
    low, high : float, optional
        Look only between these, Hz. The floor is still read over the band.
    band : UsableBand or (float, float), optional
        The band the floor and the tones are read in, Hz; `usable_band`'s
        when omitted. Give (0, inf) for every line.

    Returns
    -------
    list of Candidate
        In order of frequency; empty when nothing stands over the floor.

    Raises
    ------
    ValueError
        For a spectrum no tone can be read off (`Psd.tone_refusal`), a line
        that holds no number, or a spectrum of zeros.
    """
    from scipy.stats import f as f_law

    f, g = _density_of(psd, record)
    spacing = line_spacing(f)
    dof = _dof_of(psd, record, averaging)
    ratio = _threshold(rise_db, chance, dof, len(f))
    band = _band_of(f, g, floor_lines, band)
    floor = broadband_floor(g, dof=dof, lines=floor_lines, band=band)
    # a rise is held to the higher of its two sides as well as to the floor
    stood = np.fmax(floor, _sides(g, floor_lines, dof, band))
    kernel = leakage(averaging)
    looked = f > 0.0
    looked &= g > np.max(g) * 10.0 ** (-RANGE_DB / 10.0)
    if low is not None:
        looked &= f >= float(low)
    if high is not None:
        looked &= f <= float(high)
    with np.errstate(invalid='ignore'):
        tall = looked & (g > ratio * stood)
        edge = looked & (g > _edge(dof) * stood)
    # two estimates of one level differ by chance, more so the fewer the
    # degrees of freedom: a valley is one only past that
    valley = max(10.0 ** (VALLEY_DB / 10.0), float(f_law.isf(1e-4, dof, dof)))
    found = []
    for a, b in _groups(edge | tall, kernel.half_width):
        if not tall[a:b + 1].any():
            continue
        for first, last in _split(g, a, b, valley, tall):
            if tall[first:last + 1].any():
                found.append((first, last))
    made = []
    for first, last in found:
        top = first + int(np.argmax(g[first:last + 1]))
        made.append(Candidate(
            frequency=float(f[top]), first=first, last=last, top=top,
            low=float(f[first] - spacing / 2), high=float(f[last] + spacing / 2),
            peak=float(g[top]), floor=float(floor[top]),
            rise_db=float(10.0 * np.log10(g[top] / floor[top])),
            spacing=spacing, floor_lines=int(floor_lines), band=band))
    # a strong sine's side lobes stand over a low floor as groups of their
    # own: under Hamming, 43 dB down and a few lines off
    kept: list[Candidate] = []
    for one in sorted(made, key=lambda c: -c.peak):
        leaked = 0.0
        for other in kept:
            apart = min(abs(one.top - other.top), len(kernel.shape) // 2)
            # the envelope of the lobes: the tallest share within a line
            near = kernel.share(np.linspace(apart - 1.0, apart + 1.0, 21))
            leaked += ((other.peak - other.floor) * kernel.noise_bandwidth
                       * float(np.max(near)))
        if one.peak - one.floor > 4.0 * leaked:
            kept.append(one)
    return sorted(kept, key=lambda c: c.frequency)


# ---- sine or narrowband -----------------------------------------------------

@dataclass(frozen=True)
class ToneTest:
    """One test's reading: its `value`, what a `sine` and what `random`
    would read in the same place, and what it `says` ('sine', 'narrowband'
    or 'undecided')."""

    name: str
    value: float
    sine: float
    random: float
    says: str

    @property
    def position(self) -> float:
        """Where the value lies from the sine's (0) to random's (1)."""
        if not np.isfinite(self.value) or self.random == self.sine:
            return float('nan')
        return (self.value - self.sine) / (self.random - self.sine)


def _tested(name: str, value: float, sine: float, random: float,
            enough: bool = True) -> ToneTest:
    test = ToneTest(name, float(value), float(sine), float(random), UNDECIDED)
    where = test.position
    if not enough or not np.isfinite(where):
        return test
    says = (SINE if where < UNDECIDED_FROM
            else NARROWBAND if where > UNDECIDED_TO else UNDECIDED)
    return replace(test, says=says)


@dataclass(frozen=True, eq=False)
class Evidence:
    """What the tests read on one candidate.

    `width`, `kurtosis` and `spread` are `ToneTest`s; the last two are None
    where only a spectrum was given. `suggestion` is 'sine' or 'narrowband'
    when at least two tests say so and none of the others outnumbers them,
    'unresolved' when the candidate is several sines, else 'undecided'.
    `agree` is whether all three tests said the same. `histogram` is
    (edges, density) of the passed signal over its rms: two horns at ±1.41
    for a sine, a bell for random. `blocks` is how many blocks the spread was
    read over, `tone_share` the share of the passed mean square that is over
    the floor. `parts` holds the separate sines seen at the whole record's
    resolution, as (frequency, amplitude), and `parts_share` the share of the
    candidate's mean square they hold together. `notes` says in words what
    the numbers do not.
    """

    width: ToneTest
    kurtosis: ToneTest | None
    spread: ToneTest | None
    suggestion: str
    agree: bool
    blocks: int
    tone_share: float
    histogram: tuple[np.ndarray, np.ndarray] | None = field(
        default=None, repr=False)
    parts: tuple[tuple[float, float], ...] = ()
    parts_share: float = 0.0
    notes: tuple[str, ...] = ()

    @property
    def tests(self) -> tuple[ToneTest, ...]:
        """The tests that were made."""
        return tuple(t for t in (self.width, self.kurtosis, self.spread)
                     if t is not None)

    def describe(self) -> str:
        """The three numbers in one line, each beside what a sine and what
        random would give."""
        said = '; '.join(
            f'{t.name} {t.value:.3g} (sine {t.sine:.3g}, random '
            f'{t.random:.3g}): {t.says}' for t in self.tests)
        return f'{self.suggestion}{"" if self.agree else ", tests disagree"}: {said}'


class _Record:
    """The analyzed span of one record, transformed once for every band
    read from it."""

    def __init__(self, x: np.ndarray, rate: float, block: int) -> None:
        from scipy import fft

        self.blocks: int = len(x) // block
        x = x[:self.blocks * block]
        x = x - x.mean()
        self.n, self.rate, self.block = len(x), rate, block
        self.df: float = rate / self.n
        self.lines: np.ndarray = fft.rfft(x)
        # periodic Hann over the whole record, as `window_shape` gives it
        taper = Averaging(self.n, window='hann').shape()
        fine = fft.rfft(x * taper)
        self.fine: np.ndarray = 2.0 * np.abs(fine) ** 2 / (rate * np.sum(taper ** 2))

    def band(self, low: float, high: float) -> np.ndarray:
        """The analytic signal of the band between `low` and `high`, Hz, on
        a clock just fast enough for it: its real part is the band-passed
        signal and its magnitude the envelope. Cut in frequency rather than
        filtered, so a band a millionth of the sample rate wide is as sharp
        as any other."""
        from scipy import fft

        a = max(int(np.ceil(low / self.df)), 1)
        b = min(int(np.floor(high / self.df)), len(self.lines) - 1)
        m = fft.next_fast_len(max(4 * (b + 1), 16 * self.blocks))
        held = np.zeros(m, dtype=complex)
        if b >= a:
            held[a:b + 1] = 2.0 * self.lines[a:b + 1]
        return fft.ifft(held) * m / self.n


def _shape_width(values: np.ndarray, spacing: float) -> float:
    """The statistical bandwidth of the lines given."""
    square = float(np.sum(values ** 2))
    return float(np.sum(values)) ** 2 / square * spacing if square > 0.0 else 0.0


def _parts(record: _Record, candidate: Candidate, floor: float,
           mean_square: float) -> tuple[tuple[tuple[float, float], ...], float]:
    """The separate sines within a candidate at the whole record's
    resolution, and the share of its mean square they hold."""
    df = record.df
    reach = 40
    a = max(int(candidate.low / df) - reach, 1)
    b = min(int(np.ceil(candidate.high / df)) + reach, len(record.fine) - 1)
    f, g = np.arange(a, b + 1) * df, record.fine[a:b + 1]
    if len(f) < 9 or not mean_square > 0.0:
        return (), 0.0
    left = np.where((f >= candidate.low) & (f <= candidate.high), g, 0.0)
    # one line of a single frame passes this by chance one time in a
    # thousand over the band
    chance = floor * np.log(len(f) / 1e-3)
    found, held = [], 0.0
    for _ in range(3):
        top = int(np.argmax(left))
        lobe = slice(max(top - 2, 0), top + 3)
        power = float(np.sum(g[lobe] - floor)) * df
        if left[top] <= chance or power < 0.01 * mean_square:
            break
        # a lobe beside one already taken is that one's flank, or a
        # frequency that moves: not a separate line
        if any(abs(top - other) < 6 for other, _p in found):
            return (), held / mean_square
        found.append((top, power))
        held += power
        left[max(top - 3, 0):top + 4] = 0.0
    read = []
    for top, _power in sorted(found):
        one = read_tone(f, g, float(f[top]), window='hann', warn=False)
        read.append((one.frequency, one.amplitude))
    return tuple(read), min(held / mean_square, 1.0)


def _suggest(tests: Sequence[ToneTest], parts: Sequence[Any], share: float
             ) -> tuple[str, bool, list[str]]:
    """(suggestion, whether all three agree, notes)."""
    said = [t.says for t in tests]
    sines, bands = said.count(SINE), said.count(NARROWBAND)
    agree = len(said) == 3 and len(set(said)) == 1 and said[0] != UNDECIDED
    notes = []
    if len(said) < 3:
        notes.append('only the width was read: a wide line may be a sine that '
                     'moves, and the time history is needed to say')
    if len(parts) > 1 and share >= PARTS_SHARE:
        listed = ' and '.join(f'{hertz(f)} ({a:.3g} peak)' for f, a in parts)
        notes.append(f'several sines the analysis does not separate: {listed}; '
                     'finer lines would part them')
        return UNRESOLVED, False, notes
    suggestion = (SINE if sines >= 2 and sines > bands
                  else NARROWBAND if bands >= 2 and bands > sines
                  else UNDECIDED)
    if suggestion == SINE and tests[0].says == NARROWBAND:          # `moves` reads the same
        notes.append('steady in amplitude but wider than one line: a sine '
                     'whose frequency moves; follow the tone to read its range')
    if len(said) == 3 and not agree:
        notes.append('the tests do not agree: look at each before confirming')
    return suggestion, agree, notes


def read_evidence(candidate: Candidate, psd: Psd, record: int = 0, *,
                  averaging: Averaging, floor: np.ndarray | None = None,
                  signal: _Record | None = None) -> Evidence:
    """Put a candidate through the tests that tell a sine from narrowband
    random. `find_tones` calls this with the record's `signal`; on its own,
    with a spectrum only, it reads the width alone and suggests nothing.

    Parameters
    ----------
    candidate : Candidate
        From `find_candidates` on the same spectrum.
    psd, record, averaging
        The spectrum, its record, and what it was averaged with.
    floor : ndarray, optional
        The floor at every line; `broadband_floor`'s when omitted.
    signal : optional
        The record the spectrum was averaged from, as `find_tones` prepares
        it.

    Returns
    -------
    Evidence
    """
    from scipy.special import gammaln

    f, g = _density_of(psd, record)
    spacing = candidate.spacing
    if floor is None:
        floor = broadband_floor(
            g, dof=_dof_of(psd, record, averaging),
            lines=candidate.floor_lines,
            band=_band_of(f, g, candidate.floor_lines, candidate.band))
    kernel = leakage(averaging)
    lines = np.arange(candidate.first, candidate.last + 1)
    above = np.maximum(g[lines] - floor[lines], 0.0)
    reading = read_tone(f, g, candidate.frequency, window=averaging, warn=False)
    center = (reading.frequency - f[0]) / spacing
    # the same number for a sine at the same place under the same window
    reach = np.arange(round(center) - 2 * kernel.half_width,
                      round(center) + 2 * kernel.half_width + 1)
    own = _shape_width(kernel.share(reach - center), spacing)
    width = _shape_width(above, spacing)
    tests = [_tested('width', width / own, SINE_WIDTH, BAND_WIDTH)]
    passed = float(np.sum(g[lines]))
    tone_share = float(np.sum(above)) / passed if passed > 0.0 else 0.0
    if signal is None:
        suggestion, agree, notes = _suggest(tests, (), 0.0)
        return Evidence(tests[0], None, None, suggestion, agree, 0, tone_share,
                        notes=tuple(notes))

    z = signal.band(candidate.low, candidate.high)
    blocks = signal.blocks
    cuts = np.round(np.linspace(0, len(z), blocks + 1)).astype(int)
    if blocks >= LEAST_BLOCKS + 2:
        # a band cut in frequency rings at the record's two ends
        z, cuts = z[cuts[1]:cuts[-2]], cuts[1:-1] - cuts[1]
    enough = len(cuts) - 1 >= LEAST_BLOCKS
    x = np.real(z)
    rms = float(np.sqrt(np.mean(x ** 2)))
    histogram = None
    if rms > 0.0:
        counts, edges = np.histogram(x / rms, bins=41, range=(-4.1, 4.1),
                                     density=True)
        histogram = (edges, counts)
    tests.append(_tested('kurtosis', kurtosis(x),
                         3.0 - 1.5 * tone_share ** 2, 3.0, enough))
    powers = np.array([np.mean(np.abs(z[a:b]) ** 2) / 2.0
                       for a, b in itertools.pairwise(cuts)])
    amplitude = np.sqrt(powers)
    varied = (float(np.std(amplitude, ddof=1) / np.mean(amplitude))
              if len(powers) > 1 and np.mean(amplitude) > 0.0 else float('nan'))
    # The scatter of a block's rms, half that of its mean square. For a
    # sine of mean square S in a floor of density N over the band B, one
    # block T long: (2 S N/T + N² B/T)/(S + N B)², the beat of the two and
    # the floor's own
    seconds = signal.block / signal.rate
    under = float(np.mean(floor[lines]))
    over = float(np.sum(above)) * spacing
    band = candidate.high - candidate.low
    whole = over + under * band
    steady = 0.5 * np.sqrt((2.0 * over * under + under ** 2 * band)
                           / seconds) / whole
    # random of this shape has about 1 + (its width times the block)
    # independent amplitudes in a block, one at the least, Rayleigh
    # distributed; the width is what is left once the window's is taken out
    beyond = np.sqrt(max(width ** 2 - own ** 2, 0.0)) * seconds
    count = float(np.hypot(1.0, beyond))
    wandering = np.sqrt(count * np.exp(2.0 * (gammaln(count)
                                             - gammaln(count + 0.5))) - 1.0)
    wandering = float(np.hypot(wandering * tone_share, steady))
    tests.append(_tested('spread', varied, steady, wandering, enough))
    parts, share = _parts(signal, candidate, under, over)
    if not enough:
        parts = ()
    suggestion, agree, notes = _suggest(tests, parts, share)
    if not enough:
        notes.append(f'{blocks} blocks are too few to judge the kurtosis or '
                     f'the spread on; {LEAST_BLOCKS} are needed')
    return Evidence(tests[0], tests[1], tests[2], suggestion, agree, blocks,
                    tone_share, histogram, parts, share, tuple(notes))


# ---- a tone, read ------------------------------------------------------------

@dataclass(frozen=True, eq=False)
class FoundTone:
    """One tone of one record: where it is, how large, and what it seems.

    `candidate` and `evidence` are what it was found and judged by. `kind` is
    the class the user confirmed ('sine' or 'narrowband'), None until then;
    `suggestion` is the evidence's. `reading` is the spike read as a sine
    (`core.tone_readout.ToneReading`). `band_mean_square` is all the
    candidate holds over the floor and `band` its two edges in Hz, where the
    density crosses half its level. `track` is set by `with_track`. `family`
    and `order` place it in the finding's families, None outside one.
    `source` is the record's, so a simulated record's tone is simulated.
    """

    candidate: Candidate
    evidence: Evidence
    reading: ToneReading
    band_mean_square: float
    band: tuple[float, float]
    kind: str | None = None
    track: ToneTrack | None = None
    family: int | None = None
    order: int | None = None
    source: str | None = None

    @property
    def simulated(self) -> bool:
        """Whether the record it was found in was simulated."""
        return self.source == SIM

    @property
    def suggestion(self) -> str:
        """What the evidence suggests; not a class until confirmed."""
        return self.evidence.suggestion

    @property
    def frequency(self) -> float:
        """Hz: a sine's between lines, a band's center."""
        if self._as_line:
            return self.reading.frequency
        return 0.5 * (self.band[0] + self.band[1])

    @property
    def _as_line(self) -> bool:
        # read as one line unless it is a band, or a sine that moved
        # through more lines than its window spreads it over
        kind = self.kind or self.suggestion
        return kind != NARROWBAND and self.evidence.width.says == SINE

    @property
    def mean_square(self) -> float:
        """The tone's mean square over the floor."""
        return self.reading.mean_square if self._as_line \
            else self.band_mean_square

    @property
    def amplitude(self) -> float:
        """The peak of a sine of this mean square, root two times its rms.
        For an unresolved tone it is the sum's, and no one sine's: see
        `parts`."""
        return float(np.sqrt(2.0 * self.mean_square))

    @property
    def width(self) -> float:
        """A band's width, Hz, between its edges."""
        return self.band[1] - self.band[0]

    @property
    def level(self) -> float:
        """A band's density over the floor: its mean square over its width."""
        return self.band_mean_square / self.width

    @property
    def frequency_range(self) -> tuple[float, float]:
        """(low, high) the tone covered: its track's, or its frequency."""
        if self.track is not None:
            return self.track.frequency_range
        return self.frequency, self.frequency

    def confirm(self, kind: str | None = None) -> FoundTone:
        """This tone with its class confirmed: `kind`, or the suggestion.

        Raises ValueError for a kind that is neither 'sine' nor
        'narrowband', and, without one, where the evidence suggests neither:
        an undecided or unresolved tone is the user's to name.
        """
        if kind is None:
            kind = self.suggestion
            if kind not in (SINE, NARROWBAND):
                raise ValueError(f'the tone at {hertz(self.frequency)} is '
                                 f'{kind}: say which it is, sine or narrowband'
                                 + (', or take its parts' if kind == UNRESOLVED
                                    else ''))
        if kind not in (SINE, NARROWBAND):
            raise ValueError(f"a tone is 'sine' or 'narrowband', not {kind!r}")
        return replace(self, kind=kind)

    def with_track(self, track: ToneTrack) -> FoundTone:
        """This tone with the range `track` found for it."""
        return replace(self, track=track)

    def parts(self) -> list[FoundTone]:
        """The separate sines of an unresolved tone, each a tone of its own
        read at the whole record's resolution and still to be confirmed; the
        tone itself, alone, when it is not unresolved."""
        if self.suggestion != UNRESOLVED:
            return [self]
        made = []
        for f, a in self.evidence.parts:
            reading = replace(self.reading, frequency=f, amplitude=a,
                              mean_square=a ** 2 / 2.0, notes=(), said=())
            one = replace(self.evidence, suggestion=SINE, parts=((f, a),),
                          width=replace(self.evidence.width, says=SINE),
                          notes=(('read apart at the whole record\'s '
                                 'resolution'),))
            made.append(replace(self, reading=reading, evidence=one,
                                kind=None, family=None, order=None,
                                band_mean_square=a ** 2 / 2.0))
        return made


def _edges(f: np.ndarray, above: np.ndarray, spacing: float
           ) -> tuple[float, float]:
    """Where a group of lines crosses half its level, outermost each side.
    A rectangle seen through any even window crosses there at its edges."""
    total = float(np.sum(above))
    if not total > 0.0:
        return float(f[0] - spacing / 2), float(f[-1] + spacing / 2)
    half = 0.5 * float(np.sum(above ** 2)) / total
    over = np.flatnonzero(above >= half)
    ends = []
    for i, step in ((int(over[0]), -1), (int(over[-1]), 1)):
        j = i + step
        beyond = float(above[j]) if 0 <= j < len(above) else 0.0
        ends.append(float(f[i]) + step * spacing * (above[i] - half)
                    / (above[i] - beyond))
    return ends[0], ends[1]


def _read(candidate: Candidate, evidence: Evidence, f: np.ndarray,
          g: np.ndarray, floor: np.ndarray, averaging: Averaging,
          taken: np.ndarray) -> FoundTone:
    """A candidate with its levels read. `taken` marks other candidates'
    lines."""
    reach = leakage(averaging).half_width
    lines = np.arange(max(candidate.first - reach, 0),
                      min(candidate.last + reach, len(f) - 1) + 1)
    own = (lines >= candidate.first) & (lines <= candidate.last)
    lines = lines[(own | ~taken[lines]) & np.isfinite(floor[lines])]
    above = g[lines] - floor[lines]
    mean_square = max(float(np.sum(above)) * candidate.spacing, 0.0)
    return FoundTone(
        candidate, evidence,
        read_tone(f, g, candidate.frequency, window=averaging, warn=False),
        mean_square,
        _edges(f[lines], np.maximum(above, 0.0), candidate.spacing))


# ---- harmonic families --------------------------------------------------------

@dataclass(frozen=True)
class ToneFamily:
    """Tones at whole multiples of one fundamental.

    `fundamental` is fitted to every member, Hz, and need not be a tone
    itself. `members` are (index, order) pairs into the frequencies given.
    `width_growth` is the slope of log width on log order: near 0 for sines,
    whose width is the window's, near 1 for bands (or a wandering speed)
    whose width goes with the order; NaN where no widths were given.
    """

    fundamental: float
    members: tuple[tuple[int, int], ...]
    width_growth: float = float('nan')

    @property
    def orders(self) -> tuple[int, ...]:
        """The orders present, ascending."""
        return tuple(order for _i, order in self.members)


def _multiples(f: np.ndarray, off: np.ndarray, others: Sequence[int], i: int,
               divide: int, max_order: int) -> dict[int, tuple[float, int]]:
    """{order: (miss, index)} of the frequencies that are multiples of
    f[i]/divide. The fundamental is fitted again as each is taken, since at a
    high order a small error in it is a large one in the multiple."""
    members = {divide: (0.0, i)}
    for j in others:
        orders = np.array(list(members), dtype=float)
        index = [k for _m, k in members.values()]
        weight = float(np.sum(orders ** 2))
        base = float(np.sum(orders * f[index])) / weight
        order = round(f[j] / base)
        miss = abs(f[j] - order * base)
        if not 1 <= order <= max_order or order == divide:
            continue
        if miss > off[j] + float(np.max(off[index])) * order / np.sqrt(weight):
            continue
        if order not in members or miss < members[order][0]:
            members[order] = (miss, j)
    return members


def harmonic_families(frequencies: Any, tolerance: Any, *,
                      widths: Any = None, max_order: int = MAX_ORDER
                      ) -> list[ToneFamily]:
    """Group frequencies that are whole multiples of a fundamental.

    The fundamental tried first is the one with the most members, and among
    equals the highest, so a family is not read as the even orders of half
    its fundamental. Two tones make a family when the lower is the
    fundamental; a fundamental that is not a tone itself needs three, at
    half or more of the orders up to its highest, since any two frequencies
    are multiples of something.

    Parameters
    ----------
    frequencies : array-like
        Hz.
    tolerance : float or array-like
        How far each may be off its multiple, Hz.
    widths : array-like, optional
        Each tone's width, Hz, for `ToneFamily.width_growth`.
    max_order : int, default `MAX_ORDER`
        The highest order looked for; this project's own.

    Returns
    -------
    list of ToneFamily
        Largest first. A frequency is in one family at most.
    """
    f = np.asarray(frequencies, dtype=np.float64).ravel()
    off = np.broadcast_to(np.asarray(tolerance, dtype=np.float64), f.shape)
    if np.any(~(f > 0.0)) or np.any(~(off > 0.0)):
        raise ValueError('frequencies and their tolerance are above zero')
    free = set(range(len(f)))
    families = []
    while len(free) > 1:
        best = None
        for i in sorted(free):
            for divide in range(1, 7):
                base = f[i] / divide
                # under this a multiple of it lies near any frequency
                if base < 8.0 * off[i]:
                    break
                members = _multiples(f, off, sorted(free - {i}), i, divide,
                                     max_order)
                top = max(members)
                enough = (len(members) >= 2 if 1 in members
                          else len(members) >= 3 and 2 * len(members) >= top)
                rank = (len(members), base)
                if enough and (best is None or rank > best[0]):
                    best = (rank, members)
        if best is None:
            break
        pairs = tuple((j, order) for order, (_m, j) in sorted(best[1].items()))
        index = np.array([j for j, _o in pairs])
        order = np.array([o for _j, o in pairs], dtype=float)
        fundamental = float(np.sum(order * f[index]) / np.sum(order ** 2))
        growth = float('nan')
        if widths is not None:
            w = np.asarray(widths, dtype=np.float64)[index]
            if np.all(w > 0.0):
                growth = float(np.polyfit(np.log(order), np.log(w), 1)[0])
        families.append(ToneFamily(fundamental, pairs, growth))
        free -= set(index.tolist())
    return families


# ---- one record -------------------------------------------------------------

@dataclass(frozen=True, eq=False)
class ToneFinding:
    """The tones of one record: what `find_tones` returns.

    `psd` is the spectrum they were found on (one record), `floor` the
    broadband floor at its lines, `averaging` what it was averaged with,
    `tones` the `FoundTone`s in order of frequency and `families` the
    `ToneFamily`s among them, indexing `tones`. `source` is the record's
    (`DataArray.source`): a simulated record's tones are simulated.
    `band` is the band they were looked for in, outside which `floor` is NaN,
    and `floor_lines` the floor's window: `lift` uses both. `notes` says what
    was not looked at.
    """

    psd: Psd
    averaging: Averaging
    floor: np.ndarray = field(repr=False)
    tones: tuple[FoundTone, ...]
    families: tuple[ToneFamily, ...]
    source: str | None = None
    floor_lines: int = FLOOR_LINES
    band: UsableBand | None = None
    notes: tuple[str, ...] = ()

    def confirmed(self, kinds: Sequence[str | None] | None = None
                  ) -> ToneFinding:
        """This finding with its classes confirmed: one per tone from
        `kinds`, None in it (or no `kinds`) taking the suggestion. Raises
        ValueError where there is none to take (`FoundTone.confirm`)."""
        kinds = [None] * len(self.tones) if kinds is None else list(kinds)
        if len(kinds) != len(self.tones):
            raise ValueError(f'{count_of(len(kinds), "kind")} for '
                             f'{count_of(len(self.tones), "tone")}')
        return replace(self, tones=tuple(
            tone.confirm(kind) for tone, kind in zip(self.tones, kinds)))

    def lift(self, tolerance: float = BALANCE) -> LiftedFloor:
        """The floor with these tones off it (`lift_tones`), read with the
        window and in the band the tones were found with."""
        return lift_tones(self.psd, self.tones, averaging=self.averaging,
                          tolerance=tolerance, floor_lines=self.floor_lines,
                          band=self.band)


def find_tones(history: TimeHistory, record: int = 0, *,
               averaging: Averaging | None = None, rise_db: float = RISE_DB,
               chance: float = CHANCE, floor_lines: int = FLOOR_LINES,
               low: float | None = None, high: float | None = None,
               band: UsableBand | Sequence[float] | None = None
               ) -> ToneFinding:
    """Find the tones of one record, judge each and read its level.

    Parameters
    ----------
    history : TimeHistory
        The record, evenly sampled and whole: a gap is not bridged, so give
        an intact segment.
    record : int, default 0
        Which record.
    averaging : Averaging, optional
        The frames the spectrum is averaged over; the history's own when
        omitted. The frame length sets the resolution, so there is no
        default. The tests read the span the frames cover.
    rise_db, chance, floor_lines, low, high, band
        As in `find_candidates`.

    Returns
    -------
    ToneFinding
        With no tones when nothing stands over the floor.

    Raises
    ------
    ValueError
        When no averaging is given or held, for a record with a sample that
        is not a number, and for a dead or constant one.
    """
    averaging = averaging if averaging is not None else history.averaging
    if averaging is None:
        raise ValueError('say how the spectrum is averaged: the frame length '
                         'sets the resolution every tone is read at')
    rate = 1.0 / _even_steps(history.abscissa, 'Finding tones')
    name = history.response_dof[record]
    x = np.asarray(history.ordinate[record], dtype=np.float64)
    if not np.all(np.isfinite(x)):
        at = int(np.flatnonzero(~np.isfinite(x))[0])
        raise ValueError(f'{name}: sample {at} is not a number; tones are '
                         'found in an intact segment')
    if not np.ptp(x) > 0.0:
        raise ValueError(f'{name}: the record is constant: a dead channel '
                         'holds no tone and no floor')
    one = TimeHistory(history.abscissa, x[None],
                      response_dof=[name],
                      ordinate_dim=[history.ordinate_dim[record]],
                      ordinate_unit=[history.ordinate_unit[record]],
                      dimension_hint=[history.dimension_hint[record]])
    one.source = history.source
    psd = one.compute_psds(averaging)
    if type(psd) is not Psd:
        psd = psd.as_psd()
    psd.source = history.source
    f, g = _density_of(psd, 0)
    band = _band_of(f, g, floor_lines, band)
    floor = broadband_floor(g, dof=_dof_of(psd, 0, averaging),
                            lines=floor_lines, band=band)
    asked = {'averaging': averaging, 'rise_db': rise_db, 'chance': chance,
             'floor_lines': floor_lines, 'low': low, 'high': high}
    candidates = find_candidates(psd, 0, band=band, **asked)
    notes = []
    if band.rolls_low or band.rolls_high:
        notes.append(band.describe())
        # a clock or a mains line can stand in a stop band: said, not judged
        beyond = [c.frequency for c in find_candidates(
            psd, 0, band=(0.0, np.inf), **asked)
            if not band.low <= c.frequency <= band.high]
        if beyond:
            notes.append(
                f'{count_of(len(beyond), "rise")} outside that '
                'band not judged: ' + ', '.join(f'{v:.4g}' for v in beyond[:5])
                + (' Hz and on' if len(beyond) > 5 else ' Hz'))
    taken = np.zeros(len(f), dtype=bool)
    for one_candidate in candidates:
        taken[one_candidate.first:one_candidate.last + 1] = True
    tones = []
    if candidates:
        first = averaging.start_sample(rate)
        signal = _Record(x[first:first + averaging.span], rate,
                         averaging.frame_length)
        for c in candidates:
            evidence = read_evidence(c, psd, 0, averaging=averaging,
                                     floor=floor, signal=signal)
            tones.append(_read(c, evidence, f, g, floor, averaging, taken))
    families: list[ToneFamily] = []
    if len(tones) > 1:
        spacing = line_spacing(f)
        families = harmonic_families(
            [t.frequency for t in tones],
            [ORDER_LINES * spacing if t._as_line
             else max(ORDER_LINES * spacing, 0.1 * t.width) for t in tones],
            widths=[t.width for t in tones])
        for k, family in enumerate(families):
            for i, order in family.members:
                tones[i] = replace(tones[i], family=k, order=order)
    tones = [replace(tone, source=history.source) for tone in tones]
    return ToneFinding(psd, averaging, floor, tuple(tones), tuple(families),
                       history.source, int(floor_lines), band, tuple(notes))


# ---- off the floor -------------------------------------------------------------

@dataclass(frozen=True, eq=False)
class LiftedFloor:
    """A spectrum's floor with its tones taken off: what `lift_tones`
    returns.

    `floor` is a `Psd` on the same lines, `tones` the tones, `removed` which
    lines were interpolated. `total` is the spectrum's mean square,
    `floor_mean_square` and `tones_mean_square` the two parts', and `error`
    how far they are from the total together, as a share of it. `balanced`
    says whether that is within `tolerance`.

    `not_tones` is the mean square that was taken from under the level on
    both sides of the tones. No tone holds that, so it counts as missing: a
    floor set too low takes real broadband with the tones, and what was
    taken would otherwise be balanced by calling it theirs. `band` is the
    band the floor was read in.
    """

    floor: Psd
    tones: tuple[FoundTone, ...]
    removed: np.ndarray = field(repr=False)
    total: float
    floor_mean_square: float
    tones_mean_square: float
    tolerance: float
    not_tones: float = 0.0
    band: UsableBand | None = None

    @property
    def error(self) -> float:
        """(floor + tones - not_tones - total)/total."""
        return (self.floor_mean_square + self.tones_mean_square
                - self.not_tones - self.total) / self.total

    @property
    def balanced(self) -> bool:
        """Whether floor plus tones is the spectrum's mean square."""
        return bool(abs(self.error) <= self.tolerance)


def lift_tones(psd: Psd, tones: Sequence[FoundTone], record: int = 0, *,
               averaging: Averaging, tolerance: float = BALANCE,
               floor_lines: int | None = None,
               band: UsableBand | Sequence[float] | None = None
               ) -> LiftedFloor:
    """The spectrum with the tones' lines replaced by the floor.

    Across each tone's lines, and as many beside them as the window leaks
    into, the floor is a straight line on log axes between its levels either
    side; at an end of the band, the floor itself. Every other line is as
    measured. What was taken is what the tones hold, so floor and tones add
    up to the record's mean square, and `LiftedFloor.error` says how nearly.

    Parameters
    ----------
    psd : Psd
        The spectrum the tones were found on.
    tones : sequence of FoundTone
        The tones to take off; those left out stay in the floor.
    record : int, default 0
        Which record.
    averaging : Averaging
        What the spectrum was averaged with.
    tolerance : float, default `BALANCE`
        The largest `error` called balanced, a share of the mean square;
        this project's own.
    floor_lines, band : optional
        As in `find_candidates`. The ones the tones were found with when
        omitted; tones found with different ones need them stated.

    Returns
    -------
    LiftedFloor
        Its floor keeps the spectrum's identity and units, for one record,
        and is marked simulated when the spectrum or any tone is.
    """
    from .compliance import log_interpolate

    f, g = _density_of(psd, record)
    reach = leakage(averaging).half_width
    tones = list(tones)
    if floor_lines is None:
        floor_lines = _one({t.candidate.floor_lines for t in tones},
                           'floor_lines', FLOOR_LINES)
    if band is None:
        band = _one({t.candidate.band for t in tones}, 'band', None)
    band = _band_of(f, g, floor_lines, band)
    removed = np.zeros(len(f), dtype=bool)
    for tone in tones:
        c = tone.candidate
        if c.last >= len(f) or abs(f[c.top] - c.frequency) > c.spacing / 2:
            raise ValueError(f'the tone at {hertz(tone.frequency)} was found '
                             'on other lines than this spectrum\'s')
        removed[max(c.first - reach, 0):c.last + reach + 1] = True
    removed[:band.first] = removed[band.last + 1:] = False
    dof = _dof_of(psd, record, averaging)
    floor = broadband_floor(g, dof=dof, lines=floor_lines, band=band)
    out = g.copy()
    for a, b in _groups(removed, 0):
        below = a - 1 if a > band.first else None
        above = b + 1 if b < band.last else None
        if below is None and above is None:
            raise ValueError('the tones cover every line: no floor is left')
        if below is None or above is None:
            out[a:b + 1] = floor[a:b + 1]
            continue
        out[a:b + 1] = log_interpolate(f[a:b + 1], f[[below, above]],
                                       floor[[below, above]])
    spacing = line_spacing(f)
    made = Psd(f, out[None], response_dof=[psd.response_dof[record]],
               ordinate_dim=[psd.ordinate_dim[record]],
               ordinate_unit=[psd.ordinate_unit[record]],
               dimension_hint=[psd.dimension_hint[record]],
               comment='broadband floor, tones taken off')
    made.interpolation = 'bin'
    made.source = source_of([psd.source, *(tone.source for tone in tones)])
    made.statistical_dof = np.array([dof])
    # what lay under both sides of a rise was never the rise's
    under = np.maximum(_sides(g, floor_lines, dof) - out, 0.0)
    return LiftedFloor(
        made, tuple(tones), removed, float(np.sum(g)) * spacing,
        float(np.sum(out)) * spacing,
        float(sum(tone.mean_square for tone in tones)), float(tolerance),
        float(np.sum(under[removed])) * spacing, band)


def _one(found: set[Any], what: str, otherwise: Any) -> Any:
    """The one setting tones were found with."""
    if len(found) > 1:
        raise ValueError(f'the tones were found with different settings: '
                         f'state {what}')
    return found.pop() if found else otherwise


# ---- a tone that moves ---------------------------------------------------------

def moves(evidence: Evidence) -> bool:
    """Whether the tests read a sine whose frequency moves: steady in
    amplitude, and wider than one line."""
    return evidence.suggestion == SINE and evidence.width.says == NARROWBAND


@dataclass(frozen=True, eq=False)
class ToneTrack:
    """A tone followed through a record: `seconds` from the record's first
    sample, and the `frequency` (Hz) and peak `amplitude` there. `lost` is
    the share of the record's frames in which no tone was seen, which are
    left out. `method` says how it was followed."""

    seconds: np.ndarray
    frequency: np.ndarray
    amplitude: np.ndarray
    lost: float
    method: str

    @property
    def frequency_range(self) -> tuple[float, float]:
        """(low, high), Hz."""
        return float(np.min(self.frequency)), float(np.max(self.frequency))

    @property
    def amplitude_range(self) -> tuple[float, float]:
        """(low, high), peak."""
        return float(np.min(self.amplitude)), float(np.max(self.amplitude))


def _peak_track(x: np.ndarray, rate: float, low: float, high: float,
                frame: int, seed: float | None, rise: float
                ) -> tuple[np.ndarray, np.ndarray, int]:
    """(frame-center samples, frequencies, frames looked at) of the tallest
    line of each half-overlapped Hann frame between `low` and `high`, near
    the last one seen when `seed` starts it."""
    from scipy import fft

    shape = Averaging(frame, window='hann').shape()
    f = np.arange(frame // 2 + 1) * rate / frame
    inside = np.flatnonzero((f >= low) & (f <= high) & (f > 0.0))
    if not len(inside):
        raise ValueError(f'no line of a {frame}-sample frame lies between '
                         f'{digits(low)} and {hertz(high)}')
    centers, seen, last, looked = [], [], seed, 0
    for start in range(0, len(x) - frame + 1, max(frame // 2, 1)):
        looked += 1
        piece = x[start:start + frame]
        g = np.abs(fft.rfft((piece - piece.mean()) * shape)) ** 2
        near = inside
        if last is not None:
            # a tone moves a few lines from one frame to the next, not to
            # the other end of the band
            close = inside[np.abs(f[inside] - last) <= 4.0 * rate / frame]
            near = close if len(close) else inside
        top = int(near[np.argmax(g[near])])
        a, b = max(top - 24, 1), min(top + 24, len(f) - 1)
        beside = np.r_[g[a:max(top - 3, a)], g[top + 4:b + 1]]
        # the median of one frame's lines is under their mean by ln 2
        if len(beside) and g[top] <= rise * np.median(beside) / np.log(2.0):
            continue
        reading = read_tone(f, g, float(f[top]), window='hann', length=frame,
                            warn=False)
        centers.append(start + frame / 2.0)
        seen.append(reading.frequency)
        last = reading.frequency if seed is not None else None
    return np.asarray(centers), np.asarray(seen), looked


def track_tone(history: TimeHistory, record: int = 0, *,
               low: float | None = None, high: float | None = None,
               frequency: Any = None, frame_length: int | None = None,
               cycles: float | None = None, rise_db: float = 12.0
               ) -> ToneTrack:
    """Follow one tone through a record: the frequencies it covers and how
    large it is along the way.

    With a tachometer's `frequency` (the tone's own, so a shaft speed times
    the order) the tone is read straight through the Vold-Kalman filter of
    `core.sine`. Without one, the tallest line between `low` and `high` is
    found in short frames, and the filter is run on the path through them.
    Either way the filter's phase corrects the frequency, and the readings
    are averages over one frame, half a frame apart.

    Parameters
    ----------
    history : TimeHistory
        The record, evenly sampled, with no gap.
    record : int, default 0
        Which record.
    low, high : float, optional
        The band the tone stays in, Hz; needed without a tachometer's
        frequency.
    frequency : float or array-like, optional
        One number is a seed: where the tone is at the start of the record,
        and the path is followed from there. One value per sample is the
        tone's frequency, from a tachometer.
    frame_length : int, optional
        Samples to a frame. Omitted, the history's own averaging's; one is
        needed. A tone that crosses more than a line in one frame is read
        low and needs a shorter one.
    cycles : float, optional
        How many cycles the filter smooths over. More rejects more floor and
        follows a changing level less. Omitted, half a frame's worth at the
        tone's mean frequency, and no fewer than `core.sine.BASE_CYCLES`.
    rise_db : float, default 12
        How far over its neighbors one frame's line stands to be the tone;
        this project's own. Noise lifts about one line in ten million this
        far over its mean.

    Returns
    -------
    ToneTrack

    Raises
    ------
    ValueError
        When no band is given, the record is broken, or the tone is seen in
        fewer than two frames.
    """
    rate = 1.0 / _even_steps(history.abscissa, 'Following a tone')
    name = history.response_dof[record]
    x = np.asarray(history.ordinate[record], dtype=np.float64)
    if not np.all(np.isfinite(x)):
        raise ValueError(f'{name}: a sample is not a number; a tone is '
                         'followed through an intact segment')
    if frame_length is None:
        if history.averaging is None:
            raise ValueError('say how many samples a frame has')
        frame_length = history.averaging.frame_length
    frame = int(frame_length)
    if not 16 <= frame <= len(x):
        raise ValueError(f'a frame of {count_of(frame, "sample")} does not fit a record '
                         f'of {len(x)}; the shortest is 16')
    given = None if frequency is None else np.asarray(frequency, dtype=float)
    n = len(x)
    if given is not None and given.ndim:
        if given.shape != (n,):
            raise ValueError(f'{count_of(given.size, "frequency", "frequencies")} for '
                             f'{count_of(n, "sample")}: a '
                             'tachometer gives one a sample')
        if not np.all(np.isfinite(given) & (given > 0.0)
                      & (given < rate / 2.0)):
            raise ValueError('the tone\'s frequency is above zero and under '
                             'half the sample rate throughout')
        path, lost, method = given, 0.0, 'given frequency, Vold-Kalman filter'
        first, last = 0, n
    else:
        if low is None or high is None or not 0.0 <= float(low) < float(high):
            raise ValueError('say the band the tone stays in, low under high')
        seed = None if given is None else float(given)
        centers, seen, looked = _peak_track(
            x, rate, float(low), float(high), frame, seed,
            db_ratio(rise_db, what='a rise over the floor'))
        if len(seen) < 2:
            raise ValueError(f'{name}: no tone stands over the floor between '
                             f'{digits(low)} and {hertz(high)} in enough '
                             'frames to follow')
        first = int(centers[0])
        last = min(int(centers[-1]) + 1, n)
        path = np.interp(np.arange(first, last), centers, seen)
        lost = 1.0 - len(seen) / looked
        method = 'peak of short frames, Vold-Kalman filter'
    argument = 2.0 * np.pi * np.concatenate(
        [[0.0], np.cumsum(0.5 * (path[1:] + path[:-1]))]) / rate
    if cycles is None:
        cycles = max(0.5 * frame / rate * float(np.mean(path)), BASE_CYCLES)
    envelope = vold_kalman(x, [argument], [path], [first], 1.0 / rate,
                           cycles=float(cycles))[0]
    # The rate the envelope turns at is what the path was off by, weighted
    # by its power so the moments the floor hides it count little
    turn = np.zeros(len(envelope), dtype=complex)
    turn[1:] = envelope[1:] * np.conj(envelope[:-1])
    power = np.abs(envelope) ** 2
    half = frame // 2
    where = (np.arange(half, n - half + 1, half) - first if first == 0
             else np.round(centers).astype(int) - first)
    seconds, freq, level = [], [], []
    for at in where:
        a, b = max(at - half, 0), min(at + half, len(envelope))
        # a frame's half at the ends of a followed path is one-sided
        if b - a < 2:
            continue
        off = float(np.angle(np.sum(turn[max(a, 1):b]))) * rate / (2 * np.pi)
        seconds.append((first + 0.5 * (a + b)) / rate)
        freq.append(float(np.mean(path[a:b])) + off)
        level.append(float(np.sqrt(np.mean(power[a:b]))))
    if not seconds:
        raise ValueError(f'{name}: the record is too short to follow a tone in')
    return ToneTrack(np.asarray(seconds), np.asarray(freq), np.asarray(level),
                     float(lost), method)


# ---- several records --------------------------------------------------------------

@dataclass(frozen=True)
class MatchedTone:
    """One tone over several records: what `match_tones` returns.

    `frequency` is the mean over the records it is in and (`low`, `high`)
    every frequency it covered in any. `kind` is the class its records were
    confirmed as, or None where any was not or they differ. `mean_square` is
    the statistic of a sine's mean square, and `amplitude` its peak; for a
    narrow band, `level` is the statistic of its density and `width` the
    widest it was in any record. `present` counts the records it is in, of
    `records`; `values` are the numbers the statistic was taken over, one for
    each. `order` is set where it was matched by order. `simulated` says any
    of its records was. `tracked` says which level of a tracked tone
    `values` holds, 'highest' or 'record'; None where no record tracked it.
    `members` are its tones, as (index into the findings, index into that
    finding's `tones`), so that a class decided for the match can be given to
    each.
    """

    frequency: float
    low: float
    high: float
    kind: str | None
    mean_square: float
    level: float
    width: float
    present: int
    records: int
    values: tuple[float, ...]
    statistic: str
    order: int | None = None
    simulated: bool = False
    notes: tuple[str, ...] = ()
    tracked: str | None = None
    members: tuple[tuple[int, int], ...] = ()

    @property
    def amplitude(self) -> float:
        """The peak, root two times the rms."""
        return float(np.sqrt(2.0 * self.mean_square))

    def confirm(self, kind: str) -> MatchedTone:
        """This tone as `kind`. Its level was taken as the kind it had, so
        this only names one left None by records nobody confirmed; ValueError
        for a tone already named otherwise, which is matched again from its
        records instead."""
        if kind not in (SINE, NARROWBAND):
            raise ValueError(f"a tone is 'sine' or 'narrowband', not {kind!r}")
        if self.kind not in (None, kind):
            raise ValueError(f'the tone at {hertz(self.frequency)} was read as '
                             f'{self.kind}: confirm its records as {kind} and '
                             'match them again')
        return replace(self, kind=kind)


def _statistic(statistic: str | Callable[[np.ndarray], float]
               ) -> tuple[Callable[[np.ndarray], float], str]:
    if callable(statistic):
        return statistic, getattr(statistic, '__name__', 'given function')
    known = {'envelope': np.max, 'mean': np.mean}
    if statistic not in known:
        raise ValueError(f"a level is the 'envelope', the 'mean' or a "
                         f'function, not {statistic!r}')
    return known[statistic], str(statistic)


def across_records(statistic: str = 'tolerance', *, coverage: float = COVERAGE,
                   confidence: float = CONFIDENCE, k: float | None = None,
                   sigma_db: float | None = None
                   ) -> Callable[[np.ndarray], float]:
    """A limit of `core.field_limit` as the statistic of `match_tones`, so a
    tone's level over the records is taken as the floor's is.

        named = STATISTIC_PRESETS['P95/50']
        matched = match_tones(found, statistic=across_records(
            coverage=named.coverage, confidence=named.confidence))

    The arguments are `field_limit.field_limit`'s, and it refuses what that
    refuses: a tone in one record has no scatter to estimate, so a tolerance
    limit of it needs `sigma_db`. The count is of the records the tone is in.
    The levels are mean squares or densities, so decibels are 10 log10, and
    a factor in them is the same in decibels on a tone's amplitude.
    """
    def limit(values: np.ndarray) -> float:
        rows = np.asarray(values, dtype=float).reshape(-1, 1)
        names = [f'record {i + 1}' for i in range(len(rows))]
        # one line: the statistic is taken line by line, so its frequency
        # and quantity are never read
        return float(field_limit(
            FieldSet(np.ones(1), rows, names, [''] * len(rows), 'psd', ''),
            statistic, coverage=coverage, confidence=confidence, k=k,
            sigma_db=sigma_db).levels[0])

    limit.__name__ = f'{statistic} limit'
    return limit


def _closest_first(items: Sequence[tuple[int, float]], tolerance: float,
                   together: Sequence[Any] | None = None
                   ) -> tuple[list[int], dict[int, set[int]]]:
    """(record, frequency) pairs put in groups of one a record at most.

    The two nearest go together first, then the next two, so of two that
    would join a third the nearer does. Every pair joined is within
    `tolerance`, and so is each of a group from the group's mean. `together`
    names items already in one group (None for the rest), which stay so
    however far apart; two such groups are never joined.

    Returns the group of each item, and for each group those it has an item
    within `tolerance` of and was not joined to.
    """
    named = list(together) if together is not None else [None] * len(items)
    groups: dict[int, list[int]] = {}
    first: dict[Any, int] = {}
    group = []
    for i, name in enumerate(named):
        k = i if name is None else first.setdefault(name, i)
        # one record's second tone of the same name is its own
        if k != i and items[i][0] in {items[j][0] for j in groups[k]}:
            named[i], k = None, i
        group.append(k)
        groups.setdefault(k, []).append(i)
    order = sorted(range(len(items)), key=lambda i: items[i][1])
    pairs = []
    for at, i in enumerate(order):
        for j in order[at + 1:]:
            apart = 2.0 * (items[j][1] - items[i][1]) / (items[i][1]
                                                         + items[j][1])
            if apart > tolerance:
                break
            pairs.append((apart, i, j))
    for _apart, i, j in sorted(pairs):
        a, b = group[i], group[j]
        if a == b:
            continue
        both = groups[a] + groups[b]
        fixed = [k for k in both if named[k] is not None]
        if (len({items[k][0] for k in both}) < len(both)
                or len({named[k] for k in fixed}) > 1):
            continue
        mean = np.mean([items[k][1] for k in both])
        if any(abs(items[k][1] / mean - 1.0) > tolerance
               for k in both if named[k] is None):
            continue
        groups[a] = both
        for k in groups.pop(b):
            group[k] = a
    left: dict[int, set[int]] = {}
    for _apart, i, j in pairs:
        if group[i] != group[j]:
            left.setdefault(group[i], set()).add(group[j])
            left.setdefault(group[j], set()).add(group[i])
    return group, left


def match_tones(findings: Sequence[ToneFinding], *,
                statistic: str | Callable[[np.ndarray], float] = 'envelope',
                tolerance: float = MATCH_SHARE, speed: float = SPEED_SHARE,
                tracked: str = HIGHEST) -> list[MatchedTone]:
    """The tones of several records put together, each with one level.

    Families come first: two records' families are one when their
    fundamentals are within `speed` of each other, and their tones are then
    matched by order, however far a high order moved. Every other tone goes
    with the nearest in frequency, within `tolerance`, the closest two of all
    first, so the order the records are given in changes nothing. A record
    gives one tone to a match at most: of two that would go with a third the
    nearer does, and the other stays a tone of its own and says so.

    Parameters
    ----------
    findings : sequence of ToneFinding
        One per record.
    statistic : {'envelope', 'mean'} or callable, default 'envelope'
        How one level is taken from the records': the largest, the mean, or
        a function of an array returning a number; `across_records` makes one
        of the limit used for the floor. It is given mean squares for a sine
        and densities for a narrow band, both squares of the record's units
        as the floor's density is, and only from the records the tone is in.
    tolerance : float, default `MATCH_SHARE`
        How far a tone's frequency may be from the match's, as a share.
    speed : float, default `SPEED_SHARE`
        How far apart two fundamentals of one family may be, as a share.
        Both defaults are this project's own.
    tracked : {'highest', 'record'}, default 'highest'
        What a tracked sine's level is in each record: the highest its track
        reached, which is what a specification of that one record is written
        at, or its level over the whole record. The first cannot under-state
        a tone that was large for a part of the record, so it is the default;
        that choice is this project's own. A record without a track has the
        whole record's level only, and a note says how many do. A narrow
        band's level is its density either way.

    Returns
    -------
    list of MatchedTone
        In order of frequency. A tone missing from some records says so in
        `present`; it is not counted as a level of zero.
    """
    findings = list(findings)
    if not findings:
        raise ValueError('no record was given to match tones over')
    units = {(f.psd.ordinate_dim[0], f.psd.dimension_hint[0]) for f in findings}
    if len(units) > 1:
        raise ValueError('the records are of different quantities, '
                         f'{sorted(str(u[0]) for u in units)}: their tones have '
                         'no common level')
    take, word = _statistic(statistic)
    if tracked not in (HIGHEST, RECORD):
        raise ValueError(f"a tracked tone's level is its {HIGHEST!r} or its "
                         f'{RECORD!r}, not {tracked!r}')
    families = [(r, family) for r, finding in enumerate(findings)
                for family in finding.families]
    speeds, _ = _closest_first([(r, family.fundamental)
                                for r, family in families], speed)
    # each tone is (record, tone, order, group its family's order puts it in)
    placed: dict[tuple[int, int], tuple[int, int]] = {}
    for (r, family), group in zip(families, speeds):
        for i, order in family.members:
            placed.setdefault((r, i), (group, order))
    every = [(r, i, tone, placed.get((r, i))) for r, finding in enumerate(findings)
             for i, tone in enumerate(finding.tones)]
    where, apart = _closest_first(
        [(r, tone.frequency) for r, _i, tone, _at in every], tolerance,
        [at for _r, _i, _tone, at in every])
    groups: dict[int, dict[int, FoundTone]] = {}
    orders: dict[int, int] = {}
    held: dict[int, list[tuple[int, int]]] = {}
    for (r, i, tone, at), group in zip(every, where):
        groups.setdefault(group, {})[r] = tone
        held.setdefault(group, []).append((r, i))
        if at is not None:
            orders[group] = at[1]
    simulated = any(f.source == SIM for f in findings)
    made = []
    for group, members in groups.items():
        tones = list(members.values())
        kinds = {t.kind for t in tones}
        kind = kinds.pop() if len(kinds) == 1 else None
        notes = []
        if kind is None:
            named = sorted({t.kind or f'{t.suggestion} (not confirmed)'
                            for t in tones})
            notes.append('its class is still to be confirmed; its records say '
                         + ', '.join(named))
        # read as a band only where every record is one
        seems = kind or (NARROWBAND if all(
            (t.kind or t.suggestion) == NARROWBAND for t in tones) else SINE)
        band = seems == NARROWBAND
        followed = sum(t.track is not None for t in tones)
        highest = tracked == HIGHEST and followed > 0 and not band
        values = np.array([t.level if band else _amplitude(t) ** 2 / 2.0
                           if highest else t.mean_square for t in tones])
        if followed and not highest:
            notes.append(
                'its level is over the whole of each record, not the highest '
                'its track reached')
        elif highest:
            notes.append(
                'its level is the highest each track reached' + (
                    '' if followed == len(tones) else
                    f'; {len(tones) - followed} of {count_of(len(tones), "record")} '
                    f'{agreeing(len(tones) - followed, "have")} '
                    'no track, and count at the level of the whole record'))
        for other in sorted(apart.get(group, ())):
            near = np.mean([t.frequency for t in groups[other].values()])
            notes.append(f'kept apart from the tone near {hertz(near)}: a '
                         'record has both, or a nearer one was matched')
        try:
            value = float(take(values))
        except ValueError as error:
            raise ValueError(f'the tone near {hertz(tones[0].frequency)}, in '
                             f'{len(values)} of {count_of(len(findings), "record")}: '
                             f'{error}') from error
        if not (np.isfinite(value) and value > 0.0):
            raise ValueError(f'{word} gave {value} for the tone near '
                             f'{hertz(tones[0].frequency)}, from '
                             f'{count_of(len(values), "record")}')
        width = max(t.width for t in tones)
        lows, highs = zip(*(t.frequency_range for t in tones))
        if len(tones) < len(findings):
            notes.append(f'in {len(tones)} of {count_of(len(findings), "record")}')
        made.append(MatchedTone(
            frequency=float(np.mean([t.frequency for t in tones])),
            low=float(min(lows)), high=float(max(highs)), kind=kind,
            mean_square=value * width if band else value,
            level=value if band else value / width, width=float(width),
            present=len(tones), records=len(findings),
            values=tuple(float(v) for v in values), statistic=word,
            order=orders.get(group), simulated=simulated, notes=tuple(notes),
            tracked=None if not followed else HIGHEST if highest else RECORD,
            members=tuple(held[group])))
    return sorted(made, key=lambda t: t.frequency)


def level_in(tone: MatchedTone, records: Sequence[int],
             statistic: str | Callable[[np.ndarray], float] = 'envelope') -> tuple[float, int]:
    """The level of a matched tone over some of its records, by the statistic
    `match_tones` takes, and how many of them it is in: the level at one
    control, whose records are its own. A mean square for a sine and a density
    for a narrow band; (0.0, 0) where none of the records has it."""
    take, _word = _statistic(statistic)
    wanted = set(records)
    values = [value for (record, _i), value in zip(tone.members, tone.values, strict=True)
              if record in wanted]
    if not values:
        return 0.0, 0
    return float(take(np.array(values))), len(values)


def most_there(finding: ToneFinding, low: float, high: float) -> float:
    """The amplitude of a sine that would have all a record holds from `low`
    to `high` and two lines either side: the most a tone that does not stand
    over its floor can be."""
    lines = np.asarray(finding.psd.abscissa, dtype=float)
    step = float(lines[1] - lines[0])
    held = (lines >= low - 2.0 * step) & (lines <= high + 2.0 * step)
    return float(np.sqrt(2.0 * step * np.real(finding.psd.ordinate[0][held]).sum()))


# ---- the specification --------------------------------------------------------------

def _confirmed(tones: Sequence[FoundTone | MatchedTone]) -> list[Any]:
    tones = list(tones)
    for tone in tones:
        if tone.kind is None:
            raise ValueError(f'the tone at {hertz(tone.frequency)} is not '
                             'confirmed as a sine or narrowband random: '
                             'confirm it first')
    return tones


def _range(tone: Any) -> tuple[float, float]:
    return (tone.frequency_range if isinstance(tone, FoundTone)
            else (tone.low, tone.high))


def _amplitude(tone: Any) -> float:
    """A sine's amplitude for a specification: a tracked one's largest, since
    the sweep is written at one level."""
    if isinstance(tone, FoundTone) and tone.track is not None:
        return max(tone.amplitude, tone.track.amplitude_range[1])
    return tone.amplitude


def _sweep(low: float, high: float, seconds: float, mode: int, fixed_hz: float
           ) -> dict[str, Any]:
    """The sweep that crosses a range once in `seconds`; none for a range
    no wider than `fixed_hz`."""
    if mode not in (LINEAR, LOG):
        raise ValueError('a sweep is LINEAR or LOG')
    if not float(seconds) > 0.0:
        raise ValueError('a tone lasts more than zero seconds')
    if high - low <= fixed_hz:
        return {}
    rate = ((high - low) / seconds if mode == LINEAR
            else np.log2(high / low) / (seconds / 60.0))
    return {'sweep_to': high, 'rate': float(rate), 'mode': mode}


def _named(rows: Sequence[Tone]) -> list[Tone]:
    """The rows named by number, as a controller names them."""
    return [replace(row, name=f'Tone {i}') for i, row in enumerate(rows, 1)]


def _rows(tones: Sequence[Any], seconds: float, mode: int, fixed_hz: float
          ) -> list[Tone]:
    rows = []
    for tone in tones:
        low, high = _range(tone)
        sweep = _sweep(low, high, seconds, mode, fixed_hz)
        rows.append(Tone(low if sweep else tone.frequency, _amplitude(tone),
                         **sweep))
    return _named(rows)


def tone_floor_specification(floor: Any, tones: Sequence[FoundTone | MatchedTone],
                             seconds: float, *, sweep_seconds: float | None = None,
                             mode: int = LINEAR, fixed_hz: float = 0.0,
                             exclusion: float | None = None
                             ) -> MixedSpecification:
    """Floor and tones as one mixed-mode specification.

    The sines become the tone table and the narrow bands `Narrowband`s laid
    over the floor. A tone with a range is swept over it, a sine from its
    lowest frequency to its highest and a band's center back and forth; one
    without stands still.

    Parameters
    ----------
    floor : Specification or Psd
        The floor with the tones off it; a `Psd` is taken as a specification
        at its own lines (`Psd.as_specification`).
    tones : sequence of FoundTone or MatchedTone
        Each confirmed. The same level is written at every control channel
        of the floor.
    seconds : float
        How long the tones run.
    sweep_seconds : float, optional
        How long one pass over a range takes; `seconds` when omitted, one
        pass a test.
    mode : int, default LINEAR
        `core.sine.LINEAR` or `core.sine.LOG`, the sweep's law.
    fixed_hz : float, default 0
        A range no wider than this is written as a fixed tone at the tone's
        frequency.
    exclusion : float, optional
        The width left out of the floor either side of a tone, Hz, as
        `MixedSpecification` takes it.

    Returns
    -------
    MixedSpecification
        Its floor keeps the source of the one given, and is marked simulated
        when any tone is.

    Raises
    ------
    ValueError
        For a tone that is not confirmed.
    """
    tones = _confirmed(tones)
    once = float(seconds if sweep_seconds is None else sweep_seconds)
    source = floor.source
    floor = copy.copy(floor.as_specification() if type(floor) is Psd else floor)
    floor.source = SIM if any(t.simulated for t in tones) else source
    rows = _rows([t for t in tones if t.kind == SINE], once, mode, fixed_hz)
    bands = []
    for tone in tones:
        if tone.kind != NARROWBAND:
            continue
        low, high = _range(tone)
        sweep = _sweep(low, high, once, mode, fixed_hz)
        bands.append(Narrowband(low if sweep else tone.frequency, tone.level,
                                width=tone.width,
                                name=f'Narrowband {len(bands) + 1}', **sweep))
    return MixedSpecification(floor, rows, bands, exclusion,
                              seconds=float(seconds))


def at_each_control(spec: SineSweepSpecification, amplitudes: Sequence[Sequence[float]]
                    ) -> SineSweepSpecification:
    """A sine specification with each tone's amplitude at each control, a row
    a tone and a column a control, the same along the tone. A limit stated on
    a tone keeps its distance from the amplitude, in decibels."""
    made = []
    for tone, row in zip(spec.tones, amplitudes, strict=True):
        amplitude = np.tile(np.asarray(row, dtype=float), (len(tone.frequency), 1))
        made.append(SineTone(
            tone.name, tone.start_time, tone.frequency, amplitude, tone.segment_type,
            tone.segment_rate, tone.phase,
            **{key: held * amplitude / tone.amplitude for key, held in tone.limits.items()}))
    return SineSweepSpecification(made, spec.response_dof, spec.ordinate_dim, spec.ordinate_unit,
                                  spec.comment)


def tone_specification(tones: Sequence[FoundTone | MatchedTone], seconds: float,
                       channels: Sequence[str], *, together: bool = True,
                       mode: int = LINEAR, fixed_hz: float = 0.0,
                       ordinate_dim: str = 'acceleration',
                       ordinate_unit: str = 'm/s**2'
                       ) -> SineSweepSpecification:
    """Sines alone as a sine specification: a dwell for each that stands
    still, a sweep over its range for each that moves.

    With several channels, every tone has one level and one phase at all of
    them: the channels move together, in phase. `at_each_control` writes a
    level of its own at each. In phase depends on the
    axis directions chosen, since a channel turned about has the opposite
    sign. How the channels moved against one another in the records is not
    read, so the relation between channels is not derived from them;
    `core.tone_phase` reads it and writes it on the specification made here.

    Parameters
    ----------
    tones : sequence of FoundTone or MatchedTone
        Each confirmed as a sine.
    seconds : float
        How long each tone runs, which is how long a sweep takes to cross
        its range once.
    channels : sequence of str
        The control DOFs; every one is given the same level, in phase.
    together : bool, default True
        All at once; False runs them one after another, a list of dwells.
    mode, fixed_hz
        As in `tone_floor_specification`.
    ordinate_dim, ordinate_unit : str
        What the levels are, in SI.

    Returns
    -------
    SineSweepSpecification
        Its `comment` says so when any tone is from a simulated record,
        since this object carries no source of its own.

    Raises
    ------
    ValueError
        For no tones, one not confirmed, or a narrow band, which no sine
        specification can hold.
    """
    tones = _confirmed(tones)
    if not tones:
        raise ValueError('no tone was given to write a sine test from')
    for tone in tones:
        if tone.kind != SINE:
            raise ValueError(f'the tone at {hertz(tone.frequency)} is a narrow '
                             'band of random: it needs a floor specification '
                             'to lie on')
    made = [row.sine_tone(seconds, len(channels),
                          start_time=0.0 if together else i * float(seconds))
            for i, row in enumerate(_rows(tones, float(seconds), mode, fixed_hz))]
    simulated = any(t.simulated for t in tones)
    return SineSweepSpecification(
        made, list(channels), ordinate_dim=ordinate_dim,
        ordinate_unit=ordinate_unit,
        comment='from simulated data' if simulated else '')
