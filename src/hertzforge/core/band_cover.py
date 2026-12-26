"""Straight lines over a limit of banded spectra, held to it band by band.

A band's level is the mean square density over the band: it says how much
is in the band and nothing of how that lies inside it. A profile holds as
much where, in every band, its own mean square over the band (its area on
the band over the band's width) is at least the band's level. That is the
reading here, `MEAN_SQUARE`. The other, `STEPS`, holds the profile at or
above the level across the whole band, corners included, and is a cover of
a curve as `core.field_limit` and `core.profile_shape` fit one. A profile
that covers the steps holds every band's mean square too, so this reading
never needs more breakpoints than that one.

**A band's mean square.** The profile is straight on log-log axes between
its breakpoints, so over any stretch without one it is a power of
frequency, whose integral is exact. The first and last bands count from
the limit's first line and to its last, where the profile begins and ends.

**The overshoot** is the same under both readings: the most the profile
stands over the limit at its lines and at the edges between its bands, an
edge being read at the higher of the two bands that meet there.

**The dip.** A mean square alone would let the profile drop away inside a
band that its sides fill. So at no line or edge is a fit more than
`DIP_DB` under the quieter of the bands there, a rule of this project's
own.

**The levels at a set of breakpoints.** In decibels a band's mean square
is a convex function of the breakpoint levels (the logarithm of a sum of
exponentials), so its tangent at any levels is nowhere over it. Levels at
which every tangent is at or above its band's level therefore hold the
limit in truth, and finding the best of them is a linear program. It is
solved, the tangents are taken again at what it gave, and so on until the
levels stand still. What is asked for is the least overshoot past the
allowance, and then the least excess of the bands' mean squares, in
decibels averaged over log frequency.

**The breakpoints.** They are at lines of the limit and at the edges of
its bands. Which sets are tried is this project's own rule: those the
splits of `field_limit.cover` give over the lines alone and over the
steps, those of the exact search over each, with the bands the first falls
short in raised until it does not, and each of these with one breakpoint
fewer or moved, while that helps. So the count found is the fewest these
rules find and is not proven the fewest. A profile of fewer breakpoints is
always allowed too, so the overshoot never rises with the count.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from functools import lru_cache
from typing import TYPE_CHECKING, Any, NamedTuple

import numpy as np

if TYPE_CHECKING:                                    # pragma: no cover
    from .field_limit import FieldLimit

#: how a limit of bands is held: each band's mean square, or its level from edge to edge
MEAN_SQUARE, STEPS = 'mean_square', 'steps'
#: every one, the first of them the default
BAND_RULES = (MEAN_SQUARE, STEPS)

#: what a profile held each way is, in words after "the profile"
BAND_RULE_SAID = {
    MEAN_SQUARE: 'is held to each band\'s mean square',
    STEPS: 'covers the steps of the bands from edge to edge'}

#: how far a fit may dip under the quieter of the bands at a frequency, in dB; this project's own
DIP_DB = 3.0
#: passes of the linear program at one set of breakpoints, and where the levels stand still, in dB
_PASSES, _STILL_DB = 12, 1e-5
#: rounds of raising the bands a search falls short in, and how near a bound is on it, in dB
_RAISES, _NEAR_DB = 12, 1e-6
#: a gain worth moving a breakpoint for, in dB, so rounding cannot trade two back and forth
_GAIN_DB = 1e-4
#: how much a decibel past the allowance weighs against one of average excess
_PAST = 1e3
#: the most lines and edges on which breakpoints are moved and searched for, as
#: `profile_shape.MOST_LINES`
MOST_POINTS = 400
#: and the most breakpoints times those lines and edges on which they are: the work grows with the
#: square of the one and with the other. This project's own, for an answer in seconds
_MOST_MOVED = 4000


def _growth(z: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The integral over 0 to 1 of e^(z t), and that of t e^(z t)."""
    small = np.abs(z) < 1e-3
    s = np.where(small, 1.0, z)
    grown = np.exp(s)
    return (np.where(small, 1.0 + z / 2.0 + z * z / 6.0, (grown - 1.0) / s),
            np.where(small, 0.5 + z / 3.0 + z * z / 8.0, (grown * (s - 1.0) + 1.0) / (s * s)))


