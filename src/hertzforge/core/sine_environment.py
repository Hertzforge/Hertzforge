"""A swept sine specification from amplitudes against frequency: a limit over
several sources, a profile of constant displacement, velocity and acceleration
over it, notches, a margin and a sweep.

Every level here is an acceleration, m/s**2 peak, on frequencies in Hz, and
is read as straight lines on log axes between its points. Constant
displacement, velocity and acceleration are straight there (12, 6 and 0 dB
per octave), and so are the sides of a notch, so a profile is held exactly by
its corners.

`gather` reads tables, tracked levels and one-tone specifications onto common
lines, over the band they share. Every point of every source is a line, and
so is every crossing where another source becomes the largest, so between two
lines each source is the straight line it was given as and the largest of them
is one straight line. No source is raised, and none is read outside its own
band. `field_limit` then takes the limit, in decibels of amplitude.

`tightest` writes the profile of least level that is constant displacement D
at the low end, constant velocity V in the middle and constant acceleration A
at the top, and is nowhere under the limit a(f):

    D = max(a / (2 pi f)**2),  V = max(a / (2 pi f)),  A = max(a),
    profile = min((2 pi f)**2 D, 2 pi f V, A).

Each of the three is at or over the limit everywhere, so the least of them
is. No other D, V and A gives less: a smaller one of any is under the limit
where its maximum stands. V**2 <= D A always, so the velocity segment has a
width of zero or more. This construction is this project's own; the
crossovers are those of `sine_profile.crossover`.

A notch lowers the profile, by hand (a flat bottom and straight sides) or
to hold a response limit R through a frequency response H of that response
to the control:

    notched = min(profile, R / abs(H)).

Where H has no lines nothing is lowered and nothing is judged: a notch still
open at the last line of H ends there in a step, and the bands without lines
are kept with the notch. A linear structure then answers with R at most. H is a model's or a
measurement's at one level, so this is what the test is planned at, and not a
protection.

A pass of a sweep between f1 and f2 takes

    60 log2(f2 / f1) / rate  seconds at a rate in octaves per minute,
    (f2 - f1) / rate         seconds at a rate in Hz per second.

References
----------
1. Piersol, A. G., & Paez, T. L. (Eds.) (2010). *Harris' Shock and
   Vibration Handbook*, 6th ed. McGraw-Hill. Sinusoidal motion.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from .field_limit import FieldSet
from .ranges import as_shown, hertz
from .sine import SineLevel, SineSweepSpecification, SineTone
from .sine_profile import (
    ACCURACY,
    LAWS,
    POWERS,
    ProfileSegment,
    SineProfile,
    convert,
)
from .wording import Needs

#: the lines of the common grid, to the octave: a mode of a Q under 35 is
#: wider at half power than one of them. This project's own
PER_OCTAVE = 24
#: how far a standard deviation of the sources, on straight lines between two of
#: the common lines, may be from the one worked out there, dB. This project's own
BETWEEN_DB = 0.01
#: the width of the step a notch ends in where the frequency response has no
#: more lines, as a share of the frequency
STEP = 1e-4
#: how far typed segments may stand under the limit they are drawn over and
#: still be over it, dB: the rounding of a level written to three figures
ROUNDING_DB = 0.05
#: the slope of a notch's sides when none is typed, dB per octave: this
#: project's own, a slope a controller follows
SIDES_DB_PER_OCTAVE = 24.0
#: what the comment of a table says where neither it nor its headings said
#: whether its numbers are peaks, so that nothing takes them for one
UNSTATED = 'peak, RMS or peak to peak not stated'
#: what takes an amplitude to a peak
TO_PEAK = {'peak': 1.0, 'rms': float(np.sqrt(2.0)), 'peak to peak': 0.5}
#: a dimension that is a motion by another name
QUANTITIES = {'length': 'displacement'}


def between(frequencies: Any, f: Any, levels: Any) -> np.ndarray:
    """Levels at `frequencies`, on straight lines on log axes through the
    points (f, levels)."""
    return np.exp(np.interp(np.log(frequencies), np.log(f), np.log(levels)))


@dataclass
class SineCurve:
    """An amplitude against frequency as a source holds it: m/s**2 peak at
    increasing frequencies."""

    frequency: np.ndarray
    level: np.ndarray
    label: str
    dof: str = ''
    source: str | None = None
    #: (from, to), Hz, where lines inside the band hold no level: read as a
    #: straight line between the levels beside them
    holes: list[tuple[float, float]] = field(default_factory=list)


def _runs(flags: np.ndarray) -> list[tuple[int, int]]:
    """(first, past) of each run of True."""
    edges = np.flatnonzero(np.diff(np.r_[False, flags, False].astype(int)))
    return [(int(a), int(b)) for a, b in zip(edges[::2], edges[1::2], strict=True)]


def curves_of(data: Any, name: str, factor: float = 1.0) -> list[SineCurve]:
    """The curves a table or a tracked level (`SineLevel`), or a one-tone
    specification, holds. `factor` takes the numbers of a table that did not
    say what they are to a peak.

    Raises
    ------
    TypeError
        For another object.
    ValueError
        For several tones, a quantity that is no motion, and
        a level that is not positive.
    """
    if isinstance(data, SineSweepSpecification):
        if len(data.tones) != 1:
            raise ValueError(f'{name} plays {len(data.tones)} tones at once, and a sweep is one')
        f = np.asarray(data.tones[0].frequency, dtype=float)
        rows, dims = np.asarray(data.tones[0].amplitude, dtype=float).T, None
        dim = data.ordinate_dim
    elif isinstance(data, SineLevel):
        f, rows = np.asarray(data.abscissa, dtype=float), np.abs(np.atleast_2d(data.ordinate))
        dims, dim = list(data.ordinate_dim), ''
    else:
        raise TypeError(f'{name} is not an amplitude against frequency')
    out = []
    for k, row in enumerate(rows):
        dof = str(data.response_dof[k])
        label = f'{name}, {dof}' if dof else name if len(rows) == 1 else f'{name}, record {k + 1}'
        what = str(dims[k] if dims is not None else dim)
        what = QUANTITIES.get(what, what)
        if what not in POWERS:
            raise ValueError(f'{label} is in {what or "no unit"}; a sweep is of acceleration, '
                             'velocity or displacement')
        held = np.isfinite(row) & (f > 0.0)
        if np.any(row[held] <= 0.0):
            at = float(f[held][np.flatnonzero(row[held] <= 0.0)[0]])
            raise ValueError(f'{label} is {0:g} at {hertz(at)}; a level is more than zero')
        if np.unique(f[held]).size < 2:
            raise ValueError(f'{label} has fewer than two frequencies')
        # an up and down sweep passes a frequency twice: the most of the two
        lines, where = np.unique(f[held], return_inverse=True)
        most = np.zeros(lines.size)
        np.maximum.at(most, where, convert(row[held] * factor, f[held], what, 'acceleration'))
        every = np.unique(f[f > 0.0])
        missing = _runs(~np.isin(every, lines))
        out.append(SineCurve(lines, most, label, dof, getattr(data, 'source', None), [
            (float(every[a - 1]), float(every[b])) for a, b in missing
            if a > 0 and b < every.size]))
    return out


def short_of(curves: Sequence[SineCurve], band: tuple[float, float] | None = None
             ) -> list[tuple[str, float, float, float, float]]:
    """(label, from, to, asked from, asked to), Hz, for each curve that does
    not cover the band asked for, or with none asked the band the curves cover
    between them. `from` and `to` are what it covers inside that band, equal
    where it covers none of it."""
    low, high = band or (min(float(c.frequency[0]) for c in curves),
                         max(float(c.frequency[-1]) for c in curves))
    out = []
    for c in curves:
        first, last = float(c.frequency[0]), float(c.frequency[-1])
        if as_shown(first, low) > low * (1 + 1e-9) or as_shown(last, high) < high * (1 - 1e-9):
            start = min(max(first, low), high)
            out.append((c.label, start, max(min(last, high), start), low, high))
    return out


def _between_lines(lines: np.ndarray, curves: Sequence[SineCurve],
                   adder: np.ndarray) -> np.ndarray:
    """More lines where a statistic of the curves bends between two: each point
    where another curve becomes the largest, and the middle of a stretch whose
    standard deviation is not straight."""
    def rows(at: np.ndarray) -> np.ndarray:
        return np.array([20.0 * np.log10(between(at, c.frequency, c.level)) for c in curves]
                        ) + adder[:, None]

    # each pass finds one more of the curves between two lines, or halves a stretch
    for _pass in range(len(curves) + 40):
        x, y = np.log(lines), rows(lines)
        left, right = np.argmax(y[:, :-1], axis=0), np.argmax(y[:, 1:], axis=0)
        k = np.arange(x.size - 1)
        # how far the one largest at a line stands over the one largest at the other, at each
        start = y[left, k] - y[right, k]
        end = y[right, k + 1] - y[left, k + 1]
        change = (left != right) & (start > 1e-9) & (end > 1e-9)
        cross = np.exp(x[:-1][change] + np.diff(x)[change] * start[change]
                       / (start + end)[change])
        middle = np.sqrt(lines[:-1] * lines[1:])
        spread = y.std(axis=0, ddof=1)
        bent = ((spread[:-1] + spread[1:]) / 2.0 - rows(middle).std(axis=0, ddof=1) > BETWEEN_DB)
        bent &= np.diff(x) > 1e-9
        more = np.setdiff1d(np.r_[cross, middle[bent]], lines)
        if not more.size:
            break
        lines = np.unique(np.r_[lines, more])
    return lines


def gather(curves: Sequence[SineCurve], band: tuple[float, float] | None = None,
           adder_db: Sequence[float] | None = None) -> FieldSet:
    """The curves on common lines, over what every one covers of the band asked
    for, or of the band they cover between them. `short_of` names the curves
    that do not cover it all.

    The lines are `PER_OCTAVE` to the octave, every point of every curve and
    those a statistic bends at, so a limit drawn between them is the statistic
    of the curves there: exactly for the largest, and for a number of standard
    deviations within twice `BETWEEN_DB` for each. `adder_db` is what a curve
    will be raised by before the statistic, which moves where it passes
    another; the levels returned are not raised.

    Raises
    ------
    ValueError
        For no curve, no band in common, and a band no curve reaches.
    """
    if not curves:
        raise ValueError('nothing was given to take a limit over')
    low = max(float(c.frequency[0]) for c in curves)
    high = min(float(c.frequency[-1]) for c in curves)
    ranges = ', '.join(f'{c.label} is {hertz(c.frequency[0], c.frequency[-1])}'
                       for c in curves)
    if not low < high:
        raise ValueError(f'the sources have no band in common: {ranges}')
    notes = []
    if band is not None:
        first, last = low, high
        low, high = max(low, band[0]), min(high, band[1])
        if not low < high:
            raise ValueError(f'{hertz(*band)} was asked, and no source, or not every one, '
                             f'covers any of it: together they cover {hertz(first, last)}')
    if short_of(curves, band):
        notes.append(f'read from {hertz(low, high)}, the band every source covers')
    count = max(2, int(np.ceil(np.log2(high / low) * PER_OCTAVE)) + 1)
    own = np.unique(np.concatenate([[low, high], *[
        c.frequency[(c.frequency > low) & (c.frequency < high)] for c in curves]]))
    # a line of the grid beside a curve's own point is that point
    grid = np.geomspace(low, high, count)[1:-1]
    beside = np.clip(np.searchsorted(own, grid), 1, own.size - 1)
    near = np.minimum(np.abs(own[beside] - grid), np.abs(own[beside - 1] - grid)) < 1e-6 * grid
    lines = np.union1d(own, grid[~near])
    if len(curves) > 1:
        lines = _between_lines(lines, curves, np.zeros(len(curves)) if adder_db is None
                               else np.asarray(adder_db, dtype=float))
    levels = [between(lines, c.frequency, c.level) for c in curves]
    source = 'SIM' if any(c.source == 'SIM' for c in curves) else (
        curves[0].source if len({c.source for c in curves}) == 1 else None)
    return FieldSet(frequencies=lines, levels=np.vstack(levels), labels=[c.label for c in curves],
                    dofs=[c.dof for c in curves], kind='sine', dim='acceleration', notes=notes,
                    source=source)


@dataclass
class Profile:
    """A sine profile: its corners, joined by straight lines on log axes, and
    what each stretch holds constant.

    Attributes:
        frequency: The corners, in Hz, increasing.
        level: m/s**2 peak at each.
        segments: In words of the segments it was shaped with, each `low_hz`,
            `high_hz`, `quantity` and `level` in SI; empty for a table.
        notches: Each made, as `notch_by_hand` and `notch_to_response` say it.
    """

    frequency: np.ndarray
    level: np.ndarray
    segments: list[dict[str, Any]] = field(default_factory=list)
    notches: list[dict[str, Any]] = field(default_factory=list)

    @property
    def band(self) -> tuple[float, float]:
        """(low, high), Hz."""
        return float(self.frequency[0]), float(self.frequency[-1])

    def at(self, frequencies: Any) -> np.ndarray:
        """The level at frequencies inside the band."""
        return between(frequencies, self.frequency, self.level)

    def with_margin(self, decibels: float) -> Profile:
        """Every level raised by decibels of amplitude."""
        factor = 10.0 ** (decibels / 20.0)
        return replace(self, level=self.level * factor, segments=[
            {**each, 'level': each['level'] * factor} for each in self.segments])

    def crossovers(self) -> list[float]:
        """Where one segment meets the next, in Hz."""
        return [each['high_hz'] for each in self.segments[:-1]]

    def peaks(self) -> dict[str, float]:
        """The largest displacement, velocity and acceleration asked, SI
        peak: each is largest at a corner, since between two the three are
        straight lines on log axes."""
        return {quantity: float(np.max(convert(self.level, self.frequency, 'acceleration',
                                               quantity))) for quantity in POWERS}


def _profile(shape: SineProfile) -> Profile:
    bounds = [float(f) for f in shape.bounds]
    return Profile(np.array(bounds), np.asarray(shape.level(np.array(bounds)), dtype=float), [
        {'low_hz': bounds[k], 'high_hz': bounds[k + 1], 'quantity': each.quantity,
         'level': float(each.level)} for k, each in enumerate(shape.segments)])


def tightest(frequencies: Any, levels: Any, quantities: Sequence[str] = tuple(POWERS)) -> Profile:
    """The lowest profile of these constant quantities nowhere under a limit
    (the module's docstring)."""
    f, a = np.asarray(frequencies, dtype=float), np.asarray(levels, dtype=float)
    order = [each for each in sorted(POWERS, key=lambda q: -POWERS[q]) if each in quantities]
    if not order:
        raise ValueError('a profile holds displacement, velocity or acceleration constant')
    held = [(each, float(np.max(convert(a, f, 'acceleration', each)))) for each in order]
    if len(held) == 3:
        # a velocity segment narrower than a line of the grid says nothing the other two do not
        (_d, d), (_v, v), (_a, top) = held
        if d * top / v ** 2 < 2.0 ** (1.0 / PER_OCTAVE):
            del held[1]
    low, high = float(f[0]), float(f[-1])
    bounds, kept = [low], [held[0]]
    for quantity, level in held[1:]:
        powers = POWERS[kept[-1][0]] - POWERS[quantity]
        cross = (level / kept[-1][1]) ** (1.0 / powers) / (2.0 * np.pi)
        cross = min(max(cross, low), high)
        if cross <= bounds[-1] * (1 + 1e-9):
            kept[-1] = (quantity, level)
        elif cross < high * (1 - 1e-9):
            bounds.append(float(cross))
            kept.append((quantity, level))
    bounds.append(high)
    corners = np.array(bounds)
    # the least of them at each corner, which the segment on either side gives alike
    least = np.min([convert(level, corners, quantity, 'acceleration')
                    for quantity, level in kept], axis=0)
    return Profile(corners, least, [
        {'low_hz': bounds[k], 'high_hz': bounds[k + 1], 'quantity': quantity, 'level': level}
        for k, (quantity, level) in enumerate(kept)])


def drawn(segments: Sequence[ProfileSegment], frequencies: Any, levels: Any) -> Profile:
    """The profile of typed segments over a limit, refused where it is under
    it.

    Raises
    ------
    ValueError
        As `SineProfile` does, for segments that step, for a band other than
        the limit's, and for a profile under the limit, with where and by how
        much.
    """
    shape = SineProfile(segments)
    if not shape.continuous:
        raise ValueError(next((each.describe() for each in shape.crossings if not each.checks),
                              'the segments step, and a sweep cannot jump'))
    made = _profile(shape)
    f, a = np.asarray(frequencies, dtype=float), np.asarray(levels, dtype=float)
    low, high = made.band
    if as_shown(low, f[0]) < f[0] * (1 - 1e-6) or as_shown(high, f[-1]) > f[-1] * (1 + 1e-6):
        raise ValueError(f'the segments run from {hertz(low, high)}, and the limit under '
                         f'them from {hertz(f[0], f[-1])}')
    probe = np.unique(np.r_[f[(f >= low) & (f <= high)], made.frequency])
    under = 20.0 * np.log10(between(probe, f, a) / made.at(np.clip(probe, low, high)))
    worst = int(np.argmax(under))
    if under[worst] > ROUNDING_DB:
        raise ValueError(f'the segments are {under[worst]:.2f} dB under the limit at '
                         f'{hertz(probe[worst])}; raise the level there, or notch it after with '
                         'the reason')
    return made


def _least(profile: Profile, f: np.ndarray, ceiling: np.ndarray,
           runs: Sequence[tuple[int, int]] | None = None) -> Profile:
    """The profile held under a ceiling given at points, with a corner wherever
    the two cross. Each of `runs`, (first, past) of the points, is a stretch the
    ceiling is drawn over, all of them as one when left out. Outside them it is
    open, and one still lower than the profile where a run ends steps there."""
    low, high = np.log(profile.band)
    own, points = np.log(profile.frequency), np.log(f)
    top, under = np.log(profile.level), np.log(ceiling)
    corners = [(own, top)]
    runs = [(0, len(f))] if runs is None else runs
    for n, (first, past) in enumerate(runs):
        a, b = max(points[first], low), min(points[past - 1], high)
        if a > b:
            continue
        # a step takes no more than a third of the way to the next run
        before = points[first] - points[runs[n - 1][1] - 1] if n else np.inf
        beyond = points[runs[n + 1][0]] - points[past - 1] if n + 1 < len(runs) else np.inf
        x = np.unique(np.r_[a, b, points[first:past], own])
        x = x[(x >= a) & (x <= b)]
        d = np.interp(x, own, top) - np.interp(x, points[first:past], under[first:past])
        k = np.flatnonzero(d[:-1] * d[1:] < 0.0)
        cross = x[k] - d[k] * (x[k + 1] - x[k]) / (d[k + 1] - d[k])
        # a line of the ceiling that is over the profile is no corner of it
        keep = d >= 0.0
        at = np.r_[x[keep], cross]
        lower = np.r_[np.interp(x[keep], own, top) - d[keep], np.interp(cross, own, top)]
        for end, side, open_ in ((0, -min(STEP, before / 3.0), a > low),
                                 (-1, min(STEP, beyond / 3.0), b < high)):
            if d[end] > 0.0 and open_:
                step = min(max(x[end] + side, low), high)
                at, lower = np.r_[at, step], np.r_[lower, np.interp(step, own, top)]
        corners.append((at, lower))
    x, where = np.unique(np.concatenate([each[0] for each in corners]), return_inverse=True)
    y = np.full(x.size, np.inf)
    np.minimum.at(y, where, np.concatenate([each[1] for each in corners]))
    # the profile's own corners as they were, and not the exponential of their logarithm
    out = np.exp(x)
    out[np.searchsorted(x, own)] = profile.frequency
    return replace(profile, frequency=out, level=np.exp(y))


def _made(before: Profile, after: Profile, what: dict[str, Any]) -> Profile:
    """`after` with each stretch it lowers said: its ends, and how deep."""
    down = 20.0 * np.log10(before.at(np.clip(after.frequency, *before.band)) / after.level)
    lowered = np.flatnonzero(down > 1e-6)
    if not lowered.size:
        raise ValueError('the profile is already at or under it everywhere, so nothing is '
                         'notched')
    said = []
    for run in np.split(lowered, np.flatnonzero(np.diff(lowered) > 1) + 1):
        k = int(run[np.argmax(down[run])])
        # a stretch lowered at a corner is lowered up to the corners beside it
        said.append({**what, 'low_hz': float(after.frequency[max(run[0] - 1, 0)]),
                     'high_hz': float(after.frequency[min(run[-1] + 1, down.size - 1)]),
                     'deepest_db': float(down[k]), 'deepest_hz': float(after.frequency[k]),
                     'level': float(after.level[k])})
    return replace(after, notches=[*before.notches, *said])


def notch_by_hand(profile: Profile, center: float, width: float, depth_db: float,
                  sides: float = SIDES_DB_PER_OCTAVE) -> Profile:
    """The profile with a notch: `depth_db` under it over `width` Hz about
    `center`, with sides of `sides` dB per octave.

    Raises
    ------
    ValueError
        For a depth, a width or a slope that is not positive, and a floor
        that reaches past the band.
    """
    for word, value, param in (('depth', depth_db, 'depth_db'), ('width', width, 'width_hz'),
                               ('slope of the sides', sides, 'sides_db_per_octave'),
                               ('center', center, 'center_hz')):
        if not (np.isfinite(value) and value > 0.0):
            raise Needs(f'the {word} of a notch is more than zero', param)
    low, high = center - width / 2.0, center + width / 2.0
    band = profile.band
    if low < band[0] or high > band[1]:
        raise ValueError(f'the notch, {hertz(low, high)}, reaches past the profile, '
                         f'{hertz(band[0], band[1])}')
    reach = 2.0 ** (depth_db / sides)
    # down from the profile, dB, at the corners of the notch and of the profile inside it
    f = np.array([low / reach, low, high, high * reach])
    down = np.array([0.0, depth_db, depth_db, 0.0])
    x = np.unique(np.r_[profile.frequency, f])
    x = x[(x >= band[0]) & (x <= band[1])]
    drop = np.interp(np.log(x), np.log(f), down)
    after = replace(profile, frequency=x, level=profile.at(x) * 10.0 ** (-drop / 20.0))
    return _made(profile, after, {'kind': 'hand', 'center_hz': float(center),
                                  'width_hz': float(width), 'depth_db': float(depth_db),
                                  'sides_db_per_octave': float(sides)})


def notch_to_response(profile: Profile, frequencies: Any, gain: Any, limit: float) -> Profile:
    """The profile lowered wherever the response it gives through `gain`,
    abs(H) in m/s**2 of response to m/s**2 of control, is over `limit` in
    m/s**2 peak. Outside the lines of `gain`, and across lines of it that are
    not numbers, nothing is lowered; each notch holds those bands of the
    profile as `unjudged_hz`, and as `steps_hz` where it ends in a step
    because the lines do.

    Raises
    ------
    ValueError
        For a limit that is not positive, a response that does not reach into
        the band, and a limit the response is never over.
    """
    if not (np.isfinite(limit) and limit > 0.0):
        raise ValueError('a response limit is more than zero')
    f, h = np.asarray(frequencies, dtype=float), np.abs(np.asarray(gain))
    f, h = f[f > 0.0], h[f > 0.0]
    runs = _runs(np.isfinite(h))
    low, high = profile.band
    within = [(max(float(f[a]), low), min(float(f[b - 1]), high)) for a, b in runs
              if f[a] < high and f[b - 1] > low]
    if np.isfinite(h).sum() < 2 or not within:
        raise ValueError('the frequency response has no lines inside the profile\'s band')
    # a line of no response limits nothing, and has no logarithm
    ceiling = np.full(f.size, np.inf)
    known = np.isfinite(h)
    ceiling[known] = limit / np.maximum(h[known], max(1e-12 * h[known].max(), 1e-300))
    after = _least(profile, f, ceiling, runs)
    ends = np.r_[low, np.ravel(within), high]
    unjudged = [[float(a), float(b)] for a, b in zip(ends[::2], ends[1::2], strict=True)
                if b > a * (1 + 1e-9)]
    steps = [edge for edge in np.ravel(within).tolist()
             if low < edge < high and after.at(edge) < profile.at(edge) * (1 - 1e-6)]
    return _made(profile, after, {
        'kind': 'response', 'limit': float(limit), 'covers_hz': [within[0][0], within[-1][1]],
        'unjudged_hz': unjudged, 'steps_hz': steps})


def sweep_seconds(band: Sequence[float], rate: float, law: str) -> float:
    """The time of one pass, in seconds."""
    low, high = band
    return float(60.0 * np.log2(high / low) / rate if law == 'log' else (high - low) / rate)


def _tone_points(profile: Profile, law: str, accuracy: float) -> tuple[np.ndarray, np.ndarray]:
    """The profile's points close enough that a tone, whose amplitude is
    linear in sweep time between them, is within `accuracy` of it."""
    axis, back = (np.log, np.exp) if law == 'log' else (np.asarray, np.asarray)
    points = [profile.frequency[:1]]
    for low, high in zip(profile.frequency[:-1], profile.frequency[1:], strict=True):
        ends = profile.at(np.array([low, high]))
        slope = np.log(ends[1] / ends[0]) / np.log(high / low)
        pieces = 1
        while pieces < 1000 and not np.isclose(ends[0], ends[1], rtol=1e-9):
            f = np.geomspace(low, high, pieces + 1)
            a = profile.at(f)
            x = axis(f)
            rate = np.diff(a) / np.diff(x)
            # where the straight line stands farthest from the power of the frequency, by share:
            # the root of the derivative of one over the other. A slope of one is straight in
            # frequency
            most = (1.0 / slope - (a[:-1] / rate - x[:-1]) if law == 'log' else
                    (a[:-1] / rate - x[:-1]) * slope / (1.0 - slope) if abs(slope - 1.0) > 1e-9
                    else x[:-1])
            most = np.clip(most, x[:-1], x[1:])
            if np.all(np.abs((a[:-1] + rate * (most - x[:-1])) / profile.at(back(most)) - 1.0)
                      <= accuracy):
                break
            pieces += 1
        points.append(np.geomspace(low, high, pieces + 1)[1:])
    f = np.concatenate(points)
    f[[0, -1]] = profile.band
    return f, profile.at(f)


def sweep(profile: Profile, response_dof: Sequence[str], rate: float, *, law: str = 'log',
          descending: bool = False, alarm_db: float | None = None, abort_db: float | None = None,
          accuracy: float = ACCURACY, comment: str = '') -> SineSweepSpecification:
    """One pass of the profile as the specification a sine test is seeded
    from, with its tolerances as bands about the level."""
    if not (np.isfinite(rate) and rate > 0.0):
        raise ValueError('a sweep rate is more than zero')
    f, a = _tone_points(profile, law, accuracy)
    if descending:
        f, a = f[::-1], a[::-1]
    a = np.tile(a[:, None], (1, len(response_dof)))
    bands = {}
    for name, decibels in (('warning', alarm_db), ('abort', abort_db)):
        if decibels:
            bands[f'{name}_lower'] = a * 10.0 ** (-decibels / 20.0)
            bands[f'{name}_upper'] = a * 10.0 ** (decibels / 20.0)
    tone = SineTone('Sweep', 0.0, f, a, [LAWS[law]] * (len(f) - 1),
                    [-rate if descending else rate] * (len(f) - 1), **bands)
    return SineSweepSpecification([tone], [str(dof) for dof in response_dof],
                                  ordinate_dim='acceleration', ordinate_unit='m/s**2',
                                  comment=comment)
