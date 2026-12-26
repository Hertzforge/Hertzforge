"""Shaping a random or shock profile over a statistical limit: the
flat-line (plateau) profile, the trade between breakpoints and overshoot,
where the profile over-tests, and the statistics named as data.

`core.field_limit` takes a set of spectra to a limit and covers it with
straight lines. This module works on the same `FieldLimit` and gives its
results as the same `EnvelopeFit`, so a specification is written from
them the same way (`EnvelopeFit.specification`).

**The plateau profile.** `plateau` covers a limit with flat segments
joined by ramps, using the fewest segments that stay at or above the
limit at every line, or over a limit of bands as `field_limit.BAND_RULES`
reads it, and no more than an allowance above it at any. The
slopes are held to a set the caller gives (0, plus and minus 3 and plus
and minus 6 dB per octave by default), or left free, in which case flat
segments and ramps alternate. No published method for generating such a
profile was found: this construction is the project's own. Test
documents write their profiles with these slopes; they do not say how
the segments are chosen.

The breakpoints are at lines of the limit, and at the edges of its bands
where it has bands; "every line" here is every one of these points
(`field_limit.FieldLimit.covered`), so a profile is under no part of a
band. That is for a limit at lines, or of bands read by their steps; over
bands read by their mean squares see below. Under that rule the count is
the smallest there is, not the result of a rule of thumb. The levels a
profile of m segments can reach at each line are worked out exactly, as
intervals, from those of m - 1 segments, and the first m that reaches
the last line is the answer. Several profiles can have that many
segments. One is taken, and its breakpoints are then moved, one at a
time, while that lowers the average overshoot in decibels over log
frequency. The count is proven; that the profile has the least overshoot
of those with that count is not.

An allowance is part of the question. Without one the fewest segments
over any limit is one, flat at its highest level. A limit that climbs or
falls faster than the slopes allow cannot be followed within some
allowances, and is refused with the frequency where it fails.

Over a limit of bands read by their mean squares, the default, the same
search is made over the lines alone, with the level it stays above raised
in the bands it falls short in until every band's mean square is held
(`band_cover.raised`), and over the steps, and the shorter is kept. The
count is then the fewest those two find, and is not proven.

**The breakpoint trade.** `breakpoint_trade` gives, for each count of
breakpoints, a profile over the limit, its largest overshoot and its
rms, and names the fewest breakpoints within the allowance. The rows come
from the rule `field_limit.cover` fits by; a row whose extra breakpoint
did not help keeps the profile of the row before it, so the overshoot
never rises with the count. For a limit of up to `MOST_LINES` lines and band edges the
fewest is found exactly, by the interval method above, and `proven` says
so; beyond that, and over bands read by their mean squares, whose rows are
those of `core.band_cover`, it is the fewest the rule found. Each row's overshoot is
that of a profile found, not a lower bound on what its count could do.

**The overshoot strip.** `overshoot` is the profile less the limit in
decibels at every line, band edge and breakpoint, its range, and the bands where it
is over an amount. Whether it falls under the limit is judged as the limit is read: over bands,
by the mean square of each unless the steps are asked for. Every envelope over-tests somewhere; this says where.

**Steep segments.** `steep_segments` lists the segments of a profile
steeper than a stated slope. The controller plays any slope as a straight
line, so nothing refuses one; it is a sign that a segment follows one
narrow peak, or a typing error, where the level moves far. Between two
breakpoints close together a small step is steep too, and so is the end of
a floor inside the profile. NASA-HDBK-7005 (6.1.1) gives the slopes a
profile is usually written with, 0, 3 and 6 dB per octave. This project's
reading of the documents noted no steepest one, which does not say that none
gives one. The default, `STEEPEST_DB`, is this project's own.

**A workmanship floor.** `lift_to_floor` raises a random profile to a
floor wherever the floor is higher, and lowers it nowhere: the larger of
two straight-line profiles, with a breakpoint where they cross. What it
adds is counted band by band. `FLOORS` holds the published minimum
workmanship levels [1, 3, 4]; none is a default.

**Named statistics.** `STATISTIC_PRESETS` holds the coverage and
confidence pairs people name (P95/50, P99/90, P99/50), each with what it
rests on. `preset_factor` and `above_mean_db` read them for a count of
records through `field_limit.tolerance_factor`.

**Sources that are not alike.** `sourced_limit` adds an uncertainty in
decibels to the records of a named source, a model's prediction for
one, and weights the records of each source, both before the statistic.
The weighting is the project's own construction (see the function).

References
----------
The named levels and the standard deviation assumed for few records are
those of these documents; the fitting is worked out above.

1. SMC-S-016 (2014), *Test Requirements for Launch, Upper-Stage and
   Space Vehicles*. 3.51 and B.1.1, the P95/50 and P99/90 levels, and a
   standard deviation of 3 dB assumed for up to about 14 flights: over
   that B.1.1 asks for a tolerance interval, and 3.51 allows another
   deviation where it can be justified. Figure 6.3.5-1, the minimum
   random vibration spectrum of a unit.
2. NASA-STD-7001C (2026), 4.5.2. P95/50 for the maximum expected flight
   level, and 3 dB assumed for fewer than three records.
3. NASA-STD-7001C (2026). The minimum workmanship spectrum of a component
   under 50 kg; C.1.3 for the flat spectrum above 200 kg.
4. GSFC-STD-7000B (2021), Table 2.4-4. The same spectra, with
   its own mass steps.

The normal tolerance limit's own references are in `core.field_limit`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any

import numpy as np
from numpy.typing import ArrayLike

from .band_cover import MEAN_SQUARE, fits_over, raised, solve
from .breakpoints import segment_areas, segment_slopes
from .compliance import log_interpolate, log_log_area
from .field_limit import (
    CONFIDENCE,
    COVERAGE,
    MAX_BREAKPOINTS,
    OVERSHOOT_DB,
    SAME_LEVEL_DB,
    SEARCHED_BREAKPOINTS,
    STATISTIC_WORDS,
    EnvelopeFit,
    FieldLimit,
    FieldSet,
    cover,
    field_limit,
    tolerance_factor,
)
from .progress import Ticker
from .ranges import hertz
from .wording import count_of

#: the slopes a plateau profile is held to unless told otherwise, in dB
#: per octave: those written profiles commonly use
SLOPES = (-6.0, -3.0, 0.0, 3.0, 6.0)

#: two levels this close, in natural log, are one (4e-9 dB)
_SAME = 1e-9

#: the steepest a segment may be before it is worth a look, in dB per
#: octave. This project's own: twice the steepest slope usually written
#: (`SLOPES`), and at 20 Hz on lines 5 Hz apart it moves the level about
#: 4 dB from one line to the next, more than the 3 dB a random test is
#: commonly held to
STEEPEST_DB = 12.0

#: the tolerance a random test is commonly held to, in dB: a steep segment
#: over which the level moves less is no sign of a peak or a typing error
COMMON_TOLERANCE_DB = 3.0

#: the most lines the exact search with free slopes takes, the project's
#: own limit. Its work grows faster than the square of the count, and a
#: limit banded to a sixth of an octave has a few dozen lines
MOST_LINES = 400

#: a level within this of a bound meets it, in dB: the linear program
#: that sets the levels meets its bounds to about a tenth of this
SLACK_DB = 1e-6

#: the standard deviation assumed for a set too small to measure one, in
#: dB (both references in the module's text)
ASSUMED_SIGMA_DB = 3.0

#: how close two interval ends, or a level and an interval, must be to
#: be read as touching, in dB
_TOUCH = 1e-9

Interval = tuple[float, float]


# ---- the levels a profile of m segments can reach ------------------------


def _merged(intervals: Sequence[Interval]) -> list[Interval]:
    """The intervals sorted, with those that touch joined."""
    out: list[Interval] = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1] + _TOUCH:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _clipped(a: float, b: float, low: float, high: float) -> Interval | None:
    a, b = max(a, low), min(b, high)
    if a > b + _TOUCH:
        return None
    return min(a, b), b


def _holds(intervals: Sequence[Interval], level: float,
           slack: float = 1e-7) -> bool:
    return any(a - slack <= level <= b + slack for a, b in intervals)


def _lowest(ends: Sequence[tuple[float, Any]]) -> tuple[float, Any]:
    """The lowest of (level, how it was reached), and of levels within
    `SLACK_DB` the first way: the last digits of a level are the
    machine's, and the profile is not to be."""
    least = min(level for level, _how in ends)
    return min((each for each in ends if each[0] <= least + SLACK_DB),
               key=lambda each: each[1])


