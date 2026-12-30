"""A multi-shaker reference written as the motion of a table.

A test on a six-degree-of-freedom table is usually stated as the motion of
one point: three translations and three rotations. This module takes
records from sensors on a part that moves rigidly, gives the six motions of
a reference point, lets the caller say which of them the reference holds,
and derives it with the methods of `reference_matrix`.

**The kinematics** are the controller's own (`docs/reference-file.md`, its
rigid-body entry). A sensor at p with sensing direction n (made a unit
vector here), and r = p - o from the reference point o, reads

    n . a_o + alpha . (r x n),

so it has the row [n, r x n] of the kinematic matrix A, whose columns are
X, Y, Z, RX, RY, RZ (`MOTIONS`). The term of the angular velocity squared
is second order in vibration amplitude and is dropped. The response
transformation is the pseudo-inverse, T = A^+, the least-squares fit when
there are more sensors than motions.

**Units.** Translations are in the sensors' unit. Rotations come out in
that unit per unit length of the positions (g/m: what a sensor at unit
distance would read), or, with `rotations='rad/s**2'`, in angular
acceleration; the rows of T are scaled with the levels, so the two always
agree, and the result names each channel's unit.

**All six, then the choice.** The motions are always estimated together. A
rotation that is left out of the fit does not go away: it is read as
translation by every sensor off the reference point. So a reference of the
three translations takes three rows of the six-motion transformation, and
not a fit of three motions. Each motion is then in one of three states
(`STATES`): 'specified', with a level and cross terms in the reference;
'limited', with a ceiling carried beside the reference and not in it; or
'free', with nothing asked and its measured level reported. The rows of the
specified motions keep full row rank, since they are rows of a matrix that
has it.

**Fewer sensors, or badly placed ones,** resolve fewer motions. A motion is
resolved when its unit vector is in the row space of A, which is when T
gives it free of the others. `RigidFit.resolved` lists those, and only they
can be specified or limited.

**Resolved, but badly.** Gauges nearly on a line have a kinematic matrix of
rank six and still say almost nothing of the roll about that line: what
they give is their own noise, raised. So the layout is judged by a
condition number too (`RigidFit.scaled_condition`), taken with positions
from the gauges' centroid over their rms distance from it, so that neither
the length unit nor the reference point enters it. Over a limit, the
motions that carry it are those whose noise gain times the largest singular
value is over the limit divided by the root of six. The largest singular
value over the smallest is no more than that product's root sum of squares
over the six motions, so at the centroid there is always one. The gain of a
motion is the root of its noise density over the gauges', for noise that is
alike and independent at every gauge, relative to the size the motion has
when the six at the centroid are independent and alike (rotations times the
rms distance). Such a motion is not specified unless the caller names it,
and is reported whatever its state.

**A reference point far off.** The gain above is relative to the motion's
size, and a point far from the gauges is taken to move as the rotations
would carry it, so the gain does not say what the distance alone does. A
translation there is the one at the centroid and the rotations times the
distance, and the gauges' noise in the rotations is raised by the distance
over the gauges' spread with them. Where the point moves as the rotations
carry it, that is no error to speak of; where it moves no more than the
gauges do, the noise is what is read. The layout cannot tell the two apart,
so such a translation is a finding to look at and is not refused. It is
found where the raise, the length of its row of T (`RigidFit.noise_raised`),
is over `RAISE_LIMIT`: noise of 0.001 of the gauges' density, the one below,
then reads 1 dB on a translation as large as the gauges' own motion.

The limit, `CONDITION_LIMIT`, is this project's own. It is from a
simulation of 20000 layouts of 6 to 18 gauges, triaxial and single, squashed
toward a plane, a line or one sensing direction, with noise at every gauge
of 0.001 of the motions' density (about 3 percent of amplitude, the order of
an accelerometer's gain and cross-axis errors). Every motion was recovered
within 1 dB up to a condition number of 28, and within 0.81 dB up to the
limit. Quieter gauges bear a higher limit, and noisier ones need a lower.

**How rigid the part is.** `fit_quality` takes the residual P G P^H, with
P = I - A T. The share of a gauge's motion the fit explains is one less the
residual's autospectrum over the gauge's own. That share reads low on a
gauge that hardly moves, and a flexible gauge spreads its departure over
the others, so the judgment is made on the standardized residual, the
controller's own: the residual's autospectrum over P_ii, relative to the
mean autospectrum of the gauges at that line. The gauge that departs alone
always has the largest. The fit holds at a line, to a share s, when no
gauge's relative residual is over 1 - s; the fit then explains at least s
of the gauges' summed motion too. The controller flags a gauge at 0.1,
which is a share of 0.9. The largest relative residual is called the rigid
misfit at the gauges wherever it is shown. A small one does not show the
motion is right where there is no gauge: gauges close together can fit a
rigid motion well on a part that bends beyond them.

**Gauges nothing checks.** A gauge that departs by the density e stands in
its own standardized residual at P_ii e, and turns the fit by the rest. One
the fit depends on entirely has P_ii zero: it can read anything and leave
no residual. With six sensors that is every gauge, which is reported as a
fit not checked, never as one that holds. With more, the residual still
judges every gauge it can, and each gauge that could depart by the gauges'
mean autospectrum without failing the share asked, P_ii no more than 1 - s,
is a finding of its own (`RigidFit.unchecked`), with the motions whose rows
of T use it. Each specified or limited motion that rests on such a gauge is
named on the result (`TableReference.unchecked_motions`).

**Another reference point.** With d from the old point to the new,
a_new = a_old + alpha x d and alpha stays, so G_new = M G M^T with M the six
by six matrix of that rule (`point_change`). It needs all six motions.

References
----------
Rigid-body kinematics and a least-squares fit are standard, and the reading
of a residual and of the condition number are worked out above; this is where
the practice is set out.

1. MIL-STD-810H with Change 1 (2022), *Environmental Engineering
   Considerations and Laboratory Tests*, Method 527.2, Annex E. The runs of
   a multi-exciter test written as motion degrees of freedom before they
   are averaged.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from ..units import dimension_of, si_factor
from .matrix_checks import flagged_runs
from .reference_matrix import (
    COHERENCE_CONFIDENCE,
    METHODS,
    REPAIRS,
    LevelRule,
    RecordMatrix,
    ReferenceMatrix,
    ResponseTransform,
    _diagonal,
    annex_levels,
    combined_for,
    damage_weighted_levels,
    limit_levels,
    rebuild,
)
from .wording import NOT_WHERE_NO_GAUGE, RIGID_MISFIT, count_of

#: the six motions, in the kinematic matrix's column order
MOTIONS = ('X', 'Y', 'Z', 'RX', 'RY', 'RZ')

#: what a motion can be
STATES = ('specified', 'limited', 'free')

#: the presets of `motion_states`. The rotations of '3dof' are free unless
#: the caller sets them
PRESETS = {
    '3dof': dict.fromkeys(MOTIONS[:3], 'specified') | dict.fromkeys(MOTIONS[3:], 'free'),
    '6dof': dict.fromkeys(MOTIONS, 'specified'),
}

#: how rotations are written: 'sensor', the sensors' unit per unit length,
#: as the reference file has them, or angular acceleration
ROTATIONS = ('sensor', 'rad/s**2')

#: a relative standardized residual above this flags a sensor, as the
#: controller's own fit does
RESIDUAL_THRESHOLD = 0.1

#: a sensor with less than this left of it in the residual projector is one
#: the fit depends on entirely, as the controller's own fit has it
UNCHECKED = 1e-12

#: the condition number (`RigidFit.scaled_condition`) over which a motion can
#: be too poorly resolved to specify. No published value was found; this is
#: the project's own, from the simulation in the module's text
CONDITION_LIMIT = 25.0

#: how many times the gauges' noise may be raised in a translation of the
#: reference point (`RigidFit.noise_raised`) before it is a finding. This
#: project's own: with noise of 0.001 of the gauges' density, the one the
#: limit above was chosen with, it reads 1 dB on a motion as large as theirs
RAISE_LIMIT = 16.0

#: the file written beside a reference with what its layout has no place for
GEOMETRY_FILE = 'table_coordinates.json'

#: the angular quantity that goes with a translation's
_ANGULAR = {'acceleration': 'angular_acceleration', 'velocity': 'angular_velocity',
            'length': 'angle'}


# ---- the geometry ----------------------------------------------------------

@dataclass(frozen=True)
class Sensor:
    """One sensor: its channel's name, its position, and its sensing
    direction, of any length."""

    label: str
    position: tuple[float, float, float]
    direction: tuple[float, float, float]

    def __post_init__(self) -> None:
        for name in ('position', 'direction'):
            value = tuple(float(v) for v in getattr(self, name))
            if len(value) != 3 or not np.isfinite(value).all():
                raise ValueError(f'sensor {self.label}: its {name} is three numbers')
            object.__setattr__(self, name, value)
        if not any(self.direction):
            raise ValueError(f'sensor {self.label}: its direction must not be zero')


@dataclass(frozen=True)
class RigidGeometry:
    """The sensors, in the records' channel order, the point the motions
    are written at, and the units."""

    sensors: tuple[Sensor, ...]
    reference_point: tuple[float, float, float]
    sensor_unit: str
    length_unit: str

    def __post_init__(self) -> None:
        object.__setattr__(self, 'sensors', tuple(self.sensors))
        point = tuple(float(v) for v in self.reference_point)
        if len(point) != 3 or not np.isfinite(point).all():
            raise ValueError('the reference point is three numbers')
        object.__setattr__(self, 'reference_point', point)
        names = [s.label for s in self.sensors]
        if not names:
            raise ValueError('no sensors given')
        if len(set(names)) != len(names):
            raise ValueError('each sensor needs a name of its own')
        if dimension_of(self.length_unit) != 'length':
            raise ValueError(f'{self.length_unit!r} is not a unit of length')

    def kinematic_matrix(self) -> np.ndarray:
        """A, one row [n, r x n] per sensor, columns `MOTIONS`."""
        n = np.array([s.direction for s in self.sensors])
        n /= np.linalg.norm(n, axis=1, keepdims=True)
        r = np.array([s.position for s in self.sensors]) - np.array(self.reference_point)
        return np.hstack([n, np.cross(r, n)])

    def rotation_scale(self, rotations: str) -> float:
        """What a rotation in the sensors' unit per unit length is
        multiplied by to be in `rotations`."""
        if rotations not in ROTATIONS:
            raise ValueError(f'rotations are in {" or ".join(map(repr, ROTATIONS))}, not '
                             f'{rotations!r}')
        if rotations == 'sensor':
            return 1.0
        if dimension_of(self.sensor_unit) != 'acceleration' or not self.sensor_unit:
            raise ValueError(f'rotations are angular accelerations only for accelerometers in '
                             f'a declared unit, not {self.sensor_unit!r}')
        return si_factor(self.sensor_unit) / si_factor(self.length_unit)

    def units(self, rotations: str = 'sensor') -> tuple[str, ...]:
        """The unit of each of `MOTIONS`."""
        u = self.sensor_unit
        turned = (rotations if rotations != 'sensor'
                  else f'{u}/{self.length_unit}' if u else '')
        return (u,) * 3 + (turned,) * 3

    def dimensions(self) -> tuple[str | None, ...]:
        """The quantity of each of `MOTIONS`, None where it has no name."""
        d = dimension_of(self.sensor_unit) if self.sensor_unit else None
        return (d,) * 3 + (_ANGULAR.get(str(d)),) * 3


@dataclass(frozen=True)
class MotionPoint(RigidGeometry):
    """The motions of the reference point themselves, with no sensor to fit: what a map to a
    component gives of its interface. A rotation is in the sensors' unit per unit length, as a fit
    gives it. Each `sensors` entry stands for a motion, and is labeled with one of `MOTIONS`."""

    @classmethod
    def of(cls, motions: Sequence[str], point: Sequence[float], sensor_unit: str = 'g',
           length_unit: str = 'm') -> MotionPoint:
        """The motions named, in their order, of `point`."""
        strange = [m for m in motions if m not in MOTIONS]
        if strange:
            raise ValueError(f'{", ".join(strange)}: not a motion; one of ' + ', '.join(MOTIONS))
        at = tuple(point)
        return cls(tuple(Sensor(m, at, tuple(np.eye(3)[MOTIONS.index(m) % 3])) for m in motions),
                   at, sensor_unit, length_unit)

    def kinematic_matrix(self) -> np.ndarray:
        """Each motion is itself."""
        return np.eye(len(MOTIONS))[[MOTIONS.index(s.label) for s in self.sensors]]


@dataclass(frozen=True, eq=False)
class RigidFit:
    """The least-squares fit of the six motions to a sensor geometry."""

    geometry: RigidGeometry
    #: A, sensors x 6
    kinematic: np.ndarray
    #: T = A^+, 6 x sensors
    transformation: np.ndarray
    singular_values: np.ndarray
    rank: int
    #: the motions given free of the others
    resolved: tuple[str, ...]

    @property
    def unresolved(self) -> tuple[str, ...]:
        """The motions the sensors do not give."""
        return tuple(m for m in MOTIONS if m not in self.resolved)

    @property
    def condition(self) -> float:
        """The condition number of A, which depends on the length unit;
        infinite under rank six."""
        return (float(self.singular_values[0] / self.singular_values[-1])
                if self.rank == len(MOTIONS) else float('inf'))

    def _scaled(self) -> tuple[np.ndarray, np.ndarray]:
        """The singular values kept, and each motion's noise gain, with
        positions from the gauges' centroid over their rms distance from it."""
        a = self.kinematic.copy()
        points = np.array([s.position for s in self.geometry.sensors])
        center = points.mean(axis=0)
        length = float(np.sqrt(np.mean(np.sum((points - center) ** 2, axis=1)))) or 1.0
        a[:, 3:] = np.cross(points - center, a[:, :3]) / length
        u, s, vt = np.linalg.svd(a, full_matrices=False)
        kept = s > max(a.shape) * np.finfo(float).eps * s[0]
        s = s[kept]
        t = (vt[kept].T / s) @ u[:, kept].T
        # to the reference point, whose translations hold the rotations too
        m = point_change(center / length, np.array(self.geometry.reference_point) / length)
        return s, np.linalg.norm(m @ t, axis=1) / np.linalg.norm(m, axis=1)

    @property
    def scaled_condition(self) -> float:
        """The condition number of the kinematic matrix that depends on the
        layout alone, not on the length unit or the reference point (see the
        module's text). Over the singular values that are not zero, so it is
        finite under rank six too."""
        s, _gain = self._scaled()
        return float(s[0] / s[-1])

    @property
    def noise_gain(self) -> dict[str, float]:
        """Per resolved motion, how much noise that is alike at every gauge
        is raised in it: the root of its density in the motion over its
        density at a gauge, relative to the motion's size (see the module's
        text)."""
        _s, gain = self._scaled()
        return {m: float(g) for m, g in zip(MOTIONS, gain) if m in self.resolved}

    @property
    def noise_raised(self) -> dict[str, float]:
        """Per resolved translation, the root of the density that noise alike
        at every gauge has in it over its density at a gauge: a reference
        point far from the gauges raises it by the distance."""
        return {m: float(np.linalg.norm(row)) for m, row in
                zip(MOTIONS[:3], self.transformation) if m in self.resolved}

    def far_off(self) -> tuple[str, ...]:
        """The resolved translations whose noise the distance to the reference
        point raises over `RAISE_LIMIT`, `poorly_resolved` or not."""
        return tuple(m for m, raised in self.noise_raised.items() if raised > RAISE_LIMIT)

    def poorly_resolved(self, limit: float | None = None) -> tuple[str, ...]:
        """The resolved motions that carry the bad conditioning, when
        `scaled_condition` is over `limit` (`CONDITION_LIMIT` when omitted);
        none when it is not."""
        limit = CONDITION_LIMIT if limit is None else float(limit)
        if not (np.isfinite(limit) and limit >= 1.0):
            raise ValueError(f'a condition limit is a number of 1 or more, not {limit:g}')
        s, gain = self._scaled()
        if s[0] / s[-1] <= limit:
            return ()
        return tuple(m for m, g in zip(MOTIONS, gain)
                     if m in self.resolved and s[0] * g > limit / np.sqrt(len(MOTIONS)))

    @property
    def projector(self) -> np.ndarray:
        """P = I - A T, what the fit leaves of the sensors' readings."""
        return np.eye(len(self.kinematic)) - self.kinematic @ self.transformation

    def unchecked(self, share: float) -> dict[str, float]:
        """The gauges that could depart by the gauges' mean autospectrum and
        still pass `FitQuality.holds` at `share`, each with its P_ii: zero
        for one no other gauge checks at all. None of a `MotionPoint`, which has no gauges."""
        share = _share(share)
        if isinstance(self.geometry, MotionPoint):
            return {}
        left = np.diag(self.projector)
        return {s.label: float(p) if p > UNCHECKED else 0.0
                for s, p in zip(self.geometry.sensors, left) if p <= 1.0 - share}

    def rests_on(self, motion: str) -> tuple[str, ...]:
        """The gauges a motion's row of the transformation uses."""
        row = np.abs(self.transformation[MOTIONS.index(motion)])
        return tuple(s.label for s, v in zip(self.geometry.sensors, row)
                     if v > 1e-9 * row.max())

    def rows(self, motions: Sequence[str], rotations: str = 'sensor') -> np.ndarray:
        """The transformation's rows for `motions`, in the units asked."""
        scale = self.geometry.rotation_scale(rotations)
        missing = [m for m in motions if m not in self.resolved]
        if missing:
            raise ValueError(f'these sensors do not resolve {", ".join(missing)}; they '
                             f'resolve {", ".join(self.resolved) or "no motion"}')
        at = [MOTIONS.index(m) for m in motions]
        return self.transformation[at] * np.array([1.0 if k < 3 else scale for k in at])[:, None]

    def describe(self) -> str:
        """What the sensors resolve, in a sentence."""
        n = len(self.geometry.sensors)
        if isinstance(self.geometry, MotionPoint):
            return f'None: the motions {", ".join(self.resolved)} were given, not fitted here'
        if self.rank == len(MOTIONS):
            return (f'{count_of(n, "sensor", verb="resolve")} all six motions; condition '
                    f'{self.condition:.4g} with '
                    f'positions in {self.geometry.length_unit}')
        return (f'{count_of(n, "sensor", verb="give")} a kinematic matrix of rank {self.rank}: '
                f'they resolve '
                f'{", ".join(self.resolved) or "no motion"} and not '
                f'{", ".join(self.unresolved)}. Add sensors in other directions, or off the '
                'line or plane the others share')


