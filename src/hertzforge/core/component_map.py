"""How a component's motions are reached from the gauges that were measured.

The gauges of a system are seldom on the interface of the component a test is written for. A
`ComponentMap` is the transformation from a region of reference gauges to the component's targets,
made once and applied to every record of every event. It is held in bands of frequency, since what
is true of a structure at 30 Hz is not at 800 Hz, and each band is reached by one route (`ROUTES`):

- **direct**: the target is one of the gauges. A selection, with nothing to check.
- **rigid**: the gauges' part and the structure between it and the interface move as one rigid body
  (`core.table_coordinates.fit_rigid`). It holds under the structure's first elastic mode.
- **modal**: the gauges are fitted with the structure's mode shapes in the band, and the fit is read
  at the targets (`core.field_to_lab.band_map`, the same matrix `expand` uses). The shapes are a
  model's or a test's, and the band says which. The interface's motions are the rigid body that fits
  the interface points the modes reach.
- **measured**: the FRFs of a system-level lab test, from its drives to the gauges and to the
  component, give the transmissibility from the one to the other, a matrix at each line
  (`core.frf_map`).
- **predicted**: the same of a model's FRFs.
- **nearest**: each target takes the nearest gauge that senses its direction, as it is.
- **zone**: each target takes the highest level of the region's gauges in its direction, with no
  coherence between targets, as `core.field_to_lab.splice_zone_level` does above a model's limit.
- **stated**: a level, or a factor on one gauge's level, that a person chose, with the reason in
  that person's words. No motion of the interface was measured or computed there.

**Targets** are the interface's motions about the component's reference point, in the names of
`core.table_coordinates.MOTIONS`, or points on the component, named as a matrix names channels.
A map holds the targets every band of it reaches, so a matrix it gives is whole at every line; the
others are in `left_out`, each with why.

**Units.** A matrix is targets by inputs, in SI: the inputs are accelerations, a translation is in
m/s^2 and a rotation in rad/s^2. A band by FRFs holds a matrix at each line of theirs, and the lines.
A record on other lines is read between them, and never past them.

**How far a route holds is said and never refused.** `Elastic` gives the share of the first elastic
mode the rigid route is suggested up to. The shares are from simulated studies of two families of
structures and are this project's own. A band past its suggested end is made and applied like any
other, and the map says how far past it is. A modal band holds what it was fitted with, and leaving a
gauge out checks it where a matrix of the event is given. Either way it is a prediction. `suggest`
splits a span between the routes, each as far as the data supports it, and leaves no part empty.
"""

from __future__ import annotations

import copy
import hashlib
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Any, NamedTuple

import numpy as np

from . import field_to_lab as ftl
from . import frf_map as fm
from . import table_coordinates as tc
from .canonical import digest, plain, text
from .component import _known, _read
from .data import HARDWARE
from .drive_prediction import TRUNCATION, through
from .environment import PREDICTED, REACHED, content_hash, routes_said
from .ranges import hertz
from .shapes import mac_matrix
from .specify_findings import SpecifyFinding, first_few
from .wording import Needs, count_of

MAP_FORMAT = 'hertzforge-component-map/1'

#: the routes there are, as they are held and as they are said
ROUTES = {'direct': 'Direct', 'rigid': 'Rigid body', 'modal': 'Modal',
          'measured': 'Measured map', 'predicted': 'Model\'s FRFs', 'lab': 'Lab\'s gauges',
          'nearest': 'Nearest gauge', 'zone': 'Zone\'s level', 'stated': 'Stated level or factor'}
#: what the targets of a map can be
TARGETS = {'interface': 'the interface\'s motions about the reference point',
           'points': 'points on the component'}
#: the routes that carry a motion through FRFs, a matrix to a line
BY_FRFS = ('measured', 'predicted')
#: how a product says which route reached a band; a direct one is the gauge itself
REACHED_WORDS = {'rigid': 'a rigid-body map', 'modal': 'a modal map', 'nearest': 'the nearest gauge',
                 'zone': 'the zone\'s level', 'stated': 'a stated level',
                 'measured': 'a measured map', 'predicted': 'a model\'s FRFs',
                 'lab': 'lab gauges standing in'}
#: what is said beside a map called measured whose FRFs, or whose run, say they are simulated
OF_SIMULATED = 'from simulated data'


def of_simulated(band: Mapping[str, Any]) -> bool:
    """Whether a band called measured, or the lab's, was made from what says it is simulated."""
    return band['route'] in ('measured', 'lab') and bool(band['conditions'].get('simulated'))


def reached_words(band: Mapping[str, Any]) -> str:
    """The words of `REACHED_WORDS` for a band, with what a measured one is of where that is simulated."""
    return REACHED_WORDS[band['route']] + (f' ({OF_SIMULATED})' if of_simulated(band) else '')


def reached_short(how: str) -> str:
    """What a mapped record was reached by with the bands left out, for a plot's legend: 'reached by a
    rigid-body map, a measured map'; as it is where it names no route here."""
    names = [*REACHED_WORDS.values(), 'a stated factor']
    said = [next((name for name in names if name in each), '') for each in routes_said(how)]
    return REACHED + ', '.join(dict.fromkeys(said)) if all(said) else how


#: the routes that take a level from gauges elsewhere, with no model of the way between
LEVEL_ALONE = ('nearest', 'zone')
#: the least cosine between a gauge's direction and a target's for the gauge to stand for it; this
#: project's own
ALONG = 0.9
#: whose shapes a modal band was made with, as its mark says it
SHAPES_OF = {'model': 'model shapes', 'test': 'test shapes', '': 'shapes of no stated origin'}
#: how the comment of a mode begins that a model gave (`Project.solve_modes`, the readers of a
#: solver's file, `correlate.project_shapes`), and one a test gave, carried through a model
_OF_MODEL = (PREDICTED, 'normal modes from ', 'eigenvectors from ', 'projected to test DOFs')
_OF_TEST = ('expanded to model DOFs',)
#: the MAC of two modes over the gauges from which the gauges are said to hardly tell them apart;
#: this project's own
LOOK_ALIKE = 0.9

#: the share of the first elastic mode the rigid route is suggested up to: where the mode was
#: measured or is a person's estimate, and where it is a model's that nobody has checked. In
#: simulation, four spread triaxial gauges gave the interface within 3 dB on average up to the
#: first share, on two families of structures; the second allows for a model's mode being off.
#: Both are what the form suggests, and neither stops a band past it.
HOLDS_KNOWN, HOLDS_MODEL = 0.50, 0.31
#: the farthest reach both simulated families of structures cover
REACH_STUDIED = 0.23
#: how far past the first and the last mode of a test's shapes the test is taken to have covered, as a
#: factor on the frequency. This project's own, and it decides what is said only
SHAPES_PAST = 1.1

#: the units a stated level is held in: the quantity it is a density of, and what makes it SI
LEVEL_UNITS = {'g^2/Hz': ('acceleration', 9.80665 ** 2), '(m/s^2)^2/Hz': ('acceleration', 1.0),
               '(rad/s^2)^2/Hz': ('angular_acceleration', 1.0)}

#: how much of a target may be outside what the gauges resolve and count as rounding
_WITHIN = 1e-6
_MEMBERS = ('format', 'notes', 'made_from', 'kind', 'reference_point', 'inputs', 'targets',
            'left_out', 'elastic', 'bands', 'checks', 'chosen', 'made_with')
#: the params of a map or of a check of it that name objects of the project
_NAMING = ('component', 'region', 'geometry', 'shapes', 'check', 'lab', 'against', 'fitted_on', 'records',
           'frfs')
_BAND = ('low', 'high', 'route', 'matrix', 'matrix_sha256', 'conditions', 'stated', 'basis',
         'why', 'chosen', 'beside')
#: what a band that is a matrix to a line holds beside it, an array each: the `lines` it is given at,
#: and by FRFs the `directions` its forces can move the gauges in (`frf_map.Carried`), by the lab's
#: gauges the lab test's own matrix `at_gauges`
BESIDE = ('lines', 'directions', 'at_gauges')
#: which of them a band of each such route has
_HOLDS = {**dict.fromkeys(BY_FRFS, ('lines', 'directions')), 'lab': ('lines', 'at_gauges')}
#: how near a lab test has to be to a field record at the gauges both have, once it is scaled to it, to
#: be said to match: in level at a gauge, in coherence and in phase over the pairs; and before it is
#: scaled, in level (`map_check.FAR_LEVEL_DB`). This project's own, and it decides what is said only
LAB_MATCH_DB, LAB_MATCH_COHERENCE, LAB_MATCH_DEG = 3.0, 0.2, 30.0
#: how the name of each array of a map begins, the number of its band after it
ARRAYS = tuple(f'{each}_' for each in ('matrix', *BESIDE))


class Elastic(NamedTuple):
    """The first elastic mode of the structure between the gauges and the interface, in Hz, and
    where it is from: `measured`, a `test`'s shapes, a person's `estimate`, or a `model` nobody has
    checked."""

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

    @property
    def said(self) -> str:
        """Where it is from, in words."""
        return {'measured': 'measured', 'test': 'from a test\'s shapes', 'estimate': 'an estimate',
                'model': 'from a model nobody has checked'}[self.source]

    def describe(self) -> str:
        """The mode, where it is from and what follows, in words."""
        return (f'{hertz(self.hz)}, {self.said}: the rigid body is suggested up to {self.share:.2f} '
                f'of it, {hertz(self.holds_to)}')


class Reached(NamedTuple):
    """What a route gives of the targets: `matrix`, targets by inputs with a row of zeros for one
    it does not reach, `missed`, why for each of those, and the `conditions` measured. By FRFs
    the matrix is one to a line, and `beside` holds the arrays of `BESIDE`."""

    matrix: np.ndarray
    missed: dict[str, str]
    conditions: dict[str, Any]
    beside: Mapping[str, np.ndarray] = {}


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


def nearest(gauges: tc.RigidGeometry, targets: Sequence[str],
            points: tc.RigidGeometry | None = None) -> Reached:
    """The nearest gauge as it is: each target takes the motion of the gauge nearest to it of those
    that sense its direction (`ALONG`). The cross terms are the gauges' own.

    `points` are as in `rigid`; without them the targets are motions about the gauges' reference
    point, and a rotation is missed, since no gauge of an acceleration senses one."""
    if points is None:
        places = {each: (np.asarray(gauges.reference_point), np.eye(3)[k])
                  for k, each in enumerate(tc.MOTIONS[:3])}
    else:
        places = {each.label: (np.asarray(each.position), np.asarray(each.direction))
                  for each in points.sensors}
    at = np.array([each.position for each in gauges.sensors])
    ways = _units([each.direction for each in gauges.sensors])
    matrix, missed, picked = np.zeros((len(targets), len(gauges.sensors))), {}, {}
    for k, target in enumerate(targets):
        if target not in places:
            missed[target] = 'a gauge elsewhere does not sense a rotation'
            continue
        place, way = places[target]
        along = ways @ _units([way])[0]
        if not (np.abs(along) >= ALONG).any():
            missed[target] = 'no gauge of the region senses its direction'
            continue
        away = np.where(np.abs(along) >= ALONG, np.linalg.norm(at - place, axis=1), np.inf)
        gauge = int(away.argmin())
        matrix[k, gauge] = np.sign(along[gauge])
        picked[target] = [gauges.sensors[gauge].label, float(away[gauge])]
    return Reached(matrix, missed, {'nearest': picked})


