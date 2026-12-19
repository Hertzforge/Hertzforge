"""Strain and Stress in the window: the action on a solved shape set reads it
element by element, its form previews the model colored by one component, and the
set it adds opens on its model with each element its own color, its modes picked
in the tree and drawn by another component through Color By."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import numpy as np
import pytest

from hertzforge.service import display_units, projects
from hertzforge.service.server import OPERATIONS

from .test_projects import _exchange

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_element_shapes import _cells

OP = 'project.element_shapes'


def _state():
    state = projects.new({'title': 'p'})
    state.project.add('Cells', _cells(along=4))
    state.project.solve_modes('Cells', num_modes=9)
    return state


def _row(state, objects, op, records=None, part=None):
    columns = projects.actions(state, {'objects': objects, 'records': records or {},
                                       'part': part})['table']['columns']
    return next((row for column in columns for row in column['rows'] if row['id'] == op),
                None)


def _run(state, op_id, fill):
    op = next(o for o in OPERATIONS if o.id == op_id)
    kinds = {name: projects.kind_of(obj) for name, obj in state.project.items()}
    verbs = {name: projects.verbs_of(state.project, name) for name in state.project}
    return op.run(state.project, op.resolve(fill, objects=kinds, verbs=verbs))


def test_the_action_reads_the_modes_picked_and_draws_each_element_its_own_color():
    state = _state()
    row = _row(state, ['Cells Modes'], OP, {'Cells Modes': [6, 8]})
    assert row is not None and row['fill']['modes'] == '7, 9'
    views = _run(state, OP, {**row['fill'], 'component': 'xx'})
    view = next(v for v in views if v['view'] == 'shape3d')
    added = next(r['value'] for v in views if v['view'] == 'reading'
                 for r in v['rows'] if r['label'] == 'Added')
    read = state.project[added]
    assert read.num_shapes == 2
    held = view['element_values']
    assert held['label'] == 'Stress xx' and held['unit'] == 'Pa'
    assert held['scalar'] == 'xx' and held['quantity'] == 'stress'
    # one tensor per element and mode, the elements' centroid stress in order, which the
    # shell sums and colors by its xx component
    assert held['shapes'].shape == (2, len(read.elements), 6)
    assert held['elements'] == len(read.elements)
    np.testing.assert_allclose(held['shapes'][1, :, 0], read.values('stress', 'xx', 1), rtol=1e-6)
    # each mode's color scale is its own largest xx, wherever its sign
    assert held['max'] == pytest.approx([np.abs(read.values('stress', 'xx', k)).max()
                                         for k in (0, 1)], rel=1e-6)
    assert 'stated' not in held
    # the outside of 3 bricks and 2 wedges in a row: each triangle names its element
    assert held['owner'].max() == len(read.elements) - 1
    assert held['triangles'].shape[1] == 3 and len(held['triangles']) == len(held['owner'])
    assert held['triangles'].max() < len(view['nodes'])
    # each mode drawn moving, as the shape set it was read from moves
    assert len(view['modes']) == 2 and np.abs(view['modes'][0]['shape']).max() > 0


def test_a_shell_face_shared_by_two_elements_read_is_not_drawn():
    """The skin of the elements read: a face two of them share is inside them."""
    from hertzforge.service.ops_element_shapes import element_skin

    geometry = _cells(along=4)
    bricks = [int(e) for e, t in zip(geometry.elem_id, geometry.elem_type) if t == 115]
    skin, owner = element_skin(geometry, bricks)
    # three bricks in a row: 3 x 6 faces less the 2 shared, each twice over (both sides),
    # each face two triangles
    assert len(skin) == 2 * (3 * 6 - 2 * 2) and len(owner) == len(skin)
    assert sorted(set(owner.tolist())) == [0, 1, 2]


def test_the_set_opens_on_its_model_and_color_by_picks_another_component():
    state = _state()
    added = state.project.element_shapes('Cells Modes', modes=[6, 7, 8])
    shown = projects.show(state, {'objects': [added], 'records': {added: [1]}, 'part': None,
                                  'prefs': {}})
    view = next(v for v in shown['views'] if v['view'] == 'shape3d')
    assert view['element_values']['label'].startswith('Stress ')
    assert [m['index'] for m in view['modes']] == [2]
    row = _row(state, [added], 'project.color_element_shapes', {added: [0]})
    assert row is not None and row['fill']['modes'] == '1'
    (strain,) = _run(state, 'project.color_element_shapes',
                     {**row['fill'], 'quantity': 'strain', 'component': 'yz'})
    assert strain['element_values']['label'] == 'Strain yz'
    assert strain['element_values']['unit'] == ''
    np.testing.assert_allclose(strain['element_values']['shapes'][0, :, 4],
                               state.project[added].values('strain', 'yz', 0), rtol=1e-6)


def test_the_largest_component_is_the_one_that_reaches_furthest():
    from hertzforge.core.element_shapes import COMPONENTS
    from hertzforge.service.ops_element_shapes import largest_component

    state = _state()
    added = state.project.element_shapes('Cells Modes', modes=[6])
    read = state.project[added]
    peaks = [np.abs(read.values('stress', c, 0)).max() for c in COMPONENTS]
    assert largest_component(read, 'stress') == COMPONENTS[int(np.argmax(peaks))]


def test_a_stress_is_drawn_in_the_display_systems_pressure():
    state = _state()
    added = state.project.element_shapes('Cells Modes', modes=[6])
    (view,) = _run(state, 'project.color_element_shapes',
                   {'object': added, 'quantity': 'stress', 'component': 'xx'})
    pascals = np.array(view['element_values']['shapes'])
    top = view['element_values']['max'][0]
    display_units.convert([view], 'in-slinch-lbf-s')
    assert view['element_values']['unit'] == 'psi'
    np.testing.assert_allclose(view['element_values']['shapes'], pascals / 6894.757293168,
                               rtol=1e-5)
    assert view['element_values']['max'][0] == pytest.approx(top / 6894.757293168, rel=1e-5)


def test_the_action_is_offered_only_on_modes_that_reach_a_model_of_solids():
    """A set at a test's DOFs, drawn on the active model, does not reach its
    solids' nodes: the row says why rather than offering a read that fails."""
    from hertzforge.core.shapes import ShapeSet

    state = _state()
    assert _row(state, ['Cells Modes'], OP)['ready']
    state.project.add('Test Modes', ShapeSet([5.0], [0.0], ['1X+'], [[1.0]]))
    row = _row(state, ['Test Modes'], OP)
    assert row is not None and not row['ready']
    assert row['reason'] == 'It needs real modes on a model with a group of solids'


