"""A map to a component applied to tones.

A tone is one frequency, or a run of them where it drifts, with an amplitude and a phase at each gauge. It
goes through the map at its frequency as the signals do, x_t = T x_k, and the phase between the gauges
decides what it comes to as much as their amplitudes do.

**The width.** A map by FRFs is held line by line, and one line is noisy: its value for a tone is the mean
of the matrix, real and imaginary, over `WIDTH` of the frequency about the tone. The tone is then taken by
each line in that width alone, and how far those are from the mean is the spread (`Carried.low_db`,
`Carried.high_db`). A wide spread is a map that changes under the tone, or noise, and the mean may be of
neither side. A constant matrix has no spread.

**The ellipse.** A tone moves a point along an ellipse (`ellipse`). With complex amplitudes a along three
axes at right angles, the largest amplitude in any direction is sqrt((|a|^2 + |a . a|) / 2), with no
conjugate in a . a, by the principal axes of the real quadratic form of Re(a e^{iwt}). A test along one
axis at that axis's amplitude is under it where the axes move together.

`WIDTH`, `OFF_AXES` and `MOST_POINTS` are this project's own."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple

import numpy as np

from . import component_map as cm
from . import frf_map as fm
from .map_history import WAVEFORMS
from .ranges import hertz
from .sine import LINEAR, SineTone
from .specify_findings import SpecifyFinding, first_few

#: the width about a tone a map by FRFs is averaged over, a share of the frequency
WIDTH = 0.02
#: how far over every axis's amplitude the largest one is before it is a look, in dB
OFF_AXES = 1.0
#: the most points a drifting tone is written at
MOST_POINTS = 200
#: the fewest places the width is read at
_FEWEST = 5
_AXES = 'XYZ'


class Carried(NamedTuple):
    """One tone at the targets of a map: `frequency` its points, `values` points by targets, complex;
    `low_db` and `high_db`, by target, the least and the most any single line of the map in the width gives
    against the value; `lines`, the fewest lines of the map in the width, None for a constant matrix;
    `left`, the parts of its range that no band gives a waveform for."""

    name: str
    start: float
    frequency: np.ndarray
    values: np.ndarray
    kinds: list[int]
    rates: list[float]
    low_db: np.ndarray
    high_db: np.ndarray
    lines: int | None
    routes: list[str]
    left: list[tuple[float, float]]


def band_at(held: cm.ComponentMap, f: float) -> Mapping[str, Any] | None:
    """The band that gives a tone at `f` Hz, None where there is none or the one there is a level alone."""
    k = int(held.band_of([f])[0])
    return held.bands[k] if k >= 0 and _of_a_waveform(held.bands[k]) else None


def _of_a_waveform(band: Mapping[str, Any]) -> bool:
    return band['route'] in WAVEFORMS and ('lines' in band or np.ndim(band['matrix']) == 2)


#: why a tone, or a part of its range, is not taken: the route there is a level, or there is no route
LEVEL_ALONE = 'the route of the map there gives a level and no phase'
NO_BAND = 'the map has no band there'


def why_not(held: cm.ComponentMap, low: float, high: float) -> str:
    """Why a tone from `low` to `high` Hz is not taken to the component by this map, in words."""
    of = held.band_of(np.geomspace(low, high, 101))
    why = [said for said, true in (
        (LEVEL_ALONE, any(not _of_a_waveform(held.bands[k]) for k in set(of[of >= 0].tolist()))),
        (NO_BAND, bool((of < 0).any()))) if true]
    return ' or '.join(why) or 'it is apart from the longest part the map takes'


def matrix_about(band: Mapping[str, Any], f: float, width: float) -> tuple[np.ndarray, np.ndarray]:
    """(the matrix of a band for a tone at `f` Hz, the matrix at each line of the map in `width` of it).

    The mean is over places evenly on both sides of the tone, so that a map that rises along a straight
    line gives its value at the tone. At an end of the lines the width is what is left on the nearer side."""
    if 'lines' not in band:
        return band['matrix'], band['matrix'][None][:0]
    lines, matrix = np.asarray(band['lines']), band['matrix']
    half = max(min(0.5 * width * f, f - lines[0], lines[-1] - f), 0.0)
    at = np.flatnonzero((lines >= f - half) & (lines <= f + half))
    if not half:
        return fm.between_lines(lines, matrix, np.array([f]))[0], matrix[at]
    many = max(2 * at.size + 1, _FEWEST)
    held = fm.between_lines(lines, matrix, np.linspace(f - half, f + half, many))
    # by the trapezoid rule, so an end counts half as much as a place inside
    weight = np.full(many, 1.0)
    weight[[0, -1]] = 0.5
    return np.einsum('k,kij->ij', weight / weight.sum(), held), matrix[at]


def _points(tone: SineTone, width: float
            ) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[int], list[float]]:
    """(frequencies, the frequency the map is read at for each, complex amplitudes at them, the kind and
    the rate of the segment after each): a segment that sweeps is cut so that no two points are further
    apart than the width, and a dwell, whose two ends are a hair apart, is read at one frequency."""
    phase = np.unwrap(tone.phase, axis=0)
    spans = [abs(float(np.log(b / a))) for a, b in zip(tone.frequency, tone.frequency[1:], strict=False)]
    step = max(width, sum(spans) / MOST_POINTS)
    f, where, values, kinds, rates = [], [], [], [], []
    for i, span in enumerate(spans):
        a, b = float(tone.frequency[i]), float(tone.frequency[i + 1])
        part = np.arange(cuts := 1 if tone.is_dwell(i) else max(int(np.ceil(span / step)), 1)) / cuts
        linear = int(tone.segment_type[i]) == LINEAR
        there = list(a + (b - a) * part if linear else a * (b / a) ** part)
        f += there
        where += there
        # along the segment as the controller follows it: straight against time
        size = tone.amplitude[i] + (tone.amplitude[i + 1] - tone.amplitude[i]) * part[:, None]
        angle = phase[i] + (phase[i + 1] - phase[i]) * part[:, None]
        values += list(size * np.exp(1j * angle))
        kinds += [int(tone.segment_type[i])] * cuts
        rates += [float(tone.segment_rate[i])] * cuts
    f.append(float(tone.frequency[-1]))
    where.append(where[-1] if tone.is_dwell(len(spans) - 1) else f[-1])
    values.append(tone.amplitude[-1] * np.exp(1j * phase[-1]))
    return np.array(f), np.array(where), np.array(values), kinds, rates


def _longest(good: Sequence[bool]) -> tuple[int, int]:
    """(first, past) of the longest run of True."""
    best, first = (0, 0), 0
    for k, each in enumerate([*good, False]):
        if not each:
            if k - first > best[1] - best[0]:
                best = (first, k)
            first = k + 1
    return best


def through_tone(held: cm.ComponentMap, tone: SineTone, columns: Sequence[int], width: float = WIDTH
                 ) -> Carried | None:
    """One tone through the map; `columns` are where the tone holds each of the map's gauges. A tone that
    drifts past the bands that give a waveform is carried over the longest part inside them. None where no
    part of it is."""
    f, where, values, kinds, rates = _points(tone, width)
    bands = [band_at(held, each) for each in where]
    first, past = _longest([each is not None for each in bands])
    if past - first < 2:
        return None
    made, low, high = [], [], []
    count: int | None = None
    routes: list[str] = []
    for k in range(first, past):
        band = bands[k]
        assert band is not None
        if band['route'] not in routes:
            routes.append(band['route'])
        x = values[k][list(columns)]
        matrix, each = matrix_about(band, float(where[k]), width)
        got = matrix @ x
        made.append(got)
        if 'lines' not in band:
            continue
        count = len(each) if count is None else min(count, len(each))
        if len(each):
            with np.errstate(divide='ignore', invalid='ignore'):
                off = 20.0 * np.log10(np.abs(each @ x) / np.abs(got))
            # a target the tone does not move has no spread to give
            off = np.where(np.isfinite(off), off, 0.0)
            low.append(off.min(axis=0))
            high.append(off.max(axis=0))
    still = np.zeros(len(held.targets))
    before = SineTone(tone.name, 0.0, f[:first + 1], np.ones((first + 1, 1)), kinds[:first],
                      rates[:first]).duration() if first else 0.0
    return Carried(tone.name, tone.start_time + before, f[first:past], np.array(made),
                   kinds[first:past - 1], rates[first:past - 1],
                   np.minimum(np.min(low, axis=0), 0.0) if low else still,
                   np.maximum(np.max(high, axis=0), 0.0) if high else still, count, routes,
                   [tuple(sorted((float(f[a]), float(f[b])))) for a, b in (
                       (0, first), (past - 1, len(f) - 1)) if a != b])


class Ellipse(NamedTuple):
    """The largest amplitude of a tone in any direction, that direction, and the largest at right angles
    to it."""

    largest: float
    direction: np.ndarray
    across: float


def ellipse(along: Any) -> Ellipse:
    """What three complex amplitudes along axes at right angles move a point along."""
    a = np.asarray(along, dtype=complex)
    size, turned = float(np.vdot(a, a).real), complex(a @ a)
    largest = np.sqrt(max(size + abs(turned), 0.0) / 2.0)
    across = np.sqrt(max(size - abs(turned), 0.0) / 2.0)
    way = np.real(a * np.exp(-0.5j * np.angle(turned)))
    norm = float(np.linalg.norm(way))
    if not norm:
        return Ellipse(0.0, np.zeros(3), 0.0)
    way = way / norm
    # one of the two ways along a line: the one whose largest part is positive
    return Ellipse(float(largest), way * np.sign(way[np.argmax(np.abs(way))]), float(across))


def places(targets: Sequence[str]) -> dict[str, list[tuple[int, float]]]:
    """{point: (the column, the sign) of its motion along X, Y and Z}, for each point that has all three
    translations; '' is the reference point of an interface."""
    found: dict[str, dict[str, tuple[int, float]]] = {}
    for k, name in enumerate(targets):
        body, sign = name.rstrip('+-'), -1.0 if name.endswith('-') else 1.0
        if body[-1:] in _AXES and (not body[:-1] or body[:-1].isdigit()):
            found.setdefault(body[:-1], {}).setdefault(body[-1], (k, sign))
    return {point: [held[axis] for axis in _AXES] for point, held in found.items() if len(held) == 3}


class Strongest(NamedTuple):
    """Where a tone is strongest at a point: at `frequency`, the amplitude along each axis, the largest in
    any direction and that direction, and how far over the largest of the axes it is, in dB."""

    tone: str
    point: str
    frequency: float
    axes: tuple[float, float, float]
    largest: float
    direction: tuple[float, float, float]
    over_db: float

    @property
    def off(self) -> bool:
        """Whether it is over every axis's amplitude by more than `OFF_AXES`."""
        return self.over_db > OFF_AXES

    def as_dict(self) -> dict[str, Any]:
        """As a step records it."""
        return {'tone': self.tone, 'point': self.point, 'frequency_hz': self.frequency,
                'axes': list(self.axes), 'largest': self.largest, 'direction': list(self.direction),
                'over_the_axes_db': round(self.over_db, 3)}


