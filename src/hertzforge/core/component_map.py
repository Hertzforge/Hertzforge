"""How a component's motions are reached from the gauges that were measured.

The gauges of a system are seldom on the interface of the component a test is written for. A
`ComponentMap` is the transformation from a region of reference gauges to the component's targets,
made once and applied to every record of every event. It is held in bands of frequency, since what
is true of a structure at 30 Hz is not at 800 Hz, and each band is reached by one route (`ROUTES`):

- **direct**: the target is one of the gauges. A selection, with nothing to check.
- **rigid**: the gauges' part and the structure between it and the interface move as one rigid body
  (`core.table_coordinates.fit_rigid`). It holds under the structure's first elastic mode.
- **stated**: a level, or a factor on one gauge's level, that a person chose, with the reason in
  that person's words. No motion of the interface was measured or computed there.

**Targets** are the interface's motions about the component's reference point, in the names of
`core.table_coordinates.MOTIONS`, or points on the component, named as a matrix names channels.
A map holds the targets every band of it reaches, so a matrix it gives is whole at every line; the
others are in `left_out`, each with why.

**Units.** A matrix is targets by inputs, in SI: the inputs are accelerations, a translation is in
m/s^2 and a rotation in rad/s^2.

**How far a route holds is said and never refused.** `Elastic` gives the share of the first elastic
mode the rigid route is suggested up to. The shares are from simulated studies of two families of
structures and are this project's own. A band past its suggested end is made and applied like any
other, and the map says how far past it is.
"""

from __future__ import annotations

import copy
import hashlib
import math
from collections.abc import Iterable, Mapping, Sequence
from itertools import pairwise
from typing import Any, NamedTuple

import numpy as np

from . import table_coordinates as tc
from .canonical import digest, plain, text
from .component import _known, _read
from .drive_prediction import through
from .ranges import hertz
from .specify_findings import first_few
from .wording import Needs, count_of

MAP_FORMAT = 'hertzforge-component-map/1'

#: the routes there are, as they are held and as they are said
ROUTES = {'direct': 'Direct', 'rigid': 'Rigid body', 'stated': 'Stated level or factor'}
#: what the targets of a map can be
TARGETS = {'interface': 'the interface\'s motions about the reference point',
           'points': 'points on the component'}
#: how a product says which route reached a band; a direct one is the gauge itself
REACHED_WORDS = {'rigid': 'a rigid-body map', 'stated': 'a stated level'}

#: the share of the first elastic mode the rigid route is suggested up to: where the mode was
#: measured or is a person's estimate, and where it is a model's that nobody has checked. In
#: simulation, four spread triaxial gauges gave the interface within 3 dB on average up to the
#: first share, on two families of structures; the second allows for a model's mode being off.
#: Both are what the form suggests, and neither stops a band past it.
HOLDS_KNOWN, HOLDS_MODEL = 0.50, 0.31
#: the farthest reach both simulated families of structures cover
REACH_STUDIED = 0.23

#: the units a stated level is held in: the quantity it is a density of, and what makes it SI
LEVEL_UNITS = {'g^2/Hz': ('acceleration', 9.80665 ** 2), '(m/s^2)^2/Hz': ('acceleration', 1.0),
               '(rad/s^2)^2/Hz': ('angular_acceleration', 1.0)}

#: how much of a target may be outside what the gauges resolve and count as rounding
_WITHIN = 1e-6
_MEMBERS = ('format', 'notes', 'made_from', 'kind', 'reference_point', 'inputs', 'targets',
            'left_out', 'elastic', 'bands', 'checks', 'chosen')
_BAND = ('low', 'high', 'route', 'matrix', 'matrix_sha256', 'conditions', 'stated', 'basis',
         'chosen')


class Elastic(NamedTuple):
    """The first elastic mode of the structure between the gauges and the interface, in Hz, and
    where it is from: `measured`, a person's `estimate`, or a `model` nobody has checked."""

    hz: float
    source: str

    @property
    def share(self) -> float:
        """The share of the mode the rigid route is suggested up to."""
        return HOLDS_MODEL if self.source == 'model' else HOLDS_KNOWN

    @property
    def holds_to(self) -> float:
        """Up to where the rigid route is suggested, in Hz."""
        return self.share * self.hz

    def describe(self) -> str:
        """The mode, where it is from and what follows, in words."""
        said = {'measured': 'measured', 'estimate': 'an estimate',
                'model': 'from a model nobody has checked'}[self.source]
        return (f'{hertz(self.hz)}, {said}: the rigid body is suggested up to {self.share:.2f} of '
                f'it, {hertz(self.holds_to)}')