def _set_slopes(x: np.ndarray, low: np.ndarray, high: np.ndarray,
                slopes: Sequence[float]
                ) -> tuple[list[int], list[float]] | int:
    """The fewest segments with slopes from a set between `low` and
    `high` at every point: (the breakpoints, the slopes), or the first
    point no such profile reaches."""
    n, count = len(x), len(slopes)
    step = np.outer(np.asarray(slopes), np.diff(x))
    start: list[Interval] = [(float(low[0]), float(high[0]))]
    # with a segment to every line first: whether any count will do
    anywhere = start
    for i in range(n - 1):
        moved = [_clipped(a + step[s, i], b + step[s, i], low[i + 1], high[i + 1])
                 for s in range(count) for a, b in anywhere]
        anywhere = _merged([each for each in moved if each])
        if not anywhere:
            return i + 1
    layers: list[list[list[list[Interval]]]] = []
    # n - 1 segments, one to every line, is as many as there can be
    for _m in range(n - 1):
        reached: list[list[list[Interval]]] = [
            [[] for _ in range(n)] for _ in range(count)]
        for s in range(count):
            for i in range(n - 1):
                sources = list(reached[s][i])
                if not layers:
                    sources += start if i == 0 else []
                else:
                    for other in range(count):
                        if other != s:
                            sources += layers[-1][other][i]
                moved = [_clipped(a + step[s, i], b + step[s, i],
                                  low[i + 1], high[i + 1])
                         for a, b in sources]
                reached[s][i + 1] = _merged([each for each in moved if each])
        layers.append(reached)
        ends = [(reached[s][-1][0][0], s) for s in range(count)
                if reached[s][-1]]
        if ends:
            break
    else:                                            # pragma: no cover
        raise RuntimeError('no count of segments reached the last line, '
                           'though one with a segment to every line does')
    # back from the lowest level reached at the last line
    level, s = _lowest(ends)
    m, points, used = len(layers) - 1, [n - 1], [s]
    for i in range(n - 1, 0, -1):
        level -= step[s, i - 1]
        if _holds(layers[m][s][i - 1], level) or i == 1:
            continue
        # not on this segment one line back, so it began there
        m -= 1
        s = next(other for other in range(count)
                 if other != s and _holds(layers[m][other][i - 1], level))
        points.append(i - 1)
        used.append(s)
    points.append(0)
    return points[::-1], [float(slopes[s]) for s in used[::-1]]


def _cut(shape: list[tuple[float, float]], w: float, bound: float,
         sign: float) -> list[tuple[float, float]]:
    """The part of a convex polygon in (q, r) where
    sign * ((1 - w) q + w r) is at most sign * bound."""
    out: list[tuple[float, float]] = []
    side = [sign * ((1.0 - w) * q + w * r - bound) for q, r in shape]
    for k, here in enumerate(shape):
        before, was, now = shape[k - 1], side[k - 1], side[k]
        if (was <= _TOUCH) != (now <= _TOUCH):
            t = was / (was - now)
            out.append((before[0] + t * (here[0] - before[0]),
                        before[1] + t * (here[1] - before[1])))
        if now <= _TOUCH:
            out.append(here)
    return out


def _straight(x: np.ndarray, low: np.ndarray, high: np.ndarray, j: int,
              source: Interval, flat: bool) -> list[Interval]:
    """The levels one straight line can reach at points j + 1, j + 2 and
    on, from a level in `source` at point j, until it can reach none."""
    a, b = source
    out: list[Interval] = []
    if flat:
        for i in range(j + 1, len(x)):
            kept = _clipped(a, b, low[i], high[i])
            if kept is None:
                break
            a, b = kept
            out.append(kept)
        return out
    # a line is its level q at j and r at j + 1; the lines still inside
    # every bound are a convex polygon in (q, r), cut at each point
    l1, h1 = float(low[j + 1]), float(high[j + 1])
    shape = [(a, l1), (b, l1), (b, h1), (a, h1)]
    out.append((l1, h1))
    unit = x[j + 1] - x[j]
    for i in range(j + 2, len(x)):
        w = float((x[i] - x[j]) / unit)
        shape = _cut(shape, w, float(high[i]), 1.0)
        if shape:
            shape = _cut(shape, w, float(low[i]), -1.0)
        if not shape:
            break
        at = [(1.0 - w) * q + w * r for q, r in shape]
        out.append((min(at), max(at)))
    return out


def _free_slopes(x: np.ndarray, low: np.ndarray, high: np.ndarray,
                 alternate: bool, most: int | None = None
                 ) -> tuple[list[int], np.ndarray, list[bool]] | int:
    """The fewest straight segments of any slope between `low` and `high`
    at every point, or, with `alternate`, the fewest flats and ramps
    taken in turn: (the breakpoints, a level at each, which segments are
    flat), or the last point reached within `most` segments."""
    n = len(x)
    start: list[Interval] = [(float(low[0]), float(high[0]))]
    kinds = (True, False) if alternate else (False,)
    # what a segment may begin from: a flat from a ramp's end and a ramp
    # from a flat's, or any segment from any other
    before = {True: False, False: alternate}
    first: list[list[Interval]] = [start] + [[] for _ in range(n - 1)]
    layers: list[dict[bool, list[list[Interval]]]] = []
    known: dict[bool, list[list[Interval]]] = {
        kind: [[] for _ in range(n)] for kind in kinds}
    farthest = 0
    for _m in range(min(n - 1, most if most is not None else n - 1)):
        new: dict[bool, list[list[Interval]]] = {
            kind: [[] for _ in range(n)] for kind in kinds}
        for kind in kinds:
            sources = first if not layers else layers[-1][before[kind]]
            for j in range(n - 1):
                for source in sources[j]:
                    for k, each in enumerate(
                            _straight(x, low, high, j, source, kind)):
                        new[kind][j + 1 + k].append(each)
            for i in range(n):
                # a level fewer segments already reach leads nowhere new
                new[kind][i] = [
                    (a, b) for a, b in _merged(new[kind][i])
                    if not any(p - _TOUCH <= a and b <= q + _TOUCH
                               for p, q in known[kind][i])]
                known[kind][i] = _merged([*known[kind][i], *new[kind][i]])
                if new[kind][i]:
                    farthest = max(farthest, i)
        layers.append(new)
        if any(new[kind][-1] for kind in kinds):
            break
        if not any(any(new[kind]) for kind in kinds):
            return farthest
    else:
        return farthest
    level, kind = _lowest([(new[kind][-1][0][0], kind) for kind in kinds
                           if new[kind][-1]])
    i, points, levels, flats = n - 1, [n - 1], [level], []
    for m in range(len(layers) - 1, -1, -1):
        sources = first if m == 0 else layers[m - 1][before[kind]]
        i, level = _origin(x, low, high, sources, i, level, kind)
        points.append(i)
        levels.append(level)
        flats.append(kind)
        kind = before[kind]
    return points[::-1], np.asarray(levels[::-1]), flats[::-1]