def _share(share: float) -> float:
    share = float(share)
    if not 0.0 < share < 1.0:
        raise ValueError(f'a share is strictly between 0 and 1, not {share:g}')
    return share


def fit_rigid(geometry: RigidGeometry) -> RigidFit:
    """The six-motion fit of a geometry. Fewer than six sensors, or a rank
    under six, is not refused: `resolved` says what is left."""
    a = geometry.kinematic_matrix()
    u, s, vt = np.linalg.svd(a, full_matrices=False)
    # the controller's own floor for a numerical rank
    kept = s > max(a.shape) * np.finfo(float).eps * s[0]
    rank = int(kept.sum())
    t = (vt[kept].T / s[kept]) @ u[:, kept].T
    # judged with every column at one length, so that the length unit does
    # not decide whether a motion counts as resolved
    size = np.linalg.norm(a, axis=0)
    _u, ss, vs = np.linalg.svd(a / np.where(size > 0, size, 1.0), full_matrices=False)
    basis = vs[ss > max(a.shape) * np.finfo(float).eps * ss[0]]
    within = np.sum(basis ** 2, axis=0)
    resolved = tuple(m for m, share in zip(MOTIONS, within) if share > 1.0 - 1e-9)
    return RigidFit(geometry, a, t, s, rank, resolved)