class Reached(NamedTuple):
    """What a route gives of the targets: `matrix`, targets by inputs with a row of zeros for one
    it does not reach, `missed`, why for each of those, and the `conditions` measured."""

    matrix: np.ndarray
    missed: dict[str, str]
    conditions: dict[str, Any]


class Applied(NamedTuple):
    """A spectral density matrix at the targets, SI, at the lines some band holds: `kept`, which
    lines of the source those are, `band`, the band of each, and what is said of the rest."""

    frequency: np.ndarray
    density: np.ndarray
    kept: np.ndarray
    band: np.ndarray
    notes: list[str]


def span_said(low: float, high: float | None) -> str:
    """A band in words, one with no upper end too."""
    if high is None:
        return f'from {hertz(low)} up' if low else 'every line'
    return hertz(low, high)


def quantity_of(target: str) -> str:
    """What a target is an acceleration of: a rotation about an axis, or a translation."""
    return 'angular_acceleration' if target in tc.MOTIONS[3:] else 'acceleration'


# ---- the routes ---------------------------------------------------------------------------------


def direct(inputs: Sequence[str], targets: Sequence[str]) -> Reached:
    """The targets that are gauges: one of the same name, or the same one read the other way."""
    matrix, missed = np.zeros((len(targets), len(inputs))), {}
    for k, target in enumerate(targets):
        turned = target[:-1] + {'+': '-', '-': '+'}.get(target[-1:], '')
        if target in inputs:
            matrix[k, list(inputs).index(target)] = 1.0
        elif turned != target[:-1] and turned in inputs:
            matrix[k, list(inputs).index(turned)] = -1.0
        else:
            missed[target] = 'no gauge of the region is there'
    return Reached(matrix, missed, {})


def rigid(gauges: tc.RigidGeometry, targets: Sequence[str],
          points: tc.RigidGeometry | None = None, center: Sequence[float] | None = None) -> Reached:
    """The rigid-body route: the six motions fitted to the gauges, about their geometry's reference
    point, and those carried to each point.

    Parameters
    ----------
    gauges : table_coordinates.RigidGeometry
        The gauges, in the inputs' order, about the component's reference point.
    targets : sequence of str
        Motions of `MOTIONS`, or the labels of `points`.
    points : table_coordinates.RigidGeometry, optional
        The points, about the same reference point; the interface's motions when omitted.
    center : sequence of float, optional
        The center of the interface points, which the reach is taken to.
    """
    fit = tc.fit_rigid(gauges)
    whole = np.eye(6) if points is None else points.kinematic_matrix()
    names = tc.MOTIONS if points is None else tuple(each.label for each in points.sensors)
    rows = whole[[names.index(each) for each in targets]]
    # a target is given where its row of the kinematics is made of the gauges' rows, judged with
    # the lengths over the gauges' own so that no unit decides it
    at = np.array([each.position for each in gauges.sensors])
    spread = _spread(at)
    size = np.r_[np.ones(3), np.full(3, 1.0 / (spread or 1.0))]
    left = (rows - rows @ fit.transformation @ fit.kinematic) * size
    lost = np.linalg.norm(left, axis=1) > _WITHIN * np.linalg.norm(rows * size, axis=1)
    if points is None:
        lost = np.array([each not in fit.resolved for each in targets])
    why = needs_gauges(gauges)
    matrix = np.where(lost[:, None], 0.0, rows @ fit.transformation)
    conditions = {
        'gauges': [each.label for each in gauges.sensors], 'rank': fit.rank,
        'resolved': list(fit.resolved), 'unresolved': list(fit.unresolved),
        'poorly_resolved': list(fit.poorly_resolved()), 'far_off': list(fit.far_off()),
        'scaled_condition': fit.scaled_condition, 'noise_gain': fit.noise_gain,
        # how much noise alike at every gauge is raised at each translation, by the arm to it
        'noise_raised': {each: float(np.linalg.norm(row)) for each, row, gone in
                         zip(targets, matrix, lost, strict=True)
                         if not gone and quantity_of(each) == 'acceleration'},
        'reach': None if center is None or not spread else float(
            np.linalg.norm(np.asarray(center, dtype=float) - _spots(at).mean(axis=0)) / spread)}
    return Reached(matrix, {each: why for each, gone in zip(targets, lost, strict=True) if gone},
                   conditions)


