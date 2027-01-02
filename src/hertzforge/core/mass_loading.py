"""What a component would take from the motion of the mount it was not on: a record's own spectrum,
measured with nothing in the component's place, divided by the squared magnitude of one plus the ratio of
the component's apparent weight to the structure's (NASA-HDBK-7005, equation 6.20).

The two apparent weights are along one axis at the mount, each a complex function of frequency, so the
correction lowers the motion where the two add and raises it where they cancel. It is of one record, and
before any limit or envelope is taken: an envelope over records or points has filled the notches that the
ratio is about. What it gives is a model's prediction, and is marked as one."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from .component import NOT_STATED, Component
from .component_configuration import behind, said, stood_of
from .derivation import DerivationRecord
from .ranges import hertz
from .specify_findings import SpecifyFinding, first_few
from .wording import Needs

#: the operation that applies it
CORRECTS = 'project.correct_mass_loading'
CLAUSE = 'NASA-HDBK-7005, equation 6.20'
#: a translation by its channel: its node, its axis and its sign
_MOTION = re.compile(r'(\d*)([XYZ])([+-])')
#: the stages whose products are of more than a record's own data
_MADE_OF = ('combine', 'shape', 'margin_duration')
#: the ways of taking an axis that are no one motion's spectrum
_OF_SEVERAL = ('envelope', 'average', 'response')


@dataclass(frozen=True)
class Weight:
    """An apparent weight along one axis at a mount, as the mass that has it: `mass` in kg at
    `frequency` in Hz, complex, read from the FRFs `name`."""

    name: str
    frequency: np.ndarray
    mass: np.ndarray


def axis_of(record: Any, name: str) -> str:
    """The one axis every channel of a record is along."""
    channels = list(dict.fromkeys(map(str, record.response_dof)))
    axes = {found[2] if (found := _MOTION.fullmatch(each)) else each for each in channels}
    if len(axes) != 1 or not axes <= set('XYZ'):
        raise Needs(f'{name} holds {first_few(channels, "channels")}, and the correction is of motion along '
                    'one axis. Take one axis of it first', 'source')
    return axes.pop()


def weight_of(frf: Any, name: str, axis: str, param: str) -> Weight:
    """The apparent weight in FRFs: the drive point along `axis`, as a force per acceleration, or as an
    acceleration per force, which is one over it."""
    here = []
    for k in range(frf.num_records):
        ends = [_MOTION.fullmatch(str(each)) for each in frf.record_pair(k)]
        if all(ends) and ends[0][1] == ends[1][1] and ends[0][2] == ends[1][2] == axis:
            here.append((k, 1.0 if ends[0][3] == ends[1][3] else -1.0))
    if len(here) != 1:
        raise Needs(f'{name} has {len(here) or "no"} drive points along {axis}, a response and a drive at '
                    'one point, and the correction reads the one at the mount. Give FRFs of that one alone',
                    param)
    (k, sign), dimension = here[0], str(frf.known_dim(here[0][0]))
    f, values = np.asarray(frf.abscissa, dtype=float), sign * np.asarray(frf.ordinate[k], dtype=complex)
    if dimension == 'acceleration/force':
        with np.errstate(divide='ignore', invalid='ignore'):
            values = 1.0 / values
    elif dimension != 'force/acceleration':
        raise Needs(f'{name} is {dimension}, and an apparent weight is read from a force per acceleration '
                    'or an acceleration per force', param)
    good = np.isfinite(values)
    if good.sum() < 2:
        raise Needs(f'{name} has fewer than two lines with a number along {axis}', param)
    return Weight(name, f[good], values[good])


def divisor(item: Weight, structure: Weight, frequency: np.ndarray) -> np.ndarray:
    """|1 + W_item / W_structure|^2 at `frequency`, NaN where either is not known."""
    def on(weight: Weight) -> np.ndarray:
        f, m = weight.frequency, weight.mass
        return (np.interp(frequency, f, m.real, left=np.nan, right=np.nan)
                + 1j * np.interp(frequency, f, m.imag, left=np.nan, right=np.nan))

    with np.errstate(divide='ignore', invalid='ignore'):
        out = np.abs(1.0 + on(item) / on(structure)) ** 2
    return np.where(np.isfinite(out) & (out > 0.0), out, np.nan)


def why_not(objects: Mapping[str, Any], name: str, component: Component, called: str) -> str:
    """Why the correction is not of this record, with what to do; '' where it is."""
    every = behind(objects, name)
    comment = getattr(objects[name], 'comment', None) or ()
    if any('maximax' in str(each) for each in ([comment] if isinstance(comment, str) else comment)):
        return (f'{name} is a maximax spectrum, the highest of its stretches, and the correction is of a '
                'spectrum averaged over a record. Average the record and correct that')
    for record in objects.values():
        if not isinstance(record, DerivationRecord):
            continue
        for step in record.steps:
            made = {record.aliases.get(each['name'], each['name']) for each in step['produced']}
            if not made & every:
                continue
            if step['stage'] in _MADE_OF:
                return (f'{name} was derived from other spectra, and a limit or an envelope has filled the '
                        'notches this correction is about. Correct each record before its limit is taken')
            if step['operation'] == CORRECTS:
                return f'{name} is already corrected for the load of a component. Use it as it is'
            if step['operation'] == 'project.take_axis' and step['params'].get('way') in _OF_SEVERAL:
                return (f'{name} is taken over several interface points, so it is no one motion\'s spectrum. '
                        'Take the axis as the translation of the reference point, or each point as its own')
    stood = stood_of(objects, component, [name])
    if stood == [NOT_STATED]:
        return (f'nobody stated what stood in the place of {called} when {name} was measured, and the '
                'correction is only of data taken with nothing there. State it for the data first')
    if stood != ['nothing']:
        return (f'{name} was taken with {said(stood)} in the place of {called}, and the correction is only of '
                'data taken with nothing there. Go on with the levels as they are and the difference stated')
    return ''


def finding(record: str, called: str, item: str, structure: str, axis: str, frequency: np.ndarray,
            by: np.ndarray) -> SpecifyFinding:
    """That a spectrum is one a model corrected, with the most it was lowered and raised."""
    levels = -10.0 * np.log10(by[np.isfinite(by)])
    f = frequency[np.isfinite(by)]
    low, high = int(np.argmin(levels)), int(np.argmax(levels))
    sizes = [f'{verb} by up to {abs(levels[k]):.1f} dB, at {hertz(float(f[k]))}'
             for verb, k, moved in (('lowered', low, levels[low] < 0.0), ('raised', high, levels[high] > 0.0))
             if moved] or ['left as it was']
    left = not_covered(frequency, by, (item, structure))
    words = (f'{record}, measured with nothing in the place of {called}, was {" and ".join(sizes)}, for the '
             f'load {called} puts on its mount along {axis} ({CLAUSE})')
    return SpecifyFinding.of(
        'mass_loading_corrected', record_name=record, bands=((float(f[0]), float(f[-1])),),
        facts={'component': called, 'item': item, 'structure': structure, 'axis': axis,
               'most_lowered_db': float(max(0.0, -levels[low])),
               'most_raised_db': float(max(0.0, levels[high]))},
        effect='The levels are a model\'s prediction of what the mount would do with the component on it, '
               'and as good as the two apparent weights.',
        details={'sheet': f'{words}. It is a model\'s prediction, from the apparent weights in {item} and '
                          f'{structure}.' + ''.join(f' {each[0].upper()}{each[1:]}.' for each in left)})


def corrected(values: np.ndarray, by: np.ndarray) -> np.ndarray:
    """The records of a spectrum, each line divided by its one factor; as it was where that is not
    known."""
    return values / np.where(np.isfinite(by), by, 1.0)


def not_covered(frequency: np.ndarray, by: np.ndarray, names: Sequence[str]) -> list[str]:
    """What is said of the lines that no factor is known for, and of the band there is one over."""
    lost = ~np.isfinite(by)
    if not lost.any() or lost.all():
        return []
    edges = np.flatnonzero(np.diff(np.concatenate(([False], lost, [False])).astype(int)))
    spans = [hertz(float(frequency[a])) if b - a == 1 else hertz(float(frequency[a]), float(frequency[b - 1]))
             for a, b in edges.reshape(-1, 2)]
    known = frequency[~lost]
    return [(f'the correction is of {hertz(float(known[0]), float(known[-1]))}, and {int(lost.sum())} of '
             f'{lost.size} lines, {first_few(spans, "stretches")}, are as they were measured: '
             f'{" and ".join(names)} do not both cover them')]


__all__ = ['CLAUSE', 'CORRECTS', 'Weight', 'axis_of', 'corrected', 'divisor', 'finding', 'not_covered',
           'weight_of', 'why_not']