def _matched(record: RecordMatrix, geometry: RigidGeometry) -> None:
    names = tuple(s.label for s in geometry.sensors)
    if record.channels != names:
        raise ValueError(f'{record.label or "the record"} has channels '
                         f'{", ".join(record.channels)} and the geometry sensors '
                         f'{", ".join(names)}; they must be the same, in one order')
    if set(record.unit) != {geometry.sensor_unit}:
        raise ValueError(f'{record.label or "the record"} is in '
                         f'{", ".join(sorted(set(record.unit))) or "no declared unit"} and the '
                         f'geometry says its sensors read {geometry.sensor_unit or "no unit"}')


def transformed_record(record: RecordMatrix, matrix: Any, rows: Sequence[str],
                       units: str | Sequence[str]) -> RecordMatrix:
    """A record in the coordinates y = T x, for T `matrix`, rows x
    channels: G_v = T G T^H in the controller's E[X X^H], which for the
    conj(X_a)·X_b held here is conj(T) G T^T."""
    t = ResponseTransform(np.asarray(matrix), tuple(rows), record.channels).matrix
    g = np.conj(t) @ record.matrix @ t.T
    return replace(record, matrix=g, channels=tuple(rows),
                   unit=units if isinstance(units, str) else tuple(units))


def to_motions(record: RecordMatrix, fit: RigidFit, rotations: str = 'sensor'
               ) -> RecordMatrix:
    """A record as the motions of the reference point: all six, or those
    the sensors resolve."""
    _matched(record, fit.geometry)
    if not fit.resolved:
        raise ValueError(fit.describe())
    units = dict(zip(MOTIONS, fit.geometry.units(rotations)))
    return transformed_record(record, fit.rows(fit.resolved, rotations), fit.resolved,
                              [units[m] for m in fit.resolved])