def _origin(x: np.ndarray, low: np.ndarray, high: np.ndarray,
            sources: list[list[Interval]], i: int, level: float,
            flat: bool) -> tuple[int, float]:
    """Where a segment that reaches `level` at point i began: the
    earliest point, and a level there one of `sources` holds."""
    slack = 1e-7
    for j in range(i):
        if not sources[j]:
            continue
        inside = slice(j + 1, i)
        if flat:
            if (np.all(low[inside] <= level + slack)
                    and np.all(high[inside] >= level - slack)
                    and _holds(sources[j], level)):
                return j, level
            continue
        w = (x[inside] - x[j]) / (x[i] - x[j])
        least = np.max((low[inside] - w * level) / (1.0 - w), initial=-np.inf)
        most = np.min((high[inside] - w * level) / (1.0 - w), initial=np.inf)
        for a, b in sources[j]:
            if max(a, least) <= min(b, most) + slack:
                return j, float(np.clip(max(a, least), a, b))
    raise RuntimeError('the profile found could not be traced back')  # pragma: no cover


# ---- levels, and moving the breakpoints ----------------------------------


def _average_over(x: np.ndarray, line: np.ndarray, y: np.ndarray) -> float:
    """The average of the line over the curve, in dB, over log frequency."""
    return float(np.trapezoid(line - y, x) / (x[-1] - x[0]))


def _levels_for_slopes(x: np.ndarray, y: np.ndarray, points: list[int],
                       slopes: Sequence[float]) -> np.ndarray:
    """The lowest levels at `points` of the profile with these slopes
    that is at or above `y`: its shape is fixed, so it only slides."""
    shape = np.concatenate(([0.0], np.cumsum(np.asarray(slopes)
                                             * np.diff(x[points]))))
    return shape + float(np.max(y - np.interp(x, x[points], shape)))


def _levels_free(x: np.ndarray, y: np.ndarray, allowance: float,
                 points: list[int], flats: Sequence[bool]) -> np.ndarray | None:
    """The levels at `points` that stand least over `y` on average, at or
    above it and within the allowance at every point, with the segments
    named flat held flat; None when there are none."""
    from scipy.optimize import linprog

    at = x[points]
    basis = np.array([np.interp(x, at, row) for row in np.eye(len(points))]).T
    gaps = np.diff(at)
    area = np.zeros(len(points))
    area[:-1] += 0.5 * gaps
    area[1:] += 0.5 * gaps
    held = np.array([np.eye(len(points))[k + 1] - np.eye(len(points))[k]
                     for k, flat in enumerate(flats) if flat])
    solved = linprog(area, A_ub=np.vstack((-basis, basis)),
                     b_ub=np.concatenate((-y, y + allowance)),
                     A_eq=held if len(held) else None,
                     b_eq=np.zeros(len(held)) if len(held) else None,
                     bounds=[(None, None)] * len(points), method='highs')
    if not solved.success:
        return None
    levels = np.asarray(solved.x, dtype=float)
    # the solver meets a bound to its own tolerance; a line a hair under
    # the limit is lifted, as `field_limit` lifts its own
    return levels + max(float(np.max(y - np.interp(x, at, levels))), 0.0)


def _settled(x: np.ndarray, y: np.ndarray, allowance: float,
             points: list[int], levels: np.ndarray | None, solve: Any
             ) -> tuple[list[int], np.ndarray]:
    """Move the breakpoints one at a time while the average overshoot
    falls and the allowance holds. `solve` gives the levels at a set of
    breakpoints; `levels` stands in where it gives none at the first."""

    def judged(at: list[int], given: np.ndarray | None
               ) -> tuple[float, np.ndarray] | None:
        if given is None:
            return None
        line = np.interp(x, x[at], given)
        if np.max(line - y) > allowance + SLACK_DB:
            return None
        return _average_over(x, line, y), given

    best = judged(points, solve(points)) or judged(points, levels)
    if best is None:                                 # pragma: no cover
        raise RuntimeError('the profile found does not hold the allowance')
    moved = True
    while moved:
        moved = False
        for k in range(1, len(points) - 1):
            for by in (-8, -4, -2, -1, 1, 2, 4, 8):
                to = points[k] + by
                if not points[k - 1] < to < points[k + 1]:
                    continue
                trial = [*points[:k], to, *points[k + 1:]]
                found = judged(trial, solve(trial))
                # a gain worth the name, so rounding cannot trade two
                # breakpoints back and forth forever
                if found is not None and found[0] < best[0] - 1e-6:
                    points, best, moved = trial, found, True
    return points, best[1]


def _as_fit(limit: FieldLimit, points: list[int], levels_db: np.ndarray,
            allowance: float, most: int | None = None, held: str | None = None) -> EnvelopeFit:
    """A profile over a limit as the `EnvelopeFit` the rest of the
    package reads."""
    f, y = limit.covered()
    at = f[points]
    levels = 10.0 ** (levels_db / limit.fieldset.db_scale)
    line = np.interp(np.log10(f), np.log10(at), levels_db)
    over = max(float(np.max(line - y)), 0.0)
    area = under = added = float('nan')
    if limit.kind == 'psd':
        area = limit.fieldset.area(limit.levels)
        under = log_log_area(at, levels, float(f[0]), float(f[-1]))
        added = float(10.0 * np.log10(under / area))
    return EnvelopeFit(
        frequencies=np.asarray(at, dtype=float), levels=levels, limit=limit,
        max_overshoot_db=allowance, overshoot_db=over, rule='exceed',
        limit_area=area, envelope_area=under, added_db=added, below=0,
        deepest_db=0.0, max_breakpoints=most,
        met=over <= allowance + SAME_LEVEL_DB, notes=list(limit.notes), band_rule=held)


def _allowance(value: float) -> float:
    value = float(value)
    if not (np.isfinite(value) and value >= 0.0):
        raise ValueError('the overshoot allowed is zero or more decibels')
    return value


# ---- the plateau profile --------------------------------------------------


@dataclass
class PlateauFit(EnvelopeFit):
    """A flat-line profile over a limit: an `EnvelopeFit` with its
    segments.

    Attributes:
        slopes: Each segment's slope, in dB per octave, low end first.
        allowed_slopes: The set the slopes were held to, or None when
            they were free.
    """

    slopes: list[float] = field(default_factory=list)
    allowed_slopes: tuple[float, ...] | None = None

    @property
    def segments(self) -> int:
        """How many segments the profile has."""
        return len(self.slopes)


