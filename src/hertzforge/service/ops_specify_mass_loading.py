"""Correct Mass Loading: a record's own spectrum, measured with nothing in the component's place, as a
model says the mount would move with the component on it (`core.mass_loading`).

It is a step of its own beside the record, so both levels stay in the project and the derivation says
which was used. Data taken with something in the component's place is not corrected: the finding on it
states the difference, and the work goes on."""

from __future__ import annotations

import copy
from typing import Any

import numpy as np

from hertzforge.core import mass_loading as ml
from hertzforge.core.environment import PREDICTED, marks_of
from hertzforge.core.ranges import hertz
from hertzforge.core.wording import Needs
from hertzforge.units import si_factor

from . import ops_specify_mimo as mimo
from . import views as v
from .descriptors import Operation, Param
from .made_names import after
from .ops_environment import INSIDE, step_of
from .protocol import core_refusals
from .whole_steps import all_whole

CORRECT = ml.CORRECTS
SOURCE = Param('source', 'Spectrum of one record, along one axis', 'enum', options_from='objects:psd')
COMPONENT = Param('component', 'Component that was not there', 'enum', options_from='objects:component')
ITEM = Param('item', 'Apparent weight of the component at its mount (force per acceleration, or the reverse)',
             'enum', options_from='objects:frf')
STRUCTURE = Param('structure', 'Apparent weight of the structure at the mount, with nothing on it', 'enum',
                  options_from='objects:frf')


def correct_mass_loading(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.correct_mass_loading`: one record's spectrum divided by |1 + W_item / W_structure|^2."""
    name, called = params['source'], params['component']
    with step_of(project, CORRECT, params, 'reduce', {
            'source': [name], 'component': [called], 'item': [params['item']],
            'structure': [params['structure']]}) as step:
        with core_refusals():
            held = project[name]
            if why := ml.why_not(project, name, project[called], called):
                raise Needs(why, 'source')
            if str(held.known_dim(0)) != 'acceleration**2/frequency':
                raise Needs(f'{name} is no acceleration spectrum', 'source')
            axis = ml.axis_of(held, name)
            weights = [ml.weight_of(project[params[each]], params[each], axis, each)
                       for each in ('item', 'structure')]
            f = np.asarray(held.abscissa, dtype=float)
            by = ml.divisor(*weights, f)
            if not np.isfinite(by).any():
                raise Needs(f'{params["item"]} and {params["structure"]} share no line of {name}, so there is '
                            'no factor for any. Give apparent weights over its band', 'item')
            made = copy.deepcopy(held)
            made.ordinate = ml.corrected(np.asarray(held.ordinate), by)
            if not marks_of(held)['predicted']:
                made.comment = [f'{PREDICTED}: corrected for the load of {called}: {each}'
                                for each in made.comment]
            found = ml.finding(name, called, params['item'], params['structure'], axis, f, by)
        notes = ml.not_covered(f, by, [each.name for each in weights])
        if len(set(map(str, held.response_dof))) > 1:
            notes.append('one factor is applied to every channel, which takes the points of the mount to move '
                         'together along the axis')
        added = mimo._added(project, after(name, 'Corrected for Mass Loading'), made, name)
        step.produced.append(added)
        step.of[added] = [name]
        step.note = found.details['sheet']
        mimo._quality(step, [found], notes, name)
    unit = si_factor(mimo.UNITS['acceleration']) ** 2
    own = next(k for k in range(held.num_records) if len(set(held.record_pair(k))) == 1)
    levels = -10.0 * np.log10(by)
    return [v.reading(added, [
        *mimo._made_row(project, added, [name]),
        v.row('What it is', 'A model\'s prediction, and not a measurement', None, 'warn'),
        v.row('Rule', f'The spectrum over |1 + W1/W2|², W1 of the component and W2 of the structure '
                      f'({ml.CLAUSE})', None, 'info'),
        v.row(f'{held.response_dof[own]} before', f'{mimo.rms(f, np.real(held.ordinate[own]) / unit):.4g}', 'g', 'info'),
        v.row(f'{held.response_dof[own]} after', f'{mimo.rms(f, np.real(made.ordinate[own]) / unit):.4g}', 'g', 'info')]),
        v.table('Change by Line, the Largest', ('Frequency', 'Change [dB]'), [
            [hertz(float(f[k])), f'{levels[k] + 0.0:+.1f}'] for k in _largest(levels)]),
        v.spectrum(added, mimo.FREQUENCY, v.axis('Level', 'g²/Hz', 'log'), [
            v.drawable(each, role, f, np.real(spec.ordinate[own]) / unit, positive=True, x_above_zero=True)
            for each, role, spec in ((name, 'measured', held), (added, 'reference', made))],
            link='frequency'),
        *mimo._said([found], notes)]


def _largest(levels: np.ndarray, many: int = 5) -> list[int]:
    known = np.flatnonzero(np.isfinite(levels))
    return [int(k) for k in sorted(known, key=lambda k: -abs(levels[k]))[:many]]


OPERATIONS = all_whole((
    Operation(
        id=CORRECT, title='Correct Mass Loading', workspace='specify',
        summary='A record measured with nothing in the component\'s place, as a model says the mount would '
                'move with the component on it: each line divided by the squared magnitude of one plus the '
                f'ratio of the component\'s apparent weight to the structure\'s ({ml.CLAUSE}). It is of one '
                'record\'s own spectrum along one axis, before any limit is taken, and the result is '
                'marked a model\'s prediction. The record stays as it was beside it.',
        params=(SOURCE, COMPONENT, ITEM, STRUCTURE, INSIDE),
        outputs=('reading', 'table', 'spectrum'), run=correct_mass_loading, previews=True,
        preview_reads=mimo.preview_reads),
))