def point_change(old: Sequence[float], new: Sequence[float], rotation_scale: float = 1.0
                 ) -> np.ndarray:
    """M, six by six: the motions at `new` from those at `old`, by
    a_new = a_old + alpha x (new - old). `rotation_scale` is
    `RigidGeometry.rotation_scale` of the rotations' unit."""
    d = np.asarray(new, dtype=float) - np.asarray(old, dtype=float)
    m = np.eye(6)
    # row by row, alpha x d
    m[:3, 3:] = np.array([[0.0, d[2], -d[1]], [-d[2], 0.0, d[0]], [d[1], -d[0], 0.0]]
                         ) / rotation_scale
    return m


# ---- the choice of motions -------------------------------------------------

def motion_states(preset: str | None = None, **states: str) -> dict[str, str]:
    """Each motion's state, from a preset ('3dof' or '6dof') and any motion
    set by name: `motion_states('3dof', RX='limited')`. Without a preset
    every motion is named, since one left out would be free unsaid."""
    if preset is not None and preset not in PRESETS:
        raise ValueError(f'unknown preset {preset!r}; one of ' + ', '.join(PRESETS))
    out = dict(PRESETS[preset]) if preset else {}
    for motion, state in states.items():
        if motion not in MOTIONS:
            raise ValueError(f'{motion!r} is not a motion; one of ' + ', '.join(MOTIONS))
        if state not in STATES:
            raise ValueError(f'{motion} is {state!r}; a motion is ' + ', '.join(STATES))
        out[motion] = state
    missing = [m for m in MOTIONS if m not in out]
    if missing:
        raise ValueError(f'{", ".join(missing)} has no state; say specified, limited or free')
    return {m: out[m] for m in MOTIONS}


# ---- how rigid the part is -------------------------------------------------

@dataclass(frozen=True, eq=False)
class FitQuality:
    """How well six rigid motions explain one record, per gauge and line."""

    label: str
    frequencies: np.ndarray
    gauges: tuple[str, ...]
    #: lines x gauges: one less the residual over the gauge's autospectrum,
    #: 0 to 1; not a number on a gauge that recorded nothing
    explained: np.ndarray
    #: per line: the same over all gauges together
    explained_total: np.ndarray
    #: lines x gauges: the standardized residual, unit squared per hertz
    residual: np.ndarray
    #: lines x gauges: the standardized residual over the gauges' mean
    relative: np.ndarray
    #: per gauge: whether the other gauges can check it at all
    checkable: np.ndarray

    @property
    def flagged(self) -> tuple[str, ...]:
        """The gauges over `RESIDUAL_THRESHOLD` at some line, worst first."""
        worst = np.nanmax(np.where(np.isfinite(self.relative), self.relative, 0.0), axis=0)
        return tuple(self.gauges[i] for i in np.argsort(-worst)
                     if worst[i] > RESIDUAL_THRESHOLD)

    def holds(self, share: float) -> np.ndarray:
        """The lines where the fit holds to `share`, by the gauges that can
        be checked; none when no gauge can. It says nothing of the others,
        which `checkable` and `RigidFit.unchecked` name, and nothing of the
        motion at a point that carries no gauge."""
        share = _share(share)
        if not self.checkable.any():
            return np.zeros(self.frequencies.size, dtype=bool)
        with np.errstate(invalid='ignore'):
            return self.relative[:, self.checkable].max(axis=1) <= 1.0 - share

    def runs(self, share: float) -> list[tuple[float, float]]:
        """The runs of lines where it holds, as (first, last) in Hz."""
        return flagged_runs(self.frequencies, self.holds(share))

    def band(self, share: float) -> tuple[float, float] | None:
        """The widest of `runs`, or None."""
        runs = self.runs(share)
        return max(runs, key=lambda run: run[1] - run[0]) if runs else None

    def finding(self, share: float) -> dict[str, Any] | None:
        """What to tell the caller where the fit does not hold, or None."""
        held = self.holds(share)
        if held.all():
            return None
        if not self.checkable.any():
            return {
                'kind': 'rigid_fit_unchecked',
                'where': {'record': self.label},
                'size': {'gauges': len(self.gauges), 'checkable': 0},
                'effect': 'no gauge can be checked against the others, so a part that bends '
                          'would be read as rigid motion with nothing to show it',
                'default_action': 'accept_unchecked',
                'actions': ['accept_unchecked', 'add_gauges', 'specify_at_gauges'],
                'person_only': True}
        failing = ~held
        # the gauge named is the one that departs most, not every gauge its
        # departure leaked into
        relative = np.where(np.isfinite(self.relative), self.relative, 0.0)[failing]
        line, gauge = np.unravel_index(int(np.argmax(relative)), relative.shape)
        band = self.band(share)
        if band is not None and not band[0] < band[1]:
            band = None                         # one line is no band, and no reference is of one
        at = float(self.frequencies[failing][line])
        actions = ['leave_gauge_out', 'specify_at_gauges', 'accept_fit']
        if band:
            actions.insert(0, 'limit_fit_band')
        return {
            'kind': 'rigid_fit',
            'where': {'record': self.label, 'gauge': self.gauges[gauge], 'frequency': at,
                      'bands': flagged_runs(self.frequencies, failing),
                      'count': int(failing.sum()), 'of': int(held.size)},
            'size': {'relative_residual': float(relative[line, gauge]),
                     'allowed': 1.0 - float(share), 'band_held': band},
            'effect': f'{RIGID_MISFIT.lower()}: {relative[line, gauge]:.3g} of their mean '
                      f'autospectrum at {at:g} Hz, on {self.gauges[gauge]}, so the reference does '
                      'not describe what the gauges measured there. '
                      + NOT_WHERE_NO_GAUGE.removesuffix('.'),
            'sheet': f'The reference in table coordinates treats the points of {self.label} as '
                     f'one rigid part from {self.frequencies[0]:g} to '
                     f'{self.frequencies[-1]:g} Hz. They do not all move as one: the '
                     f'{RIGID_MISFIT.lower()} is over its limit at {int(failing.sum())} of '
                     f'{held.size} lines, and at worst is {100.0 * relative[line, gauge]:.3g} '
                     f'percent of their mean autospectrum against {100.0 * (1.0 - share):.3g} '
                     f'percent, at {at:g} Hz on {self.gauges[gauge]}.',
            'default_action': 'limit_fit_band' if band else 'specify_at_gauges',
            'actions': actions,
            'person_only': True}