def test_the_form_previews_and_adds_nothing(tmp_path):
    state = _state()
    path = tmp_path / 'cells.hforge'
    state.project.save(str(path))
    params = {'source': 'Cells Modes', 'groups': '', 'modes': '7', 'quantity': 'stress',
              'component': 'largest'}
    responses = asyncio.run(_exchange([
        ('project.open', {'path': str(path)}),
        ('op.run', {'op': OP, 'params': params, 'preview': True}),
        ('op.run', {'op': OP, 'params': params}),
    ]))
    preview, ran = (got[-1]['result'] for got in responses[1:])
    assert 'project' not in preview
    rows = {row['label']: row for view in preview['views'] if view['view'] == 'reading'
            for row in view['rows']}
    assert 'Would add' in rows and 'Added' not in rows
    assert any(view['view'] == 'shape3d' and 'element_values' in view
               for view in preview['views'])
    names = [o['name'] for o in ran['project']['objects']]
    assert names.count('Cells Modes Strain and Stress') == 1, 'the preview added nothing'


def test_a_group_the_model_does_not_have_is_refused_by_number():
    from hertzforge.service.protocol import ProtocolError

    state = _state()
    with pytest.raises(ProtocolError, match=r'Cells has element groups 1, 2; not 99'):
        _run(state, OP, {'source': 'Cells Modes', 'groups': '99', 'modes': '',
                         'quantity': 'stress', 'component': 'xx'})


def test_a_rigid_body_mode_is_drawn_at_zero_with_a_note():
    """Its stress is round-off, which its own peak would spread over the whole
    colormap as if it were a mode's stress; the stored set keeps what was read."""
    state = _state()
    added = state.project.element_shapes('Cells Modes', modes=[0, 6])
    (view,) = _run(state, 'project.color_element_shapes',
                   {'object': added, 'quantity': 'stress', 'component': 'xx'})
    values = view['element_values']['shapes']
    assert np.all(values[0] == 0.0) and np.abs(values[1]).max() > 0
    assert view['element_values']['max'][0] == 0.0
    assert 'rigid-body mode at 0 Hz strains nothing' in view['note']
    assert np.abs(state.project[added].values('stress', 'xx', 0)).max() > 0, \
        'the round-off is kept in the set itself'