def band_means(edges: np.ndarray, first: float, last: float, frequencies: np.ndarray,
               levels_db: np.ndarray) -> np.ndarray:
    """The mean square, in dB, that a profile straight on log-log axes between its breakpoints
    has over each band between `edges`, from `first` to `last`; NaN for a band it does not
    reach across."""
    f = np.asarray(frequencies, dtype=float)
    inner = np.clip(edges, first, last)
    at = np.unique(np.concatenate((inner, f[(f > first) & (f < last)])))
    line = np.interp(np.log10(at), np.log10(f), levels_db)
    mean = _means(at, line, np.clip(np.searchsorted(edges, 0.5 * (at[1:] + at[:-1])) - 1,
                                    0, len(edges) - 2), np.diff(inner))[0]
    reached = (inner[:-1] >= f[0] * (1.0 - 1e-9)) & (inner[1:] <= f[-1] * (1.0 + 1e-9))
    return np.where(reached, mean, np.nan)


def _means(f: np.ndarray, line_db: np.ndarray, band: np.ndarray, width: np.ndarray
           ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(each band's mean square in dB, and by stretch between two frequencies how much of it
    each end's level moves it), `band` being the band each stretch is in."""
    ten = np.log(10.0) / 10.0
    # against the highest level, so no density is too small to hold
    top = float(np.max(line_db))
    natural = ten * (line_db - top)
    ratio = np.log(f[1:] / f[:-1])
    whole, late = _growth(np.diff(natural) + ratio)
    scale = f[:-1] * ratio * np.exp(natural[:-1])
    area = np.bincount(band, scale * whole, len(width))
    with np.errstate(divide='ignore', invalid='ignore'):
        mean = top + 10.0 * np.log10(area / width)
        return mean, scale * (whole - late) / area[band], scale * late / area[band]


class Bands:
    """The bands of a limit, and the mean square a profile has over each.

    Attributes:
        frequencies: Where a breakpoint may be, in Hz: the lines, and the
            edges between bands (`FieldLimit.covered`).
        steps_db: The limit there, in dB.
        lines: Which of those the lines are.
        levels_db: Each band's level, in dB.
        least_db: The lowest a fit may stand at each frequency, in dB.
        octaves: Each band's width as a share of the whole on a log axis.
    """

    def __init__(self, frequencies: np.ndarray, steps_db: np.ndarray, lines: np.ndarray,
                 edges: np.ndarray, levels_db: np.ndarray) -> None:
        self.frequencies, self.steps_db = frequencies, steps_db
        f = frequencies
        self.x: np.ndarray = np.log10(f)
        self.lines, self.levels_db = np.searchsorted(f, lines), levels_db
        self.band: np.ndarray = np.clip(np.searchsorted(edges, 0.5 * (f[1:] + f[:-1])) - 1,
                                        0, len(levels_db) - 1)
        beside = np.full((2, len(f)), np.inf)
        beside[0, :-1] = beside[1, 1:] = levels_db[self.band]
        self.least_db: np.ndarray = np.min(beside, axis=0) - DIP_DB
        self.width: np.ndarray = np.bincount(self.band, np.diff(f), len(levels_db))
        spans = np.bincount(self.band, np.diff(self.x), len(levels_db))
        self.octaves: np.ndarray = spans / spans.sum()

    def tangent(self, line_db: np.ndarray, span: np.ndarray, weight: np.ndarray, count: int
                ) -> tuple[np.ndarray, np.ndarray]:
        """(each band's mean square in dB, how each breakpoint's level moves it: a row a band),
        with each frequency `weight` of the way along the segment `span` it is in."""
        mean, left, right = _means(self.frequencies, line_db, self.band, self.width)
        slope = np.zeros((len(self.levels_db), count))
        for part, at in ((left, slice(None, -1)), (right, slice(1, None))):
            np.add.at(slope, (self.band, span[at]), part * (1.0 - weight[at]))
            np.add.at(slope, (self.band, span[at] + 1), part * weight[at])
        return mean, slope

    def excess(self, line_db: np.ndarray) -> np.ndarray:
        """How far the profile's mean square is over each band's level, in dB: under zero where
        the band is not held."""
        return _means(self.frequencies, line_db, self.band, self.width)[0] - self.levels_db

    def lines_at(self, points: Sequence[int], levels: np.ndarray) -> np.ndarray:
        """A profile with these breakpoints, at every one of `frequencies`."""
        return np.interp(self.x, self.x[np.asarray(points)], levels)

    def slid(self, points: Sequence[int], shape: np.ndarray) -> np.ndarray | None:
        """The lowest levels of a profile of a fixed shape that hold every band, or None where
        it dips too far in one."""
        line = self.lines_at(points, shape)
        by = -float(np.min(self.excess(line)))
        return None if np.any(line + by < self.least_db - _NEAR_DB) else shape + by


def solve(bands: Bands, points: Sequence[int], allowance: float,
          flats: Sequence[bool] = (), start: np.ndarray | None = None,
          passes: int = _PASSES) -> tuple[float, float, np.ndarray]:
    """The levels at these breakpoints that hold every band, least past the allowance and then
    least over the bands on average, with the segments named flat held flat: (how far past the
    allowance, the average, the levels)."""
    from scipy.optimize import linprog

    x, at = bands.x, np.asarray(points)
    count = len(at)
    span = np.clip(np.searchsorted(x[at], x, side='right') - 1, 0, count - 2)
    weight = (x - x[at][span]) / (x[at][span + 1] - x[at][span])
    basis = np.zeros((len(x), count))
    row = np.arange(len(x))
    basis[row, span], basis[row, span + 1] = 1.0 - weight, weight
    held = np.zeros((sum(map(bool, flats)), count + 1))
    for i, k in enumerate(k for k, flat in enumerate(flats) if flat):
        held[i, k], held[i, k + 1] = -1.0, 1.0
    levels = bands.steps_db[at] if start is None else start
    best: tuple[float, float, np.ndarray] | None = None
    y, one = bands.levels_db, np.ones((len(x), 1))
    fixed = np.vstack((np.hstack((basis, -one)), np.hstack((-basis, 0.0 * one))))
    bounds = np.concatenate((bands.steps_db + allowance, -bands.least_db))
    for _pass in range(passes):
        mean, slope = bands.tangent(basis @ levels, span, weight, count)
        solved = linprog(
            np.append(bands.octaves @ slope, _PAST),
            A_ub=np.vstack((np.hstack((-slope, np.zeros((len(y), 1)))), fixed)),
            b_ub=np.concatenate((mean - slope @ levels - y, bounds)),
            A_eq=held if len(held) else None, b_eq=np.zeros(len(held)) if len(held) else None,
            bounds=[(None, None)] * count + [(0.0, None)], method='highs')
        if not solved.success:                       # pragma: no cover
            raise ValueError(f'the envelope could not be fitted: {solved.message}')
        new = np.asarray(solved.x[:count])
        # the program meets a bound to its own tolerance
        new = new + max(float(-np.min(bands.excess(basis @ new))), 0.0)
        line = basis @ new
        found = (max(float(np.max(line - bands.steps_db)) - allowance, 0.0),
                 float(bands.octaves @ bands.excess(line)), new)
        moved, levels = float(np.max(np.abs(new - levels))), new
        if best is None or _better(found, best, 0.0):
            best = found
        if moved < _STILL_DB:
            break
    assert best is not None
    return best


def _better(one: Any, other: Any, by: float = _GAIN_DB) -> bool:
    """Whether a solution is less past the allowance, or as much and less on average."""
    past, average = one[-3] - other[-3], one[-2] - other[-2]
    return bool(past < 0.0 if abs(past) > max(by, 1e-7) else average < -by)


class Fit(NamedTuple):
    """Breakpoints as places in `Bands.frequencies`, how far the profile stands past the
    allowance it was solved for, its average excess, and its levels, in dB."""

    points: list[int]
    past: float
    average: float
    levels: np.ndarray


def _quiet() -> None:
    """Tell nobody."""


class Fits:
    """The profiles over one limit, by the most breakpoints they may have: each fitted once,
    whatever allowance is asked of them."""

    def __init__(self, bands: Bands) -> None:
        self.bands: Bands = bands
        self.few: bool = len(bands.x) <= MOST_POINTS
        self._lock = threading.RLock()
        self._rows: list[Fit] = []
        self._within: dict[tuple[float, int], Fit | None] = {}
        self._searched: dict[float, Fit | None] = {}
        self._alive: Callable[[], None] = _quiet

    @contextmanager
    def _told(self, alive: Callable[[], None] | None) -> Iterator[None]:
        """`alive` called before each profile is solved, on the one thread that solves: a count
        can take seconds. What it raises stops the work, and the counts fitted by then stay."""
        with self._lock:
            before = self._alive
            self._alive = alive or before
            try:
                yield
            finally:
                self._alive = before

    def at(self, count: int, alive: Callable[[], None] | None = None) -> Fit:
        """The profile of at most `count` breakpoints that stands least over the limit."""
        with self._told(alive):
            while len(self._rows) < min(count, len(self.bands.x)) - 1:
                self._rows.append(self._next(len(self._rows) + 2))
            return self._rows[min(count, len(self.bands.x)) - 2]

    def _solved(self, points: Sequence[int], allowance: float = 0.0,
                near: Fit | None = None) -> Fit:
        self._alive()
        bands = self.bands
        start = None if near is None else np.interp(
            bands.x[list(points)], bands.x[near.points], near.levels)
        return Fit(list(points), *solve(bands, points, allowance, start=start))

    def _next(self, count: int) -> Fit:
        from .field_limit import _splits_of

        bands, step = self.bands, count - 2
        by_line = bands.x[bands.lines]
        sets = [bands.lines[_splits_of(by_line.tobytes(), bands.levels_db.tobytes()).at(
                    min(step, len(by_line) - 2))[0]].tolist(),
                _splits_of(bands.x.tobytes(), bands.steps_db.tobytes()).at(step)[0]]
        last = self._rows[-1] if self._rows else None
        tried = [self._solved(points) for points in sets]
        if last is not None:
            # one more beside where the last one stands highest
            worst = int(np.argmax(bands.lines_at(last.points, last.levels) - bands.steps_db))
            tried += [self._solved(sorted({*last.points, j}), near=last)
                      for j in range(max(worst - 3, 1), min(worst + 4, len(bands.x) - 1))
                      if j not in last.points]
        best = tried[0]
        for each in tried[1:]:
            best = each if _better(each, best) else best
        best = self._moved(best, 0.0)
        return last if last is not None and not _better(best, last) else best

    def moves(self, count: int) -> bool:
        """Whether so many breakpoints are few enough to try others in the place of each."""
        return self.few and count * len(self.bands.x) <= _MOST_MOVED

    def _moved(self, fit: Fit, allowance: float) -> Fit:
        """The breakpoints moved one at a time while that is better."""
        bands, again = self.bands, self.moves(len(fit.points))
        # against the least past the allowance so far: against the last one, a little further past
        # it for a little less on average could go on without end
        least = fit.past
        while again:
            again = False
            for k in range(1, len(fit.points) - 1):
                for by in (-4, -2, -1, 1, 2, 4):
                    points, to = fit.points, fit.points[k] + by
                    if not points[k - 1] < to < points[k + 1]:
                        continue
                    trial = [*points[:k], to, *points[k + 1:]]
                    start = np.interp(bands.x[trial], bands.x[points], fit.levels)
                    self._alive()
                    # one pass says whether it is worth the others
                    first = solve(bands, trial, allowance, start=start, passes=1)
                    if first[0] > least + _GAIN_DB:
                        continue
                    got = Fit(trial, *solve(bands, trial, allowance, start=first[2]))
                    if _better(got, fit._replace(past=least)):
                        fit, again, least = got, True, min(least, got.past)
        return fit

    def within(self, allowance: float, most: int,
               tick: Callable[[], None] | None = None,
               alive: Callable[[], None] | None = None) -> Fit | None:
        """The profile of the fewest breakpoints found, up to `most`, that is within the
        allowance, and then the least over the bands on average; None where none is. `tick` is
        called as each count is fitted."""
        with self._told(alive):
            key = float(allowance), int(most)
            if key not in self._within:
                self._within[key] = self._found(*key, tick or _quiet)
            return self._within[key]

    def _found(self, allowance: float, most: int, tick: Callable[[], None]) -> Fit | None:
        best = self._search(allowance)
        ceiling = min(most, len(self.bands.x))
        if best is not None and len(best.points) > ceiling:
            best = None
        for count in range(2, (ceiling if best is None else len(best.points) - 1) + 1):
            row = self.at(count)
            tick()
            if row.past <= allowance + _NEAR_DB:
                best = row
                break
        if best is None:
            return None
        shorter = self.moves(len(best.points))
        while shorter and len(best.points) > 2:
            shorter = False
            for k in range(1, len(best.points) - 1):
                trial = self._solved(best.points[:k] + best.points[k + 1:], allowance, best)
                if trial.past <= _NEAR_DB:
                    best, shorter = trial, True
                    break
        return self._moved(self._solved(best.points, allowance, best), allowance)

    def _search(self, allowance: float) -> Fit | None:
        """The shortest the exact search gives, over the lines (`raised`) or over the steps."""
        from .profile_shape import _free_slopes

        if not self.few:
            return None
        if allowance not in self._searched:
            bands = self.bands

            def find(low: np.ndarray, high: np.ndarray) -> Any:
                self._alive()
                found = _free_slopes(bands.x, low, high, alternate=False)
                return None if isinstance(found, int) else found[:2]

            got = [each for each in raised(bands, allowance, find) if each is not None]
            self._searched[allowance] = (None if not got else self._solved(
                min((each[0] for each in got), key=len), allowance))
        return self._searched[allowance]


def raised(bands: Bands, allowance: float, find: Callable[[np.ndarray, np.ndarray], Any],
           over_steps: Any = None) -> list[Any]:
    """What `find` gives, a set of breakpoints first and their levels second, between the least
    and the most a profile may stand at each of `bands.frequencies`: over the lines, with the
    least raised at those of the bands it falls short in until it is short in none, and over the
    steps, where it is not given as `over_steps`. None for each that leads nowhere."""
    high = bands.steps_db + allowance

    def over_lines() -> Any:
        low = bands.least_db.copy()
        low[bands.lines] = bands.levels_db
        for _pass in range(_RAISES):
            found = find(low, high)
            if found is None:
                return None
            off = bands.excess(bands.lines_at(found[0], found[1]))
            if np.min(off) >= -_NEAR_DB:
                return found
            low[bands.lines] += np.where(off < 0.0, -off + _NEAR_DB, 0.0)
            if np.any(low > high):
                return None
        return None

    return [over_lines(), find(bands.steps_db, high) if over_steps is None
            else None if isinstance(over_steps, int) else over_steps]


@lru_cache(maxsize=4)
def _fits_of(*held: bytes) -> Fits:
    return Fits(Bands(*(np.frombuffer(each) for each in held)))


def fits_over(limit: FieldLimit) -> Fits:
    """The profiles over a limit of bands, kept for the last few limits: a profile is fitted, its
    trade tabled and its advice worked out over one."""
    edges = limit.fieldset.band_edges
    assert edges is not None
    return _fits_of(*(np.asarray(each, dtype=float).tobytes() for each in (
        *limit.covered(), limit.frequencies, edges, limit.levels_db)))