def plateau(limit: FieldLimit, max_overshoot_db: float = OVERSHOOT_DB,
            slopes: Sequence[float] | None = SLOPES, *,
            band_rule: str = MEAN_SQUARE) -> PlateauFit:
    """Cover a limit with the fewest flat segments and ramps.

    The construction is this project's own; no published method was found
    (see the module's text). Breakpoints are at lines of the limit, the
    profile is at or above the limit at every line and within the
    allowance at every line, and no profile under those rules has fewer
    segments (see the module's text for a limit of bands).

        fit = plateau(limit, max_overshoot_db=3.0)
        spec = fit.specification(margin_db=3.0)

    Parameters
    ----------
    limit : FieldLimit
        The limit (`field_limit.field_limit`).
    max_overshoot_db : float, default `field_limit.OVERSHOOT_DB`
        The most the profile may stand over the limit at any line.
    slopes : sequence of float or None, default `SLOPES`
        The slopes allowed, in dB per octave; zero must be among them.
        None leaves them free: flat segments and ramps of any slope,
        taken in turn.
    band_rule : str, default 'mean_square'
        How the profile is held to a limit of bands
        (`field_limit.BAND_RULES`); over a limit at lines it changes
        nothing.

    Returns
    -------
    PlateauFit

    Raises
    ------
    ValueError
        For an allowance that is negative or not finite; a set of slopes
        that is empty, not finite or without zero; free slopes over more
        than `MOST_LINES` lines and band edges; or a limit no such profile can follow
        within the allowance, naming the frequency where it fails. A
        tone left in the spectra does this: lift the tones first
        (`core.tones.lift_tones`).
    """
    allowance = _allowance(max_overshoot_db)
    held = limit.band_rule(band_rule)
    f, y = limit.covered()
    x = np.log2(f)
    bands = fits_over(limit).bands if held == MEAN_SQUARE else None

    def searched(search: Callable[[np.ndarray, np.ndarray], Any]) -> Any:
        """The shortest profile the search finds, or the point it stops at."""
        over = search(y, y + allowance)
        if bands is None:
            return over
        got = [each for each in raised(
            bands, allowance, lambda low, high: _or_none(search(low, high)), over)
            if each is not None]
        return min(got, key=lambda each: len(each[0])) if got else over

    if slopes is None:
        allowed = None
        if len(f) > MOST_LINES:
            raise ValueError(
                f'the limit has {count_of(len(f), "line")}'
                + (' and band edges' if limit.fieldset.area_read == 'bands' else '')
                + f', over the {MOST_LINES} free slopes are searched on; band the spectra first '
                'in octaves, or give the slopes allowed')
        found = searched(lambda low, high: _free_slopes(x, low, high, alternate=True))
        if isinstance(found, int):
            raise ValueError(_no_profile(f, found + 1, allowance,
                                         'flat segments and ramps in turn'))
        points, first, flats = found
        points, levels = _settled(
            x, y, allowance, points, first,
            lambda at: _levels_free(x, y, allowance, at, flats) if bands is None
            else solve(bands, at, allowance, flats)[2])
        run = np.diff(levels) / np.diff(x[points])
        used = [0.0 if flat else float(each)
                for flat, each in zip(flats, run, strict=True)]
    else:
        allowed = tuple(sorted({float(each) for each in slopes}))
        if not allowed or not np.all(np.isfinite(allowed)):
            raise ValueError('the slopes allowed are finite numbers of '
                             'decibels per octave')
        if 0.0 not in allowed:
            raise ValueError('a plateau profile has flat segments, so zero '
                             'must be among the slopes allowed')
        def by_slopes(low: np.ndarray, high: np.ndarray) -> Any:
            got = _set_slopes(x, low, high, allowed)
            if bands is None or isinstance(got, int):
                return got
            points, used = got
            return points, _levels_for_slopes(x, low, points, used), used

        got = searched(by_slopes)
        if isinstance(got, int):
            raise ValueError(_no_profile(
                f, got, allowance, 'slopes of '
                + ', '.join(f'{each:g}' for each in allowed)
                + ' dB per octave'))
        points, first, used = got if len(got) == 3 else (got[0], None, got[1])
        points, levels = _settled(
            x, y, allowance, points, first,
            lambda at: _levels_for_slopes(x, y, at, used) if bands is None
            else bands.slid(at, _levels_for_slopes(x, y, at, used)))
    fit = _as_fit(limit, points, levels, allowance, held=held)
    return PlateauFit(**vars(fit), slopes=used, allowed_slopes=allowed)


def _or_none(found: Any) -> Any:
    return None if isinstance(found, int) else found


def _no_profile(f: np.ndarray, at: int, allowance: float, what: str) -> str:
    where = f[min(at, len(f) - 1)]
    return (f'no profile with {what} stays within {allowance:g} dB of the '
            f'limit past {hertz(where)}. If a tone stands there, lift the tones '
            'off the spectra first and fit the floor; '
            'otherwise allow more overshoot, or other slopes')


# ---- breakpoints against overshoot ---------------------------------------


@dataclass(frozen=True)
class TradeRow:
    """One row of the trade.

    Attributes:
        breakpoints: The breakpoints allowed.
        used: The breakpoints of the profile given, which is fewer where
            the last one allowed did not lower the overshoot.
        overshoot_db: The profile's largest overshoot at any line.
        rms: Its overall rms, in SI; NaN for an SRS.
        added_db: The area it adds over the limit, in dB; NaN for an SRS.
        fit: The profile.
    """

    breakpoints: int
    used: int
    overshoot_db: float
    rms: float
    added_db: float
    fit: EnvelopeFit


@dataclass
class BreakpointTrade:
    """Breakpoints against overshoot and rms (`breakpoint_trade`).

    Attributes:
        rows: One per count, from two up.
        max_overshoot_db: The allowance asked.
        chosen: The profile with the fewest breakpoints within the
            allowance, or None when no count tried meets it.
        proven: Whether that count (or that none will do) was found by
            the exact search rather than by the fitting rule.
    """

    rows: list[TradeRow]
    max_overshoot_db: float
    chosen: EnvelopeFit | None
    proven: bool

    @property
    def fewest(self) -> int | None:
        """The fewest breakpoints within the allowance, or None."""
        return None if self.chosen is None else self.chosen.breakpoints

    def table(self) -> list[dict[str, Any]]:
        """The rows as plain numbers, for a screen to draw."""
        return [{'breakpoints': row.breakpoints, 'used': row.used,
                 'overshoot_db': row.overshoot_db, 'rms': row.rms,
                 'added_db': row.added_db,
                 'within': row.fit.met,
                 'chosen': row.breakpoints == self.fewest}
                for row in self.rows]


def _simplest(trials: Sequence[EnvelopeFit]) -> EnvelopeFit:
    """The profile that stands least over its limit, and of those within
    `SLACK_DB` of that the one with the fewest breakpoints. Two that tie
    to fourteen digits can be decibels apart in the damage they add, and
    the last digit falls differently on another machine."""
    least = min(each.overshoot_db for each in trials)
    return min((each for each in trials if each.overshoot_db <= least + SLACK_DB),
               key=lambda each: each.breakpoints)


def exact_cover(x: np.ndarray, y: np.ndarray, allowance: float, most: int
                ) -> tuple[list[int], np.ndarray] | None:
    """The cover of a curve of the fewest breakpoints within the allowance, by the exact search:
    (their places, their levels), or None where `most` do not hold it."""
    found = _free_slopes(x, y, y + allowance, alternate=False, most=most - 1)
    if isinstance(found, int):
        return None
    points, first, flats = found
    return _settled(x, y, allowance, points, first,
                    lambda at: _levels_free(x, y, allowance, at, flats))