def zone(channels: Sequence[str], targets: Sequence[str], gauges: tc.RigidGeometry | None = None,
         points: tc.RigidGeometry | None = None, turned: Reached | None = None) -> Reached:
    """The zone's level: each target takes the highest level of the region's gauges that sense its
    direction, or of all of them where none does.

    Parameters
    ----------
    channels : sequence of str
        The region's gauges of acceleration.
    targets : sequence of str
        As in `rigid`.
    gauges, points : table_coordinates.RigidGeometry, optional
        Where the directions are read from. Without them a direction is the letter of its name.
    turned : Reached, optional
        What `rigid` gives of the gauges in `gauges`. A rotation takes its level from it, since no
        gauge of an acceleration has the level of one; without it a rotation is missed.

    Returns
    -------
    Reached
        A row holds 1 at each gauge whose level counts, and for a rotation the rigid body's row.
    """
    channels, matrix = list(channels), np.zeros((len(targets), len(channels)))
    way_of = {} if gauges is None else {each.label: each.direction for each in gauges.sensors}
    way_to = dict(zip(tc.MOTIONS[:3], np.eye(3), strict=True)) if points is None else {
        each.label: each.direction for each in points.sensors}
    missed, held, turns = {}, {}, []
    for k, target in enumerate(targets):
        if quantity_of(target) != 'acceleration':
            if turned is None or target in turned.missed or not any(
                    each.label in channels for each in (gauges.sensors if gauges else ())):
                missed[target] = ('a gauge has no level of a rotation, and no rigid body gives '
                                  'this one')
                continue
            for column, each in enumerate(gauges.sensors):
                matrix[k, channels.index(each.label)] = turned.matrix[k, column]
            turns.append(target)
            continue
        if way_of and target in way_to:
            same = [each for each in channels if each in way_of and abs(float(
                _units([way_of[each]])[0] @ _units([way_to[target]])[0])) >= ALONG]
        else:
            axis = target.rstrip('+-')[-1:]
            same = [each for each in channels if each.rstrip('+-')[-1:] == axis]
        held[target] = same or channels
        matrix[k, [channels.index(each) for each in held[target]]] = 1.0
    return Reached(matrix, missed, {'zone': held, 'rotations_by_rigid_body': turns})


def _units(vectors: Sequence[Any]) -> np.ndarray:
    """Directions at length one."""
    held = np.asarray(vectors, dtype=float)
    return held / np.linalg.norm(held, axis=1, keepdims=True)


def _spots(positions: np.ndarray) -> np.ndarray:
    """The places gauged, one with several gauges counted once."""
    return np.unique(np.round(positions, 9), axis=0)


def _spread(positions: np.ndarray) -> float:
    """The rms distance of the places gauged from their center."""
    at = _spots(positions)
    return float(np.sqrt(np.mean(np.sum((at - at.mean(axis=0)) ** 2, axis=1))))


def needs_gauges(gauges: tc.RigidGeometry, what: str = 'gauge', of: str = 'the region') -> str:
    """What it takes to resolve all six motions that the gauges, or the points a rigid body is
    fitted to, do not have, in words."""
    at = _spots(np.array([each.position for each in gauges.sensors]))
    said = count_of(len(at), f'{what} location')
    if len(at) >= 3:
        arms = np.linalg.svd(at - at.mean(axis=0), compute_uv=False)
        said = (f'its {said} are in a line' if arms[1] <= 1e-6 * arms[0] else
                f'its {said} sense too few directions')
    else:
        said = f'it has {said}'
    return f'all six motions take three {what}s not in a line on one part; of {of}, {said}'


@dataclass(frozen=True, eq=False)
class ShapesAt:
    """A structure's mode shapes at the gauges and at the points asked for: each by its labels, and
    its values, (DOFs, modes); each mode's frequency in `modes`, 0 for a rigid-body one; and whose
    they are, one of `SHAPES_OF`."""

    gauges: tuple[str, ...]
    at_gauges: np.ndarray
    points: tuple[str, ...]
    at_points: np.ndarray
    modes: np.ndarray
    origin: str = ''

    @property
    def room(self) -> int:
        """The most modes a band can be fitted with and still have one answer when the point with
        the most gauges is left out."""
        places = ftl._places(None, self.gauges, 'point')
        return len(places) - max(map(places.count, places))


def shapes_from(shapes: Any, modes: np.ndarray) -> str:
    """Whether a shape set says it is a 'model''s or a 'test''s, by its elastic `modes` (0 Hz for
    a rigid-body one, which is computed either way); '' where it does not say.

    What a set carries is the comment of each mode, and the label of the data it was fitted to. A
    fit to simulated responses and a set solved from a model have one label, so that label alone
    says nothing here."""
    said = {'test' if str(each).startswith(_OF_TEST) else
            'model' if str(each).startswith(_OF_MODEL) else ''
            for each, hz in zip(shapes.comment, modes, strict=True) if hz > 0.0}
    if len(said) == 1 and said != {''}:
        return said.pop()
    return 'test' if getattr(shapes, 'source', None) == HARDWARE and 'model' not in said else ''


def modal(shapes: ShapesAt, targets: Sequence[str], low: float, high: float | None,
          rule: ftl.ModeRule, *, regularize: float | None = None,
          interface: tc.RigidGeometry | None = None,
          event: tuple[np.ndarray, np.ndarray] | str = '', allowed_db: float = 0.0) -> Reached:
    """The modal route in one band: the modes fitted to the gauges and read at the points
    (`core.field_to_lab.band_map`), and for the interface's motions the rigid body fitted to those.

    Parameters
    ----------
    shapes : ShapesAt
        The shapes; `points` in the order of `interface` where that is given.
    targets : sequence of str
        Labels of `shapes.points`, or motions of `MOTIONS` with `interface`. A point the shapes do
        not have is missed.
    low, high : float
        The band, in Hz. Both, since the rule chooses the modes by them.
    rule : field_to_lab.ModeRule
        Which modes the band is fitted with.
    regularize : float, optional
        The Tikhonov weight a band is fitted with whose gauges do not resolve its modes.
    interface : table_coordinates.RigidGeometry, optional
        The interface points the shapes have, about the component's reference point.
    event : (lines, density) or str
        A matrix at the gauges to leave each point out of; or why there is none, '' for not asked.
    allowed_db : float
        The error allowed in that check.

    Raises
    ------
    Needs
        For a band with no upper end, no mode, or no one answer and no weight.
    """
    if high is None:
        raise Needs(f'{span_said(low, high)}: a modal band needs its upper end, since its modes are '
                    'chosen by the band', 'bands')
    fit, to_points = ftl.band_map(shapes.at_gauges, shapes.at_points, shapes.modes, low, high, rule,
                                  regularize=regularize)
    if to_points is None:
        raise Needs(f'{span_said(low, high)}: {fit.refused}',
                    *(('regularize', 'nearest', 'factor') if fit.modes else ('factor', 'shapes')))
    if not (np.iscomplexobj(shapes.at_gauges) or np.iscomplexobj(shapes.at_points)):
        to_points = np.real(to_points)          # a regularized one comes as complex, of no phase
    if interface is None:
        matrix, missed = np.zeros((len(targets), len(shapes.gauges)), dtype=to_points.dtype), {}
        for k, target in enumerate(targets):
            if target in shapes.points:
                matrix[k] = to_points[shapes.points.index(target)]
            else:
                missed[target] = 'the shapes have no value there'
        body = None
    else:
        fitted = rigid(interface, targets)
        matrix, body = fitted.matrix @ to_points, fitted.conditions
        why = needs_gauges(interface, 'point', 'the interface points the shapes have')
        missed = dict.fromkeys(fitted.missed, why)
    picked = list(fit.modes)
    conditions = {
        'shapes_from': shapes.origin, 'shapes_hz': [
            float(np.min(shapes.modes)), float(np.max(shapes.modes))],
        'rule': rule.describe(), 'gauges': list(shapes.gauges),
        'modes_hz': shapes.modes[picked].tolist(), 'mode_count': len(picked),
        'channel_count': fit.gauges,
        # an infinite one, of gauges that do not resolve the modes, is held as None
        'condition': fit.condition if math.isfinite(fit.condition) else None,
        'regularized': fit.weight,
        'gain_at': {each: float(np.linalg.norm(row)) for each, row in
                    zip(targets, matrix, strict=True)
                    if each not in missed and quantity_of(each) == 'acceleration'},
        'look_alike': _look_alike(shapes.at_gauges[:, picked], shapes.modes[picked]),
        'left_out_check': _left_out(shapes, low, high, rule, regularize, event, allowed_db),
        'interface': body and {
            **{key: body[key] for key in ('rank', 'resolved', 'unresolved', 'poorly_resolved',
                                          'scaled_condition')}, 'points': body['gauges'],
            'residual_share': None if isinstance(event, str) else
            _not_rigid(interface, to_points, low, high, *event)}}
    conditions['stretched'] = _stretched(conditions, shapes, high, allowed_db)
    return Reached(matrix, missed, conditions)


def _look_alike(phi: np.ndarray, hz: np.ndarray) -> list[list[float]]:
    """The pairs of modes the gauges hardly tell apart: their frequencies, and the MAC over the
    gauges. A mode none of the gauges sees is in no pair."""
    seen = np.flatnonzero(np.abs(phi).max(axis=0) > 0.0)
    if seen.size < 2:
        return []
    mac = mac_matrix(phi[:, seen].T)
    return [[float(hz[seen[i]]), float(hz[seen[j]]), float(mac[i, j])]
            for i, j in zip(*np.triu_indices(seen.size, 1), strict=True) if mac[i, j] > LOOK_ALIKE]


def _left_out(shapes: ShapesAt, low: float, high: float, rule: ftl.ModeRule,
              regularize: float | None, event: tuple[np.ndarray, np.ndarray] | str,
              allowed_db: float) -> dict[str, Any]:
    """The band's leave-one-out check (`field_to_lab.leave_one_out`) as it is held. One that cannot
    be made says why and stops nothing."""
    none = {'status': ftl.UNCHECKED, 'allowed_db': None, 'worst_gauge': None, 'worst_db': None,
            'not_judged': []}
    if isinstance(event, str):
        return {**none, 'why': event or 'no matrix of the event was given to check it with'}
    try:
        check = ftl.leave_one_out(*event, shapes.at_gauges, shapes.modes, [(low, high)], rule,
                                  allowed_db=allowed_db, regularize=regularize,
                                  gauges=shapes.gauges)
    except ValueError as error:
        return {**none, 'why': f'it could not be made: {error}'}
    worst = check.worst[0]
    return {'status': check.status[0], 'allowed_db': float(allowed_db),
            'worst_gauge': worst and worst[0], 'worst_db': worst and worst[1],
            'not_judged': list(check.unchecked[0]),
            'why': '' if check.status[0] == ftl.PASS else check.reason}


def _not_rigid(interface: tc.RigidGeometry | None, to_points: np.ndarray, low: float, high: float,
               frequency: np.ndarray, density: np.ndarray) -> float | None:
    """The share of the interface points' mean square in the band that no rigid body explains; None
    where the points only just give the motions, or the matrix has no line in the band."""
    if interface is None:
        return None
    fit = tc.fit_rigid(interface)
    lines = (frequency >= low) & (frequency <= high)
    if fit.rank == len(interface.sensors) or not lines.any():
        return None
    moved = through(to_points[None], density[lines])
    left = through(fit.projector[None], moved)
    whole = float(np.real(np.einsum('kii->', moved)))
    return max(float(np.real(np.einsum('kii->', left))) / whole, 0.0) if whole > 0.0 else None