def fit_quality(record: RecordMatrix, fit: RigidFit) -> FitQuality:
    """The rigid fit's residuals on one record, line by line. The largest of
    `relative` over the lines is what the controller's fit reports per
    sensor."""
    _matched(record, fit.geometry)
    if not np.isfinite(record.matrix).all():
        raise ValueError(f'{record.label or "the record"} holds a value that is not a number')
    p = fit.projector
    own = _diagonal(record.matrix)
    left = np.maximum(_diagonal(p @ record.matrix @ p.T), 0.0)
    pii = np.diag(p)
    checkable = pii > UNCHECKED
    standard = np.where(checkable, left / np.where(checkable, pii, 1.0), 0.0)
    mean = own.mean(axis=1)
    with np.errstate(divide='ignore', invalid='ignore'):
        explained = np.where(own > 0, np.clip(1.0 - left / own, 0.0, 1.0), np.nan)
        total = np.where(mean > 0, np.clip(1.0 - left.sum(axis=1) / own.sum(axis=1), 0, 1),
                         np.nan)
        relative = np.where(mean[:, None] > 0, standard / mean[:, None], np.nan)
    return FitQuality(record.label or 'the record', record.frequencies, record.channels,
                      explained, total, standard, relative, checkable)


# ---- the reference ---------------------------------------------------------

#: what becomes of a specified motion entered as zero
NOT_CONTROLLED = (
    'No controller can hold a level of zero, which has no decibels. The reference folder leaves '
    'the motion out, and nothing controls or limits it in the test. To control it, enter a small '
    'level. To hold it down, mark it limited and give it a ceiling')