def breakpoint_trade(limit: FieldLimit, max_overshoot_db: float = OVERSHOOT_DB,
                     max_breakpoints: int = MAX_BREAKPOINTS,
                     progress: Callable[[int, int], None] | None = None, *,
                     band_rule: str = MEAN_SQUARE) -> BreakpointTrade:
    """The trade between breakpoints and overshoot, and the fewest
    breakpoints within an allowance (see the module's text).

    Parameters
    ----------
    limit : FieldLimit
        The limit.
    max_overshoot_db : float, default `field_limit.OVERSHOOT_DB`
        The most the chosen profile may stand over the limit at any line.
    max_breakpoints : int, default `field_limit.MAX_BREAKPOINTS`
        The most breakpoints tried, two or more. The table ends sooner
        where the limit has fewer lines.
    progress : callable, optional
        Called with ``(done, total)`` as each count is fitted; the exact
        search, which cannot count itself, is announced as busy.
    band_rule : str, default 'mean_square'
        How each profile is held to a limit of bands
        (`field_limit.BAND_RULES`); over a limit at lines it changes
        nothing.

    Returns
    -------
    BreakpointTrade

    Raises
    ------
    ValueError
        For an allowance that is negative or not finite, or fewer than
        two breakpoints.
    """
    allowance = _allowance(max_overshoot_db)
    most = int(max_breakpoints)
    if most < 2:
        raise ValueError('an envelope has at least two breakpoints, its two '
                         'ends')
    held = limit.band_rule(band_rule)
    f, y = limit.covered()
    x = np.log10(f)
    searched = max(most, SEARCHED_BREAKPOINTS)
    most = min(most, len(f))
    ticker = Ticker(progress)
    ticker.add(most)
    proven = held != MEAN_SQUARE and len(f) <= MOST_LINES
    trials: list[EnvelopeFit] = []

    def tried(points: list[int], levels_db: np.ndarray) -> None:
        trials.append(_as_fit(limit, points, levels_db, allowance, most, held))

    if held == MEAN_SQUARE:
        fits = fits_over(limit)
        ranked = []
        for count in range(2, most + 1):
            ranked.append(fits.at(count, partial(ticker.tick, 0)))
            ticker.tick()
        ticker.busy()
        within = fits.within(allowance, min(searched, len(f)), alive=ticker.busy)
        if within is not None and len(within.points) <= most:
            # the fewest within the allowance is the one that adds the least, not the lowest
            ranked = [within, *(row for count, row in enumerate(ranked, 2)
                                if count < len(within.points)
                                or len(row.points) > len(within.points))]
        for row in ranked:
            tried(row.points, row.levels)
    else:
        if proven:
            ticker.busy()
            exact = exact_cover(x, y, allowance, most)
        # the rule with nothing removed fits each count as well as it can;
        # with the allowance it also drops breakpoints it does not need, so the fewest within it is
        # looked for past the most allowed and taken where it is no more than that
        for count in range(2, most + 1):
            tried(*cover(x, y, 0.0, count))
            ticker.tick()
        points, levels = cover(x, y, allowance, searched)
        if len(points) <= most:
            tried(points, levels)
        ticker.tick()
        if proven and exact is not None:
            tried(*exact)
    rows = []
    for count in range(2, most + 1):
        best = _simplest([each for each in trials if each.breakpoints <= count])
        rows.append(TradeRow(count, best.breakpoints, best.overshoot_db,
                             best.envelope_rms, best.added_db, best))
    chosen = next((row.fit for row in rows if row.fit.met), None)
    return BreakpointTrade(rows=rows, max_overshoot_db=allowance,
                           chosen=chosen, proven=proven)


def fewest_breakpoints(limit: FieldLimit, max_overshoot_db: float, max_breakpoints: int,
                       progress: Callable[[int, int], None] | None = None, *,
                       band_rule: str = MEAN_SQUARE) -> int | None:
    """The fewest breakpoints of straight lines within an allowance, as `breakpoint_trade` finds
    it but without its table; None where no count up to `max_breakpoints` is."""
    if limit.band_rule(band_rule) != MEAN_SQUARE:
        return breakpoint_trade(limit, max_overshoot_db, max_breakpoints, progress,
                                band_rule=band_rule).fewest
    ticker = Ticker(progress)
    ticker.add(max_breakpoints)
    found = fits_over(limit).within(_allowance(max_overshoot_db), max_breakpoints, ticker.tick,
                                    partial(ticker.tick, 0))
    return None if found is None else len(found.points)


# ---- where the profile over-tests ----------------------------------------


@dataclass(frozen=True)
class Overshoot:
    """A profile less its limit, in dB (`overshoot`).

    Attributes:
        frequencies: The limit's lines, the edges of its bands where it
            has bands, and the profile's breakpoints among them, in Hz.
        db: The profile less the limit at each; NaN where the profile
            does not reach.
        lowest, highest: The range of `db` where there is one. A lowest
            under zero is a profile that falls below its limit.
        amount_db: The amount the bands are over.
        bands: (low, high) in Hz of each stretch over the amount, its
            edges where the straight line between two frequencies
            crosses it.
        uncovered: How many of the frequencies the profile does not
            reach, and nothing is said about.
        band_db: Where the profile is judged by each band's mean square,
            that less the band's level, in dB, NaN for a band it does not
            reach across; `lowest` is then the lowest of these. None
            otherwise.
        band_edges: The edges of those bands inside the limit, in Hz.
    """

    frequencies: np.ndarray
    db: np.ndarray
    lowest: float
    highest: float
    amount_db: float
    bands: list[tuple[float, float]]
    uncovered: int
    band_db: np.ndarray | None = None
    band_edges: np.ndarray | None = None

    @property
    def under(self) -> tuple[tuple[float, float], ...]:
        """(low, high) in Hz of each stretch under the limit by more than
        `SAME_LEVEL_DB`: from its first frequency to its last, or of whole
        bands where their mean squares are what is judged."""
        low = high = self.frequencies
        db = self.db
        if self.band_db is not None and self.band_edges is not None:
            low, high, db = self.band_edges[:-1], self.band_edges[1:], self.band_db
        with np.errstate(invalid='ignore'):
            at = np.flatnonzero(db < -SAME_LEVEL_DB)
        return tuple((float(low[run[0]]), float(high[run[-1]]))
                     for run in np.split(at, np.flatnonzero(np.diff(at) > 1) + 1) if run.size)

    @property
    def share_under(self) -> float:
        """The share of the band the profile reaches, in octaves, over
        which it is under the limit by more than `SAME_LEVEL_DB`, read
        straight between the frequencies on log-log axes, or band by band
        where the bands' mean squares are what is judged."""
        if self.band_db is not None and self.band_edges is not None:
            reached = np.isfinite(self.band_db)
            wide = np.diff(np.log2(self.band_edges))[reached]
            return float(wide @ (self.band_db[reached] < -SAME_LEVEL_DB) / wide.sum())
        held = np.isfinite(self.db)
        x, y = np.log2(self.frequencies[held]), self.db[held] + SAME_LEVEL_DB
        if len(x) < 2:
            return 0.0
        a, b = y[:-1], y[1:]
        with np.errstate(divide='ignore', invalid='ignore'):
            crossed = np.where(a < 0.0, a, b) / np.where(a < 0.0, a - b, b - a)
        part = np.where((a < 0.0) & (b < 0.0), 1.0,
                        np.where((a < 0.0) != (b < 0.0), crossed, 0.0))
        return float(part @ np.diff(x) / (x[-1] - x[0]))