def _stretched(held: Mapping[str, Any], shapes: ShapesAt, high: float,
               allowed_db: float) -> list[str]:
    """What a modal band is stretched by, each in words; none of it stops the band."""
    out = []
    modes, gauges = count_of(held['mode_count'], 'mode'), count_of(held['channel_count'], 'gauge')
    if held['regularized'] is not None:
        out.append(f'the {gauges} do not resolve the {modes}, and a regularized fit of weight '
                   f'{held["regularized"]:g} was accepted')
    elif held['mode_count'] > shapes.room:
        out.append(f'{modes} for {gauges}: with a point left out there would be no one answer, so '
                   f'the fit cannot be checked whole. {count_of(shapes.room, "mode")} would leave '
                   'room for that')
    if held['look_alike']:
        out.append('the gauges hardly tell apart the modes at ' + first_few(
            [f'{hertz(one)} and {hertz(two)} (MAC {mac:.2f})' for one, two, mac in
             held['look_alike']], 'pairs'))
    last = float(shapes.modes.max())
    if high > last:
        out.append(f'the shapes end at a mode of {hertz(last)}, under the end of the band')
    if shapes.origin != 'model' and not (shapes.modes == 0.0).any():
        out.append('the shapes have no rigid-body modes, so on a structure that was free or softly '
                   'held the result is far off')
    if allowed_db > 0.0 and held['gain_at']:
        at, gain = max(held['gain_at'].items(), key=lambda each: each[1])
        if gain > ftl.gain_allowed(allowed_db):
            out.append(f'an error at the gauges is {gain:.3g} times as large at {at}')
    return out


#: said wherever a modal band's check with a gauge left out is reported
#: how what a map made says that its mapping was compared with nothing
NOT_CHECKED = 'not made, since nothing was compared with a measurement'
NOT_A_BOUND = ('Leaving a gauge out checks the map at the gauges; it does not bound the error at '
               'a point that carries none')


def check_said(conditions: Mapping[str, Any]) -> str:
    """How a modal band came out when each point of gauges was left out in turn, in words."""
    held = conditions.get('left_out_check') or {}
    status = held.get('status', ftl.UNCHECKED)
    if status == ftl.UNCHECKED:
        return 'not checked by leaving a gauge out: ' + (held.get('why') or 'nothing says it was')
    verdict = {ftl.PASS: 'passed', ftl.FAIL: 'failed', ftl.IN_PART: 'passed in part'}[status]
    said = (f'{verdict} with each point of gauges left out in turn, the worst '
            f'{held["worst_db"]:.2f} dB at {held["worst_gauge"]} against '
            f'{held["allowed_db"]:g} dB allowed')
    return said + (f', {first_few(held["not_judged"])} not judged' if held['not_judged'] else '')


@dataclass(frozen=True, eq=False)
class FrfsAt:
    """FRFs from one set of forces to the gauges and to the points asked for: the `lines`, each by its
    labels, and its values, (lines, DOFs, forces), all of one quantity; the `forces` by name; what
    they were `read` from; and the runs they are known to have been estimated from. With `responses`
    they are no FRFs but a run's own matrix, from each gauge in the place of each force. `simulated`
    where they say that they are of simulated records."""

    lines: np.ndarray
    gauges: tuple[str, ...]
    at_gauges: np.ndarray
    points: tuple[str, ...]
    at_points: np.ndarray
    forces: tuple[str, ...]
    read: str
    runs: tuple[str, ...] = ()
    responses: bool = False
    simulated: bool = False


def by_frfs(held: FrfsAt, targets: Sequence[str], low: float, high: float, *,
            interface: tc.RigidGeometry | None = None, inverse: str = '',
            truncation: float = TRUNCATION, weight: float = fm.WEIGHT) -> Reached:
    """The route through FRFs in one band: at each line the motion of the points that goes with a
    motion of the gauges, for the forces the FRFs are from (`core.frf_map.transmissibility`), and for
    the interface's motions the rigid body fitted to those points.

    Parameters
    ----------
    held : FrfsAt
        The FRFs; `points` in the order of `interface` where that is given.
    targets : sequence of str
        Labels of `held.points`, or motions of `MOTIONS` with `interface`.
    low, high : float
        The band, in Hz, within the lines of the FRFs.
    interface : table_coordinates.RigidGeometry, optional
        The interface points the FRFs have, about the component's reference point.
    inverse, truncation, weight
        As `frf_map.transmissibility` takes them.
    """
    # with the line on either side, so that the band is read whole between them
    first = max(int(np.searchsorted(held.lines, low, side='right')) - 1, 0)
    last = min(int(np.searchsorted(held.lines, high, side='left')), len(held.lines) - 1)
    at = slice(first, last + 1)
    made = (fm.from_responses if held.responses else fm.transmissibility)(
        held.at_gauges[at], held.at_points[at], inverse=inverse, truncation=truncation, weight=weight)
    return _by_lines(made, held.lines[at], held.gauges, held.points, targets, interface, {
        'read': held.read, 'gauges': list(held.gauges), 'forces': list(held.forces),
        'runs': list(held.runs), **({'from': 'responses'} if held.responses else {}),
        **({'simulated': True} if held.simulated else {})})


def _by_lines(made: fm.Carried, lines: np.ndarray, gauges: Sequence[str], points: Sequence[str],
              targets: Sequence[str], interface: tc.RigidGeometry | None,
              said: Mapping[str, Any]) -> Reached:
    """A map that is a matrix to a line, at the targets asked for, with what is known of it."""
    rows, missed = _rows_of(points, targets, interface, 'there is no FRF to it',
                            'the interface points there are FRFs to')
    octave_of = octaves(max(float(lines[0]), 1e-9), float(lines[-1])) if len(lines) > 1 else [
        (float(lines[0]), float(lines[0]))]
    by_octave = []
    for low, high in octave_of:
        here = (lines >= low) & (lines <= high)
        if here.any():
            worst = float(made.condition[here].max())
            by_octave.append({'low': low, 'high': high,
                              'condition': worst if math.isfinite(worst) else None,
                              'rank': [int(made.rank[here].min()), int(made.rank[here].max())]})
    conditions = {**said, 'line_count': len(lines), 'inverse': made.inverse, 'amount': made.amount,
                  'inverse_why': made.why, 'by_octave': by_octave}
    conditions['stretched'] = _short_of(conditions)
    return Reached(rows @ made.matrix, missed, conditions,
                   {'lines': np.asarray(lines, dtype=float), 'directions': made.directions})


def rank_of(held: Mapping[str, Any]) -> tuple[int, int]:
    """The fewest and the most directions a band by FRFs keeps at a line."""
    return (min(each['rank'][0] for each in held['by_octave']),
            max(each['rank'][1] for each in held['by_octave']))


def by_responses(held: Mapping[str, Any]) -> bool:
    """Whether a band by FRFs was estimated from a run's responses, with no drive signal."""
    return held.get('from') == 'responses'


#: what an estimate from responses alone is, said wherever one is used
RESPONSES_ALONE = ('No drive signal was read, so noise on the reference gauges makes it low, and it holds '
                   'only for the forces that run applied')


def _short_of(held: Mapping[str, Any]) -> list[str]:
    """What a band by FRFs is stretched by, each in words; none of it stops the band."""
    gauges, forces = len(held['gauges']), len(held['forces'])
    if by_responses(held):
        return []                               # it holds no force to be short of, and says so itself
    out = []
    if gauges < forces:
        out.append(f'{count_of(gauges, "gauge")} for {count_of(forces, "force")}: more than one set '
                   'of forces gives the gauges the same motion, and the smallest is taken')
    least = rank_of(held)[0]
    if least < min(gauges, forces):
        weak = [each for each in held['by_octave'] if each['rank'][0] < min(gauges, forces)]
        worst = [each['condition'] for each in weak]
        size = 'no finite value' if None in worst else f'{max(worst):.3g}'
        out.append(f'the gauges tell only {least} of {count_of(min(gauges, forces), "direction")} apart '
                   'at a line of ' + first_few([span_said(each['low'], each['high'])
                                                for each in weak], 'bands')
                   + f', where the condition reaches {size}: what the forces do in the others is '
                   + ('left out' if held['inverse'] == 'truncated' else 'held down'))
    return out


def frf_error(held: Mapping[str, Any]) -> str:
    """What is known of the error of a band by FRFs, by what it was made under."""
    low, high = rank_of(held)
    rank = f'{low}' if low == high else f'{low} to {high}'
    worst = [each['condition'] for each in held['by_octave']]
    size = 'of no finite value' if None in worst else f'up to {max(worst):.3g}'
    amount = f'{held["amount"]:g} of the largest singular value' + (
        ' squared' if held['inverse'] == 'tikhonov' else '')
    seen = ('' if by_responses(held) else f'{count_of(len(held["forces"]), "force")} seen by ') + count_of(
        len(held['gauges']), 'gauge')
    return (f'{seen}, '
            f'a rank of {rank} used at a condition {size}; {fm.INVERSES[held["inverse"]]} at {amount}, '
            f'{"as chosen" if held["inverse_why"] == "chosen" else "since " + held["inverse_why"]}'
            + (f'. {RESPONSES_ALONE}' if by_responses(held) else ''))


#: what a map by FRFs holds for, said wherever one is used
FORCES_ALONE = ('It holds for the structure and the mounting the FRFs are of, and for motion made by '
                'forces where theirs were')


#: the share of a field's motion at the gauges that a map by FRFs carries: from the higher the map is
#: suggested, and under the lower it is not. Both are this project's own, from its simulated study, and
#: neither decides whether a map may be used
SHARE_HIGH, SHARE_LOW = 0.9, 0.6
#: what is said wherever a share is given
SHARE_IS_NOT_PROOF = ('A high share does not show that the map is right: a force it does not know makes '
                      'motion inside its directions too')
#: what the study found, each side of its limits
_UNDER_LOW = ('In simulation a map with a share under 0.6 was more than 3 dB wrong at the interface in '
              'about nine bands in ten')
_OVER_HIGH = ('in simulation a map with a share of 0.9 or more beat a gauge used directly by 3 dB or more '
              'over the whole band, though not in every band')


def share_in(held: Mapping[str, Any], lines: np.ndarray, directions: np.ndarray, frequency: np.ndarray,
             density: np.ndarray) -> tuple[float | None, str]:
    """(how much of a field's power at the gauges lies in the directions a band's forces make there,
    over all of `frequency`; None with why it is not judged). `density` is at the band's gauges."""
    gauges = len(held['gauges'])
    most = int((np.abs(directions).max(axis=1) > 0.0).sum(axis=1).max())
    if gauges <= most or gauges < len(held['forces']):
        need = max(most, len(held['forces'])) if gauges < len(held['forces']) else most
        return None, (f'not judged: {count_of(gauges, "gauge")} for {need} independent forces, so '
                      'nothing at the gauges shows what the forces cannot make. It takes more gauges '
                      'than that')
    power, whole = fm.inside(lines, directions, frequency, density)
    width = np.gradient(frequency) if frequency.size > 1 else np.ones(1)
    total = float((whole * width).sum())
    if not total > 0.0:
        return None, 'not judged: the field has no level there'
    return float(np.clip((power * width).sum() / total, 0.0, 1.0)), ''


@dataclass(frozen=True, eq=False)
class LabAt:
    """A lab test's own matrix at the gauges and at the points asked for, each at the same `lines`; what
    it was `read` from; and the runs behind it. `simulated` where it says that it is."""

    lines: np.ndarray
    gauges: tuple[str, ...]
    at_gauges: np.ndarray
    points: tuple[str, ...]
    at_points: np.ndarray
    read: str
    runs: tuple[str, ...] = ()
    simulated: bool = False