@dataclass(frozen=True, eq=False)
class TableReference:
    """A reference in table coordinates, and what goes with it.

    `reference` holds the specified motions and their response
    transformation. `ceilings` holds each limited motion's autospectrum
    ceiling and `free` the highest measured autospectrum of each resolved
    free motion, both on the reference's lines and in `units`. Neither is
    in the reference, and nothing here enforces a ceiling. A specified
    motion entered as zero (`at_zero`) is in the reference and not in the
    folder a controller reads (`as_controlled`).
    """

    reference: ReferenceMatrix
    geometry: RigidGeometry
    fit: RigidFit
    states: dict[str, str]
    rotations: str
    ceilings: dict[str, np.ndarray] = field(default_factory=dict)
    free: dict[str, np.ndarray] = field(default_factory=dict)
    quality: tuple[FitQuality, ...] = ()
    findings: tuple[dict[str, Any], ...] = ()
    condition_limit: float = CONDITION_LIMIT
    #: the motions specified though the layout resolves them poorly
    accepted: tuple[str, ...] = ()
    #: the share the rigid fit was held to
    rigid_share: float = 1.0 - RESIDUAL_THRESHOLD
    #: the reference point the levels were derived at, once `moved`
    derived_at: tuple[float, float, float] | None = None

    @property
    def unchecked_motions(self) -> dict[str, tuple[str, ...]]:
        """Each specified or limited motion that rests on gauges the others
        do not check (`RigidFit.unchecked`), with those gauges."""
        alone = self.fit.unchecked(self.rigid_share)
        rests = {m: tuple(g for g in self.fit.rests_on(m) if g in alone)
                 for m in MOTIONS if self.states[m] != 'free'}
        return {m: gauges for m, gauges in rests.items() if gauges}

    @property
    def at_zero(self) -> tuple[str, ...]:
        """The specified motions that are zero at every line, which no
        controller can hold: a level of zero has no decibels."""
        asked = self.reference.autospectra.any(axis=0)
        return tuple(m for m, some in zip(self.reference.channels, asked) if not some)

    def as_controlled(self) -> TableReference:
        """This reference as a controller can run it: a motion at zero
        (`at_zero`) is free, and out of the reference and of its response
        transformation. The others keep their levels and cross terms."""
        zero = self.at_zero
        if not zero:
            return self
        old = self.reference
        at = [k for k, m in enumerate(old.channels) if m not in zero]
        kept = tuple(old.channels[k] for k in at)
        reference = replace(
            old, matrix=old.matrix[:, at][:, :, at], channels=kept,
            units=tuple(old.units[k] for k in at),
            levels=tuple(row for row in old.levels if row['channel'] in kept),
            average=None if old.average is None else old.average[:, at][:, :, at],
            highest=None if old.highest is None else old.highest[:, at],
            zeroed=tuple(z for z in old.zeroed if not set(z.pair) & set(zero)),
            dimensions=tuple(old.dimensions[k] for k in at) if old.dimensions else (),
            transform=ResponseTransform(old.transform.matrix[at], kept, old.transform.columns))
        return replace(self, reference=reference,
                       states={**self.states, **dict.fromkeys(zero, 'free')})

    @property
    def units(self) -> dict[str, str]:
        """The unit of each motion; levels are its square per hertz."""
        return dict(zip(MOTIONS, self.geometry.units(self.rotations)))

    def moved(self, point: Sequence[float]) -> TableReference:
        """The same reference restated at another point of the rigid part.

        It needs all six motions specified: a rotation that is not known
        changes the translations at the new point by an unknown amount. The
        levels were derived at the old point, so no limit or cap on them is
        restated, and the notes say where they were set. So does the
        statement of the cross terms: a pair set to zero there is not zero
        here, and `zeroed` is empty. A translation that
        a poorly resolved rotation reaches at the new point is refused, as
        `derive_table_reference` does, unless it was accepted by name.
        """
        given = isinstance(self.geometry, MotionPoint)
        if given:
            raise ValueError('these are the motions of the point they were mapped to; make the map '
                             'about the other point instead')
        if any(state != 'specified' for state in self.states.values()):
            raise ValueError('moving the reference point needs all six motions specified; '
                             'derive the reference again at the new point instead')
        geometry = replace(self.geometry, reference_point=tuple(point))
        m = point_change(self.geometry.reference_point, geometry.reference_point,
                         geometry.rotation_scale(self.rotations))
        old = self.reference
        g = m @ old.matrix @ m.T
        fit = fit_rigid(geometry)
        findings = (*(f for f in self.findings if f['kind'] not in _LAYOUT_FINDINGS),
                    *_layout_findings(fit, self.states, self.rigid_share, self.condition_limit,
                                      self.accepted))
        # what was set at the point the reference was derived at stays said of
        # that point, however often it is moved
        if self.derived_at is None:
            at = 'the motions at ({:g}, {:g}, {:g}) {}'.format(
                *self.geometry.reference_point, self.geometry.length_unit)
            cross_terms = (f'{old.cross_terms}, as set with {at}; at this point the '
                           'translations hold the rotations too, and their cross terms are '
                           'what that makes them at every line')
            said = (f'the levels, the pairs set to zero and any repair were set with {at}, and '
                    'the settings and repairs stated are for that point')
            notes = (*old.notes, said)
        else:
            cross_terms, notes = old.cross_terms, old.notes
        reference = replace(
            old, matrix=0.5 * (g + np.conj(np.swapaxes(g, 1, 2))),
            average=None if old.average is None else m @ old.average @ m.T,
            highest=None, levels=(), zeroed=(), cross_terms=cross_terms, notes=notes,
            transform=ResponseTransform(fit.rows(MOTIONS, self.rotations), MOTIONS,
                                        old.transform.columns))
        return replace(self, reference=reference, geometry=geometry, fit=fit,
                       findings=findings,
                       derived_at=self.derived_at or self.geometry.reference_point)

    def assumptions(self) -> list[str]:
        """What the reference file's provenance says of the coordinates."""
        g = self.geometry
        units = self.units
        fitted = (f'rigid-body response transformation over {count_of(len(g.sensors), "sensor")}, '
                  f'condition '
                  f'{self.fit.condition:.4f}, {self.fit.scaled_condition:.4g} scaled to the '
                  f'layout; translations in {units["X"] or "no declared unit"}, '
                  f'rotations in {units["RX"] or "no declared unit"}')
        given = isinstance(g, MotionPoint)
        if given:
            fitted = (f'the motions {", ".join(self.fit.resolved)} as they were given, and no fit to '
                      f'sensors; translations in {units["X"] or "no declared unit"}, rotations in '
                      f'{units["RX"] or "no declared unit"}')
        said = [fitted,
                'motions at ({:g}, {:g}, {:g}) {}'.format(*g.reference_point, g.length_unit)]
        said += ['sensor {} at ({:g}, {:g}, {:g}) {}, direction ({:g}, {:g}, {:g})'.format(
            s.label, *s.position, g.length_unit, *s.direction)
            for s in (() if given else g.sensors)]
        for state in STATES[1:]:
            named = [m for m in MOTIONS if self.states[m] == state]
            if named:
                said.append(f'{state}, not in the reference: {", ".join(named)}')
        said += [f'{m} rests on {", ".join(gauges)}, which the other gauges do not check'
                 for m, gauges in self.unchecked_motions.items()]
        said += [f'{f["kind"]}: {f["effect"]}' for f in self.findings]
        return said

    def as_dict(self) -> dict[str, Any]:
        """The geometry, the states and the ceilings as plain values.
        `limited_motions` holds each limited motion's weights, one per
        sensor in the order of `sensors`, which is the controls' order, and
        its unit. The controller works the weights out again from the
        sensors, by the same fit."""
        g = self.geometry
        return {
            'sensors': [{'label': s.label, 'position': list(s.position),
                         'direction': list(s.direction)} for s in g.sensors],
            'reference_point': list(g.reference_point), 'sensor_unit': g.sensor_unit,
            'length_unit': g.length_unit, 'units': self.units, 'states': self.states,
            'source': self.reference.source,
            'frequencies_hz': self.reference.frequencies.tolist(),
            'ceilings_psd': {m: v.tolist() for m, v in self.ceilings.items()},
            'limited_motions': {
                m: {'weights': self.fit.rows([m], self.rotations)[0].tolist(),
                    'unit': self.units[m]} for m in self.ceilings},
            'free_highest_psd': {m: v.tolist() for m, v in self.free.items()},
            'unchecked_motions': {m: list(g) for m, g in self.unchecked_motions.items()},
            'findings': list(self.findings)}

    def write(self, folder: str | os.PathLike, *, df_hz: float, lines: int,
              assumptions: Sequence[str] = (), created_unix_secs: int | None = None) -> str:
        """Write the controller's reference folder, its response
        transformation in it, and beside it `GEOMETRY_FILE`: the sensors the
        transformation expects and each limited motion's ceiling, weights
        and unit, which the layout has no field for. The random module for
        several shakers reads that file and holds a limited motion when its
        setup asks for it. A motion at zero is written as free
        (`as_controlled`), and `entered_at_zero` names it. `assumptions` are
        said in the reference's provenance before those of the coordinates.
        Returns the content hash."""
        zero, run = self.at_zero, self.as_controlled()
        digest = run.reference.write(
            folder, df_hz=df_hz, lines=lines, unit=self.geometry.sensor_unit or 'not declared',
            assumptions=[*assumptions, *run.assumptions()], created_unix_secs=created_unix_secs)
        said = {'content_hash': digest, **run.as_dict(),
                **({'entered_at_zero': list(zero)} if zero else {})}
        path = os.path.join(os.fspath(folder), GEOMETRY_FILE)
        from ..io.atomic import once_free

        with open(path + '.partial', 'w', encoding='utf-8') as f:
            json.dump(said, f, indent=2)
        once_free(os.replace, path + '.partial', path)
        return digest


#: the kinds of finding that depend on the layout and the reference point
#: and not on a record
_LAYOUT_FINDINGS = ('gauge_unchecked', 'motions_poorly_resolved')


def _gauges_unchecked(fit: RigidFit, states: Mapping[str, str], share: float
                      ) -> list[dict[str, Any]]:
    """A finding for each gauge the others do not check. Where none can be,
    `FitQuality.finding` says so for the whole fit."""
    if len(fit.kinematic) <= fit.rank:
        return []
    out = []
    for gauge, redundancy in fit.unchecked(share).items():
        rests = [m for m in fit.resolved if states[m] != 'free' and gauge in fit.rests_on(m)]
        how = (f'no other gauge checks {gauge}' if redundancy == 0.0 else
               f'a departure of {gauge} shows at only {redundancy:.2g} of its size')
        out.append({
            'kind': 'gauge_unchecked',
            'where': {'gauge': gauge, 'motions': rests},
            'size': {'redundancy': redundancy, 'needed': 1.0 - float(share)},
            'effect': f'{how}, so an error or a bend there is read as rigid motion with '
                      'nothing to show it' + (f'; {", ".join(rests)} rests on it' if rests
                                              else ''),
            'default_action': 'accept_unchecked',
            'actions': ['accept_unchecked', 'add_gauges', 'specify_at_gauges'],
            'person_only': True})
    return out