def test_with_its_shape_set_gone_the_set_is_drawn_still():
    state = _state()
    added = state.project.element_shapes('Cells Modes', modes=[6, 7])
    state.project.remove('Cells Modes')
    (view,) = _run(state, 'project.color_element_shapes',
                   {'object': added, 'quantity': 'stress', 'component': 'xx'})
    assert all(np.abs(m['shape']).max() == 0 for m in view['modes'])
    assert 'was read from is gone, so its modes are drawn still' in view['note']
    assert np.abs(view['element_values']['shapes']).max() > 0


def _group(state, *names):
    """Element groups of Cells picked in the tree, as the shell sends them."""
    cells = state.project['Cells']
    ids = [int(cells.group_id[list(cells.group_name).index(name)]) for name in names]
    return {'kind': 'group', 'id': ids[0], **({'ids': ids} if len(ids) > 1 else {})}


def _rows(views):
    return {row['label']: row['value'] for view in views if view['view'] == 'reading'
            for row in view['rows']}


def test_the_element_groups_picked_in_the_tree_are_the_ones_read():
    """Picked beside the shape set, with the modes picked under it: the form has no field
    for them, since the tree does not show a named group's number."""
    state = _state()
    wedges = _group(state, 'wedges')
    row = _row(state, ['Cells', 'Cells Modes'], OP, {'Cells Modes': [6]}, wedges)
    assert row is not None and row['ready']
    assert row['fill'] == {'source': 'Cells Modes', 'groups': str(wedges['id']), 'modes': '7'}
    assert {'groups', 'modes'} <= set(row['omit'])
    views = _run(state, OP, row['fill'])
    rows = _rows(views)
    assert rows['Element groups'] == 'wedges (2 elements)'
    # 2 wedges at 7 points, 12 values of 8 bytes each, one mode
    assert rows['Size'] == '1.3 kB of the 1 GB a set may hold'
    assert len(state.project[rows['Added']].elements) == 2
    both = _row(state, ['Cells', 'Cells Modes'], OP, None, _group(state, 'bricks', 'wedges'))
    assert both['fill']['groups'] == '1, 2'


def test_with_no_group_picked_every_group_of_solids_is_read_and_named():
    state = _state()
    for objects in (['Cells Modes'], ['Cells', 'Cells Modes']):
        row = _row(state, objects, OP)
        assert row['ready'] and row['fill']['groups'] == '' and 'groups' in row['omit']
    rows = _rows(_run(state, OP, row['fill']))
    assert rows['Element groups'] == 'bricks (3 elements), wedges (2 elements)'


def test_groups_picked_alone_do_not_offer_to_read_strain():
    """With no shape set picked there is nothing to read."""
    state = _state()
    for op in (OP, 'project.color_element_shapes', 'project.plan_instrumentation'):
        assert _row(state, ['Cells'], op, None, _group(state, 'bricks')) is None


def test_groups_of_another_geometry_are_refused_with_both_named():
    state = _state()
    state.project.add('Other', _cells(along=4))
    row = _row(state, ['Other', 'Cells Modes'], OP, None, _group(state, 'bricks'))
    assert row is not None and not row['ready']
    assert row['reason'] == 'The element groups picked are on Other, and Cells Modes is on Cells'


def test_groups_with_no_solids_are_refused_before_the_form_opens():
    state = _state()
    cells = state.project['Cells']
    cells.elem_type = np.where(cells.elem_type == 112, 161, cells.elem_type)
    cells.elem_conn = [c[:1] if t == 161 else c
                       for c, t in zip(cells.elem_conn, cells.elem_type, strict=True)]
    assert _row(state, ['Cells', 'Cells Modes'], OP, None, _group(state, 'bricks'))['ready']
    row = _row(state, ['Cells', 'Cells Modes'], OP, None, _group(state, 'wedges'))
    assert not row['ready'] and row['reason'] == 'It has no solid elements'


def test_color_by_colors_the_groups_picked_and_names_them():
    state = _state()
    added = state.project.element_shapes('Cells Modes', modes=[6, 7])
    wedges = _group(state, 'wedges')
    op = 'project.color_element_shapes'
    row = _row(state, ['Cells', added], op, {added: [1]}, wedges)
    assert row['ready'] and row['live'] and row['shows']
    assert row['fill'] == {'object': added, 'color_groups': str(wedges['id']), 'modes': '2'}
    assert {'color_groups', 'modes'} <= set(row['omit'])
    (view,) = _run(state, op, row['fill'])
    assert view['element_values']['elements'] == 2
    assert view['note'] == 'colored: wedges (2 elements)'
    whole = _row(state, [added], op)
    (view,) = _run(state, op, whole['fill'])
    assert view['element_values']['elements'] == 5 and 'note' not in view