def _spots(positions: np.ndarray) -> np.ndarray:
    """The places gauged, one with several gauges counted once."""
    return np.unique(np.round(positions, 9), axis=0)


def _spread(positions: np.ndarray) -> float:
    """The rms distance of the places gauged from their center."""
    at = _spots(positions)
    return float(np.sqrt(np.mean(np.sum((at - at.mean(axis=0)) ** 2, axis=1))))


def needs_gauges(gauges: tc.RigidGeometry) -> str:
    """What it takes to resolve all six motions that the gauges do not have, in words."""
    at = _spots(np.array([each.position for each in gauges.sensors]))
    said = count_of(len(at), 'gauge location')
    if len(at) >= 3:
        arms = np.linalg.svd(at - at.mean(axis=0), compute_uv=False)
        said = (f'its {said} are in a line' if arms[1] <= 1e-6 * arms[0] else
                f'its {said} sense too few directions')
    else:
        said = f'it has {said}'
    return f'all six motions take three gauges not in a line on one part; of the region, {said}'


def stated(terms: Sequence[Mapping[str, Any]], targets: Sequence[str]) -> Reached:
    """Which targets a person's stated levels give: a level those of its quantity, and a factor on
    a gauge's level the translations. No matrix, so its rows are empty."""
    gives = {LEVEL_UNITS[each['unit']][0] if 'level' in each else 'acceleration' for each in terms}
    said = {'acceleration': 'no level is stated for translations',
            'angular_acceleration': 'no level is stated for rotations, in (rad/s^2)^2/Hz'}
    return Reached(np.zeros((len(targets), 0)),
                   {each: said[quantity_of(each)] for each in targets
                    if quantity_of(each) not in gives}, {})


