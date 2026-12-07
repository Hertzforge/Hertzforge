"""The Residual item: a solved shape set ends its list in the tree with the
modes its solve did not reach, picked with the modes as the index after the
last, and Synthesize Modal FRFs carries it when it is picked or the set is
selected whole."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import fem
from hertzforge.core.fem import GroupProperties
from hertzforge.core.shapes import ShapeSet
from hertzforge.project import Project
from hertzforge.service import projects, tree
from hertzforge.service.ops_generate import OPERATIONS as GENERATE

ALUMINUM = fem.Material('aluminum', youngs_modulus=69e9, density=2700, poissons_ratio=0.33)
SYNTHESIZE = next(op for op in GENERATE if op.id == 'project.synthesize_modal_frfs')
SOLVED = 10


def _state():
    model = fem.Model('plate')
    for j in range(4):
        for i in range(5):
            model.add_node(1 + 5 * j + i, 0.25 * i, 0.25 * j, 0.0)
    for j in range(3):
        for i in range(4):
            n = 1 + 5 * j + i
            model.add_plate((n, n + 1, n + 6, n + 5), ALUMINUM, 0.01)
    geometry = model.geometry()
    geometry.group_properties = {int(geometry.group_id[0]): GroupProperties(ALUMINUM, 0.01)}
    project = Project()
    project.add('Plate', geometry)
    project.solve_modes('Plate', num_modes=SOLVED)
    project.add('Typed', ShapeSet([10.0, 20.0], [0.01, 0.01], ['1Z+', '2Z+'], np.eye(2),
                                  mass_unit='kg'))
    return projects.OpenProject(project=project)


def _row(state, name, records=None, op='project.synthesize_modal_frfs', validate=None):
    columns = projects.actions(state, {'objects': [name], 'records': records or {}})
    if validate:
        validate(columns, 'actions')
    return next(row for row in columns['table']['columns'][0]['rows'] if row['id'] == op)


def _synthesize(state, row):
    values = SYNTHESIZE.resolve(
        {**row['fill'], 'sample_rate': 256.0, 'frame_length': 256},
        objects={n: projects.kind_of(o) for n, o in state.project.items()},
        verbs={n: projects.verbs_of(state.project, n) for n in state.project})
    return SYNTHESIZE.run(state.project, values)


def test_a_solved_set_ends_with_its_residual_and_a_typed_one_does_not(validate):
    state = _state()
    solved = projects.children(state, {'name': 'Plate Modes'})
    validate(solved, 'children')
    assert solved['residual'] is True and len(solved['modes']) == SOLVED
    typed = projects.children(state, {'name': 'Typed'})
    assert 'residual' not in typed


def test_the_residual_is_taken_out_of_the_picks_before_anything_reads_them():
    state = _state()
    project = state.project
    assert tree.residual_index(project, 'Plate Modes') == SOLVED
    assert tree.residual_index(project, 'Typed') is None
    picks, residual = tree.residual_picks(project, {'Plate Modes': [6, 7, SOLVED],
                                                    'Typed': [0, 2]})
    assert picks == {'Plate Modes': [6, 7], 'Typed': [0, 2]}, 'past the last of a typed set is left'
    assert residual == {'Plate Modes'}


def test_the_set_whole_or_its_residual_picked_carries_it(validate):
    state = _state()
    whole = _row(state, 'Plate Modes', validate=validate)
    assert whole['fill']['residual'] == 'true' and 'residual' in whole['omit']
    modes = _row(state, 'Plate Modes', {'Plate Modes': [6, 7, 8]})
    assert modes['fill']['residual'] == 'false' and modes['fill']['modes'] == '7-9'
    both = _row(state, 'Plate Modes', {'Plate Modes': [6, 7, 8, SOLVED]})
    assert both['fill']['residual'] == 'true' and both['fill']['modes'] == '7-9'
    alone = _row(state, 'Plate Modes', {'Plate Modes': [SOLVED]})
    assert alone.get('ready') is False
    assert 'Pick the modes to go with the Residual' in alone['reason']
    assert _row(state, 'Typed')['fill']['residual'] == 'false', 'no model behind it'


def test_synthesize_records_the_residual_and_its_modal_frfs_list_it(validate):
    state = _state()
    views = _synthesize(state, _row(state, 'Plate Modes', {'Plate Modes': [6, 7, SOLVED]}))
    reading = {row['label']: row['value'] for row in views[1]['rows']}
    assert reading['Residual'].startswith(f'carried: the modes above M{SOLVED}')
    modal = 'Plate Modes Modal FRFs'
    assert state.project.provenance[modal]['params']['residual'] is True
    assert state.project.modal_residual(modal) == 'Plate Modes'
    held = projects.children(state, {'name': modal})
    validate(held, 'children')
    assert held['residual'] is True
    assert tree.residual_index(state.project, modal) == 2, 'after its two records'
    views = _synthesize(state, _row(state, 'Plate Modes', {'Plate Modes': [6, 7]}))
    reading = {row['label']: row['value'] for row in views[1]['rows']}
    assert reading['Residual'].startswith('not carried')
    second = reading['Added']
    assert second != modal
    assert 'residual' not in state.project.provenance[second]['params']
    assert 'residual' not in projects.children(state, {'name': second})


def test_a_residual_is_refused_for_a_set_with_no_model_behind_it():
    project = _state().project
    with pytest.raises(ValueError, match='no model to take its residual from'):
        project.synthesize_modal_frfs('Typed', sample_rate=256.0, frame_length=256,
                                      residual=True)


def test_delete_leaves_the_residual_and_refuses_it_alone():
    from hertzforge.service.protocol import ProtocolError

    state = _state()
    with pytest.raises(ProtocolError, match='nothing to delete'):
        projects.delete_parts(state, {'parts': {'Plate Modes': [SOLVED]}})
    projects.delete_parts(state, {'parts': {'Plate Modes': [SOLVED - 1, SOLVED]}})
    assert state.project['Plate Modes'].num_shapes == SOLVED - 1
