"""One axis of a component's interface from what has a phase, a mapped time history or mapped tones, as a
project holds it. A signal goes through the rows of `core.single_axis.Interface` as the matrix of a random
record does, and comes out as a history or a sine specification that every route of a single shaker reads.
Take One Axis runs it (`ops_specify_single_axis`)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from hertzforge.core import component_environment as ce
from hertzforge.core import map_history as mh
from hertzforge.core import map_tones as mt
from hertzforge.core import single_axis as sa
from hertzforge.core import table_coordinates as tc
from hertzforge.core.component import Component
from hertzforge.core.environment import PREDICTED, REACHED, how_mapped
from hertzforge.core.filters import carrying_marks
from hertzforge.core.memory import refuse_over
from hertzforge.core.ranges import hertz
from hertzforge.core.sine import SineSweepSpecification, SineTone
from hertzforge.core.specify_findings import SpecifyFinding, first_few
from hertzforge.core.wording import Needs

from . import display_units
from . import ops_specify_mimo as mimo
from . import views as v
from .screened_samples import by_dof

#: a signal this far under the largest there is, is the rounding of a motion that is not there
_NO_MOTION = 1e-6


@dataclass(frozen=True, eq=False)
class Waveform:
    """What a history or tones say of an interface's motion: `signals` in m/s² and rad/s², a row for each
    channel, not a number where a history was masked; of tones, every breakpoint of each in turn."""

    name: str
    data: Any
    held: sa.Interface
    signals: np.ndarray
    span: tuple[float, float]
    notes: tuple[str, ...]

    @property
    def tones(self) -> bool:
        """Whether it holds tones, and not a time history."""
        return not ce.is_history(self.data)

    def along(self, axis: str, way: str, point: str = '') -> dict[str, np.ndarray]:
        """{point: its motion along an axis}, '' the reference point.

        Raises
        ------
        ValueError
            Where there is no such motion in it, in words that say what would give one.
        """
        out = {label: _through(row, self.signals)
               for label, row in self.held.rows(axis, way, point).items()}
        if max(_most(each) for each in out.values()) <= _NO_MOTION * _most(self.signals):
            raise Needs(f'there is no motion along {axis} to take', 'history_way')
        return out

    def points(self) -> dict[str, np.ndarray]:
        """{point: its motion along X, Y and Z} of every point that has all three."""
        out = {}
        for label in ('', *self.held.points['X']):
            rows = [self.held.motions[k] if not label else self.held.points[axis].get(label)
                    for k, axis in enumerate(sa.AXES)]
            if all(row is not None and np.isfinite(row).all() for row in rows):
                out[label] = np.stack([_through(row, self.signals) for row in rows])
        return out


def _through(row: np.ndarray, signals: np.ndarray) -> np.ndarray:
    """A row of channels times the signals, reading only the channels it uses: one that is masked and
    not used takes nothing away."""
    used = np.flatnonzero(row)
    return row[used] @ signals[used] if used.size else np.zeros(signals.shape[1], signals.dtype)


def _most(signals: np.ndarray) -> float:
    good = np.abs(signals[np.isfinite(signals)])
    return float(good.max()) if good.size else 0.0


def read(project: Any, component: str, name: str) -> Waveform:
    """A history or tones as the motion of a component's interface."""
    from .ops_specify_single_axis import shape_of

    part: Component = project[component]
    data = project[name]
    if not ce.holds_interface(part, data):
        raise ValueError(f'{name} says nothing of {component}\'s interface: it holds neither the '
                         'interface\'s motions nor channels at its points. Map the record to the '
                         'component first')
    motions = {f'{each}+' for each in tc.MOTIONS}
    nodes = {f'{each["node"]}{axis}+' for each in part.interface if 'node' in each for axis in sa.AXES}
    dofs = [str(each) for each in data.response_dof]
    turned = bool(motions & set(dofs))
    wanted = [each for each in dict.fromkeys(dofs) if each in (motions if turned else nodes)]
    twice = [each for each in wanted if dofs.count(each) > 1]
    if twice:
        raise ValueError(f'{name} has more than one record at {first_few(twice)}: split it into one for '
                         'each run')
    notes: list[str] = []
    if ce.is_history(data):
        refuse_over(8.0 * np.asarray(data.ordinate).size * 4.0, f'Taking an axis of {name}',
                    'Truncate the record to the event first')
        got, notes = by_dof(project, name)
        history = got.history
        here = [str(each) for each in history.response_dof]
        # a channel Screen Data left out is said, and the others still give what they can
        wanted = [each for each in wanted if each in here]
        if not wanted:
            raise ValueError(f'Screen Data left out every channel of {name} at {component}\'s interface: '
                             'keep one there, or take another record')
        at = [here.index(each) for each in wanted]
        dims = [history.ordinate_dim[k] for k in at]
        signals = np.real(np.asarray(history.ordinate))[at]
        if masked := got.said(name):
            notes = [*notes, f'{masked}: no motion is taken there']
        span = mh.held_by(data) or (0.0, float(data.sample_rate) / 2.0)
    else:
        at = [dofs.index(each) for each in wanted]
        dims = [data.ordinate_dim if data.ordinate_unit is not None else ''] * len(at)
        signals = np.concatenate([tone.amplitude[:, at] * np.exp(1j * tone.phase[:, at])
                                  for tone in data.tones]).T
        lines = np.concatenate([tone.frequency for tone in data.tones])
        span = (float(lines.min()), float(lines.max()))
    strange = [each for each, dim in zip(wanted, dims, strict=True)
               if dim != ('angular_acceleration' if each[0] == 'R' else 'acceleration')]
    if strange:
        raise ValueError(f'{name} is not an acceleration at {first_few(strange)}, or does not say what it '
                         'is: state its unit first')
    # the kinematics alone: there is no matrix, and nothing of this Interface reads one
    size = len(wanted)
    held, said = shape_of(project, component, [each[:-1] for each in wanted] if turned else wanted,
                          turned, np.array(span), np.zeros((2, size, size)))
    return Waveform(name, data, held, signals, span, (*notes, *said))