def _far_off(fit: RigidFit, found: Sequence[str], accepted: Sequence[str]) -> dict[str, Any]:
    """The finding for a reference point so far from the gauges that their
    noise in the rotations is read there as translation."""
    points = np.array([s.position for s in fit.geometry.sensors])
    from_middle = points - points.mean(axis=0)
    away = float(np.linalg.norm(np.array(fit.geometry.reference_point) - points.mean(axis=0)))
    spread, unit = float(np.sqrt(np.mean(np.sum(from_middle ** 2, axis=1)))), fit.geometry.length_unit
    raised = fit.noise_raised
    named = ', '.join(f'{m} (gauge noise raised {raised[m]:.3g} times)' for m in found)
    return {
        'kind': 'motions_poorly_resolved',
        'where': {'motions': list(found), 'accepted': [m for m in found if m in accepted]},
        'size': {'noise_raised': raised, 'limit': RAISE_LIMIT},
        'effect': f'the reference point is {away:.3g} {unit} from the middle of gauges that '
                  f'spread {spread:.3g} {unit} about it, so their noise in the rotations is read '
                  f'there as translation: {named}. Where the point moves no more than the gauges '
                  'do, its level may be that noise; a point nearer the gauges, or gauges farther '
                  'apart, lowers it',
        'default_action': 'leave_free',
        'actions': ['leave_free', 'add_gauges', 'accept_by_name'],
        'person_only': False}


def _layout_findings(fit: RigidFit, states: Mapping[str, str], share: float, limit: float,
                     accepted: Sequence[str]) -> list[dict[str, Any]]:
    """What the layout alone puts in doubt. A specified motion it resolves
    poorly, and not accepted by name, is refused."""
    unchecked = _gauges_unchecked(fit, states, share)
    poor = fit.poorly_resolved(limit)
    refused = [m for m in poor if states[m] == 'specified' and m not in accepted]
    condition, gain = fit.scaled_condition, fit.noise_gain
    if refused:
        raise ValueError(
            f'these sensors do not resolve {", ".join(refused)} well enough to specify: the '
            f'layout\'s condition number is {condition:.4g}, over the limit of {limit:g}. Add '
            'sensors off the line or plane the others share, leave the motion free, or accept '
            'it by name')
    if far := [m for m in fit.far_off() if m not in poor and states[m] != 'free']:
        unchecked.append(_far_off(fit, far, accepted))
    if condition <= limit:
        return unchecked
    named = ', '.join(f'{m} (gauge noise raised {gain[m]:.3g} times)' for m in poor)
    return [*unchecked, {
        'kind': 'motions_poorly_resolved',
        'where': {'motions': list(poor), 'accepted': [m for m in poor if m in accepted]},
        'size': {'condition': condition, 'limit': float(limit), 'noise_gain': gain},
        'effect': f'the layout\'s condition number is {condition:.4g}, over the limit of '
                  f'{limit:g}' + (f'; poorly resolved: {named}, so their levels may be the '
                                  'gauges\' noise and not the motion' if poor else
                                  '; no motion at this point carries it'),
        'default_action': 'leave_free',
        'actions': ['leave_free', 'add_gauges', 'accept_by_name'],
        'person_only': True}]


def _rule(method: str, settings: Mapping[str, Any], motions: Sequence[str]) -> LevelRule:
    """A method's level rule for some motions; an exponent may be given by
    motion."""
    settings = dict(settings)
    if method == 'limit_rebuild':
        return limit_levels(**settings)
    if method == 'damage_weighted':
        return damage_weighted_levels(**settings)
    if method != 'annex':
        raise ValueError(f'unknown method {method!r}; one of ' + ', '.join(map(repr, METHODS)))
    exponent = settings.get('exponent')
    if isinstance(exponent, Mapping):
        missing = [m for m in motions if m not in exponent]
        if missing:
            raise ValueError(f'no fatigue exponent given for {", ".join(missing)}')
        settings['exponent'] = [exponent[m] for m in motions]
    elif exponent is not None and np.ndim(exponent):
        raise ValueError('give one fatigue exponent, or one by motion: {"X": ..., "RX": ...}')
    return annex_levels(**settings)


def _entered(reference: ReferenceMatrix, levels: Mapping[str, Any] | None,
             states: Mapping[str, str]) -> ReferenceMatrix:
    """The reference with the levels entered in place of those its records
    gave: what a rule said of a level it no longer has is taken out."""
    given = dict(levels or {})
    for m in given:
        if states.get(m) != 'specified':
            raise ValueError(f'a level is given for {m}, which is {states.get(m, "not a motion")}; '
                             'mark it specified to give it one')
    if not given:
        return reference
    f, matrix = reference.frequencies, reference.matrix.copy()
    highest = None if reference.highest is None else reference.highest.copy()
    # a rule's note of one level starts with its name
    notes = [note for note in reference.notes
             if not note.startswith(tuple(f'{m} {said}' for m in given
                                          for said in ('was held to', 'stands more than')))]
    for m, value in given.items():
        k = reference.channels.index(m)
        value = np.asarray(value, dtype=float)
        if value.shape not in ((), f.shape) or not (np.isfinite(value) & (value >= 0)).all():
            raise ValueError(f'the level of {m} is a density of zero or more, or one for each of '
                             f'the {f.size} lines')
        value = np.broadcast_to(value, f.shape)
        was = np.real(matrix[:, k, k])
        factor = np.sqrt(np.divide(value, was, out=np.zeros(f.size), where=was > 0))
        matrix[:, k, :] *= factor[:, None]
        matrix[:, :, k] *= factor[:, None]
        matrix[:, k, k] = value
        if highest is not None:
            highest[:, k] = np.nan               # no cap was applied to it
        notes.append(f'{m} was entered as zero. {NOT_CONTROLLED}' if not value.any() else
                     f'the level of {m} was entered, and is not what the records gave; its '
                     'coherence and phase are the records\'')
    if not np.real(np.einsum('kii->ki', matrix)).any():
        raise ValueError('every motion is at zero; a reference holds at least one level')
    return replace(
        reference, matrix=matrix, highest=highest, notes=tuple(notes),
        levels=tuple(row for row in reference.levels if row['channel'] not in given),
        findings=tuple(each for each in reference.findings
                       if each.get('where', {}).get('channel') not in given),
        settings={**reference.settings, 'levels_entered': sorted(given, key=MOTIONS.index)})