def checked_terms(terms: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Stated terms as they are held: each `level` with its `unit`, or `factor` on the density of
    an input `channel`, and no more than one for a quantity."""
    out: list[dict[str, Any]] = []
    given = []
    for each in terms:
        known = ('level', 'unit') if 'level' in each else ('factor', 'channel')
        _known(each, known, 'a stated level')
        value = float(each[known[0]])
        if not (math.isfinite(value) and value >= 0.0):
            raise Needs(f'a stated {known[0]} is a number of 0 or more, not {value:g}', 'bands')
        if 'level' in each and each['unit'] not in LEVEL_UNITS:
            raise Needs(f'a stated level is in {", ".join(LEVEL_UNITS)}, not {each["unit"]!r}',
                        'bands')
        given.append(LEVEL_UNITS[each['unit']][0] if 'level' in each else 'acceleration')
        out.append({known[0]: value, known[1]: text(each[known[1]])})
    if not out or len(set(given)) < len(given):
        raise Needs('a stated band has one level or factor, or one for translations and one for '
                    'rotations', 'bands')
    return out


def term_said(term: Mapping[str, Any]) -> str:
    """A stated term in words."""
    return (f'{term["level"]:g} {term["unit"]}' if 'level' in term else
            f'{term["factor"]:g} times the level of {term["channel"]}')


# ---- the object ---------------------------------------------------------------------------------


def _array_digest(array: np.ndarray) -> str:
    """The SHA-256 of a matrix: its shape and its values, in one byte order."""
    held = np.ascontiguousarray(array).astype('<c16' if np.iscomplexobj(array) else '<f8')
    return hashlib.sha256(repr(held.shape).encode() + held.tobytes()).hexdigest()


class ComponentMap:
    """The transformation from a region's gauges to a component's targets; the module text says
    what each part is.

    Parameters
    ----------
    kind : str
        One of `TARGETS`.
    inputs : iterable of str
        The gauges read, in the order of the matrices' columns; none where every band states a
        level.
    targets : iterable of str
        What is given, in the order of their rows.
    bands : iterable of mapping
        Each with `low` and `high` in Hz (`high` None for no upper end), `route`, `matrix` (targets
        by inputs, or lines by targets by inputs; None for a stated band), `conditions`, `stated`
        and `basis` for a stated band, and `chosen`, who chose the route.
    made_from : iterable of mapping
        Each object read: `as` (the component, the region, the geometry or the shapes), `name` and
        `sha256`.
    reference_point : sequence of float, optional
        The point the motions are about, in meters; None where nothing needed one.
    left_out : mapping, optional
        `{target: why}` for what was asked for and is not given.
    elastic : Elastic, optional
        The first elastic mode; not known when omitted.
    chosen : mapping, optional
        `{name of a value: who chose it}` (`core.canonical.choice`).
    notes : str, optional
        Free text.
    """

    def __init__(self, kind: str, inputs: Iterable[str], targets: Iterable[str],
                 bands: Iterable[Mapping[str, Any]], *,
                 made_from: Iterable[Mapping[str, str]] = (),
                 reference_point: Sequence[float] | None = None,
                 left_out: Mapping[str, str] | None = None, elastic: Elastic | None = None,
                 chosen: Mapping[str, Any] | None = None, notes: str = '') -> None:
        if kind not in TARGETS:
            raise ValueError(f'the targets are one of {", ".join(TARGETS)}, not {kind!r}')
        self.kind = kind
        self.inputs: list[str] = [text(each) for each in inputs]
        self.targets: list[str] = [text(each) for each in targets]
        for names, what in ((self.inputs, 'input'), (self.targets, 'target')):
            if len(set(names)) < len(names):
                raise ValueError(f'a map names each {what} once')
        if not self.targets:
            raise ValueError('a map gives at least one target')
        self.made_from: list[dict[str, str]] = [
            {key: text(each[key]) for key in ('as', 'name', 'sha256')} for each in made_from]
        self.reference_point: list[float] | None = None if reference_point is None else [
            float(each) for each in reference_point]
        self.left_out: dict[str, str] = {text(k): text(v) for k, v in (left_out or {}).items()}
        if elastic is not None and not (math.isfinite(elastic.hz) and elastic.hz > 0.0):
            raise Needs('a first elastic mode is a frequency above 0 Hz; leave it blank where it '
                        'is not known', 'first_mode')
        self.elastic: Elastic | None = elastic
        self.bands: list[dict[str, Any]] = [self._band(each) for each in bands]
        _apart(self.bands)
        self.chosen: dict[str, Any] = plain(chosen or {})
        self.notes: str = text(notes or '')
        #: what was compared with a measurement, one for each check; nothing makes one yet
        self.checks: list[dict[str, Any]] = []
        #: how it came by import (`core.brought_in`), not part of what it says
        self.brought: dict[str, Any] | None = None

    def _band(self, given: Mapping[str, Any]) -> dict[str, Any]:
        """A band as it is held, or refused in words."""
        route, high = given['route'], given.get('high')
        if route not in ROUTES:
            raise Needs(f'a route is one of {", ".join(ROUTES)}, not {route!r}', 'bands')
        low, high = float(given['low']), None if high is None else float(high)
        if not (math.isfinite(low) and low >= 0.0) or (
                high is not None and not (math.isfinite(high) and high > low)):
            raise Needs(f'a band goes from a lower frequency to a higher one, not from {low:g} to '
                        f'{"no end" if high is None else format(high, "g")} Hz', 'bands')
        out = {'low': low, 'high': high, 'route': route, 'matrix': None,
               'conditions': plain(given.get('conditions') or {}), 'stated': [], 'basis': '',
               'chosen': plain(given.get('chosen') or {'by': 'default'})}
        if route == 'stated':
            if given.get('matrix') is not None:
                raise ValueError('a stated band holds a level and no matrix')
            out['stated'] = checked_terms(given.get('stated') or ())
            strange = [each['channel'] for each in out['stated']
                       if 'channel' in each and each['channel'] not in self.inputs]
            if strange:
                raise Needs(f'a factor is on the level of a gauge of the region, and '
                            f'{first_few(strange)} is not one', 'bands')
            out['basis'] = text(given.get('basis') or '').strip()
            if not out['basis']:
                raise Needs('a stated level needs its basis in words: it is what the specification '
                            'says of that band', 'basis')
            return out
        matrix = np.asarray(given['matrix'])
        matrix = np.array(matrix, dtype=complex if np.iscomplexobj(matrix) else float) + 0.0
        if matrix.ndim not in (2, 3) or matrix.shape[-2:] != (len(self.targets), len(self.inputs)):
            raise ValueError(f'the matrix of {span_said(low, high)} is {matrix.shape}, not '
                             f'{len(self.targets)} targets by {len(self.inputs)} inputs')
        if not np.isfinite(matrix).all():
            raise ValueError(f'the matrix of {span_said(low, high)} holds a value that is not a '
                             'number')
        matrix.flags.writeable = False
        out['matrix'] = matrix
        return out

    # ---- what it gives ------------------------------------------------------

    def band_of(self, frequency: Any) -> np.ndarray:
        """The band each line is in, -1 for none. A line two bands meet at is the upper one's, and
        the last line of a band with none above it is that band's."""
        f = np.asarray(frequency, dtype=float)
        out = np.full(f.shape, -1)
        for k, each in enumerate(self.bands):
            top = np.inf if each['high'] is None else each['high']
            out[(f >= each['low']) & (f < top)] = k
        for k, each in enumerate(self.bands):
            out[(out < 0) & (f == (np.inf if each['high'] is None else each['high']))] = k
        return out

    def apply(self, frequency: Any, density: Any) -> Applied:
        """A spectral density matrix at the targets, from one at the inputs.

        Parameters
        ----------
        frequency : array_like
            The lines, in Hz.
        density : array_like
            (lines, inputs, inputs), SI, each cross term conj(X_a)·X_b.

        Returns
        -------
        Applied
            The matrix by `core.drive_prediction.through`, in a stated band the level on the
            diagonal with no cross terms. A line in no band is left out, and said.
        """
        f, s = np.asarray(frequency, dtype=float), np.asarray(density, dtype=complex)
        count = len(self.inputs)
        if s.shape != (f.size, count, count):
            raise ValueError(f'the matrix is {s.shape}, and the map reads {count_of(count, "gauge")}'
                             f' at {count_of(f.size, "line")}')
        band = self.band_of(f)
        out = np.zeros((f.size, len(self.targets), len(self.targets)), dtype=complex)
        for k, each in enumerate(self.bands):
            at = np.flatnonzero(band == k)
            if not at.size:
                continue
            if each['route'] == 'stated':
                for row, target in enumerate(self.targets):
                    out[at, row, row] = self._level(each, target, s[at])
                continue
            matrix = each['matrix']
            if matrix.ndim == 3 and len(matrix) != at.size:
                raise ValueError(f'the map holds {count_of(len(matrix), "line")} in '
                                 f'{span_said(each["low"], each["high"])} and the matrix has '
                                 f'{at.size}')
            out[at] = through(matrix if matrix.ndim == 3 else matrix[None], s[at])
        kept = np.flatnonzero(band >= 0)
        return Applied(f[kept], out[kept], kept, band[kept], self._outside(f, band))

    def _level(self, band: Mapping[str, Any], target: str, density: np.ndarray) -> Any:
        """The level a stated band gives a target, SI, at each line."""
        for each in band['stated']:
            if 'factor' in each and quantity_of(target) == 'acceleration':
                k = self.inputs.index(each['channel'])
                return each['factor'] * np.real(density[:, k, k])
            if 'level' in each and LEVEL_UNITS[each['unit']][0] == quantity_of(target):
                return each['level'] * LEVEL_UNITS[each['unit']][1]
        raise ValueError(f'{span_said(band["low"], band["high"])} states no level for {target}')

    def _outside(self, f: np.ndarray, band: np.ndarray) -> list[str]:
        """What is said of the lines in no band: each run of them, and how many."""
        gone = np.flatnonzero(band < 0)
        runs = np.split(gone, np.flatnonzero(np.diff(gone) > 1) + 1) if gone.size else []
        return [f'{hertz(f[run[0]], f[run[-1]]) if run.size > 1 else hertz(f[run[0]])} is in no '
                f'band of the map: {count_of(run.size, "line")} left out' for run in runs]

    def past(self, band: Mapping[str, Any], top: float | None = None) -> str:
        """How far a rigid band goes over what is suggested, in words, for a source that ends at
        `top` Hz; '' for one that does not, and for another route."""
        if band['route'] != 'rigid':
            return ''
        ends = [each for each in (band['high'], top) if each is not None]
        if self.elastic is None:
            return ('the first elastic mode is not known, so how far up the rigid body holds is '
                    'not judged')
        limit = self.elastic.holds_to
        if ends and min(ends) <= limit * (1.0 + 1e-9):
            return ''
        if not ends:
            return (f'the rigid body is suggested up to {hertz(limit)}, and this band has no upper '
                    'end')
        return (f'the rigid body is suggested up to {hertz(limit)}, and is used here up to '
                f'{hertz(min(ends))}: {min(ends) / limit:.2f} times that, '
                f'{min(ends) / self.elastic.hz:.2f} of the first elastic mode')

    def reached(self, top: float | None = None, low: float | None = None) -> str:
        """Which route reached each band, for the mark of what the map made of a source from `low`
        to `top` Hz; '' where every band is direct, whose values are the gauges' own."""
        said = []
        for each in self.bands:
            start = max(each['low'], low or 0.0)
            end = min((x for x in (each['high'], top) if x is not None), default=None)
            if each['route'] in REACHED_WORDS and (end is None or end >= start):
                words = REACHED_WORDS[each['route']]
                if each['route'] == 'stated' and all('factor' in term for term in each['stated']):
                    words = 'a stated factor'
                said.append(f'reached by {words} {span_said(start, end)}')
        return ', '.join(said)

    # ---- the project's side -------------------------------------------------

    def read(self, role: str) -> dict[str, str] | None:
        """What it was made from in a role ('component', 'region', 'geometry', 'shapes')."""
        return next((each for each in self.made_from if each['as'] == role), None)

    def rename_source(self, old: str, new: str) -> None:
        """Follow an object renamed in the project (`project.retarget`)."""
        for each in self.made_from:
            if each['name'] == old:
                each['name'] = new

    def arrays(self) -> dict[str, np.ndarray]:
        """The matrices, each under the name its band gives it in `as_dict`."""
        return {f'matrix_{k}': each['matrix'] for k, each in enumerate(self.bands)
                if each['matrix'] is not None}

    def as_dict(self) -> dict[str, Any]:
        """What it says as a file holds it, a matrix by its name in `arrays` and its SHA-256."""
        bands = [{**each, 'matrix': None if each['matrix'] is None else f'matrix_{k}',
                  'matrix_sha256': '' if each['matrix'] is None else _array_digest(each['matrix'])}
                 for k, each in enumerate(self.bands)]
        return copy.deepcopy({
            'format': MAP_FORMAT, 'notes': self.notes, 'made_from': self.made_from,
            'kind': self.kind, 'reference_point': self.reference_point, 'inputs': self.inputs,
            'targets': self.targets, 'left_out': self.left_out,
            'elastic': None if self.elastic is None else {
                'hz': self.elastic.hz, 'source': self.elastic.source},
            'bands': bands, 'checks': self.checks, 'chosen': self.chosen})

    @classmethod
    def from_dict(cls, held: Mapping[str, Any], arrays: Mapping[str, Any]) -> ComponentMap:
        """The map a file holds, with its matrices; ValueError, in words, for one this version
        cannot hold, and for a matrix that is not the one it says it holds."""
        from ..io.refusals import form_words
        from ..io.strict_json import ABOVE_ZERO, NUMBER, TEXT, Maybe

        try:
            _read(held, MAP_FORMAT, {
                'notes': TEXT, 'made_from': [{'as': TEXT, 'name': TEXT, 'sha256': TEXT}],
                'kind': TEXT, 'reference_point': Maybe([NUMBER]), 'inputs': [TEXT],
                'targets': [TEXT], 'left_out': {'*': TEXT}, 'elastic': Maybe({'hz': ABOVE_ZERO, 'source': TEXT}),
                'bands': [{'low': NUMBER, 'high': Maybe(NUMBER), 'route': TEXT,
                           'matrix': Maybe(TEXT), 'matrix_sha256': TEXT, 'basis': TEXT,
                           'chosen': {'by': TEXT}}]},
                _MEMBERS, 'the map')
            elastic = held['elastic']
            if elastic is not None and elastic['source'] not in ('measured', 'estimate', 'model'):
                raise ValueError(f'a first elastic mode is measured, an estimate or a model\'s, '
                                 f'not {elastic["source"]!r}')
            bands = []
            for each in held['bands']:
                _known(each, _BAND, 'a band of the map')
                name = each['matrix']
                if name is not None and (name not in arrays or _array_digest(
                        np.asarray(arrays[name])) != each['matrix_sha256']):
                    raise ValueError(f'the matrix of {span_said(each["low"], each["high"])} is not '
                                     'the one the map says it holds')
                bands.append({**each, 'matrix': None if name is None else arrays[name]})
            out = cls(held['kind'], held['inputs'], held['targets'], bands,
                      made_from=held['made_from'], reference_point=held['reference_point'],
                      left_out=held['left_out'],
                      elastic=None if elastic is None else Elastic(float(elastic['hz']),
                                                                   elastic['source']),
                      chosen=held['chosen'], notes=held['notes'])
            out.checks = plain(list(held['checks']))
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError) as error:
            raise ValueError(form_words(error, 'the map')) from None
        return out

    @property
    def sha256(self) -> str:
        """The SHA-256 of what it says, its matrices by theirs."""
        return digest(self.as_dict())

    def describe(self) -> str:
        """A few words on it: what it gives from how many gauges, and the route of each band."""
        what = ('interface motion' if self.kind == 'interface' else 'point DOF')
        return (f'{count_of(len(self.targets), what)} from {count_of(len(self.inputs), "gauge")}: '
                + ', '.join(f'{ROUTES[each["route"]].lower()} {span_said(each["low"], each["high"])}'
                            for each in self.bands))

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return f'ComponentMap({self.describe()})'

    def __eq__(self, other: object) -> bool:
        return isinstance(other, ComponentMap) and self.as_dict() == other.as_dict()


