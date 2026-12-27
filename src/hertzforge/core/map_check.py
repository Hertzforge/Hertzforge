"""What a map to a component gives, held against a measurement and against another map.

**A check against a lab test.** The map (`core.component_map`) is applied to the lab test's own
matrix at the reference gauges, and the result is compared with what the lab measured at the
component. The points compared are the check points: channels of the lab's matrix that are targets of
the map and are not read by it. Each band of the map is taken an octave at a time, so that a band
that holds at its lower end and not at its upper one says so.

**What a check shows.** Where the check points are points the map never saw, a small error is
evidence. A map with a test's shapes fitted to the same run, or whose leave-one-out check was made
with it, is held against its own data, and that says little. The caller says which it is; the
arithmetic is the same.

**The rigid body's reach.** How well the gauges themselves fit a rigid body says nothing of a point
that carries no gauge. Where mode shapes are at hand, `departure` gives how far the interface leaves
the rigid motion of the gauges, by those shapes.

Every limit here decides what is said, and none stops a map from being used.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from itertools import combinations
from typing import Any, NamedTuple

import numpy as np

from . import field_to_lab as ftl
from . import table_coordinates as tc
from .component_map import octaves, span_said
from .data import ordinary_coherence
from .drive_prediction import through
from .reference_matrix import RecordMatrix
from .specify_findings import first_few
from .wording import RIGID_MISFIT

#: how far a lab test's level may be from a field record's at the reference gauges before it is said
#: to be another condition, in dB; this project's own
FAR_LEVEL_DB = 6.0
#: the fewest lines a band is read over; a shorter one goes with the band below it
_FEWEST = 3


class Span(NamedTuple):
    """A band of lines read together, and the route that reached it."""

    low: float
    high: float
    route: str


def spans(frequency: np.ndarray, bands: Sequence[Mapping[str, Any]], band: np.ndarray) -> list[Span]:
    """The octaves of each band of a map over the lines it gave; `band` is each line's band
    (`ComponentMap.apply`)."""
    out: list[Span] = []
    for k, each in enumerate(bands):
        f = frequency[band == k]
        if f.size < 2:
            continue                # one line, where a lab test ends at this band, is no band of it
        # its own ends where the lines go past them, so that bands that meet are said to
        first = each['low'] if each['low'] > frequency[0] else float(f[0])
        top = each['high']
        last = float(f[-1]) if top is None or top > frequency[-1] else float(top)
        here: list[Span] = []
        for low, high in octaves(first, last):
            if here and lines_in(f, (low, high), high == last).sum() < _FEWEST:
                here[-1] = here[-1]._replace(high=high)
            else:
                here.append(Span(low, high, each['route']))
        out += here
    return out


def lines_in(frequency: np.ndarray, span: Sequence[Any], last: bool) -> np.ndarray:
    """Which lines are in a band; the line at its upper end is the next band's, or its own where it
    is the `last`."""
    return (frequency >= span[0]) & ((frequency <= span[1]) if last else (frequency < span[1]))


def _number(value: Any) -> float | None:
    """A number as a record holds it, None for one that is not finite."""
    return float(value) if np.isfinite(value) else None


def _pairs_error(got: np.ndarray, want: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(coherence error, phase error in degrees) of each pair of points, (points, points), each an
    rms over the lines; the phase weighted by the coherence measured. Not a number where nothing can
    be compared, as the phase where one of the two has no cross term."""
    n = got.shape[1]
    coherence, phase = np.full((n, n), np.nan), np.full((n, n), np.nan)
    for i in range(n):
        for j in range(i + 1, n):
            one, two = (ordinary_coherence(np.real(s[:, i, i]), np.real(s[:, j, j]), s[:, i, j])
                        for s in (got, want))
            both = np.isfinite(one) & np.isfinite(two)
            if both.any():
                coherence[i, j] = coherence[j, i] = np.sqrt(np.mean((one - two)[both] ** 2))
            seen = both & (np.abs(got[:, i, j]) > 0.0) & (np.abs(want[:, i, j]) > 0.0)
            weight = np.where(seen, two, 0.0)
            if weight.sum() > 0.0:
                off = np.degrees(np.angle(got[:, i, j] * np.conj(want[:, i, j])))
                phase[i, j] = phase[j, i] = np.sqrt((weight * off ** 2).sum() / weight.sum())
    return coherence, phase