def overshoot(profile: EnvelopeFit | tuple[ArrayLike, ArrayLike],
              amount_db: float, limit: FieldLimit | None = None, *,
              band_rule: str | None = None) -> Overshoot:
    """Where a profile stands over its limit, and by how much.

    Parameters
    ----------
    profile : EnvelopeFit, or (frequencies, levels)
        The profile; as arrays, its breakpoints in Hz and levels in SI,
        straight between them on log-log axes.
    amount_db : float
        The overshoot whose bands are listed: those strictly over it.
    limit : FieldLimit, optional
        The limit; the fit's own when omitted.
    band_rule : str, optional
        How the profile is held to a limit of bands
        (`field_limit.BAND_RULES`), which is how it is judged to fall
        under one; the fit's own when omitted, or 'mean_square'.

    Returns
    -------
    Overshoot

    Raises
    ------
    ValueError
        For arrays with no limit given, an amount that is not finite, or
        a profile that shares no frequency with the limit.
    """
    amount = float(amount_db)
    if not np.isfinite(amount):
        raise ValueError('the amount is a finite number of decibels')
    if isinstance(profile, EnvelopeFit):
        at, levels = profile.frequencies, profile.levels
        limit = profile.limit if limit is None else limit
        band_rule = band_rule or profile.band_rule
    else:
        at, levels = (np.asarray(each, dtype=float) for each in profile)
    if limit is None:
        raise ValueError('give the limit the profile was written over')
    own = limit.frequencies
    # a breakpoint between two lines is where the overshoot can be
    # largest, so it is read as well
    f = np.union1d(limit.covered()[0], at[(at >= own[0]) & (at <= own[-1])])
    scale = limit.fieldset.db_scale
    with np.errstate(invalid='ignore'):
        db = scale * (np.log10(log_interpolate(f, at, levels))
                      - np.log10(limit.read(f)))
    read = np.isfinite(db)
    if not read.any():
        raise ValueError('the profile and the limit share no frequency')
    x = np.log10(f)
    bands: list[tuple[float, float]] = []
    opened: float | None = None
    for i in range(len(f)):
        over = read[i] and db[i] > amount
        joined = i > 0 and read[i - 1] and read[i]
        if over and opened is None:
            opened = _crossing(x, db, i, amount) if joined else float(f[i])
        elif not over and opened is not None:
            shut = _crossing(x, db, i, amount) if joined else float(f[i - 1])
            bands.append((opened, shut))
            opened = None
    if opened is not None:
        bands.append((opened, float(f[-1])))
    lowest, by_band, edges = float(np.min(db[read])), None, None
    if limit.band_rule(band_rule or MEAN_SQUARE) == MEAN_SQUARE:
        with np.errstate(divide='ignore'):
            by_band = limit.band_excess(at, scale * np.log10(levels))
        if np.isfinite(by_band).any():
            lowest = float(np.nanmin(by_band))
            edges = np.clip(np.asarray(limit.fieldset.band_edges), own[0], own[-1])
        else:
            by_band = None
    return Overshoot(frequencies=f, db=db, lowest=lowest,
                     highest=float(np.max(db[read])), amount_db=amount,
                     bands=bands, uncovered=int(np.sum(~read)), band_db=by_band,
                     band_edges=edges)


def steep_segments(frequencies: ArrayLike, levels: ArrayLike,
                   steepest_db: float = STEEPEST_DB
                   ) -> list[tuple[float, float, float]]:
    """The segments of a profile steeper than a slope, either way.

    Parameters
    ----------
    frequencies, levels : array_like
        The breakpoints in Hz and their densities, straight between them
        on log-log axes.
    steepest_db : float
        The slope in dB per octave; a segment exactly at it is not listed.

    Returns
    -------
    list of (float, float, float)
        Each segment's ends in Hz and its slope in dB per octave, below
        zero for one that falls.

    Raises
    ------
    ValueError
        For a slope that is not above zero, or a table no profile could
        be written from.
    """
    steepest = float(steepest_db)
    if not (np.isfinite(steepest) and steepest > 0.0):
        raise ValueError('the steepest slope is a number of dB per octave '
                         'above zero')
    f = np.asarray(frequencies, dtype=float)
    # a slope read back off levels held to rounding is the slope written
    return [(float(f[k]), float(f[k + 1]), float(slope)) for k, slope in
            enumerate(segment_slopes(f, levels))
            if abs(slope) > steepest * (1.0 + 1e-6)]


@dataclass(frozen=True)
class Floor:
    """A least level for a random test, from a document.

    Attributes:
        name: What a record calls it.
        title: The document and what the floor is for, in words.
        frequencies: The breakpoints in Hz.
        levels_g: Their densities in g^2/Hz, straight between them on
            log-log axes.
        reference: The document it is from.
    """

    name: str
    title: str
    frequencies: tuple[float, ...]
    levels_g: tuple[float, ...]
    reference: str


_COMPONENT = ((20.0, 80.0, 500.0, 2000.0), (0.01, 0.04, 0.04, 0.01))
_FLAT = ((20.0, 2000.0), (0.01, 0.01))
_GEVS = 'GSFC-STD-7000B (2021), Table 2.4-4'

#: published minimum workmanship levels, by name. Each document's own mass
#: steps are kept; between them each document reduces the level with mass,
#: which is not offered here
FLOORS: dict[str, Floor] = {each.name: each for each in (
    Floor('nasa_component', 'NASA-STD-7001 component under 50 kg', *_COMPONENT,
          'as described in NASA-STD-7001C (2026)'),
    Floor('nasa_heavy', 'NASA-STD-7001 item over 200 kg', *_FLAT,
          'NASA-STD-7001C (2026), C.1.3'),
    Floor('gsfc_component', 'GSFC-STD-7000 component of 45.4 kg or less',
          *_COMPONENT, _GEVS),
    Floor('gsfc_heavy', 'GSFC-STD-7000 item over 182 kg', *_FLAT, _GEVS),
    Floor('smc_unit', 'SMC-S-016 unit of 50 lb or less', (20.0, 150.0, 800.0, 2000.0),
          (0.0053, 0.04, 0.04, 0.00644), 'SMC-S-016 (2014), Figure 6.3.5-1'),
)}

#: how far outside a floor's end the profile starts to climb to it, where
#: the floor ends inside the profile above its level, in octaves. This
#: project's own: two levels cannot stand at one frequency, and a controller
#: line at 20 Hz is wider than this
FLOOR_EDGE_OCTAVES = 1.0 / 24.0


@dataclass(frozen=True)
class FloorLift:
    """A profile raised to a floor (`lift_to_floor`).

    Attributes:
        frequencies: The breakpoints in Hz, the profile's own among them.
        levels: The levels there, in the profile's unit.
        bands: A dict a stretch raised: `low` and `high` in Hz, `most_db`
            the most added, `mean_db` the dB its mean square rose by, and
            `share` the part of the raised profile's mean square in it.
        rms_before, rms_after: The rms over the profile's band.
        share: The part of the raised profile's mean square that is in
            the bands raised, where the level is the floor's.
        added_share: The part of it the floor added.
        beyond: (low, high) in Hz of each stretch of the floor past the
            profile's ends, where nothing is specified.
        unfloored: (low, high) of each stretch of the profile past the
            floor's ends, where the floor asks nothing.
        edges: (low, high) of each stretch the level climbs over to a floor
            that ends inside the profile above it (`FLOOR_EDGE_OCTAVES`).
    """

    frequencies: np.ndarray
    levels: np.ndarray
    bands: list[dict[str, float]]
    rms_before: float
    rms_after: float
    share: float
    added_share: float
    beyond: list[tuple[float, float]]
    unfloored: list[tuple[float, float]]
    edges: list[tuple[float, float]]