@dataclass(frozen=True)
class Taken:
    """One axis of a waveform: the object, its lines by point, and what is said of it."""

    made: Any
    lines: dict[str, np.ndarray]
    findings: list[SpecifyFinding]
    notes: list[str]
    strongest: list[mt.Strongest]


def _names(project: Any, component: str, axis: str, labels: Sequence[str]
           ) -> tuple[list[str], list[str]]:
    """(a channel for each line, by its node so that no two are read as one; what is said of a point that
    has none)."""
    part = project[component]
    node = {each['label']: int(each['node']) for each in part.interface if 'node' in each}
    out, said, taken = [], [], set(node.values())
    for label in labels:
        if not label:
            out.append(f'{axis}+')
            continue
        number = node.get(label)
        if number is None or f'{number}{axis}+' in out:
            number = max(taken, default=0) + 1
            taken.add(number)
            said.append(f'{label} has no node of its own here and is called {number}{axis}+')
        out.append(f'{number}{axis}+')
    return out, said


def _strongest(wave: Waveform) -> list[mt.Strongest]:
    """Each tone where it is furthest over its three axes, at every point that has them."""
    held = wave.points()
    if not held:
        return []
    labels, out, at = list(held), [], 0
    targets = [f'{k}{axis}+' for k in range(1, len(labels) + 1) for axis in sa.AXES]
    for tone in wave.data.tones:
        n = len(tone.frequency)
        values = np.concatenate([held[each][:, at:at + n] for each in labels]).T
        at += n
        nothing = np.zeros(len(targets))
        carried = mt.Carried(tone.name, tone.start_time, tone.frequency, values, [], [], nothing, nothing,
                             None, [], [])
        out += [each._replace(point=labels[int(each.point) - 1])
                for each in mt.strongest(carried, targets)]
    return out