def _together(values: np.ndarray) -> float | None:
    """The rms of the numbers among them, None of none."""
    good = values[np.isfinite(values)]
    return float(np.sqrt(np.mean(good ** 2))) if good.size else None


def compare(frequency: np.ndarray, got: np.ndarray, want: np.ndarray, points: Sequence[str],
            over: Sequence[Span], allowed_db: float) -> list[dict[str, Any]]:
    """What a map gave at the check points against what was measured there.

    Parameters
    ----------
    frequency : ndarray
        The lines, in Hz.
    got, want : ndarray
        (lines, points, points), given and measured, in one set of units.
    points : sequence of str
        The check points.
    over : sequence of Span
        The bands to read it over (`spans`).
    allowed_db : float
        The rms level error a point may have in a band.

    Returns
    -------
    list of dict
        For each band the rms level error of each point (`rms_db`) with its mean, which has a sign
        (`mean_db`), the median and the worst of them over the points with the worst point's name,
        the coherence and phase errors, and `holds`: whether every point is within what is allowed,
        None where none could be judged.
    """
    out = []
    for k, span in enumerate(over):
        at = lines_in(frequency, span, k + 1 == len(over) or over[k + 1].low > span.high)
        a, b = got[at], want[at]
        report = ftl.error_report(frequency[at], a, b, gauges=points, tolerance_db=allowed_db)
        coherence, phase = _pairs_error(a, b)
        by_point = [{'point': name, 'rms_db': _number(report.rms_db[i]),
                     'mean_db': _number(report.mean_db[i]),
                     'coherence_error': _together(coherence[i]),
                     'phase_error_deg': _together(phase[i])} for i, name in enumerate(points)]
        judged = [each for each in by_point if each['rms_db'] is not None]
        worst = max(judged, key=lambda each: each['rms_db'], default=None)
        above = np.triu_indices(len(points), 1)
        out.append({
            'low': span.low, 'high': span.high, 'route': span.route, 'lines': int(at.sum()),
            'median_db': float(np.median([each['rms_db'] for each in judged])) if judged else None,
            'worst_db': worst and worst['rms_db'], 'worst_point': worst and worst['point'],
            'coherence_error': _together(coherence[above]),
            'phase_error_deg': _together(phase[above]),
            'holds': worst and worst['rms_db'] <= allowed_db, 'points': by_point})
    return out


def runs(bands: Sequence[Mapping[str, Any]]) -> list[tuple[float, float]]:
    """The bands' spans, those that meet joined."""
    out: list[tuple[float, float]] = []
    for each in bands:
        if out and math.isclose(out[-1][1], each['low']):
            out[-1] = (out[-1][0], each['high'])
        else:
            out.append((each['low'], each['high']))
    return out


def spans_said(bands: Sequence[Mapping[str, Any]]) -> str:
    """The bands in words, those that meet joined."""
    return first_few([span_said(*each) for each in runs(bands)], 'bands')