def strongest(made: Carried, targets: Sequence[str]) -> list[Strongest]:
    """For each point with three translations, the tone where it is furthest over its axes: an axis is run
    at the amplitude that axis has over the whole of the tone's range."""
    out = []
    for point, columns in places(targets).items():
        along = np.stack([made.values[:, k] * sign for k, sign in columns], axis=1)
        axes = np.abs(along).max(axis=0)
        each = [ellipse(row) for row in along]
        k = int(np.argmax([one.largest for one in each]))
        if not axes.max():
            continue
        out.append(Strongest(made.name, point, float(made.frequency[k]),
                             (float(axes[0]), float(axes[1]), float(axes[2])), each[k].largest,
                             (float(each[k].direction[0]), float(each[k].direction[1]),
                              float(each[k].direction[2])),
                             20.0 * float(np.log10(each[k].largest / axes.max()))))
    return out


def direction_said(way: Sequence[float]) -> str:
    """A direction by its part along each axis."""
    return ', '.join(f'{part + 0.0:.2f} {axis}' for axis, part in zip(_AXES, way, strict=True))


def off_the_axes(name: str, found: Sequence[Strongest]) -> list[SpecifyFinding]:
    """That a tone is stronger in a direction between the test axes than along any of them."""
    off = [each for each in found if each.off]
    if not off:
        return []
    worst = max(off, key=lambda each: each.over_db)
    tones = list(dict.fromkeys(each.tone for each in off))
    where = f' at {worst.point}' if worst.point else ''
    what = (f'{worst.tone} near {hertz(worst.frequency)}{where} is {worst.over_db:.2g} dB stronger along '
            f'({direction_said(worst.direction)}) than along any one axis')
    return [SpecifyFinding.of(
        'tone_off_the_axes', record_name=name, measured=worst.over_db, unit='dB',
        measure='over the largest axis', limit=OFF_AXES,
        facts={'tones': tones, 'points': list(dict.fromkeys(each.point for each in off))},
        effect=f'{what}{f", the most of {len(tones)} tones" if len(tones) > 1 else ""}. A test along one '
               'axis at a time does not reach it.',
        details={'sheet': (
            f'A tone moves the component along an ellipse. {what}. Tests along one axis at a time, each at '
            'the amplitude of that axis, do not reach that amplitude.')})]


def left_out(held: cm.ComponentMap, name: str, gone: Sequence[tuple[str, tuple[float, float]]]
             ) -> list[SpecifyFinding]:
    """That a tone, or a part of its range, is in no band of the map or in one that gives no waveform."""
    if not gone:
        return []
    by: dict[str, list[str]] = {}
    for tone, (low, high) in gone:
        by.setdefault(why_not(held, low, high), []).append(
            f'{tone} at {hertz(low)}' if high <= low * (1.0 + 1e-3) else f'{tone} from {hertz(low, high)}')
    what = '; '.join(f'{first_few(said)}, as {why}' for why, said in by.items())
    return [SpecifyFinding.of(
        'tone_not_mapped', record_name=name, bands=tuple(span for _tone, span in gone),
        facts={'tones': list(dict.fromkeys(tone for tone, _span in gone))},
        effect=f'Not taken: {what}. So there is no tone at the component to give. The others are mapped.',
        details={'sheet': f'Not taken to the component: {what}.'})]