def _together(wave: Waveform) -> float | None:
    """How far the largest motion of a point, its three axes together, is over the largest of one axis at
    it, in dB: the most over the points."""
    over = []
    for each in wave.points().values():
        good = np.isfinite(each).all(axis=0)
        alone = np.abs(each[:, good]).max(initial=0.0)
        if alone > 0.0:
            whole = np.sqrt((each[:, good] ** 2).sum(axis=0)).max()
            over.append(20.0 * float(np.log10(whole / alone)))
    return max(over) if over else None


def sort_of(wave: Waveform, kind: str) -> str:
    """What a waveform is of, by the `kind` of the event it is taken for and the windows marked in it."""
    if wave.tones or kind in ('sine', 'random_and_tones'):
        return sa.TONES
    return sa.SHOCKED if kind == 'shock' or (kind != 'replication' and wave.data.shocks) else sa.PLAYED


def take(project: Any, component: str, wave: Waveform, axis: str, way: str, point: str, kind: str
         ) -> Taken:
    """One axis of a waveform, one way, for an event of a `kind`."""
    name, data = wave.name, wave.data
    lines = wave.along(axis, way, point)
    dofs, said = _names(project, component, axis, list(lines))
    values = np.array(list(lines.values()))
    computed = wave.held.computed_points and way != 'reference_point'
    reached = (f'{REACHED}the interface\'s six motions taken as a rigid body {hertz(*wave.span)}'
               if computed and not how_mapped(data) else '')
    heads = [f'{name} along {axis}: ' + (f'the motion of {label}' if label else
                                       sa.WAVEFORM_WAYS['reference_point'].line) for label in lines]
    notes = [*wave.notes, *said]
    strong = _strongest(wave) if wave.tones else []
    if wave.tones:
        parts, at = [], 0
        for tone in data.tones:
            n = len(tone.frequency)
            each = values[:, at:at + n].T
            at += n
            parts.append(SineTone(tone.name, tone.start_time, tone.frequency, np.abs(each),
                                  tone.segment_type, tone.segment_rate, np.angle(each)))
        # the marks of the tones it is from stand at the head of the comment, where they are read
        made: Any = SineSweepSpecification(
            parts, dofs, 'acceleration', data.ordinate_unit, '\n'.join(filter(None, (
                f'{PREDICTED}: {reached}: {heads[0]}' if reached else '', data.comment, *heads))))
        if any(tone.limits for tone in data.tones):
            notes.append(f'the tolerance bands of {name} are not carried to the axis')
    else:
        from hertzforge.core.data import TimeHistory

        words = mh.holding(mh.held_by(data))
        made = carrying_marks(data, TimeHistory(
            data.abscissa, values, dofs, ordinate_dim='acceleration',
            comment=[', '.join(filter(None, (head, words))) for head in heads]))
        made.source = mimo._label(project, [name])
        made = mimo._marked(project, made, [name], reached=reached)
    found = [*sa.waveform_findings(
        name, axis, way, list(lines), sort_of(wave, kind), wave.held.computed_points, wave.span,
        None if wave.tones else _together(wave)), *mt.off_the_axes(name, strong)]
    return Taken(made, lines, found, notes, strong)


def strongest_table(over: Sequence[Mapping[str, Any]]) -> list[dict]:
    """The largest amplitude of each tone in any direction beside those of the three axes."""
    unit, scale = display_units.words_in('acceleration')
    rows = [[one['tone'], f'Point {one["point"]}' if one['point'] else 'Reference point',
             hertz(one['frequency_hz']), *(f'{scale * value:.4g}' for value in one['axes']),
             f'{scale * one["largest"]:.4g}', mt.direction_said(one['direction']),
             f'{one["over_the_axes_db"]:.2g}'] for one in over]
    return [v.table('Strongest Direction of Each Tone', (
        'Tone', 'At', 'Frequency', f'X [{unit}]', f'Y [{unit}]', f'Z [{unit}]',
        f'In Any Direction [{unit}]', 'Direction', 'Over the Largest Axis [dB]'), rows)] if rows else []


def largest(taken: Taken) -> list[tuple[str, float]]:
    """(channel, its largest value) of what was made, in m/s²."""
    return [(str(dof), _most(line)) for dof, line in zip(taken.made.response_dof, taken.lines.values(),
                                                         strict=True)]