def worst_of(bands: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The band with the largest error at a point."""
    return max((each for each in bands if each['worst_db'] is not None),
               key=lambda each: each['worst_db'], default=None)


def verdict(bands: Sequence[Mapping[str, Any]], allowed_db: float) -> tuple[str, str]:
    """(`passed`, `failed`, `in part` or `not judged`, that in words)."""
    good = [each for each in bands if each['holds']]
    bad = [each for each in bands if each['holds'] is False]
    worst = worst_of(bads := bad or good)
    if worst is None:
        return 'not judged', ('Not checked at the component: the lab matrix has nothing measured at '
                              'a target of the map that the map does not read')
    size = f'{worst["worst_db"]:.3g} dB at {worst["worst_point"]}'
    where = '' if len(bads) == 1 else f' in {span_said(worst["low"], worst["high"])}'
    if not bad:
        return 'passed', (f'The map gives what the lab measured within {allowed_db:g} dB at every '
                          f'check point, {spans_said(good)}. The worst is {size}{where}')
    said = (f'The map misses what the lab measured in {spans_said(bad)}: {size}{where} at worst, '
            f'against {allowed_db:g} dB allowed')
    return ('in part', f'{said}. It holds in {spans_said(good)}') if good else ('failed', said)


# ---- the level of the lab test ------------------------------------------------------------------


def level_against(lab: tuple[np.ndarray, np.ndarray], field: tuple[np.ndarray, np.ndarray],
                  gauges: Sequence[str]) -> dict[str, Any] | None:
    """How far a lab test's level is over a field record's at the gauges both have, in dB, each
    summed over the band both cover on its own lines; None where they share none. `lab` and `field`
    are lines and autospectra, (lines, gauges)."""
    from .compliance import rms

    low, high = max(lab[0][0], field[0][0]), min(lab[0][-1], field[0][-1])
    levels = []
    for f, s in (lab, field):
        here = (f >= low) & (f <= high)
        if here.sum() < 2:
            return None
        levels.append(np.array([rms(f[here], s[here, k]) for k in range(len(gauges))]))
    both = (levels[0] > 0.0) & (levels[1] > 0.0)
    if not both.any():
        return None
    over = 2.0 * ftl._decibels(levels[0][both], levels[1][both])      # of rms values
    names = [name for name, kept in zip(gauges, both, strict=True) if kept]
    return {'low': float(low), 'high': float(high), 'gauges': len(names),
            'median_db': float(np.median(over)), 'lowest_db': float(over.min()),
            'lowest_at': names[int(over.argmin())], 'highest_db': float(over.max()),
            'highest_at': names[int(over.argmax())]}


# ---- the rigid body's reach ---------------------------------------------------------------------


def gauge_fit(frequency: np.ndarray, density: np.ndarray, gauges: tc.RigidGeometry,
              low: float, high: float) -> dict[str, Any]:
    """How well the gauges move as one rigid body over a band of the lab test: the `share` of their
    mean square no rigid body explains, the `worst_gauge` with its misfit, and in `words` what that
    does and does not show. No share where nothing is left over to check the fit with."""
    names = tuple(each.label for each in gauges.sensors)
    fit = tc.fit_rigid(gauges)
    here = lines_in(frequency, (low, high), True)
    none = {'share': None, 'worst_gauge': None, 'worst_misfit': None}
    if fit.rank == len(names):
        return {**none, 'words': f'The {len(names)} gauges only just give the motions they resolve, '
                                 'so nothing checks that they move as one rigid body'}
    if not here.any():
        return {**none, 'words': 'The lab matrix has no line there'}
    s = density[here]
    # shares alone are read of it, which the unit does not change
    quality = tc.fit_quality(RecordMatrix(frequency[here], s, names, 1.0, 1.0,
                                          unit=gauges.sensor_unit), fit)
    whole = float(np.real(np.einsum('kii->', s)))
    share = float(np.real(np.einsum('kii->', through(fit.projector[None], s)))) / whole \
        if whole > 0.0 else math.nan
    misfit = np.where(quality.checkable & np.isfinite(quality.relative), quality.relative, 0.0)
    worst = int(misfit.max(axis=0).argmax())
    size = float(misfit[:, worst].max())
    words = (f'{100.0 * max(share, 0.0):.3g} percent of the gauges\' mean square is not of a rigid '
             f'body, and the largest {RIGID_MISFIT.lower()} at a line is {100.0 * size:.3g} percent '
             f'at {names[worst]}') if whole > 0.0 else 'The gauges have no level there'
    return {'share': _number(max(share, 0.0)), 'worst_gauge': names[worst], 'worst_misfit': size,
            'words': words}


def departure(gauges: tc.RigidGeometry, points: tc.RigidGeometry, at_gauges: np.ndarray,
              at_points: np.ndarray, modes: np.ndarray, frequency: np.ndarray,
              density: np.ndarray, low: float, high: float) -> dict[str, Any]:
    """How far the interface points leave the rigid motion of the gauges over a band, by a
    structure's mode shapes.

    The gauges' matrix is fitted with the six rigid-body motions, from the places of the gauges, and
    the elastic modes nearest the band, as many as leave one gauge over. The fit read at the points
    is what the shapes say they do, and the rigid fit read there is what a rigid map says.

    Parameters
    ----------
    gauges, points : table_coordinates.RigidGeometry
        About one reference point.
    at_gauges, at_points : ndarray
        The shapes there, (DOFs, modes).
    modes : ndarray
        Each mode's frequency, 0 for a rigid-body one, which is not read.
    frequency, density : ndarray
        The lab's matrix at the gauges.
    low, high : float
        The band, in Hz.

    Returns
    -------
    dict
        `share` of the points' mean square that is not the gauges' rigid motion, `worst_point` with
        the `worst_db` a rigid map is off there, the `modes` counted, and `words`.
    """
    fit = tc.fit_rigid(gauges)
    here = lines_in(frequency, (low, high), True)
    room = min(len(gauges.sensors) - fit.rank - 1, int((modes > 0.0).sum()))
    none = {'share': None, 'worst_point': None, 'worst_db': None, 'modes': 0}
    if room < 1 or not here.any():
        return {**none, 'words': 'The shapes say nothing of it: ' + (
            'the lab matrix has no line there' if room > 0 else
            'the gauges leave no room for an elastic mode beside the rigid body')}
    picked = ftl.ModeRule(nearest=room, rigid=False).pick(modes, max(low, 1e-9), high)
    a, b = gauges.kinematic_matrix(), points.kinematic_matrix()
    near, far = np.hstack([a, at_gauges[:, picked]]), np.hstack([b, at_points[:, picked]])
    size = np.linalg.norm(near, axis=0)
    size[size == 0.0] = 1.0
    if np.linalg.matrix_rank(near / size) < fit.rank + room:
        return {**none, 'words': 'The shapes say nothing of it: the gauges do not tell the elastic '
                                 'modes from a rigid motion'}
    model, rigid = (far / size) @ np.linalg.pinv(near / size), b @ fit.transformation
    moved, left, held = (np.real(np.einsum('kii->i', through(each[None], density[here])))
                         for each in (model, model - rigid, rigid))
    if not (moved > 0.0).any():
        return {**none, 'words': 'The shapes give the interface no motion there'}
    names = [each.label for each in points.sensors]
    off = np.where((held > 0.0) & (moved > 0.0), ftl._decibels(held, moved), 0.0)
    worst = int(np.argmax(np.abs(off)))
    share = float(left.sum() / moved.sum())
    return {'share': share, 'worst_point': names[worst], 'worst_db': float(off[worst]),
            'modes': room, 'words':
            f'By the shapes, {100.0 * share:.3g} percent of the interface points\' mean square is '
            f'not the rigid motion of the gauges, and a rigid map is {off[worst]:+.3g} dB off at '
            f'{names[worst]}, the most of any'}


# ---- one route against another ------------------------------------------------------------------


class Tried(NamedTuple):
    """What one route gives of a source: its `name`, the things it `rests_on`, the targets it reaches, and
    the density there, not a number at a line it gives nothing on."""

    name: str
    rests_on: tuple[str, ...]
    targets: list[str]
    density: np.ndarray


def between(frequency: np.ndarray, tried: Sequence[Tried], over: Sequence[tuple[float, float]],
            allowed_db: float) -> list[dict[str, Any]]:
    """Each pair of routes against each other in each band: the rms difference in level at each
    target both reach, the median and the largest of them with its target, and `agree`, whether the
    largest is within what is allowed. `apart` says whether the two rest on different things, which
    is what makes their agreeing evidence. A pair that shares no target or line in a band is not
    given there."""
    out = []
    for k, span in enumerate(over):
        at = lines_in(frequency, span, k + 1 == len(over))
        for one, two in combinations(tried, 2):
            both = [each for each in one.targets if each in two.targets]
            if not both or not at.any():
                continue
            levels = [np.real(np.einsum('kii->ki', each.density))[at][
                :, [each.targets.index(name) for name in both]] for each in (one, two)]
            report = ftl.error_report(frequency[at], *levels, gauges=both, tolerance_db=allowed_db)
            judged = np.isfinite(report.rms_db)
            if not judged.any():
                continue
            rms, names = report.rms_db[judged], [x for x, y in zip(both, judged, strict=True) if y]
            worst = int(rms.argmax())
            out.append({'low': float(span[0]), 'high': float(span[1]), 'one': one.name,
                        'two': two.name, 'median_db': float(np.median(rms)),
                        'worst_db': float(rms[worst]), 'worst_target': names[worst],
                        'mean_db': float(report.mean_db[judged][worst]),
                        'agree': bool(rms[worst] <= allowed_db),
                        'apart': not set(one.rests_on) & set(two.rests_on)})
    return out