def lift_to_floor(frequencies: ArrayLike, levels: ArrayLike,
                  floor_frequencies: ArrayLike, floor_levels: ArrayLike
                  ) -> FloorLift:
    """A random profile raised to a floor where it is under it.

    The result is the larger of the two at every frequency of the
    profile's band. Every breakpoint of the profile is kept, and one is
    added at each crossing and at each breakpoint of the floor that
    stands over the profile. The band is not widened. Where the floor
    ends inside it above the profile, the level climbs to it over
    `FLOOR_EDGE_OCTAVES` outside the floor's end.

    Parameters
    ----------
    frequencies, levels : array_like
        The profile's breakpoints in Hz and their densities, straight
        between them on log-log axes.
    floor_frequencies, floor_levels : array_like
        The floor's, in the same unit.

    Returns
    -------
    FloorLift

    Raises
    ------
    ValueError
        For a table no profile could be written from, or a floor that
        shares no band with the profile.
    """
    # the tables' own checks: ascending, positive, at least two
    segment_slopes(frequencies, levels)
    segment_slopes(floor_frequencies, floor_levels)
    f, y = (np.asarray(each, dtype=float) for each in (frequencies, levels))
    ff, fy = (np.asarray(each, dtype=float)
              for each in (floor_frequencies, floor_levels))
    if min(f[-1], ff[-1]) <= max(f[0], ff[0]):
        raise ValueError(
            f'the floor, {hertz(ff[0], ff[-1])}, shares no band with the '
            f'profile, {hertz(f[0], f[-1])}')
    beyond = [(float(a), float(b)) for a, b in (
        (ff[0], f[0]), (f[-1], ff[-1])) if b > a]
    unfloored = [(float(a), float(b)) for a, b in (
        (f[0], ff[0]), (ff[-1], f[-1])) if b > a]
    # in logs both are straight, and so are their difference and crossings
    x, ly, fx, lfy = np.log(f), np.log(y), np.log(ff), np.log(fy)

    def own(at: np.ndarray) -> np.ndarray:
        return np.interp(at, x, ly)

    edge, edges = FLOOR_EDGE_OCTAVES * np.log(2.0), []
    for first in (True, False):
        end, stop = (fx[0], x[0]) if first else (fx[-1], x[-1])
        height = lfy[0] if first else lfy[-1]
        inside = end > stop if first else end < stop
        if inside and height > own(end) + _SAME:
            foot = max(end - edge, stop) if first else min(end + edge, stop)
            within = x[(x > min(foot, end)) & (x < max(foot, end))]
            low = min(own(foot), own(end), *own(within), height)
            edges.append((float(np.exp(min(foot, end))),
                          float(np.exp(max(foot, end)))))
            fx, lfy = ((np.r_[foot, fx], np.r_[low, lfy]) if first else
                       (np.r_[fx, foot], np.r_[lfy, low]))

    def floor(at: np.ndarray) -> np.ndarray:
        return np.interp(at, fx, lfy, left=-np.inf, right=-np.inf)

    knots = np.union1d(x, fx[(fx >= x[0]) & (fx <= x[-1])])
    over = floor(knots) - own(knots)
    cross = [knots[k] + (knots[k + 1] - knots[k]) * over[k] / (over[k] - over[k + 1])
             for k in range(len(knots) - 1)
             if np.isfinite(over[k]) and np.isfinite(over[k + 1])
             and over[k] * over[k + 1] < 0.0]
    whole = np.union1d(knots, cross)
    lifted = floor(whole) - own(whole) > _SAME
    middles = (whole[1:] + whole[:-1]) / 2.0
    raised = floor(middles) - own(middles) > _SAME
    # a floor's breakpoint under the profile bends nothing; one that ends a
    # raised stretch does
    kept = np.isin(whole, x) | np.r_[raised, False] | np.r_[False, raised]
    grid = whole[kept]
    # a table's own frequencies as they were written, not through a log
    written = dict(zip(np.log(ff), ff)) | dict(zip(x, f))
    lines_hz = np.array([written.get(each, np.exp(each)) for each in whole])
    top = np.maximum(own(grid), floor(grid))
    out_f, out_y = lines_hz[kept], np.exp(top)
    # the profile's own numbers where it is not raised
    same = np.isin(grid, x)
    still = same & ~lifted[kept]
    out_y[still] = y[np.searchsorted(x, grid[still])]
    before = segment_areas(f, y)
    after = segment_areas(out_f, out_y)
    bands = []
    for start, stop in _runs_of(raised):
        low, high = float(lines_hz[start]), float(lines_hz[stop])
        at = whole[start:stop + 1]
        base = log_log_area(lines_hz[start:stop + 1], np.exp(own(at)), low, high)
        now = log_log_area(lines_hz[start:stop + 1],
                           np.exp(np.maximum(own(at), floor(at))), low, high)
        bands.append({
            'low': low, 'high': high,
            'most_db': float(10.0 / np.log(10.0) * np.max(floor(at) - own(at))),
            'mean_db': float(10.0 * np.log10(now / base)),
            'share': float(now / after.sum())})
    return FloorLift(
        frequencies=out_f, levels=out_y, bands=bands,
        rms_before=float(np.sqrt(before.sum())),
        rms_after=float(np.sqrt(after.sum())),
        share=float(sum(each['share'] for each in bands)),
        added_share=float(max(1.0 - before.sum() / after.sum(), 0.0)),
        beyond=beyond, unfloored=unfloored, edges=edges)


def _runs_of(flags: np.ndarray) -> list[tuple[int, int]]:
    """(first, one past the last) of each run of True."""
    edges = np.flatnonzero(np.diff(np.r_[0, flags.astype(int), 0]))
    return [(int(a), int(b)) for a, b in zip(edges[::2], edges[1::2], strict=True)]


def _crossing(x: np.ndarray, db: np.ndarray, i: int, amount: float) -> float:
    """The frequency between points i - 1 and i where `db` is `amount`."""
    share = (amount - db[i - 1]) / (db[i] - db[i - 1])
    return float(10.0 ** (x[i - 1] + share * (x[i] - x[i - 1])))


# ---- named statistics -----------------------------------------------------


@dataclass(frozen=True)
class StatisticPreset:
    """A coverage and confidence pair people name.

    Attributes:
        key: Its name, such as 'P95/50'.
        label: What it is, in a few words.
        coverage, confidence: The pair, as shares.
        reference: What it rests on.
        convention: Whether it is a program convention rather than the
            level of a standard that was read.
    """

    key: str
    label: str
    coverage: float
    confidence: float
    reference: str
    convention: bool = False


#: the named statistics, by key
STATISTIC_PRESETS: dict[str, StatisticPreset] = {each.key: each for each in (
    StatisticPreset(
        'P95/50', 'Maximum expected environment', 0.95, 0.50,
        'NASA-STD-7001C (2026), 4.5.2 (the maximum expected flight level); SMC-S-016 (2014), '
        '3.27 (the maximum predicted environment, random vibration) and 3.51 (the statistic, '
        'not its fixed 4.9 dB)'),
    StatisticPreset(
        'P99/90', 'Qualification level', 0.99, 0.90,
        'SMC-S-016 (2014), B.1.1'),
    StatisticPreset(
        'P99/50', 'Program convention', 0.99, 0.50,
        'A program convention, not a requirement of any standard read',
        convention=True),
)}


def _preset(preset: str | StatisticPreset) -> StatisticPreset:
    if isinstance(preset, StatisticPreset):
        return preset
    if preset not in STATISTIC_PRESETS:
        raise ValueError(f'unknown statistic {preset!r}; one of '
                         + ', '.join(STATISTIC_PRESETS))
    return STATISTIC_PRESETS[preset]