def derive_table_reference(
        records: Sequence[RecordMatrix], geometry: RigidGeometry,
        states: Mapping[str, str], *, rigid_share: float, method: str = 'annex',
        rotations: str = 'sensor', ceilings: Mapping[str, Any] | None = None,
        levels: Mapping[str, Any] | None = None,
        band: tuple[float, float] | None = None,
        coherence_confidence: float | None = COHERENCE_CONFIDENCE,
        coherence_floor: float = 0.0,
        cross_bands: Sequence[tuple[float, float]] | None = None,
        repair: str = REPAIRS[0], condition_limit: float = CONDITION_LIMIT,
        accept_poorly_resolved: Sequence[str] = (), **settings: Any) -> TableReference:
    """A reference for the motions of a rigid part, from its sensors.

    Parameters
    ----------
    records : sequence of RecordMatrix
        The sensors' records, their channels in the geometry's order.
    geometry : RigidGeometry
        The sensors, the reference point and the units.
    states : mapping
        Each motion's state (`motion_states`).
    rigid_share : float
        The share the rigid fit is held to (`FitQuality.holds`). Where a
        record's fit fails it, a finding says so; the reference is not cut
        on its own. A gauge the others cannot check to this share is a
        finding too.
    method : str, default 'annex'
        One of `reference_matrix.METHODS`; `settings` are that method's
        (`derive_annex`, `derive_limit_rebuild`, `derive_damage_weighted`).
        By the annex's method an exponent may be a mapping by motion.
    rotations : str, default 'sensor'
        One of `ROTATIONS`.
    ceilings : mapping, optional
        A limited motion's ceiling, a density or one per line of the
        reference, in the motion's unit squared per hertz. A limited motion
        not named takes the level the method gives it.
    levels : mapping, optional
        A specified motion's level where it is entered and not taken from the
        records: a density or one per line of the reference, in the motion's
        unit squared per hertz; 0 for none of the motion. The coherence and
        phase stay as the records have them, but a line at zero has no cross
        term. No cap, margin or time is applied to a level entered.
    band, coherence_confidence, coherence_floor, cross_bands, repair
        As for `derive_annex`.
    condition_limit : float, default `CONDITION_LIMIT`
        The layout's condition number (`RigidFit.scaled_condition`) over
        which its poorly resolved motions are refused.
    accept_poorly_resolved : sequence of str, optional
        The motions to specify although the layout resolves them poorly.
    """
    states = motion_states(None, **states)
    accepted = tuple(accept_poorly_resolved)
    for m in accepted:
        if m not in MOTIONS:
            raise ValueError(f'{m!r} is not a motion; one of ' + ', '.join(MOTIONS))
    fit = fit_rigid(geometry)
    by_state = {s: [m for m in MOTIONS if states[m] == s] for s in STATES}
    specified, limited = by_state['specified'], by_state['limited']
    if not specified:
        raise ValueError('no motion is specified; a reference holds at least one')
    given = dict(ceilings or {})
    stray = [m for m in given if m not in limited]
    if stray:
        raise ValueError(f'a ceiling is given for {", ".join(stray)}, which is not limited')
    fit.rows(specified + limited)             # refuses a motion not resolved
    in_layout = _layout_findings(fit, states, rigid_share, condition_limit, accepted)

    moved = [to_motions(r, fit, rotations) for r in records]

    def only(motions: Sequence[str]) -> list[RecordMatrix]:
        at = [fit.resolved.index(m) for m in motions]
        return [replace(r, matrix=r.matrix[:, at][:, :, at], channels=tuple(motions),
                        unit=tuple(r.unit[k] for k in at)) for r in moved]

    reference = rebuild(combined_for(method, only(specified), band, **settings), method,
                        _rule(method, settings, specified),
                        coherence_confidence=coherence_confidence,
                        coherence_floor=coherence_floor, cross_bands=cross_bands,
                        repair=repair)
    reference = _entered(reference, levels, states)
    dims = dict(zip(MOTIONS, geometry.dimensions()))
    reference = replace(
        reference, dimensions=tuple(dims[m] for m in specified),
        transform=ResponseTransform(fit.rows(specified, rotations), tuple(specified),
                                    tuple(s.label for s in geometry.sensors)))
    f = reference.frequencies
    held: dict[str, np.ndarray] = {}
    for m in limited:
        if m in given:
            value = np.asarray(given[m], dtype=float)
            if value.shape not in ((), f.shape) or not (np.isfinite(value) & (value > 0)).all():
                raise ValueError(f'the ceiling of {m} is a positive density, or one for each '
                                 f'of the {count_of(f.size, "line")}')
            held[m] = np.broadcast_to(value, f.shape).copy()
        else:
            levels, _rows, _settings, said = _rule(method, settings, [m])(
                combined_for(method, only([m]), band, **settings))
            held[m] = levels[:, 0]
            reference = replace(reference, notes=(*reference.notes, *(
                f'ceiling: {note}' for note in said if note not in reference.notes)))
    keep = np.isin(records[0].frequencies, f)
    free = {m: np.maximum(np.max([_diagonal(r.matrix)[keep, 0] for r in only([m])], axis=0), 0)
            for m in by_state['free'] if m in fit.resolved}
    quality = () if isinstance(geometry, MotionPoint) else tuple(
        fit_quality(replace(r, frequencies=f, matrix=r.matrix[keep],
                            label=r.label or f'record {k + 1}'), fit)
        for k, r in enumerate(records))
    findings = [found for q in quality if (found := q.finding(rigid_share)) is not None]
    findings += in_layout
    if fit.unresolved:
        findings.append({
            'kind': 'motions_unresolved', 'where': {'motions': list(fit.unresolved)},
            'size': {'sensors': len(geometry.sensors), 'rank': fit.rank, 'of': len(MOTIONS)},
            'effect': 'these motions are not estimated, so they are neither specified nor '
                      'reported',
            'default_action': 'specify_resolved',
            'actions': ['specify_resolved', 'add_gauges'],
            'person_only': False})
        if limited:
            findings.append({
                'kind': 'limits_refused_by_controller', 'where': {'motions': list(limited)},
                'size': {'sensors': len(geometry.sensors), 'rank': fit.rank,
                         'of': len(MOTIONS)},
                'effect': f'the sensors resolve {fit.rank} of the six motions, and the '
                          'controller refuses the limited motions of a set that does not '
                          'resolve all six',
                'default_action': 'add_gauges', 'actions': ['add_gauges', 'leave_free'],
                'person_only': True})
    return TableReference(reference, geometry, fit, states, rotations, held, free, quality,
                          tuple(findings), float(condition_limit), accepted,
                          float(rigid_share))


def derive_transformed_reference(
        records: Sequence[RecordMatrix], matrix: Any, labels: Sequence[str],
        units: str | Sequence[str], *, method: str = 'annex',
        band: tuple[float, float] | None = None,
        coherence_confidence: float | None = COHERENCE_CONFIDENCE,
        coherence_floor: float = 0.0,
        cross_bands: Sequence[tuple[float, float]] | None = None,
        repair: str = REPAIRS[0], **settings: Any) -> ReferenceMatrix:
    """A reference in coordinates the caller defines: y = T x, for `matrix`
    any full-row-rank matrix of rows x channels (a mean and differences,
    say), with a label and a unit per row. The rest is as for
    `derive_table_reference`; the transformation travels with the result.
    """
    rows = [transformed_record(r, matrix, labels, units) for r in records]
    made = rebuild(combined_for(method, rows, band, **settings), method, _rule(method, settings, tuple(labels)),
                   coherence_confidence=coherence_confidence,
                   coherence_floor=coherence_floor, cross_bands=cross_bands,
                   repair=repair)
    return replace(made, transform=ResponseTransform(np.asarray(matrix), tuple(labels),
                                                     records[0].channels))