def _apart(bands: list[dict[str, Any]]) -> None:
    """Put the bands in order, and refuse two that share more than an end."""
    if not bands:
        raise Needs('a map has at least one band', 'bands')
    bands.sort(key=lambda each: each['low'])
    for below, above in pairwise(bands):
        if below['high'] is None or below['high'] > above['low']:
            raise Needs(f'{span_said(below["low"], below["high"])} and '
                        f'{span_said(above["low"], above["high"])} overlap: one route to a line',
                        'bands')


def across(bands: Sequence[tuple[tuple[float, float | None], Reached]], targets: Sequence[str]
           ) -> tuple[list[int], dict[str, str]]:
    """(which targets every band reaches, why each other is left out)."""
    left = {target: f'{span_said(*span)}: {reached.missed[target]}'
            for span, reached in reversed(list(bands)) for target in targets
            if target in reached.missed}
    return [k for k, target in enumerate(targets) if target not in left], left


# ---- which routes there are ---------------------------------------------------------------------


class Route(NamedTuple):
    """What one route can do for these gauges and targets: whether it runs, which targets it
    reaches, the band it holds over and what is known of its error, in words."""

    route: str
    runs: bool
    why: str
    reaches: list[str]
    holds: str
    error: str


def routes(targets: Sequence[str], by_direct: Reached, by_rigid: Reached | None, no_rigid: str,
           elastic: Elastic | None) -> list[Route]:
    """Every route for these gauges and targets, in the order it is worth looking at them. One that
    is stretched is listed with what is known of its error; `no_rigid` says why `by_rigid` is
    None."""
    here = [each for each in targets if each not in by_direct.missed]
    out = [Route('direct', bool(here), '' if here else 'no gauge of the region is at a target', here,
                 'Every line' if here else '', 'The gauge\'s own' if here else '')]
    if by_rigid is None:
        out.append(Route('rigid', False, no_rigid, [], '', ''))
    else:
        given = [each for each in targets if each not in by_rigid.missed]
        why = next(iter(by_rigid.missed.values()), '')
        holds = ('Not judged: the first elastic mode is not known' if elastic is None else
                 f'Up to {hertz(elastic.holds_to)}, {elastic.share:.2f} of the first elastic mode')
        out.append(Route('rigid', bool(given), why, given, holds if given else '',
                         rigid_error(by_rigid.conditions) if given else ''))
    out.append(Route('stated', True, '', list(targets), 'Every line', 'Not known: a person\'s '
                     'judgement, with its basis in words'))
    return out


def rigid_error(conditions: Mapping[str, Any]) -> str:
    """What is known of the rigid route's error for one layout of gauges."""
    said = [('In simulation, within 3 dB on average for four spread triaxial gauges up to '
             f'{HOLDS_KNOWN:.2f} of the first elastic mode')]
    reach = conditions['reach']
    if reach is not None:
        said.append(f'the interface\'s center is {reach:.2g} times the gauges\' spread from theirs'
                    + (f', and past {REACH_STUDIED:g} only one family of structures was simulated'
                       if reach > REACH_STUDIED else ''))
    if conditions['poorly_resolved']:
        said.append(f'the gauges resolve {", ".join(conditions["poorly_resolved"])} poorly, at a '
                    f'condition of {conditions["scaled_condition"]:.3g}')
    if conditions['far_off']:
        said.append('the distance to the reference point raises the gauges\' noise in '
                    f'{", ".join(conditions["far_off"])}')
    return '; '.join(said)