#: what the lab's gauges are, and are not, said wherever they are used
LAB_ALONE = ('It is one unit and one test. Its coherence and its phase are the lab test\'s for every '
             'record, and nothing checks it at the component')
ONE_LAB_MATRIX = ('Every record shares the one lab matrix, so the scatter at the component is only that of '
                  'the level at the shared gauges, and a limit taken over the records understates it')


def by_lab(held: LabAt, targets: Sequence[str], low: float, high: float,
           interface: tc.RigidGeometry | None = None) -> Reached:
    """The lab's gauges taken directly in one band: what the lab test measured at the component, to be
    scaled to each field record by `lab_factor`. For the interface's motions it is the rigid body
    fitted to the interface points measured. Unlike the other routes its matrix is targets by targets."""
    first = max(int(np.searchsorted(held.lines, low, side='right')) - 1, 0)
    last = min(int(np.searchsorted(held.lines, high, side='left')), len(held.lines) - 1)
    at = slice(first, last + 1)
    rows, missed = _rows_of(held.points, targets, interface, 'the lab test has no gauge there',
                            'the interface points the lab test has')
    return Reached(through(rows[None], held.at_points[at]), missed, {
        'read': held.read, 'gauges': list(held.gauges), 'runs': list(held.runs),
        'points': list(held.points), 'line_count': last + 1 - first,
        **({'simulated': True} if held.simulated else {})},
        {'lines': np.asarray(held.lines[at], dtype=float), 'at_gauges': held.at_gauges[at]})


def _rows_of(points: Sequence[str], targets: Sequence[str], interface: tc.RigidGeometry | None,
             none: str, which: str) -> tuple[np.ndarray, dict[str, str]]:
    """(the targets from the points, why each other is not given): a point itself, or the rigid body
    fitted to them."""
    if interface is not None:
        fitted = rigid(interface, targets)
        return fitted.matrix, dict.fromkeys(fitted.missed, needs_gauges(interface, 'point', which))
    rows, missed = np.zeros((len(targets), len(points))), {}
    for k, target in enumerate(targets):
        if target in points:
            rows[k, list(points).index(target)] = 1.0
        else:
            missed[target] = none
    return rows, missed


def lab_factor(lines: np.ndarray, at_gauges: np.ndarray, frequency: np.ndarray, density: np.ndarray
               ) -> np.ndarray:
    """What a lab test's matrix is scaled by to stand for a field record: at each line the power of the
    record over that of the lab test, each summed over the gauges both have. One real factor for the whole
    matrix, so what it gives is a motion that can exist."""
    of_lab = fm.between_lines(lines, np.real(np.einsum('kgg->kg', at_gauges)), frequency).sum(axis=1)
    return np.real(np.einsum('kgg->k', density)) / of_lab


def lab_difference(held: Mapping[str, Any], lines: np.ndarray, at_gauges: np.ndarray,
                   frequency: np.ndarray, density: np.ndarray, over: Sequence[Any]
                   ) -> list[dict[str, Any]]:
    """How far a field record is from a lab test at the shared gauges, over each span of `over`:
    `level_db`, the record's level over the lab test's, over all of them; and what is left once the lab
    test is scaled to it line by line, `left_db` in level at the gauge `left_at` where it is most, and
    the `coherence` and `phase_deg` errors over the pairs, None where a matrix has no cross terms.
    `matches` is whether all of it is within this project's own limits, None with one gauge, which the
    scaling makes the same."""
    from .map_check import FAR_LEVEL_DB, compare, lines_in

    lab = fm.between_lines(lines, at_gauges, frequency)
    scaled = lab_factor(lines, at_gauges, frequency, density)[:, None, None] * lab
    apart = ~np.eye(len(held['gauges']), dtype=bool)
    crossed = all(np.abs(each[:, apart]).any() for each in (lab, density)) if apart.any() else False
    out = []
    width = np.gradient(frequency) if frequency.size > 1 else np.ones(1)
    for k, each in enumerate(compare(frequency, scaled, density, held['gauges'], over, LAB_MATCH_DB)):
        at = lines_in(frequency, over[k], k + 1 == len(over))
        power = [float((np.real(np.einsum('kgg->k', s[at])) * width[at]).sum()) for s in (density, lab)]
        level = 10.0 * math.log10(power[0] / power[1]) if min(power) > 0.0 else None
        coherence, phase = (each[name] if crossed else None
                            for name in ('coherence_error', 'phase_error_deg'))
        matches = None if len(held['gauges']) == 1 or level is None or each['worst_db'] is None else bool(
            each['worst_db'] <= LAB_MATCH_DB and abs(level) <= FAR_LEVEL_DB + 1e-6
            and (coherence is None or coherence <= LAB_MATCH_COHERENCE)
            and (phase is None or phase <= LAB_MATCH_DEG))
        out.append({'low': each['low'], 'high': each['high'], 'lab': held['read'], 'level_db': level,
                    'left_db': each['worst_db'], 'left_at': each['worst_point'] or '',
                    'coherence': coherence, 'phase_deg': phase, 'matches': matches})
    return out


def lab_findings(record: str, differences: Sequence[Mapping[str, Any]]) -> list[SpecifyFinding]:
    """A look with what one field record differs from the lab test by at the shared gauges
    (`ComponentMap.against_lab`), and where they do not match, that as a known difference."""
    from .map_check import runs, spans_said

    out = []
    for lab in dict.fromkeys(each['lab'] for each in differences):
        mine = [each for each in differences if each['lab'] == lab]
        off = [each for each in mine if not each['matches']]
        here = off or mine
        worst = max(here, key=lambda each: each['left_db'] or 0.0)
        levels = [each['level_db'] for each in here if each['level_db'] is not None]
        said = []
        if levels:
            said.append(f'{record} is {_ends(levels, "+.1f")} dB from {lab}')
        if worst['left_db'] is not None and worst['left_at'] and worst['matches'] is not None:
            said.append(f'once that is taken out, up to {worst["left_db"]:.2g} dB is left at '
                        f'{worst["left_at"]}')
        for key, what, form in (('coherence', 'in coherence', '.2g'), ('phase_deg', 'degrees in phase', '.2g')):
            values = [each[key] for each in here if each[key] is not None]
            if values:
                said.append(f'{max(values):{form}} {what}')
        if all(each['matches'] is None for each in here):
            said.append('there is nothing at the shared gauges to say whether the two match')
        words = f'At the shared gauges, {spans_said(here)}, {", ".join(said)}'
        verdict = ('This is a known difference' if off else 'They match there within what this project '
                   'asks, which is not a check at the component')
        out.append(SpecifyFinding.of(
            'lab_gauges_difference', record_name=record, bands=tuple(runs(here)),
            channel_name=worst['left_at'], measured=worst['left_db'], unit='dB',
            measure='left at a shared gauge, at worst', limit=LAB_MATCH_DB, facts={'lab': lab},
            effect=f'{words}. {verdict}.',
            details={'known_difference': bool(off),
                     'sheet': f'{"Known difference. " if off else ""}{words}. {verdict}.'}))
    return out


