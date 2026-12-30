"""One axis of a component's interface, taken from a matrix of its motion, and what testing one axis
at a time leaves out.

A single-axis test shakes the component along X, then Y, then Z. The interface in service moves in
six motions at once, and each point of it moves differently. `Interface` holds what a matrix says of
that motion, whichever way it says it: as the six motions of the reference point, or as the points
themselves. `WAYS` are the ways one line for one axis is taken from it, each with what it keeps and
what it gives up. `left_out` is what no single-axis line can hold, a band at a time.

Every quantity here is a description of the data and none is a test: there is no amount under which
what is left out is said to be small. The decibels quoted beside a way are from the project's own
simulated study (random only, two families of 24 simulated structures), which does not single one
out.

Matrices are lines x channels x channels, stored as conj(X_a) X_b, accelerations in one unit and
rotations in that unit per meter, so a kinematic row [n, r x n] reads both."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple

import numpy as np

from . import table_coordinates as tc
from .component_map import octaves
from .drive_prediction import through
from .ranges import hertz
from .specify_findings import SpecifyFinding, first_few
from .wording import Needs

AXES = tc.MOTIONS[:3]
ROTATIONS = tc.MOTIONS[3:]


class Way(NamedTuple):
    """One way of taking an axis, in words: its `label`, what the line `is`, what it `keeps` and
    `gives_up`, how it came out in the simulated `study`, and the `control` that matches it."""

    label: str
    line: str
    keeps: str
    gives_up: str
    study: str
    control: str


WAYS: dict[str, Way] = {
    'reference_point': Way(
        'Translation of the reference point', 'the translation of the reference point',
        'The motion of the interface as a whole',
        'What the rotations do at the points, which move more than the reference point',
        'Under-tested by about 6.0 dB on the box family and 3.6 dB on the frame family, where it '
        'and the average came nearer than the envelope',
        'control on one point, at the reference point'),
    'envelope': Way(
        'Envelope over the interface points', 'the envelope over the interface points',
        'The highest point at every frequency',
        'That no one point has every peak: the line is over the motion of each of them',
        'Came nearest on the box family, and over-tested by about 6.5 dB on the frame family',
        'control on the maximum of the interface points'),
    'average': Way(
        'Average over the interface points', 'the power average over the interface points',
        'The mean power of the points, what the rotations add included',
        'The points that move more than the average',
        'Came nearer than the envelope on the frame family',
        'control on the average of the interface points'),
    'zone': Way(
        'Statistical limit over the interface points as one zone',
        'every interface point, for a limit over the points and the records together',
        'The scatter from point to point, with that from record to record',
        'Which point was which, and that the points of one record are not independent of each other',
        'Not tried in the study',
        'control on the average of the interface points'),
    'response': Way(
        'Matched to the component\'s response', 'the input that gives the component\'s response',
        'The response the component had in service',
        'The motion of the interface itself',
        'Over-tested by about 11 dB on the frame family, and was not tried on the box family',
        'control on the interface, with the response of the component watched'),
}
#: the way taken where nobody chose one
DEFAULT_WAY = 'envelope'
#: the ways of taking an axis from a waveform, a history or a tone. An envelope and an average are of
#: spectra: neither is the motion of any point, so neither can be played
WAVEFORM_WAYS: dict[str, Way] = {
    'reference_point': Way(
        'Translation of the reference point', 'the translation of the reference point',
        'The motion of the interface as a whole', 'What the rotations do at the points',
        WAYS['reference_point'].study, 'control at the reference point'),
    'point': Way(
        'One interface point', 'the motion of one interface point',
        'The motion that point had, what the rotations add included',
        'The points that move more than it', 'Not tried in the study', 'control at that point'),
    'every_point': Way(
        'Every interface point, each a record of its own', 'the motion of every interface point',
        'Every point\'s motion, for a limit over the points and the records together',
        'Which point was which, once a limit is taken, and that the points of one record are not '
        'independent of each other', 'Not tried in the study',
        'control on the maximum of the interface points'),
}
DEFAULT_WAVEFORM_WAY = 'every_point'
#: what a tested axis is of, for what is lost when the axes are run apart
SHOCKED, PLAYED, TONES = 'shock', 'replication', 'tones'
#: what is lost of each, and its sentence for a specification sheet
_APART = {
    SHOCKED: ('The peaks along the axes no longer fall together, or apart, as they did.', (
        'The shock moved the component along its three axes at once. Tests along one axis at a time do '
        'not keep the timing between the axes.')),
    PLAYED: ('What the motions along the axes did together is not played.', (
        'The histories of the three axes happened together. Each is played on its own, one after '
        'another.')),
    TONES: ('The component moves along a line in each test, and not along the ellipse it moved along.', (
        'A tone moved the component along its three axes at once. Tests along one axis at a time do not '
        'keep the phase between the axes.')),
}

#: what the last way needs of every record, which this package does not bring together
RESPONSE_NEEDS = ('not available here: it needs the component on its test fixture, measured or '
                  'modeled, from the motion of the base along each axis to the component\'s response '
                  'points, and the field of every record at those points. Compare Component Test with '
                  'Field shows how near a test taken another way comes to the response')
STUDY = ('Simulated, random only, on two families of 24 simulated structures. The study does not '
         'single out a way')
#: what is known of the difference before any data is looked at
STANDING = ('In simulation, on two families of 24 simulated structures under random vibration, '
            'running the axes one at a time lost about 1.6 dB of the component\'s stress in both '
            'families, and dropping the rotations lost about 1.0 dB on a box family and 1.7 dB on a '
            'frame family')
#: the same of a waveform, by what it is of. Nothing was simulated of tones
STANDING_OF = {
    SHOCKED: ('In simulation, on two families of 24 simulated structures on a rigid fixture, one pulse made '
              'to match the shock response spectrum of each axis, one axis at a time, read about 6 to 9 dB '
              'low in the component\'s peak stress: 8.6 dB on a box family and 6.2 dB on a frame family. '
              'That is all such tests lose together, and not what running the axes in turn loses alone. It '
              'was reported by the study, and was not one of its hypotheses'),
    PLAYED: ('In simulation, on two families of 24 simulated structures on a rigid fixture, each axis\'s own '
             'history at one reference point, replayed one axis at a time, read about 6 to 7 dB low in the '
             'component\'s peak stress: 7.1 dB on a box family and 6.4 dB on a frame family. The replay '
             'also leaves out the rotations and the motion of the mounts against each other, so running '
             'the axes in turn is only part of that, roughly a fifth to a half of it, which was explored '
             'and not tested'),
}


def standing(findings: Iterable[Mapping[str, Any]]) -> str:
    """What is known from simulation of testing one axis at a time, of what these findings, as a step
    holds them, say was taken: '' where nothing is."""
    kinds = {each['kind']: (each.get('details') or {}).get('facts') or {} for each in findings}
    return STANDING if 'axes_run_apart' in kinds else STANDING_OF.get(
        kinds.get('axes_not_together', {}).get('of'), '')


#: the findings that say what a test along one axis leaves out and how the axis was taken, which a
#: specification sheet keeps together
LEFT_OUT = ('axis_way', 'rotations_left_out', 'axes_run_apart', 'axes_not_together', 'interface_not_rigid',
            'axis_tests_not_predicted', 'cross_axis_of_test')

#: the published bound on the cross-axis motion of a single-axis random test: the largest share of
#: the in-axis density under and over the frequency
CROSS_REFERENCE = 'MIL-STD-810H, Method 514.8, Table 514.8-II'
CROSS_SPLIT_HZ, CROSS_BELOW, CROSS_ABOVE = 500.0, 0.5, 1.0

#: a lever arm in meters, a direction or a share under which there is none but for rounding
_NOTHING = 1e-9
#: a line this far under the motion of the points is the rounding of a motion that is not there
_NO_MOTION = 1e-12


def _diagonal(matrix: np.ndarray) -> np.ndarray:
    return np.maximum(np.einsum('kii->ki', matrix).real, 0.0)


def _of(rows: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    """The matrix of `rows` times the channels."""
    return through(np.broadcast_to(rows, (len(matrix), *rows.shape)), matrix)


@dataclass(frozen=True, eq=False)
class Interface:
    """What one matrix says of the motion of a component's interface.

    `from_motions` or `from_points` makes one; the rest reads it.
    """

    frequencies: np.ndarray
    matrix: np.ndarray
    #: motions x channels, a row of nan for a motion the matrix does not give
    motions: np.ndarray
    #: by axis: {point: its row of channels}
    points: Mapping[str, Mapping[str, np.ndarray]]
    #: points x 3, meters from the reference point, of every interface point
    arms: np.ndarray
    #: whether the matrix holds the six motions, and the points are computed from them
    computed_points: bool
    #: channels x channels, what the rigid fit leaves; None where there is nothing to fit
    residual: np.ndarray | None = None
    #: why the share that is not rigid is not known, '' where it is
    no_residual: str = ''
    notes: tuple[str, ...] = field(default=())

    @classmethod
    def from_motions(cls, frequencies: Any, matrix: Any, held: Sequence[str],
                     points: Mapping[str, Sequence[float]]) -> Interface:
        """Of the motions of the reference point named by `held`; `points` are the interface's, by
        label, in meters from it."""
        matrix = _whole(matrix)
        motions = np.full((6, len(held)), np.nan)
        for k, name in enumerate(held):
            motions[tc.MOTIONS.index(name)] = np.eye(len(held))[k]
        arms = np.array(list(points.values()), dtype=float).reshape(-1, 3)
        rows: dict[str, dict[str, np.ndarray]] = {}
        for a, axis in enumerate(AXES):
            rows[axis] = {}
            for label, arm in zip(points, arms, strict=True):
                row = np.concatenate([np.eye(3)[a], np.cross(arm, np.eye(3)[a])])
                used = np.abs(row) > _NOTHING
                if np.isfinite(motions[used]).all():
                    rows[axis][label] = row[used] @ motions[used]
        return cls(np.asarray(frequencies, dtype=float), matrix, motions, rows, arms, True,
                   no_residual='the matrix holds the motions of a rigid interface, and how far the '
                               'interface bends is not in them')

    @classmethod
    def from_points(cls, frequencies: Any, matrix: Any, geometry: tc.RigidGeometry,
                    of: Sequence[str], points: Mapping[str, Sequence[float]]) -> Interface:
        """Of the interface points themselves: `geometry` places the channels about the reference
        point, and `of` is the label of the point each channel is at."""
        matrix = _whole(matrix)
        fit = tc.fit_rigid(geometry)
        motions = np.where(np.isin(tc.MOTIONS, fit.resolved)[:, None], fit.transformation, np.nan)
        directions = fit.kinematic[:, :3]
        rows: dict[str, dict[str, np.ndarray]] = {axis: {} for axis in AXES}
        for label in dict.fromkeys(of):
            at = [k for k, each in enumerate(of) if each == label]
            # what the point's channels say of a direction, theirs or not
            inverse = np.linalg.pinv(directions[at])
            seen = inverse @ directions[at]
            for a, axis in enumerate(AXES):
                if np.abs(seen[a] - np.eye(3)[a]).max() < 1e-6:
                    row = np.zeros(len(of))
                    row[at] = inverse[a]
                    rows[axis][label] = row
        free = np.diag(fit.projector) > tc.UNCHECKED
        why = '' if free.any() else ('the points have no more channels than rigid motions, so a fit '
                                     'passes through every one of them whether the interface bends '
                                     'or not')
        return cls(np.asarray(frequencies, dtype=float), matrix, motions, rows,
                   np.array(list(points.values()), dtype=float).reshape(-1, 3), False,
                   None if why else fit.projector, why)

    # ---- one axis -----------------------------------------------------------

    def rests_on(self, axis: str) -> dict[str, float]:
        """{motion: the longest arm in meters} of the motions that move a point along an axis: the
        translation along it, whose arm is 1 of itself, and the rotations about the other two."""
        a = AXES.index(axis)
        arm = np.abs(np.cross(self.arms, np.eye(3)[a])) if len(self.arms) else np.zeros((1, 3))
        return {axis: 1.0, **{ROTATIONS[k]: float(arm[:, k].max()) for k in range(3) if k != a}}

    def lacks(self, axis: str) -> list[str]:
        """The motions an axis rests on that the matrix does not give."""
        return [m for m, arm in self.rests_on(axis).items() if arm > _NOTHING
                and not np.isfinite(self.motions[tc.MOTIONS.index(m)]).all()]

    def level(self, axis: str, way: str) -> dict[str, np.ndarray]:
        """{point: its autospectrum along an axis}, one line for every way but 'zone', which has one
        for each interface point.

        Raises
        ------
        ValueError
            Where the matrix has no number to give for it, in words that say what would.
        """
        if way not in WAYS:
            raise ValueError(f'a way is one of {", ".join(WAYS)}, not {way!r}')
        if way == 'response':
            raise Needs(f'{WAYS[way].label} is {RESPONSE_NEEDS}. Take the axis another way', 'way')
        if way == 'reference_point':
            row = self.motions[AXES.index(axis)]
            if not np.isfinite(row).all():
                raise Needs(self._no_reference(axis), 'way')
            out = {'the reference point': _diagonal(_of(row[None], self.matrix))[:, 0]}
        else:
            rows = self.points[axis]
            if not rows:
                raise Needs(self._no_points(axis), 'way')
            each = _diagonal(_of(np.array(list(rows.values())), self.matrix)).T
            out = dict(zip(rows, each, strict=True)) if way == 'zone' else {
                'the interface points': each.max(axis=0) if way == 'envelope' else each.mean(axis=0)}
        largest = _diagonal(self._everywhere()).max(initial=0.0)
        if max(line.max(initial=0.0) for line in out.values()) <= _NO_MOTION * largest or not largest:
            raise Needs(f'there is no motion along {axis} to take'
                        + (': the reference point stands still while the points move, so take the '
                           'axis from the points' if way == 'reference_point' and largest else ''),
                        'way')
        return out

    def rows(self, axis: str, way: str, point: str = '') -> dict[str, np.ndarray]:
        """{point: the channels' part in its motion along an axis}, for a waveform, one row for each line
        there is by a way of `WAVEFORM_WAYS`; '' names the reference point.

        Raises
        ------
        ValueError
            Where the record has no such motion to give, in words that say what would.
        """
        if way not in WAVEFORM_WAYS:
            raise ValueError(f'a way of a waveform is one of {", ".join(WAVEFORM_WAYS)}, not {way!r}')
        if way == 'reference_point':
            row = self.motions[AXES.index(axis)]
            if not np.isfinite(row).all():
                raise Needs(self._no_reference(axis), 'history_way')
            return {'': row}
        held = self.points[axis]
        if not held:
            raise Needs(self._no_points(axis), 'history_way')
        if way == 'every_point':
            return dict(held)
        if point not in held:
            raise Needs(f'{point or "the point"} has no motion along {axis} in it: name one of '
                        f'{first_few(list(held), "points")}, or make a map that gives it', 'point')
        return {point: held[point]}

    @staticmethod
    def _no_reference(axis: str) -> str:
        return (f'the translation of the reference point along {axis} is not in it, and no rigid fit of '
                'its points gives it: map with more points or directions, or take the axis from the '
                'points')

    def _no_points(self, axis: str) -> str:
        if not len(self.arms):
            return ('the component has no interface points: declare them, or take the translation of '
                    'the reference point')
        if self.computed_points:
            return (f'the points\' motion along {axis} rests on {", ".join(self.lacks(axis))}, which '
                    'it does not hold: take the translation of the reference point, or make a map '
                    'that gives it')
        return (f'no interface point in it has a direction along {axis}: make a map that gives the '
                'points in three directions')

    def _everywhere(self) -> np.ndarray:
        """The matrix of every point in every direction there is, or of the translations."""
        rows = [row for each in self.points.values() for row in each.values()] or [
            row for row in self.motions[:3] if np.isfinite(row).all()]
        return _of(np.array(rows), self.matrix) if rows else np.zeros((len(self.frequencies), 1, 1))

    # ---- what one axis at a time leaves out ----------------------------------

    def rotations_share(self) -> tuple[np.ndarray, np.ndarray] | str:
        """(power of the points by the rotations alone, by the translations and the rotations each
        alone), a line at a time and summed over the points; why not, where a motion is not there."""
        if not len(self.arms):
            return 'the component has no interface points to move'
        lacking = [m for m, row in zip(tc.MOTIONS, self.motions, strict=True)
                   if not np.isfinite(row).all()]
        if lacking:
            return f'the matrix does not give {", ".join(lacking)}'
        eye = np.eye(3)
        turned = np.array([np.cross(arm, n) for arm in self.arms for n in eye])
        shifted = np.array([n for _arm in self.arms for n in eye])
        by = [_diagonal(_of(rows @ each, self.matrix)).sum(axis=1) for rows, each in (
            (turned, self.motions[3:]), (shifted, self.motions[:3]))]
        return by[0], by[0] + by[1]

    def translations(self) -> np.ndarray | str:
        """The 3 x 3 matrix of the reference point's translations at every line, or why not."""
        rows = self.motions[:3]
        lacking = [m for m, row in zip(AXES, rows, strict=True) if not np.isfinite(row).all()]
        return f'the matrix does not give {", ".join(lacking)}' if lacking else \
            _of(rows, self.matrix)

    def not_rigid(self) -> tuple[np.ndarray, np.ndarray] | str:
        """(power the rigid fit leaves, power of every channel), a line at a time, or why not."""
        if self.residual is None:
            return self.no_residual
        return (_diagonal(_of(self.residual, self.matrix)).sum(axis=1),
                _diagonal(self.matrix).sum(axis=1))


def _whole(matrix: Any) -> np.ndarray:
    out = np.asarray(matrix, dtype=np.complex128)
    if not np.isfinite(out).all():
        raise ValueError('the matrix holds a value that is not a number')
    return out


# ---- by band ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class LeftOut:
    """What one band says of the motion a single-axis test leaves out; None where it is not known."""

    low: float
    high: float
    #: the share of the interface points' power that the three rotations carry
    rotations: float | None
    #: the largest coherence between two translations, power-weighted over the band, and the pair
    coherence: float | None
    pair: tuple[str, str] | None
    #: decibels from the largest single-axis level to that along the strongest direction
    strongest_db: float | None
    #: the share of the interface's power no rigid motion holds
    not_rigid: float | None


def _spans(low: float, high: float) -> list[tuple[float, float]]:
    return octaves(low, high) if high > low > 0 else [(low, high)]


def _in_bands(f: np.ndarray, spans: Sequence[tuple[float, float]]
              ) -> list[tuple[float, float, np.ndarray]]:
    """(low, high, the lines in it) of each span that has any; the last takes its own end."""
    out = []
    for k, (low, high) in enumerate(spans):
        here = (f >= low) & ((f < high) | (f == high) & (k == len(spans) - 1))
        if here.any():
            out.append((low, high, here))
    return out


def _widths(f: np.ndarray) -> np.ndarray:
    return np.gradient(f) if f.size > 1 else np.ones(f.size)


def _share(parts: tuple[np.ndarray, np.ndarray] | str, here: np.ndarray, widths: np.ndarray
           ) -> float | None:
    if isinstance(parts, str):
        return None
    part, whole = (float((each * widths)[here].sum()) for each in parts)
    return part / whole if whole > 0 else None


def left_out(held: Interface, rigid_by_map: Sequence[tuple[float, float]] = ()) -> list[LeftOut]:
    """What a single-axis test leaves out, an octave band at a time.

    `rigid_by_map` are the bands a rigid-body map reached: points that came through one move as a
    rigid body because the map says so, and their share that is not rigid is not known there.

    A share is of power summed over the band. The rotations' is of the sum of what the rotations do
    alone and what the translations do alone, which is the points' whole motion where the reference
    point is their center. The strongest direction is the largest eigenvalue of the real part of the
    translations' 3 x 3 matrix summed over the band: for equal and fully coherent motion in phase in
    three axes it is 3 times the level of each, 10 log10(3) = 4.8 dB, and for two axes a quarter turn
    apart it is no more than either.
    """
    f, widths = held.frequencies, _widths(held.frequencies)
    turned, moved, bent = held.rotations_share(), held.translations(), held.not_rigid()
    out = []
    for low, high, here in _in_bands(f, _spans(float(f[0]), float(f[-1]))):
        coherence, pair, strongest = None, None, None
        if not isinstance(moved, str):
            coherence, pair, strongest = _together(moved[here], widths[here])
        known = not any(a < high and low < b for a, b in rigid_by_map)
        out.append(LeftOut(low, high, _share(turned, here, widths), coherence, pair, strongest,
                           _share(bent, here, widths) if known else None))
    return out


def _together(s: np.ndarray, widths: np.ndarray
              ) -> tuple[float | None, tuple[str, str] | None, float | None]:
    own = _diagonal(s)
    levels = own.T @ widths
    if not levels.max() > 0:
        return None, None, None
    # along a direction n the level is n' Re(S) n, and one direction holds for the whole band
    along = np.linalg.eigvalsh(np.einsum('kij,k->ij', np.real(s), widths))[-1]
    found = []
    for i, j in ((0, 1), (0, 2), (1, 2)):
        both = own[:, i] * own[:, j]
        used = both > 0
        if used.any():
            weight = np.sqrt(both[used]) * widths[used]
            value = np.minimum(np.abs(s[used, i, j]) ** 2 / both[used], 1.0)
            found.append((float((value * weight).sum() / weight.sum()), (AXES[i], AXES[j])))
    coherence, pair = max(found, default=(None, None), key=lambda each: each[0])
    return coherence, pair, float(10.0 * np.log10(along / levels.max()))


class Cross(NamedTuple):
    """The motion along one other axis over that along the axis tested, in one band."""

    axis: str
    low: float
    high: float
    ratio: float
    #: the published bound there, as a reference
    bound: float

    @property
    def over(self) -> bool:
        """Whether the ratio is past the published bound, which is a reference and no rule."""
        return self.ratio > self.bound


def cross_axis(f: Any, along: Any, others: Mapping[str, Any]) -> list[Cross]:
    """Each other axis's density over the tested one's, by octave band, none across the frequency the
    published bound changes at."""
    f, along = np.asarray(f, dtype=float), np.asarray(along, dtype=float)
    low, high, widths = float(f[0]), float(f[-1]), _widths(f)
    spans = _spans(low, high) if not low < CROSS_SPLIT_HZ < high else [
        *_spans(low, CROSS_SPLIT_HZ), *_spans(CROSS_SPLIT_HZ, high)]
    out = []
    for axis, level in others.items():
        for a, b, here in _in_bands(f, spans):
            tested = float((along * widths)[here].sum())
            if tested > 0:
                out.append(Cross(axis, a, b, float((np.asarray(level) * widths)[here].sum()) / tested,
                                 CROSS_BELOW if b <= CROSS_SPLIT_HZ else CROSS_ABOVE))
    return out


# ---- in words ----------------------------------------------------------------------------------------


def percent(share: float | None) -> str:
    """A share as a person reads it; what is not known is said and never left blank."""
    return 'not known' if share is None else f'{100.0 * share:.3g} percent'


def _by_band(bands: Sequence[LeftOut], value: Any, said: Any) -> str:
    """Each band's value, the bands of one wording joined."""
    runs: list[list[Any]] = []
    for each in bands:
        words = 'not known' if value(each) is None else said(each)
        if runs and runs[-1][2] == words and runs[-1][1] == each.low:
            runs[-1][1] = each.high
        else:
            runs.append([each.low, each.high, words])
    return '; '.join(f'{hertz(low, high)}: {words}' for low, high, words in runs)


def _largest(bands: Sequence[LeftOut], value: Any) -> LeftOut | None:
    known = [each for each in bands if value(each) is not None]
    return max(known, key=value) if known else None


def findings(held: Interface, bands: Sequence[LeftOut], record: str, axis: str, way: str,
             rigid_by_map: bool = False, averages: float | None = None) -> list[SpecifyFinding]:
    """What taking one axis this way, and testing one at a time, leaves out of a record: each a note
    that stops nothing and says what it is of. `details['sheet']` of each is its sentence for a
    specification's assumptions and known differences."""
    span = ((float(held.frequencies[0]), float(held.frequencies[-1])),)
    out = [_way_finding(held, record, axis, way)]

    def add(kind: str, value: Any, effect: str, sheet: str, no: str, **more: Any) -> None:
        worst = _largest(bands, value)
        size = {} if worst is None else {
            'measured': 100.0 * value(worst), 'unit': 'percent', 'measure': more['measure'],
            'bands': ((worst.low, worst.high),)}
        out.append(SpecifyFinding.of(
            kind, record_name=record, **{'bands': span, **size, **more.get('size', {})},
            effect=effect, facts={'by_band': sheet if worst is not None else no},
            details={'sheet': sheet if worst is not None else no}))

    turned = held.rotations_share()
    add('rotations_left_out', lambda each: each.rotations,
        'A test along one axis does not turn the interface, so what the rotations do at its points is '
        'in the line only as far as the way it was taken puts it there.',
        'Of the power of the interface points\' motion, the three rotations carry, by band, '
        f'{_by_band(bands, lambda x: x.rotations, lambda x: percent(x.rotations))}. A single-axis '
        'test does not turn the interface.',
        'How much of the interface points\' motion the three rotations carry was not computed: '
        f'{turned if isinstance(turned, str) else "the points do not move"}.',
        measure='of the points\' motion at most')
    moved = held.translations()
    # said where it is of the size of what is read beside it
    noise = '' if not averages or averages > 200.0 else (
        f' A coherence from {averages:.4g} averages reads about {1.0 / averages:.2g} where there is '
        'none.')
    worst = _largest(bands, lambda each: each.strongest_db)
    add('axes_run_apart', lambda each: each.strongest_db,
        'Tested one after another, the axes never move together as they did in service.',
        'The largest coherence between two of the interface\'s translations and the level along the '
        'strongest direction over the largest single-axis level are, by band, '
        + _by_band(bands, lambda x: x.strongest_db, lambda x: (
            '' if x.pair is None else f'{x.coherence:.2g} between {x.pair[0]} and {x.pair[1]}, ')
            + f'{x.strongest_db:.1f} dB')
        + f'.{noise} The test runs one axis at a time. {STANDING}.',
        'The coherence between the interface\'s translations was not computed: '
        f'{moved if isinstance(moved, str) else "they do not move"}. The test runs one axis at a '
        f'time. {STANDING}.',
        measure='along the strongest direction over the largest single-axis level, at most',
        size={} if worst is None else {'measured': worst.strongest_db, 'unit': 'dB'})
    bent = held.not_rigid()
    why = bent if isinstance(bent, str) else (
        'the points were reached by a rigid-body map, which moves them as one body whether the '
        'interface bends or not' if rigid_by_map else 'the points do not move')
    known = _by_band(bands, lambda x: x.not_rigid, lambda x: percent(x.not_rigid))
    add('interface_not_rigid', lambda each: each.not_rigid,
        'A fixture moves the interface as one body, and does not bend it as the structure did.',
        f'Of the power of the interface\'s motion, the part no rigid motion holds is, by band, {known}.'
        + (f' Where it is not known, {why}.' if rigid_by_map else ''),
        f'The part of the interface\'s motion that is not rigid is not known: {why}.',
        measure='of the interface\'s motion at most')
    out.append(SpecifyFinding.of(
        'axis_tests_not_predicted', record_name=record, bands=span,
        effect='How the component\'s response to the three tests compares with its response in '
               'service is not known.',
        details={'sheet': ('The component\'s response to the single-axis tests was not computed '
                           'beside its response in service, which takes FRFs of the component on '
                           'its test fixture, measured or modeled.')}))
    return out


def _way_finding(held: Interface, record: str, axis: str, way: str) -> SpecifyFinding:
    chosen = WAYS[way]
    points = [] if way == 'reference_point' else list(held.points[axis])
    how = ''
    if points and held.computed_points:
        how = (' The motion of the points was computed from the six motions of the reference point '
               'and where the points are, as one rigid body.')
    elif way == 'reference_point' and not held.computed_points:
        parts = held.not_rigid()
        share = None if isinstance(parts, str) else _share(
            parts, np.ones(len(held.frequencies), dtype=bool), _widths(held.frequencies))
        how = (' The motion of the reference point is from a rigid fit of the points'
               + ('.' if share is None else f', which holds {percent(1.0 - share)} of their power.'))
    many = '' if not points else f' ({first_few(points, "points")})'
    # `io.seeds` sets it, from `component_configuration.COMPOSITES`
    seeded = ('' if not points else
              ', which a Random test seeded from the specification is set to')
    zone = (' Each point of each record counts as one sample of the limit, and the points of one '
            'record are not independent.' if way == 'zone' else '')
    return SpecifyFinding.of(
        'axis_way', record_name=record,
        bands=((float(held.frequencies[0]), float(held.frequencies[-1])),),
        effect=f'{axis} is {chosen.line}{many}. It keeps {_lower(chosen.keeps)}. It gives up '
               f'{_lower(chosen.gives_up)}. In the simulated study: {_lower(chosen.study)}.',
        facts={'axis': axis, 'way': way, 'points': points},
        details={'sheet': (
            f'The level along {axis} is {chosen.line}{many}.{how}{zone} It goes with '
            f'{chosen.control}{seeded}. In the project\'s simulated study this way: '
            f'{_lower(chosen.study)}. {STUDY}.')})


def waveform_findings(record: str, axis: str, way: str, points: Sequence[str], sort: str,
                      computed: bool, span: tuple[float, float],
                      over_db: float | None = None) -> list[SpecifyFinding]:
    """How an axis was taken from a waveform, and what a test along it leaves out. `sort` is what the
    waveform is of; `over_db`, how far the largest of the three axes together is over the largest one of
    them, at any point there is."""
    chosen = WAVEFORM_WAYS[way]
    named = [each for each in points if each]
    many = f' ({first_few(named, "points")})' if named else ''
    how = (' The motion of the points was computed from the six motions of the reference point and where '
           'the points are, as one rigid body.' if computed and named else '')
    lost, sheet = _APART[sort]
    size = '' if over_db is None else (
        f' The three together reach {max(over_db, 0.0):.1f} dB over the largest of them alone.')
    known = f' {STANDING_OF[sort]}.' if sort in STANDING_OF else ''
    return [SpecifyFinding.of(
        'axis_way', record_name=record, bands=(span,),
        effect=f'{axis} is {chosen.line}{many}. It keeps {_lower(chosen.keeps)}. It gives up '
               f'{_lower(chosen.gives_up)}.',
        facts={'axis': axis, 'way': way, 'points': named},
        details={'sheet': f'The motion along {axis} is {chosen.line}{many}.{how} It goes with '
                          f'{chosen.control}. The project\'s simulated study of the ways to take an axis is '
                          'of random vibration alone, and says nothing of this one.'}),
        SpecifyFinding.of(
            'axes_not_together', record_name=record, bands=(span,), effect=lost + size,
            facts={'of': sort}, details={'sheet': sheet + size + known},
            **({} if over_db is None else {
                'measured': max(over_db, 0.0), 'unit': 'dB', 'measure': 'over the largest axis alone'}))]


def cross_finding(record: str, axis: str, state: str, found: Sequence[Cross]) -> SpecifyFinding:
    """How the motion along the other two axes is held in the test, and the mapped one beside the
    published bound, which is a reference here and no rule."""
    held = ('limited to the mapped level, a ceiling the single-axis test does not enforce by itself'
            if state == 'limited' else 'left free, and measured')
    worst = max(found, key=lambda each: each.ratio / each.bound, default=None)
    if worst is None:
        beside = 'The mapped motion along the other axes was not compared with it: it is not known'
    else:
        beside = (f'Mapped, the motion along {worst.axis} is {percent(worst.ratio)} of that along '
                  f'{axis} from {hertz(worst.low, worst.high)}, beside the {percent(worst.bound)} '
                  f'of {CROSS_REFERENCE}, a reference and not a rule')
    return SpecifyFinding.of(
        'cross_axis_of_test', record_name=record,
        bands=() if worst is None else ((worst.low, worst.high),),
        **({} if worst is None else {
            'measured': 100.0 * worst.ratio, 'unit': 'percent',
            'measure': f'of the density along {axis}, along {worst.axis}',
            'limit': 100.0 * worst.bound}),
        effect='A shaker driven along one axis moves the component along the others too.',
        facts={'axis': axis, 'state': state},
        details={'sheet': f'In the test along {axis}, the motion along the other two axes is {held}. '
                          f'{beside}.'})


def _lower(said: str) -> str:
    return said[:1].lower() + said[1:]


__all__ = ['AXES', 'CROSS_REFERENCE', 'DEFAULT_WAY', 'LEFT_OUT', 'RESPONSE_NEEDS', 'STANDING', 'STANDING_OF',
           'STUDY', 'WAYS', 'Cross', 'Interface', 'LeftOut', 'Way', 'cross_axis', 'cross_finding', 'findings',
           'left_out', 'percent', 'standing']