def test_play_strain_and_stress_colors_the_groups_picked():
    from hertzforge.core.data import TimeHistory

    state = _state()
    added = state.project.element_shapes('Cells Modes', modes=[6])
    state.project.add('Clip', TimeHistory(np.arange(3) / 10.0, [[0.0, 1e-6, 0.0]], ['M7'],
                                          ordinate_dim='modal_length'))
    op = 'project.play_element_shapes'
    row = _row(state, ['Cells', added, 'Clip'], op, None, _group(state, 'wedges'))
    assert row['ready'] and row['fill']['color_groups'] == str(_group(state, 'wedges')['id'])
    assert 'color_groups' in row['omit']
    view = _run(state, op, {**row['fill'], 'component': 'von_mises'})[0]
    assert view['element_values']['elements'] == 2
    assert view['note'].startswith('colored: wedges (2 elements)')


def test_plan_instrumentation_takes_the_groups_picked():
    state = _state()
    op = 'project.plan_instrumentation'
    bricks = _group(state, 'bricks')
    row = _row(state, ['Cells', 'Cells Modes'], op, None, bricks)
    assert row['ready'] and row['fill']['groups'] == str(bricks['id'])
    assert 'groups' in row['omit']
    assert _rows(_run(state, op, {**row['fill'], 'edge_distance': 0.0}))[
        'Element groups'] == 'bricks (3 elements)'


def test_a_reading_of_many_groups_names_the_first_and_counts_the_rest():
    from hertzforge.core.mesh import assemble, block
    from hertzforge.service.ops_element_shapes import groups_text

    model = assemble(*(block([2 * k, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], 1.0, f'B{k}')
                       for k in range(8)))
    said = groups_text(model, model.elem_id)
    assert said.startswith('B0 (1 element), B1 (1 element)') and said.endswith(
        'B5 (1 element), 2 more groups')


def test_the_form_says_what_it_would_read_and_its_size_before_it_is_run(validate, monkeypatch):
    """The groups by name, whether they were picked, and the set's size, which follow the
    picks; a set past the limit says so before it is run."""
    from hertzforge.core import element_shapes as es

    state = _state()
    whole = _row(state, ['Cells Modes'], OP)['reads']
    # 3 bricks at 9 points and 2 wedges at 7, 96 bytes a point, for 9 modes
    assert whole == {'groups': ['bricks (3 elements)', 'wedges (2 elements)'], 'picked': False,
                     'size': '34.6 kB of the 1 GB a set may hold'}
    picked = _row(state, ['Cells', 'Cells Modes'], OP, {'Cells Modes': [6]},
                  _group(state, 'wedges'))
    assert picked['reads'] == {'groups': ['wedges (2 elements)'], 'picked': True,
                               'size': '1.3 kB of the 1 GB a set may hold'}
    read = state.project[_rows(_run(state, OP, picked['fill']))['Added']]
    assert read.strain.nbytes + read.stress.nbytes == es.read_size(
        state.project['Cells'], [_group(state, 'wedges')['id']], 1).total
    validate(projects.actions(state, {'objects': ['Cells Modes'], 'records': {}, 'part': None}),
             'actions')
    monkeypatch.setattr(es, 'LIMIT', 3 * 3936)
    over = _row(state, ['Cells Modes'], OP)['reads']
    assert over['over'] is True
    assert over['size'].endswith('GB a set may hold. Up to 3 modes would fit')
    assert 'over' not in _row(state, ['Cells Modes'], OP, {'Cells Modes': [6, 7, 8]})['reads']


def test_the_coloring_and_planning_forms_name_their_groups_too():
    state = _state()
    added = state.project.element_shapes('Cells Modes', groups=['bricks'], modes=[6])
    color = 'project.color_element_shapes'
    # what the set holds, not what the model has
    assert _row(state, [added], color)['reads'] == {
        'groups': ['bricks (3 elements)'], 'picked': False}
    missed = _row(state, ['Cells', added], color, None, _group(state, 'wedges'))
    assert not missed['ready']
    assert missed['reason'] == f'{added} read no element of wedges; it read bricks'
    plan = _row(state, ['Cells', 'Cells Modes'], 'project.plan_instrumentation', None,
                _group(state, 'wedges'))
    assert plan['reads'] == {'groups': ['wedges (2 elements)'], 'picked': True}