def _ends(values: Sequence[float], form: str) -> str:
    low, high = (format(each, form) for each in (min(values), max(values)))
    return low if low == high else f'{low} to {high}'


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
        and `basis` for a stated band, `why` for a band suggested, and `chosen`, who chose the
        route.
    made_from : iterable of mapping
        Each object read: `as` (the component, the region, the geometry, the shapes or the check),
        `name` and `sha256`.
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
    made_with : mapping, optional
        The params it was made with, from which it is made again when what it was made from
        changes; empty where nothing says.
    """

    def __init__(self, kind: str, inputs: Iterable[str], targets: Iterable[str],
                 bands: Iterable[Mapping[str, Any]], *,
                 made_from: Iterable[Mapping[str, str]] = (),
                 reference_point: Sequence[float] | None = None,
                 left_out: Mapping[str, str] | None = None, elastic: Elastic | None = None,
                 chosen: Mapping[str, Any] | None = None, notes: str = '',
                 made_with: Mapping[str, Any] | None = None) -> None:
        if kind not in TARGETS:
            raise ValueError(f'the targets are one of {", ".join(TARGETS)}, not {kind!r}')
        self.kind: str = kind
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
        self.made_with: dict[str, Any] = plain(made_with or {})
        #: each check of it against a measurement (`core.map_check`), in the order they were made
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
               'why': text(given.get('why') or ''),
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
        across = self.targets if route == 'lab' else self.inputs
        if matrix.ndim not in (2, 3) or matrix.shape[-2:] != (len(self.targets), len(across)):
            raise ValueError(f'the matrix of {span_said(low, high)} is {matrix.shape}, not '
                             f'{len(self.targets)} targets by {len(across)} '
                             + ('targets' if route == 'lab' else 'inputs'))
        if not np.isfinite(matrix).all():
            raise ValueError(f'the matrix of {span_said(low, high)} holds a value that is not a '
                             'number')
        matrix.flags.writeable = False
        out['matrix'] = matrix
        for name in BESIDE:
            array = given.get(name)
            if array is None:
                continue
            held = np.array(array, dtype=complex if np.iscomplexobj(array) else float) + 0.0
            whole = {'lines': (len(matrix),), 'directions': (len(matrix), len(self.inputs)),
                     'at_gauges': (len(matrix), len(self.inputs), len(self.inputs))}[name]
            if matrix.ndim != 3 or held.shape[:len(whole)] != whole or not np.isfinite(held).all():
                raise ValueError(f'the {name} of {span_said(low, high)} do not go with its matrix')
            held.flags.writeable = False
            out[name] = held
        if any(name not in out for name in _HOLDS.get(route, ())):
            raise ValueError(f'{span_said(low, high)} is a matrix to a line, and holds no lines of it')
        if 'lines' in out and (np.diff(out['lines']) <= 0.0).any():
            raise ValueError(f'the lines of {span_said(low, high)} do not go up')
        return out

    # ---- what it gives ------------------------------------------------------

    def band_of(self, frequency: Any) -> np.ndarray:
        """The band each line is in, -1 for none. A line two bands meet at is the upper one's, and
        the last line of a band with none above it is that band's. A line past those a band by
        FRFs holds is in none."""
        f = np.asarray(frequency, dtype=float)
        out = np.full(f.shape, -1)
        for k, each in enumerate(self.bands):
            top = np.inf if each['high'] is None else each['high']
            out[(f >= each['low']) & (f < top)] = k
        for k, each in enumerate(self.bands):
            out[(out < 0) & (f == (np.inf if each['high'] is None else each['high']))] = k
        for k, each in enumerate(self.bands):
            if 'lines' in each:
                out[(out == k) & ~fm.within(each['lines'], f)] = -1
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
            diagonal with no cross terms, in a zone's band its gauges' highest, and by the lab's gauges the
            lab test's own at the level of this one. A line in no
            band is left out, and said.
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
            if each['route'] == 'zone':
                out[at] = ftl.levels_alone(self._zone_levels(each['matrix'], s[at]))
                continue
            matrix = each['matrix']
            if each['route'] == 'lab':
                factor = lab_factor(each['lines'], *self._shared(each, f[at], s[at]))
                out[at] = factor[:, None, None] * fm.between_lines(each['lines'], matrix, f[at])
                continue
            if 'lines' in each:
                out[at] = through(fm.between_lines(each['lines'], matrix, f[at]), s[at])
                continue
            if matrix.ndim == 3 and len(matrix) != at.size:
                raise ValueError(f'the map holds {count_of(len(matrix), "line")} in '
                                 f'{span_said(each["low"], each["high"])} and the matrix has '
                                 f'{at.size}')
            out[at] = through(matrix if matrix.ndim == 3 else matrix[None], s[at])
        kept = np.flatnonzero(band >= 0)
        return Applied(f[kept], out[kept], kept, band[kept], self._outside(f, band))

    def _shared(self, band: Mapping[str, Any], frequency: np.ndarray, density: np.ndarray
                ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(the lab test's matrix, the lines of a field record, its matrix), both at the gauges the lab
        test has alone: the map's other bands may read more."""
        pick = [self.inputs.index(name) for name in band['conditions']['gauges']]
        return band['at_gauges'][:, pick][:, :, pick], frequency, density[:, pick][:, :, pick]

    def _zone_levels(self, matrix: np.ndarray, density: np.ndarray) -> np.ndarray:
        """The level a zone's band gives each target at each line (`zone`)."""
        levels = np.real(np.einsum('kii->ki', density))
        turned = np.real(np.einsum('kii->ki', through(matrix[None], density)))
        return np.stack([levels[:, matrix[row] != 0.0].max(axis=1)
                         if quantity_of(target) == 'acceleration' else turned[:, row]
                         for row, target in enumerate(self.targets)], axis=1)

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
        past = np.zeros(f.size, dtype=bool)
        for each in self.bands:
            if 'lines' in each:
                top = np.inf if each['high'] is None else each['high']
                past |= (f >= each['low']) & (f <= top) & ~fm.within(each['lines'], f)
        return [f'{hertz(f[run[0]], f[run[-1]]) if run.size > 1 else hertz(f[run[0]])} is ' + (
            'past the lines the map holds, and nothing is extrapolated' if past[run].all() else
            'in no band of the map') + f': {count_of(run.size, "line")} left out' for run in runs]

    def past(self, band: Mapping[str, Any], top: float | None = None) -> str:
        """How far a rigid band goes over what is suggested, in words, for a source that ends at
        `top` Hz, and what a modal one or one by FRFs is stretched by; '' for one that is not, and for another
        route."""
        if band['route'] in ('modal', *BY_FRFS):
            return '; '.join(band['conditions'].get('stretched') or ())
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

    def _holds(self, band: Mapping[str, Any], start: float, end: float | None) -> bool:
        """Whether a band gives anything from `start` to `end` Hz: where the two are one line, whether
        the line is its own and not that of the band it meets there."""
        if end is None or end != start:
            return end is None or end > start
        k = int(self.band_of([start])[0])
        return k >= 0 and self.bands[k] is band

    def reached(self, top: float | None = None, low: float | None = None) -> str:
        """Which route reached each band, for the mark of what the map made of a source from `low`
        to `top` Hz; '' where every band is direct, whose values are the gauges' own."""
        said = []
        for each in self.bands:
            start = max(each['low'], low or 0.0)
            end = min((x for x in (each['high'], top) if x is not None), default=None)
            if each['route'] in REACHED_WORDS and self._holds(each, start, end):
                words = reached_words(each)
                if each['route'] == 'stated' and all('factor' in term for term in each['stated']):
                    words = 'a stated factor'
                if each['route'] == 'modal':
                    origin = each['conditions'].get('shapes_from')
                    words += f' ({SHAPES_OF.get(origin, SHAPES_OF[""])})'
                begins = ('carried through ' if each['route'] in BY_FRFS else
                          '' if each['route'] == 'lab' else REACHED)
                said.append(f'{begins}{words} {span_said(start, end)}')
        return ', '.join(said)

    def checked(self, top: float | None = None, low: float | None = None) -> str:
        """How each modal band came out with a gauge left out, for a source from `low` to `top` Hz;
        '' where no band there is modal."""
        said = []
        for each in self.bands:
            start = max(each['low'], low or 0.0)
            end = min((x for x in (each['high'], top) if x is not None), default=None)
            if each['route'] == 'modal' and self._holds(each, start, end):
                said.append(f'{span_said(start, end)} {check_said(each["conditions"])}')
        return '; '.join(said)

    def changed_since(self, objects: Mapping[str, Any]) -> list[str]:
        """The objects it was made from, or a check of it was made with, that are not in the
        project as they were, each once."""
        return list(dict.fromkeys(each['name'] for each in self._behind() if each['name'] not in objects
                                  or content_hash(objects[each['name']]) != each['sha256']))

    def out_of_date(self, objects: Mapping[str, Any]) -> dict[str, str]:
        """{name: why} of the objects it was made from, or a check of it was made with, that are as
        they were and are out of date themselves: FRFs whose recording changed and that nobody
        computed again. Making the map again changes nothing until they are."""
        from .derivation import stale_in

        behind = getattr(objects, 'stale_behind', lambda _names: {})
        out: dict[str, str] = {}
        for name in dict.fromkeys(each['name'] for each in self._behind()):
            if name not in objects:
                continue
            said = [why if each == name else f'{each}, which it was computed from, is out of date: {why}'
                    for each, why in behind([name]).items()] or stale_in(objects, name)
            if said:
                out[name] = said[0].rstrip('.')
        return out

    def _behind(self) -> list[dict[str, str]]:
        """Each object read by the map or by a check of it."""
        return [*self.made_from, *(each for check in self.checks
                                   for each in (check['with'], check['fitted_on']) if each)]

    def add_check(self, check: Mapping[str, Any]) -> None:
        """Hold a check of the map against a measurement (`project.check_component_map`). It is part
        of what the map says, so its hash changes."""
        self.checks.append(_checked(check))

    def _checks_here(self, low: float | None, top: float | None
                     ) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
        """The last check with each matrix, with its bands from `low` to `top` Hz."""
        last = {each['with']['name']: each for each in self.checks}
        out = [(each, [band for band in each['bands'] if (top is None or band['low'] < top)
                       and (low is None or band['high'] > low)]) for each in last.values()]
        return [(each, here) for each, here in out if here]

    def lab_said(self, top: float | None = None, low: float | None = None) -> str:
        """How the map came out against the lab tests it was checked with, for a source from `low` to
        `top` Hz; '' where it was not."""
        from .map_check import verdict

        said = []
        for each, here in self._checks_here(low, top):
            status, words = verdict(here, each['allowed_db'])
            if status != 'not judged':
                said.append(f'against {each["with"]["name"]}: {words[0].lower()}{words[1:]}' + (
                    ', on the data the map was fitted to' if each['own_data'] else
                    ', which the map was chosen by' if each['chosen_on_it'] else ''))
        return '; '.join(said)

    def findings(self, name: str, low: float | None = None, top: float | None = None
                 ) -> list[SpecifyFinding]:
        """What the use of the map from `low` to `top` Hz rests on, each a look or a note and none
        of them a stop; `name` is the map's in the project. `details['sheet']` of each is the
        sentence for a specification's assumptions and known differences."""
        return [*self._of_checks(name, low, top), *self._of_cover(name, low, top),
                *self._of_gaps(name, low, top), *self._of_bands(name, low, top)]

    def gaps(self) -> list[tuple[float, float]]:
        """The spans between two bands that no band takes, Hz."""
        return [(below['high'], above['low']) for below, above in pairwise(self.bands)
                if above['low'] > below['high']]

    def _of_gaps(self, name: str, low: float | None, top: float | None) -> list[SpecifyFinding]:
        """The use of a map across a span between two of its bands."""
        from .map_check import spans_said

        # a source that begins or ends in one has nothing drawn across it
        gone = [(a, b) for a, b in self.gaps() if (low is None or low < a) and (top is None or top > b)]
        if not gone:
            return []
        said = spans_said([{'low': a, 'high': b} for a, b in gone])
        return [SpecifyFinding.of(
            'band_with_no_route', record_name=name, bands=tuple(gone),
            effect='The level there is drawn between the bands beside it, and nothing measured or modeled '
                   'gives it. A resonance there would not show.',
            details={'sheet': f'The map to the component has no route in {said}. The level there is drawn '
                              'between the bands beside it, and nothing measured or modeled gives it.'})]

    def _of_cover(self, name: str, low: float | None, top: float | None) -> list[SpecifyFinding]:
        """What no lab test showed of the use of the map: at the component at all, or past its band."""
        from .map_check import runs, spans_said

        used = [(max(each['low'], low or 0.0), min((x for x in (each['high'], top) if x is not None),
                                                   default=math.inf), each) for each in self.bands]
        # a gauge at the target needs no check, and a stated level and the lab's own are said as such
        used = [each for each in used if each[0] < each[1]
                and each[2]['route'] not in ('direct', 'stated', 'lab')]
        if not used:
            return []
        out, checks = [], [(check, here) for check, here in self._checks_here(low, top) if check['points']]
        if checks:
            covered = [(min(each['low'] for each in here), max(each['high'] for each in here))
                       for _check, here in checks]
            past = _left_of(used, covered)
            lab = [check['with']['name'] for check, _here in checks]
            why = 'it was checked at the component ' + spans_said(
                [{'low': a, 'high': b} for a, b in sorted(covered)])
        else:
            said = spans_said([{'low': a, 'high': None if b == math.inf else b} for a, b, _band in used])
            words = (f'No lab test checked the map at the component, {said}: how far its levels there are '
                     'from the true ones was not measured')
            out.append(SpecifyFinding.of(
                'map_not_at_component', record_name=name, bands=tuple(
                    (a, b) for a, b, _band in used if b < math.inf),
                facts={'checked_with': [check['with']['name'] for check in self.checks]},
                effect='How far its levels there are from the true ones was not measured. A gauge left out '
                       'of a fit is on the structure, not on the component.',
                details={'sheet': f'{words}.'}))
            # a test's shapes are of the band its modes were found in, which is all they hold of it
            past, lab, modes = [], [], None
            for each in used:
                held = each[2]['conditions']
                if each[2]['route'] == 'modal' and held.get('shapes_from') == 'test' and held.get('shapes_hz'):
                    modes = held['shapes_hz']
                    past += _left_of([each], [(modes[0] / SHAPES_PAST, modes[1] * SHAPES_PAST)])
                    lab = [(self.read('shapes') or {'name': 'the shapes'})['name']]
            why = modes and f'the modes of its shapes are at {modes[0]:.4g} to {modes[1]:.4g} Hz'
        past = [each for each in past if each[1] < math.inf]
        if past:
            words = (f'The map is used {spans_said([{"low": a, "high": b} for a, b in past])}, which the '
                     f'lab test did not cover: {why}')
            out.append(SpecifyFinding.of(
                'outside_lab_band', record_name=name,
                bands=tuple(runs([{'low': a, 'high': b} for a, b in past])), facts={'lab_test': lab},
                effect=f'{why[0].upper()}{why[1:]}, and nothing measured says how the map does past that.',
                details={'sheet': f'{words}.'}))
        return out

    def _of_checks(self, name: str, low: float | None, top: float | None) -> list[SpecifyFinding]:
        from .map_check import FAR_LEVEL_DB, runs, spans_said, worst_of

        out = []
        for check, here in self._checks_here(low, top):
            lab, bad = check['with']['name'], [each for each in here if each['holds'] is False]
            worst = worst_of(bad)
            if worst is not None:
                out.append(SpecifyFinding.of(
                    'map_check_failed', record_name=name, channel_name=worst['worst_point'],
                    bands=tuple(runs(bad)), measured=worst['worst_db'], unit='dB',
                    measure='at worst', limit=check['allowed_db'],
                    effect=f'Held against {lab}, the map is this far from what was measured there.',
                    facts={'checked_with': lab},
                    details={'sheet': (
                        f'In {spans_said(bad)} the map to the component differed from a lab test by '
                        f'up to {worst["worst_db"]:.3g} dB, at {worst["worst_point"]}.')}))
            for kind, on, effect, sheet in (
                    ('map_checked_on_own_data', check['own_data'],
                     (f'The map was fitted to {lab} and then checked with it, so the check says little '
                     'of any other run.'),
                     ('The map to the component was checked on the data it was made from, and with no '
                     'other run.')),
                    ('map_chosen_on_check', check['chosen_on_it'],
                     (f'{lab} was used to choose the routes of the map, so its check with it is not '
                     'independent.'),
                     ('The lab test that checks the map to the component was also used to choose its '
                     'routes.'))):
                if on:
                    out.append(SpecifyFinding.of(kind, record_name=name, effect=effect,
                                                 facts={'checked_with': lab},
                                                 details={'sheet': sheet}))
            far = max((each for each in check['levels'] if abs(each['median_db']) > FAR_LEVEL_DB),
                      key=lambda each: abs(each['median_db']), default=None)
            if far is not None:
                over = 'over' if far['median_db'] > 0.0 else 'under'
                words = (f'{lab} was run {abs(far["median_db"]):.3g} dB {over} {far["record"]} at the '
                         'gauges both have')
                out.append(SpecifyFinding.of(
                    'map_level_differs', record_name=name, measured=far['median_db'], unit='dB',
                    measure='lab test over the field record, the median gauge', limit=FAR_LEVEL_DB,
                    bands=((far['low'], far['high']),),
                    facts={'checked_with': lab, 'field': far['record']},
                    effect=f'{lab} is another condition than {far["record"]}. Damping and joints change '
                    'with level, so what holds at one may not hold at the other.',
                    details={'known_difference': True, 'sheet': (
                        f'Known difference. {words}, so the map was checked at another level than the '
                        'data\'s.')}))
        return out

    def _seen_at_component(self, low: float, high: float | None) -> bool:
        """Whether a lab test was held against the map at the component over all of a band."""
        return high is not None and any(
            check['points'] and min(each['low'] for each in here) <= low
            and max(each['high'] for each in here) >= high for check, here in self._checks_here(low, high))

    def _of_bands(self, name: str, low: float | None, top: float | None) -> list[SpecifyFinding]:
        out = []
        for each in self.bands:
            start = max(each['low'], low or 0.0)
            end = min((x for x in (each['high'], top) if x is not None), default=None)
            if not self._holds(each, start, end):
                continue
            said, held = span_said(start, end), each['conditions']
            place = {'record_name': name, 'bands': () if end is None else ((start, end),)}
            if each['route'] == 'rigid' and self.elastic is not None and self.past(each, top):
                limit = self.elastic.holds_to
                out.append(SpecifyFinding.of(
                    'rigid_band_past', **place, measured=end, unit='Hz', measure='at its end',
                    limit=limit, effect='Past the band suggested, the structure between the gauges '
                    'and the interface may bend, and a rigid body does not.',
                    details={'sheet': (
                        f'The interface is taken to move as one rigid body with the gauges, {said}, '
                        f'past the {hertz(limit)} suggested by the first elastic mode.')}))
            if each['route'] == 'rigid' and self.elastic is None and not self._seen_at_component(start, end):
                out.append(SpecifyFinding.of(
                    'rigid_band_not_judged', **place, effect='No first elastic mode was given, so nothing '
                    'says how far up the structure moves as one. Past it a rigid body can be far off.',
                    details={'sheet': (
                        f'The interface is taken to move as one rigid body with the gauges, {said}. The '
                        'first elastic mode of the structure is not known, so how far up that holds was '
                        'not judged.')}))
            reach = held.get('reach') if each['route'] == 'rigid' else None
            if reach is not None and reach > REACH_STUDIED:
                out.append(SpecifyFinding.of(
                    'rigid_reach_past_studied', **place, measured=reach,
                    measure='times the gauges\' spread from their center to the interface\'s',
                    limit=REACH_STUDIED, effect='What is known of the error past this reach is from '
                    'one family of structures, in simulation.',
                    details={'sheet': (
                        f'The interface is {reach:.2g} times the gauges\' spread from them. Past '
                        f'{REACH_STUDIED:g} only one family of structures was simulated.')}))
            if cut := held.get('cut'):
                words = (f'The band {span_said(*cut["asked"])} was asked of what holds '
                         f'{span_said(*cut["holds"])}, so the map gives nothing in the rest of it')
                out.append(SpecifyFinding.of(
                    'band_cut_to_data', **place, facts={'asked': cut['asked'], 'holds': cut['holds']},
                    effect=f'{words}.', details={'sheet': f'{words}.'}))
            if each['route'] in LEVEL_ALONE:
                what = ('the highest level of the region\'s gauges, with no coherence between '
                        'targets' if each['route'] == 'zone' else 'the level of the nearest gauge')
                shared = [] if each['route'] == 'zone' else self._sharing(each)
                alike = '' if not shared else (
                    f' {" and ".join(shared)}, so the coherence of 1 between them there is from the map '
                    'and was not measured.')
                out.append(SpecifyFinding.of(
                    'rests_on_level_alone', **place, facts={'route': each['route']},
                    effect=f'The component takes {what} there. How the structure carries the motion '
                    f'from the gauges to the component is not in it.{alike}',
                    details={'sheet': (
                        f'The component\'s levels, {said}, are taken as {what}: no map of the '
                        f'structure between them was used there.{alike}')}))
            if each['route'] in BY_FRFS:
                out += self._of_frfs(each, said, place)
            if each['route'] == 'lab':
                out += self._of_lab(each, said, place)
            if each['route'] == 'modal':
                status = (held.get('left_out_check') or {}).get('status', ftl.UNCHECKED)
                if status != ftl.PASS:
                    out.append(SpecifyFinding.of(
                        'modal_band_not_checked', **place, facts={'status': str(status)},
                        effect=f'{check_said(held)[0].upper()}{check_said(held)[1:]}.',
                        details={'sheet': (
                            f'The component\'s motion, {said}, is from mode shapes: '
                            f'{check_said(held)}.')}))
        return out

    def _sharing(self, band: Mapping[str, Any]) -> list[str]:
        """The targets that take one gauge as it is, in words, for each gauge more than one takes."""
        takes = np.abs(np.asarray(band['matrix'])) > 0
        return [f'{first_few([self.targets[k] for k in np.flatnonzero(column)], "points")} take one gauge, {gauge}'
                for gauge, column in zip(self.inputs, takes.T, strict=True) if column.sum() > 1]

    def _of_frfs(self, band: Mapping[str, Any], said: str, place: Mapping[str, Any]
                 ) -> list[SpecifyFinding]:
        """What the use of a band by FRFs rests on, and what it is stretched by."""
        held = band['conditions']
        alone = by_responses(held)
        what = (f'is carried through {reached_words(band)}, {held["read"]}, from '
                + ('its responses alone' if alone else count_of(len(held['forces']), 'force'))
                + (', and is a model\'s prediction' if band['route'] == 'predicted' else ''))
        out = [SpecifyFinding.of(
            'rests_on_frf_map', **place, facts={'route': band['route'], 'frfs': held['read']},
            effect=f'The motion {what}. {FORCES_ALONE}.',
            details={'sheet': f'The component\'s motion, {said}, {what}. {FORCES_ALONE}.'})]
        if alone:
            out.append(SpecifyFinding.of(
                'response_only_map', **place, facts={'route': band['route'], 'frfs': held['read']},
                effect=f'{RESPONSES_ALONE}.',
                details={'sheet': (
                    f'The map from the gauges to the component, {said}, was estimated from the responses '
                    f'of {held["read"]}. {RESPONSES_ALONE}.')}))
        if held['stretched']:
            words = '; '.join(held['stretched'])
            out.append(SpecifyFinding.of(
                'frf_map_stretched', **place, facts={'route': band['route'], 'frfs': held['read']},
                effect=f'{words[0].upper()}{words[1:]}.',
                details={'sheet': (
                    f'The map from the gauges to the component, {said}, is stretched: {words}.')}))
        return out

    def shares(self, frequency: Any, density: Any) -> list[dict[str, Any]]:
        """How much of a field record's motion at the gauges each band by FRFs carries, an octave at a
        time: `low`, `high`, `route`, `frfs`, and `share`, None with `why`. As `apply` takes its
        arguments."""
        from .map_check import lines_in, spans

        f, s = np.asarray(frequency, dtype=float), np.asarray(density, dtype=complex)
        band, out = self.band_of(f), []
        for k, each in enumerate(self.bands):
            if each['route'] not in BY_FRFS or not (band == k).any():
                continue
            pick = [self.inputs.index(name) for name in each['conditions']['gauges']]
            here = band == k
            over = spans(f[here], [each], np.zeros(int(here.sum()), dtype=int))
            for j, span in enumerate(over):
                at = np.flatnonzero(here)[lines_in(f[here], span, j + 1 == len(over))]
                share, why = share_in(each['conditions'], each['lines'], each['directions'][:, pick],
                                      f[at], s[at][:, pick][:, :, pick])
                out.append({'low': span.low, 'high': span.high, 'route': each['route'],
                            'frfs': each['conditions']['read'], 'share': share, 'why': why})
        return out

    def _of_lab(self, band: Mapping[str, Any], said: str, place: Mapping[str, Any]
                ) -> list[SpecifyFinding]:
        """What the use of the lab's own gauges rests on."""
        lab = band['conditions']['read']
        facts = {'lab': lab}
        got = f'gives at the component, {OF_SIMULATED},' if of_simulated(band) else 'measured at the component'
        stands = (f'the matrix {lab} {got} stands in for the field\'s, at the level of '
                  'each field record')
        return [
            SpecifyFinding.of(
                'lab_gauges_stand_in', **place, facts=facts,
                effect=f'{stands[0].upper()}{stands[1:]}. {LAB_ALONE}.',
                details={'sheet': f'{said[0].upper()}{said[1:]}, {stands}. {LAB_ALONE}.'}),
            SpecifyFinding.of(
                'lab_gauges_one_matrix', **place, facts=facts,
                effect=f'{ONE_LAB_MATRIX}.',
                details={'sheet': f'{said[0].upper()}{said[1:]}: {ONE_LAB_MATRIX[0].lower()}'
                                  f'{ONE_LAB_MATRIX[1:]}.'})]

    def against_lab(self, frequency: Any, density: Any) -> list[dict[str, Any]]:
        """How far a field record is from the lab test at the gauges both have, an octave at a time of
        each band by the lab's gauges (`lab_difference`). As `apply` takes its arguments."""
        from .map_check import spans

        f, s = np.asarray(frequency, dtype=float), np.asarray(density, dtype=complex)
        band, out = self.band_of(f), []
        for k, each in enumerate(self.bands):
            here = band == k
            if each['route'] != 'lab' or not here.any():
                continue
            over = spans(f[here], [each], np.zeros(int(here.sum()), dtype=int))
            out += lab_difference(each['conditions'], each['lines'], *self._shared(each, f[here], s[here]),
                                  over)
        return out

    # ---- the project's side -------------------------------------------------

    def read(self, role: str) -> dict[str, str] | None:
        """What it was made from in a role ('component', 'region', 'geometry', 'shapes'), or
        what a modal band was checked with ('check')."""
        return next((each for each in self.made_from if each['as'] == role), None)

    def rename_source(self, old: str, new: str) -> None:
        """Follow an object renamed in the project (`project.retarget`)."""
        for each in self.made_from:
            if each['name'] == old:
                each['name'] = new
        for each in self.bands:
            held = each['conditions']
            if held.get('read') == old:
                held['read'] = new
            if old in held.get('runs', ()):
                held['runs'] = [new if name == old else name for name in held['runs']]
        for asked in (self.made_with, *(check.get('made_with') or {} for check in self.checks)):
            for key in _NAMING:
                if key in asked:
                    asked[key] = '\n'.join(new if each == old else each
                                           for each in asked[key].split('\n'))
        for check in self.checks:
            for each in (check['with'], check['fitted_on'] or {}):
                if each.get('name') == old:
                    each['name'] = new

    def arrays(self) -> dict[str, np.ndarray]:
        """The matrices and what is beside them, each under the name its band gives it in
        `as_dict`."""
        return {f'{name}_{k}': each[name] for k, each in enumerate(self.bands)
                for name in ('matrix', *BESIDE) if each.get(name) is not None}

    def as_dict(self) -> dict[str, Any]:
        """What it says as a file holds it, a matrix by its name in `arrays` and its SHA-256."""
        bands = [{**{key: value for key, value in each.items() if key not in BESIDE},
                  'matrix': None if each['matrix'] is None else f'matrix_{k}',
                  'matrix_sha256': '' if each['matrix'] is None else _array_digest(each['matrix']),
                  **({'beside': {name: {'array': f'{name}_{k}', 'sha256': _array_digest(each[name])}
                                 for name in BESIDE if name in each}} if 'lines' in each else {})}
                 for k, each in enumerate(self.bands)]
        return copy.deepcopy({
            'format': MAP_FORMAT, 'notes': self.notes, 'made_from': self.made_from,
            'kind': self.kind, 'reference_point': self.reference_point, 'inputs': self.inputs,
            'targets': self.targets, 'left_out': self.left_out,
            'elastic': None if self.elastic is None else {
                'hz': self.elastic.hz, 'source': self.elastic.source},
            'bands': bands, 'checks': self.checks, 'chosen': self.chosen,
            **({'made_with': self.made_with} if self.made_with else {})})

    @classmethod
    def from_dict(cls, held: Mapping[str, Any], arrays: Mapping[str, Any]) -> ComponentMap:
        """The map a file holds, with its matrices; ValueError, in words, for one this version
        cannot hold, and for a matrix that is not the one it says it holds."""
        from ..io.refusals import form_words
        from ..io.strict_json import ABOVE_ZERO, ANY, NUMBER, TEXT, Maybe
        try:
            _read(held, MAP_FORMAT, {
                'notes': TEXT, 'made_from': [{'as': TEXT, 'name': TEXT, 'sha256': TEXT}],
                'kind': TEXT, 'reference_point': Maybe([NUMBER]), 'inputs': [TEXT],
                'targets': [TEXT], 'made_with?': {'*': ANY}, 'left_out': {'*': TEXT}, 'elastic': Maybe({'hz': ABOVE_ZERO, 'source': TEXT}),
                'bands': [{'low': NUMBER, 'high': Maybe(NUMBER), 'route': TEXT,
                           'matrix': Maybe(TEXT), 'matrix_sha256': TEXT, 'basis': TEXT, 'why?': TEXT,
                           'beside?': {'*': {'array': TEXT, 'sha256': TEXT}},
                           'chosen': {'by': TEXT}}]},
                _MEMBERS, 'the map')
            elastic = held['elastic']
            if elastic is not None and elastic['source'] not in ('measured', 'test', 'estimate', 'model'):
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
                beside = each.get('beside') or {}
                _known(beside, BESIDE, 'what a band of the map holds')
                for what, one in beside.items():
                    if one['array'] not in arrays or _array_digest(
                            np.asarray(arrays[one['array']])) != one['sha256']:
                        raise ValueError(f'the {what} of {span_said(each["low"], each["high"])} are '
                                         'not those the map says it holds')
                bands.append({**each, 'matrix': None if name is None else arrays[name],
                              **{what: arrays[one['array']] for what, one in beside.items()}})
            out = cls(held['kind'], held['inputs'], held['targets'], bands,
                      made_from=held['made_from'], reference_point=held['reference_point'],
                      left_out=held['left_out'],
                      elastic=None if elastic is None else Elastic(float(elastic['hz']),
                                                                   elastic['source']),
                      chosen=held['chosen'], notes=held['notes'],
                      made_with=held.get('made_with'))
            out.checks = [_checked(each) for each in held['checks']]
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