def preset_factor(preset: str | StatisticPreset, count: int, *,
                  sigma_known: bool = False) -> float:
    """The tolerance factor k of a named statistic over `count` records:
    `field_limit.tolerance_factor` at the preset's pair. Five records at
    P95/50 give 1.779. One record is refused unless the standard
    deviation is taken as known."""
    named = _preset(preset)
    return tolerance_factor(count, named.coverage, named.confidence,
                            sigma_known=sigma_known)


def above_mean_db(preset: str | StatisticPreset, count: int, *,
                  sigma_db: float = ASSUMED_SIGMA_DB,
                  measured: bool = False) -> float:
    """How far above the log mean a named statistic stands, in dB: its
    factor times the standard deviation.

    Parameters
    ----------
    preset : str or StatisticPreset
        The statistic.
    count : int
        The records.
    sigma_db : float, default `ASSUMED_SIGMA_DB`
        The standard deviation, in dB: assumed, and so taken as known,
        unless `measured`. One record with 3 dB assumed puts P95/50 4.93
        dB above the mean, which is that record.
    measured : bool, default False
        The standard deviation was estimated from the records, so the
        factor carries the doubt in it.

    Returns
    -------
    float

    Raises
    ------
    ValueError
        For an unknown preset, a standard deviation that is not
        positive, or a measured one from fewer than two records.
    """
    sigma_db = float(sigma_db)
    if not (np.isfinite(sigma_db) and sigma_db > 0.0):
        raise ValueError('a standard deviation is a positive number of '
                         'decibels')
    return preset_factor(preset, count, sigma_known=not measured) * sigma_db


# ---- sources that are not alike ------------------------------------------


def sourced_limit(fieldset: FieldSet, statistic: str = 'tolerance', *,
                  sources: Sequence[str],
                  adder_db: Mapping[str, float] | None = None,
                  weight: Mapping[str, float] | None = None,
                  coverage: float = COVERAGE, confidence: float = CONFIDENCE,
                  k: float | None = None,
                  sigma_db: float | None = None) -> FieldLimit:
    """The statistical limit over records from sources that are not alike.

    The adder raises every record of its source, at every line: an
    uncertainty on a predicted spectrum. No value is supplied, since none
    was found in print for a finite element prediction. It enters the
    mean, or the largest record, and not the standard deviation, which is
    that of the records as they were given. An adder is doubt and not
    scatter, and one that brought a low source up to the others would
    otherwise shrink the deviation by more than it raised the mean. So
    adding to any source raises the limit or leaves it. That order is
    this project's own. The weights then enter the mean and the standard
    deviation of the levels in decibels,

        mean = sum(w y) / sum(w)
        s**2 = sum(w (y - mean)**2) / (sum(w) - sum(w**2) / sum(w))

    and the tolerance factor is read at the effective count
    sum(w)**2 / sum(w**2) rounded down, which never lowers the factor at
    a coverage and a confidence of 50 percent or more. Each weight applies to each
    record of its source, only their ratios matter, and equal weights are
    `field_limit.field_limit` exactly. The weighting is this project's
    own construction: no published rule for weighting sources of a
    maximum expected level was found.

    Parameters
    ----------
    fieldset : FieldSet
        The set (`field_limit.gather`).
    statistic, coverage, confidence, k, sigma_db
        As `field_limit.field_limit` takes them.
    sources : sequence of str
        The source of each record, in the set's order.
    adder_db : mapping of str to float, optional
        Decibels added to a source's records, zero or more; none for a
        source not named.
    weight : mapping of str to float, optional
        A source's weight, positive; one for a source not named.

    Returns
    -------
    FieldLimit
        The limit, its set holding the raised records and its
        `scatter_db` that of the records as given, with a note for each
        adder and for the weights. Its `source`, and that of any
        specification written from it, is 'SIM' when any record is
        simulated.

    Raises
    ------
    ValueError
        For sources that do not match the records, a name no record has,
        an adder under zero, a weight that is not positive, unequal
        weights for a limit that is the largest record, or an effective
        count under two where a standard deviation is estimated.
    """
    names = [str(each) for each in sources]
    if len(names) != fieldset.count:
        raise ValueError(f'{count_of(len(names), "source", verb="were")} given for '
                         f'{count_of(fieldset.count, "record")}; name one for each')
    adder = {str(name): float(value) for name, value in (adder_db or {}).items()}
    weights = {str(name): float(value) for name, value in (weight or {}).items()}
    for name in (*adder, *weights):
        if name not in names:
            raise ValueError(f'no record is from {name!r}')
    for name, value in adder.items():
        if not (np.isfinite(value) and value >= 0.0):
            raise ValueError(f'the uncertainty added to {name!r} is zero or '
                             'more decibels')
    for name, value in weights.items():
        if not (np.isfinite(value) and value > 0.0):
            raise ValueError(f'the weight of {name!r} is a positive number; '
                             'leave a source out by leaving out its records')
    raised = np.array([adder.get(name, 0.0) for name in names])
    notes = list(fieldset.notes)
    notes += [f'{value:g} dB of uncertainty added to the '
              f'{count_of(names.count(name), "record")} of {name}, and not counted in the '
              'scatter' for name, value in adder.items() if value]
    held = replace(fieldset, notes=notes,
                   levels=fieldset.levels
                   * 10.0 ** (raised / fieldset.db_scale)[:, None])
    plain = {'coverage': coverage, 'confidence': confidence, 'k': k,
             'sigma_db': sigma_db}
    w = np.array([weights.get(name, 1.0) for name in names])
    even = bool(np.all(w == w[0]))
    if even and (not raised.any()
                 or statistic in ('envelope', 'distribution_free')):
        return field_limit(held, statistic, **plain)
    if statistic in ('envelope', 'distribution_free'):
        raise ValueError(
            f'the {STATISTIC_WORDS[statistic]} limit is the largest record, '
            'which no weight changes; take the mean plus k sigma or a '
            'tolerance limit')
    effective = float(w.sum() ** 2 / np.sum(w ** 2))
    count = int(np.floor(effective + 1e-9))
    mean = w @ held.levels_db / w.sum()
    # every argument is checked, and the result laid out, by the one
    # function that does it; the values worked out here then replace its own
    out = field_limit(held, statistic, **plain)
    factor = out.factor
    scatter = None
    if fieldset.count > 1:
        given = fieldset.levels_db
        scatter = np.sqrt(w @ (given - w @ given / w.sum()) ** 2
                          / (w.sum() - np.sum(w ** 2) / w.sum()))
    if statistic == 'tolerance':
        if sigma_db is None and count < 2:
            raise ValueError(
                f'the weights leave an effective count of {effective:.2f} '
                'records, too few to estimate a standard deviation: add a '
                'record or a model source, state a scatter, or '
                'use equal weights')
        factor = tolerance_factor(count, coverage, confidence,
                                  sigma_known=sigma_db is not None)
    assert factor is not None
    spread = scatter if sigma_db is None else np.full_like(mean, sigma_db)
    if sigma_db is not None and scatter is not None:
        notes.append(f'the records scatter {float(np.median(scatter)):.2f} dB '
                     f'at the median line; {sigma_db:g} dB was stated')
    if not even:
        said = ', '.join(f'{name} {weights.get(name, 1.0):g}'
                         for name in dict.fromkeys(names))
        notes.append(f'the records are weighted by source ({said}): an '
                     f'effective count of {effective:.2f} for '
                     f'{count_of(fieldset.count, "record")}')
    return replace(
        out, levels=10.0 ** ((mean + factor * spread) / held.db_scale),
        factor=factor, mean_db=mean, scatter_db=scatter, notes=notes)