def share_findings(record: str, shares: Sequence[Mapping[str, Any]]) -> list[SpecifyFinding]:
    """What the shares of one field record (`ComponentMap.shares`) leave to know, each a look or a note:
    where the map is incomplete, what a share that is high does not show, and where none is judged."""
    from .map_check import runs, spans_said

    out = []
    for route, frfs in dict.fromkeys((each['route'], each['frfs']) for each in shares):
        mine = [each for each in shares if (each['route'], each['frfs']) == (route, frfs)]
        facts = {'route': route, 'frfs': frfs}
        judged = [each for each in mine if each['share'] is not None]
        for kind, here in (('field_outside_map', [x for x in judged if x['share'] < SHARE_HIGH]),
                           ('field_share', [x for x in judged if x['share'] >= SHARE_HIGH]),
                           ('field_share_not_judged', [x for x in mine if x['share'] is None])):
            if not here:
                continue
            at = spans_said(here)
            place = {'record_name': record, 'bands': tuple(runs(here)), 'facts': facts}
            if kind == 'field_share_not_judged':
                why = here[0]['why']
                out.append(SpecifyFinding.of(
                    kind, **place, effect=f'How much of the field the map carries is {why}.',
                    details={'sheet': f'How much of the motion of {record} the map carries, {at}, is '
                                      f'{why}.'}))
                continue
            least = min(each['share'] for each in here)
            said = (f'{least:.2f} of the motion of {record} at the reference gauges, at the least, is '
                    'motion the forces of the map can make')
            more = ('. The rest is not in what is given at the component, so the map is incomplete'
                    + (f'. {_UNDER_LOW}' if least < SHARE_LOW else '')) if kind == 'field_outside_map' \
                else ''
            out.append(SpecifyFinding.of(
                kind, **place, measured=least, measure='of the field\'s motion, at the least',
                limit=SHARE_HIGH, effect=f'{said}{more}. {SHARE_IS_NOT_PROOF}.',
                details={'sheet': f'{at[0].upper()}{at[1:]}, {said}{more}. {SHARE_IS_NOT_PROOF}.'}))
    return out


def _checked(check: Mapping[str, Any]) -> dict[str, Any]:
    """A check of a map as it is held, or refused in words."""
    from ..io.strict_json import ANY, FLAG, NUMBER, TEXT, Maybe, of_form

    of = {'name': TEXT, 'sha256': TEXT}
    form = {'with': of, 'fitted_on': Maybe(of), 'allowed_db': NUMBER, 'status': TEXT,
            'verdict': TEXT, 'rests_on': TEXT, 'own_data': FLAG, 'chosen_on_it': FLAG,
            'made_with?': {'*': ANY}, 'points': [TEXT], 'levels': [ANY], 'rigid': [ANY], 'chosen': {'by': TEXT},
            'bands': [{'low': NUMBER, 'high': NUMBER, 'route': TEXT, 'holds': Maybe(FLAG),
                       'worst_db': Maybe(NUMBER), 'worst_point': Maybe(TEXT)}]}
    held = plain(dict(check))
    _known(held, [key.rstrip('?') for key in form], 'a check of the map')
    of_form(held, form)
    return held


def _left_of(used: Iterable[Sequence[Any]], covered: Iterable[tuple[float, float]]
             ) -> list[tuple[float, float]]:
    """What is left of each band used, by its two ends, once the bands covered are taken out."""
    left = [(each[0], each[1]) for each in used]
    for low, high in covered:
        left = [piece for a, b in left for piece in ((a, min(b, low)), (max(a, high), b))
                if piece[1] - piece[0] > 1e-3 * piece[1]]
    return left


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
           elastic: Elastic | None, by_modal: Sequence[Route] = (),
           by_frf: Sequence[Route] = (),
           alone: Mapping[str, Reached | None] | None = None) -> list[Route]:
    """Every route for these gauges and targets, in the order it is worth looking at them. One that
    is stretched is listed with what is known of its error; `no_rigid` says why `by_rigid` is
    None, `by_modal` is what `modal_routes` gives, `by_frf` what `frf_routes` does, and `alone` what each route of `LEVEL_ALONE`
    does."""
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
    out += [*by_modal, *by_frf]
    for route, one in (alone or {}).items():
        given = [] if one is None else [each for each in targets if each not in one.missed]
        out.append(Route(route, bool(given), no_rigid if one is None else
                         next(iter(one.missed.values()), ''), given, 'Every line' if given else '',
                         alone_said(route, one.conditions) if given else ''))
    out.append(Route('stated', True, '', list(targets), 'Every line', 'Not known: a person\'s '
                     'judgement, with its basis in words'))
    return out


def modal_routes(shapes: ShapesAt | None, why: str,
                 bands: Sequence[tuple[tuple[float, float | None], Reached | str]],
                 targets: Sequence[str]) -> list[Route]:
    """The modal route, for each band typed so: what it gives there, or why it gives nothing. With
    no such band, what the gauges and the shapes leave room for; `why` says why there is no
    `shapes`."""
    if shapes is None:
        return [Route('modal', False, why, [], '', '')]
    if not bands:
        room, elastic = shapes.room, shapes.modes[shapes.modes > 0.0]
        return [Route(
            'modal', True, f'a band takes at most {count_of(room, "mode")}, rigid-body ones counted, '
            'for a point of gauges to be left out and still have an answer' if room else
            'the gauges are all at one point, so none can be left out to check it', [],
            f'Up to {hertz(float(elastic.max()))}, the last mode of the shapes' if elastic.size else
            'Under the first elastic mode: the shapes have rigid-body modes alone',
            'Known for a band: type one, such as "60-500: modal"')]
    out = []
    for span, one in bands:
        said = span_said(*span)
        if isinstance(one, str):
            out.append(Route('modal', False, one.removeprefix(f'{said}: '), [], said, ''))
            continue
        given, held = [each for each in targets if each not in one.missed], one.conditions
        lost = f'{first_few(one.missed)}: {next(iter(one.missed.values()))}' if one.missed else ''
        out.append(Route('modal', bool(given), '; '.join(filter(None, (lost, *held['stretched']))),
                         given, said, modal_error(held)))
    return out


def modal_error(held: Mapping[str, Any]) -> str:
    """What is known of a modal band's error, by the conditions it was fitted under."""
    said = [(f'{count_of(held["mode_count"], "mode")} fitted to '
             f'{count_of(held["channel_count"], "gauge")}, {SHAPES_OF[held["shapes_from"]]}'),
            'a condition of ' + ('no finite value' if held['condition'] is None else
                                 f'{held["condition"]:.3g}, which depends on how the modes are scaled')]
    if held['gain_at']:
        at, gain = max(held['gain_at'].items(), key=lambda each: each[1])
        said.append(f'an error at the gauges is {gain:.3g} times as large at {at}, the most of any '
                    'target')
    body = held['interface']
    if body:
        share = body['residual_share']
        said.append(f'the interface points resolve {count_of(len(body["resolved"]), "motion")}' + (
            '' if share is None else
            f', and {100.0 * share:.3g} percent of their mean square is not of a rigid body'))
    return '; '.join([*said, check_said(held)])


def frf_routes(route: str, one: Reached | None, why: str, targets: Sequence[str],
               span: tuple[float, float] | None = None) -> list[Route]:
    """The two routes through FRFs: what `one` gives over the whole of the FRFs' `span` for the
    `route` they are of, or `why` there is none, and what the other needs."""
    needs = {'measured': 'name the FRFs of a system-level lab test, from its drives to the gauges and '
                         'to the component, or its matrix there where no drive signal was kept',
             'predicted': 'name the FRFs of a model, from its forces to the gauges and to the component'}
    out = []
    for each in BY_FRFS:
        if each != route or one is None or span is None:
            out.append(Route(each, False, why if each == route and why else needs[each], [], '', ''))
            continue
        given = [name for name in targets if name not in one.missed]
        lost = f'{first_few(one.missed)}: {next(iter(one.missed.values()))}' if one.missed else ''
        out.append(Route(
            each, bool(given), '; '.join(filter(None, (lost, *one.conditions['stretched']))), given,
            f'{span_said(*span)}, the lines of the FRFs, for motion made by forces where theirs were'
            if given else '',
            ('Not known at the component until a run it was not made from checks it: '
             + frf_error(one.conditions)) if given else ''))
    return out


def lab_route(one: Reached | None, why: str, targets: Sequence[str],
              span: tuple[float, float] | None) -> Route:
    """The lab's gauges taken directly, over the lines of the lab test, or `why` they cannot be."""
    if one is None or span is None:
        return Route('lab', False, why or 'name the matrix of a lab test that gauged the component and the '
                     'reference points', [], '', '')
    given = [name for name in targets if name not in one.missed]
    return Route('lab', bool(given), f'{first_few(one.missed)}: {next(iter(one.missed.values()))}'
                 if one.missed else '', given, f'{span_said(*span)}, the lines of the lab test'
                 if given else '', f'Not known. {LAB_ALONE}' if given else '')


def alone_said(route: str, conditions: Mapping[str, Any]) -> str:
    """What a band of a route of `LEVEL_ALONE` rests on, in words."""
    if route == 'nearest':
        return ('Not known: each target takes the nearest gauge as it is, ' + first_few(
            [f'{target} from {gauge}, {away:.3g} m away' for target, (gauge, away) in
             conditions['nearest'].items()], 'targets'))
    turned = conditions['rotations_by_rigid_body']
    return ('Not known: the highest level of the region\'s gauges in each direction, with no '
            'coherence between targets' + (
                f'; {first_few(turned, "rotations")} by the rigid body fitted to the gauges'
                if turned else ''))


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


# ---- which route to take where ------------------------------------------------------------------


class Proposed(NamedTuple):
    """One part of a span as `suggest` gives it: the route, what it reaches, and why, in words; and
    `beside`, another route that is as good a choice there by what is known."""

    low: float
    high: float | None
    route: str
    why: str
    reached: Reached
    beside: str = ''


class ByShare(NamedTuple):
    """The route through FRFs as `suggest` weighs it: which `route` it is, its lines from `low` to
    `high`, the targets it `missed`, what it gives in a band, and the least share of the field records
    named that it carries there, None with why."""

    route: str
    low: float
    high: float
    missed: Mapping[str, str]
    reached: Callable[[float, float], Reached]
    share: Callable[[float, float], tuple[float | None, str]]


def edge_under(hz: float) -> float:
    """A frequency to three significant figures and never above it, for the edge of a band a person
    reads and types: past the frequency is past what supports the band."""
    if not (hz > 0.0 and math.isfinite(hz)):
        return hz
    step = 10.0 ** (math.floor(math.log10(hz)) - 2)
    return float(f'{math.floor(hz / step * (1.0 + 1e-12)) * step:.3g}')


def octaves(low: float, high: float, edge: Callable[[float], float] = float) -> list[tuple[float, float]]:
    """A band an octave at a time from its lower end, a last part under half an octave kept with
    the one before it. `edge` gives an edge between two of them as it is to read."""
    edges = [float(low)]
    while edges[-1] > 0.0 and edges[-1] * 2.0 * math.sqrt(2.0) <= high * (1.0 + 1e-12):
        edges.append(edge(2.0 * edges[-1]))
    return list(pairwise([*edges, float(high)]))


def suggest(low: float, high: float | None, *, elastic: Elastic | None, by_direct: Reached,
            by_rigid: Reached | None, no_rigid: str, by_nearest: Reached | None, by_zone: Reached,
            modal_at: Callable[[float, float], Reached | str], modal_top: float,
            by_share: ByShare | None = None) -> list[Proposed]:
    """A span split between the routes, each as far up as the data supports it.

    A gauge at every target is taken for all of it. Otherwise the rigid body, up to the share of the
    first elastic mode it is suggested to; then mode shapes, an octave at a time, until a fit does
    not resolve, a target is lost, or a check does not pass; above that the map through FRFs, in each
    octave where it carries enough of the field; and in what is left the nearest gauge as it
    is, or the zone's level where no gauge can stand for every target. Where the share is between the
    two limits, or not known, the last route is taken with the map `beside` it. The last has no condition, so
    no part is left empty while the region has a gauge. An edge between two routes has three figures
    (`edge_under`); the ends of the span, and of the FRFs, are as they are.

    Parameters
    ----------
    low, high : float
        The span, in Hz; `high` None for no upper end.
    elastic : Elastic, optional
        The first elastic mode, None where it is not known.
    by_direct, by_rigid, by_nearest, by_zone : Reached
        What each route gives, None for one that cannot be tried; `no_rigid` says why.
    modal_at : callable
        What the modal route gives in a band, or in words why it gives nothing.
    modal_top : float
        The last mode of the shapes, 0 without any.
    by_share : ByShare, optional
        The route through FRFs, None without any.
    """
    if not by_direct.missed:
        return [Proposed(low, high, 'direct', 'a gauge of the region is at every target', by_direct)]
    last, route = by_zone, 'zone'
    if by_nearest is not None and len(by_nearest.missed) <= len(by_zone.missed):
        last, route = by_nearest, 'nearest'
    top = math.inf if high is None else high
    rigid_to = 0.0 if elastic is None else edge_under(elastic.holds_to)
    out: list[Proposed] = []
    at, reasons = low, []
    if by_rigid is None:
        reasons.append(f'the rigid body cannot be used: {no_rigid}')
    elif set(by_rigid.missed) - set(last.missed):
        reasons.append(f'the rigid body does not reach {first_few(by_rigid.missed)}: '
                       f'{next(iter(by_rigid.missed.values()))}')
    elif elastic is None:
        reasons.append('the first elastic mode is not known, so how far up the rigid body holds is '
                       'not either: type an estimate of it')
    elif at < rigid_to:
        reach = by_rigid.conditions.get('reach')
        why = (f'the rigid body, up to {elastic.share:.2f} of the first elastic mode ('
               f'{hertz(elastic.hz)}, {elastic.said}). In simulation four spread triaxial gauges '
               'gave the interface within 3 dB on average up to '
               f'{HOLDS_KNOWN:.2f} of it') + (
            '' if reach is None or reach <= REACH_STUDIED else
            f'; the interface is {reach:.2g} times the gauges\' spread away, and past '
            f'{REACH_STUDIED:g} the simulated evidence is from one family of structures only')
        end = min(rigid_to, top)
        out.append(Proposed(at, high if end == top else end, 'rigid', why, by_rigid))
        at = end
    if at < top and edge_under(modal_top) > at:
        end = min(edge_under(modal_top), top)
        # under the band the rigid body would have had, one band; above it an octave at a time
        first = min(rigid_to, end) if at < rigid_to else at
        for a, b in [*([(at, first)] if first > at else ()),
                     *(octaves(first, end, edge_under) if first < end else ())]:
            one = modal_at(a, b)
            stopped = one if isinstance(one, str) else _not_supported(one, last)
            if stopped:
                reasons.append(f'mode shapes were not taken past {hertz(a)}: {stopped}')
                break
            held = one.conditions
            out.append(Proposed(a, b, 'modal', (
                f'mode shapes: {count_of(held["channel_count"], "gauge")} resolve '
                f'{count_of(held["mode_count"], "mode")} there, {check_said(held)}'), one))
            at = b
        else:
            if at < top:
                reasons.append(f'the shapes end at a mode of {hertz(modal_top)}')
    elif at < top:
        reasons.append('there are no mode shapes to go on with' if not modal_top else
                       f'the shapes end at a mode of {hertz(modal_top)}')
    if at < top and len(last.missed) < len(last.matrix):
        words = ('the nearest gauge as it is' if route == 'nearest' else
                 'the highest level of the region\'s gauges, with no coherence between targets')
        for a, b, share, why, both in _weighed(at, high, by_share, last):
            name = 'the map through FRFs'
            if share is not None and share >= SHARE_HIGH:
                out.append(Proposed(a, b, by_share.route, (
                    f'{name} carries {share:.2f} of the field\'s motion at the gauges, at the least, and '
                    f'{_OVER_HIGH}. {SHARE_IS_NOT_PROOF}'), by_share.reached(a, b)))
                continue
            more = why if share is None else (
                f'{name} carries {share:.2f} of the field\'s motion at the gauges, at the least'
                + ('' if both else f', and {_UNDER_LOW[0].lower()}{_UNDER_LOW[1:]}'))
            if both:
                more += '. Neither it nor this route is preferred by what is known'
            out.append(Proposed(a, b, route, f'{words}, since {"; ".join(filter(None, (*reasons, more)))}',
                                last, by_share.route if both and by_share is not None else ''))
    return out


def _weighed(low: float, high: float | None, by_share: ByShare | None, last: Reached
             ) -> list[tuple[float, float | None, float | None, str, bool]]:
    """(low, high, the least share, why there is none, whether the map is as good a choice there as the
    last route by what is known) of each part of what the other routes leave, the octaves that come out
    alike taken together."""
    top = math.inf if high is None else high
    if by_share is None:
        return [(low, high, None, '', False)]
    start, end = max(low, by_share.low), min(top, by_share.high)
    none = 'the FRFs have no line there'
    if lost := [each for each in by_share.missed if each not in last.missed]:
        return [(low, high, None, f'the map through FRFs does not reach {first_few(lost)}', False)]
    if start >= end:
        return [(low, high, None, none, False)]
    out: list[tuple[float, float | None, float | None, str, bool]] = []
    was = None
    for a, b in octaves(start, end, edge_under):
        share, why = by_share.share(a, b)
        kind = (0 if share is None else 1 if share >= SHARE_HIGH else 2 if share >= SHARE_LOW else 3, why)
        if kind == was:
            before = out.pop()
            a, share = before[0], share if share is None else min(share, before[2])
        out.append((a, b, share, why, kind[0] in (0, 2)))
        was = kind
    return [*([(low, start, None, none, False)] if low < start else ()), *out,
            *([(end, high, None, none, False)] if end < top else ())]


def _not_supported(one: Reached, last: Reached) -> str:
    """Why a modal band that can be made is not the one to suggest; '' where it is."""
    lost = [each for each in one.missed if each not in last.missed]
    if lost:
        return f'they do not reach {first_few(lost)}'
    check = one.conditions['left_out_check']
    return check_said(one.conditions) if check['status'] in (ftl.FAIL, ftl.IN_PART) else ''
