"""Align Layout as the shell reaches it: the preview of a layout where
a known geometry sets it, a one-axis sensor slid in it, and Apply."""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_geometry_alignment import ERROR, found, places
from test_motion_geometry import FLAT, FOUR, Layout

from hertzforge import Geometry, Project
from hertzforge.service import projects
from hertzforge.service.action_table import action_table
from hertzforge.service.ops_align_layout import APART, OPERATIONS
from hertzforge.service.ops_motion import SLIDE
from hertzforge.service.protocol import ProtocolError

from .conftest import wire_views

(OP,) = OPERATIONS
SIX = (*FOUR, 50, 60)


@pytest.fixture
def layout():
    return Layout()


@pytest.fixture
def project(layout):
    out = Project()
    out.add('Found', found(layout))
    out.add('Known', layout.geometry(FOUR))
    return out


def run(project, **given):
    values = OP.resolve({'layout': 'Found', 'known': 'Known', **given},
                        objects={name: projects.kind_of(obj) for name, obj in project.items()},
                        verbs={name: projects.verbs_of(project, name) for name in project})
    return OP.run(project, values)


def _rows(reading):
    return {row['label']: (row['value'], row['status']) for row in reading['rows']}


def _nodes(table):
    return {int(row[0]): row for row in table['rows']}


def test_the_preview_draws_the_layout_where_the_known_nodes_set_it_and_moves_nothing(
        project, layout, validate):
    journal, before = list(project.journal), project['Found'].node_xyz.copy()
    views = run(project)
    wire_views(views, validate)
    scene, table, reading = views
    assert project.journal == journal and np.array_equal(project['Found'].node_xyz, before)
    assert [param.name for param in OP.params if not param.in_view] == [
        'layout', 'known', 'model', 'tolerance', 'mirror', 'keep']
    # what a click or a drag in the 3-D view sets is kept with the form and not asked on it
    assert [param.name for param in OP.params if param.in_view] == [
        'slides', 'x', 'y', 'z', 'seen', 'handle', 'slide_by']
    assert scene['title'] == 'Found aligned to Known' and scene['unit'] == 'm'
    held = [k for k, node in enumerate(layout.nodes) if len(layout.kinds[node]) > 1]
    np.testing.assert_allclose(scene['nodes'][held],
                               [layout.position[layout.nodes[k]] for k in held], atol=5 * ERROR)
    assert table['columns'] == ['Node', 'Axes', 'X [m]', 'Y [m]', 'Z [m]', 'Expected error [m]',
                                'From known position [m]', 'Off [deg]', 'Note']
    rows = _nodes(table)
    assert rows[10][-1] == 'at its known position' and rows[50][-1] == ''
    assert rows[90][-1] == 'anywhere along its Z' and rows[50][6] == rows[50][7] == ''
    said = _rows(reading)
    assert said['Fitted to'] == (('4 of the 4 nodes of Known with sensors of two axes or more: '
                                  'one turn, one shift and one size'), 'pass')
    assert said['Mirror image'] == ('settled by Known', 'pass')
    assert said['At their known positions'][0].startswith('10, 20, 30, 40: ')
    assert said['Directions'][0].startswith('12 of 12 channels read within 15 degrees')
    assert said['Position error'][1] == 'pass'
    assert said['Not moved'] == ('Apply moves Found', 'info')


def test_a_wrong_known_position_is_named_and_drawn_where_it_is_apart(project, layout, validate):
    known = layout.geometry(SIX)
    known.node_xyz[0] += [0.05, 0.0, 0.0]        # 10, wrong
    known.node_xyz[1] += [0.0, 0.006, 0.0]       # 20, a little off
    project.add('Six', known)
    views = run(project, known='Six')
    wire_views(views, validate)
    scene, table, reading = views
    rows, said = _nodes(table), _rows(reading)
    assert rows[10][-1] == 'known position not used' and rows[20][-1] == 'where the data puts it'
    assert said['Fitted to'][1] == 'warn' and said['Fitted to'][0].startswith('5 of the 6 nodes')
    assert said['Node 10 from its known position'][1] == 'warn'
    assert said['Node 10 from its known position'][0] == pytest.approx(0.05, abs=5 * ERROR)
    assert said['Where the data puts them'][0].startswith('10, 20: ')
    # a line from each of the two to its known position, beside those the one-axis ones may be on
    slides, *apart = scene['segments']
    assert slides['color'] == list(SLIDE) and len(slides['xyz']) == 6
    assert [one['color'] for one in apart] == [list(APART)] * 2
    np.testing.assert_allclose(apart[0]['xyz'][1], known.node_xyz[0], atol=1e-6)
    assert np.linalg.norm(apart[0]['xyz'][0] - layout.position[10]) < 5 * ERROR


def test_the_tolerance_and_mirror_are_the_forms_own(project, layout):
    known = places(layout, SIX)
    known.node_xyz[0] += [0.03, 0.0, 0.0]
    project.add('Six', known)
    assert 'Node 10 from its known position' in _rows(run(project, known='Six')[-1])
    assert 'Node 10 from its known position' not in _rows(
        run(project, known='Six', tolerance=10.0)[-1])
    project.add('Three', places(layout, FOUR[:3]))
    one, other = (_nodes(run(project, known='Three', mirror=mirror)[1])[40][2:5]
                  for mirror in (False, True))
    assert np.linalg.norm(np.array(one, float) - np.array(other, float)) > 0.1
    assert _rows(run(project, known='Three')[-1])['Mirror image'][1] == 'warn'
    with pytest.raises(ProtocolError, match='nothing for Mirror to choose'):
        run(project, mirror=True)


def test_what_is_left_open_is_warned_of(layout):
    flat = Layout(kinds=FLAT)
    out = Project()
    out.add('Found', found(flat))
    out.add('Known', places(flat, FOUR))
    said = _rows(run(out)[-1])
    assert said['Direction of the axes'][1] == 'warn' and 'Directions' not in said
    out.add('Turned', flat.geometry(FOUR))
    assert 'Direction of the axes' not in _rows(run(out, known='Turned')[-1])
    out.add('Sized', found(flat, sized=True))
    assert _rows(run(out, layout='Sized', known='Turned')[-1])['Size'][0].startswith(
        "the layout's own, from its span; Turned would make it ")
    out.add('Guess', found(layout, relied=False, clear=False))
    out.add('Four', layout.geometry(FOUR))
    _scene, table, reading = run(out, layout='Guess', known='Four')
    assert _nodes(table)[50][-1] == 'a guess'
    assert _rows(reading)['Largest distance from a known position'][1] == 'warn'
    assert 'Position error' not in _rows(reading)


def test_apply_moves_the_layout_in_place(project, layout):
    *_views, reading = run(project, keep=True)
    assert list(project) == ['Found', 'Known']
    assert _rows(reading)['Moved'] == ('Found is at the size and in the frame of Known', 'info')
    assert project.journal[-1].startswith("project.align_layout('Found', 'Known'")
    where = dict(zip(project['Found'].node_id.tolist(), project['Found'].node_xyz, strict=True))
    assert np.linalg.norm(where[50] - layout.position[50]) < 5 * ERROR
    # and again gives the same: it starts from what the data gave
    first = project['Found'].node_xyz.copy()
    run(project, keep=True)
    np.testing.assert_array_equal(project['Found'].node_xyz, first)


# ---- a model drawn behind the sensors ---------------------------------------


def _model(length_unit='m'):
    """A plate of one four-sided element and a bar off its corner: two
    triangles, and five lines with the plate's outline."""
    return Geometry(node_id=[1, 2, 3, 4, 5, 6],
                    node_xyz=[[-0.3, -0.3, 0.0], [0.3, -0.3, 0.0], [0.3, 0.3, 0.0],
                              [-0.3, 0.3, 0.0], [0.3, 0.3, 0.3], [9.0, 9.0, 9.0]],
                    elem_id=[1, 2], elem_type=[44, 21],
                    elem_conn=[np.array([1, 2, 3, 4]), np.array([3, 5])], elem_group=[1, 1],
                    group_id=[1], length_unit=length_unit)


def test_a_model_is_drawn_behind_the_sensors(project, validate):
    project.add('Model', _model())
    plain, *_rest = run(project)
    scene, *_rest = run(project, model='Model')
    wire_views([scene], validate)
    # the sensors first, as without the model, then the nodes its faces and lines use
    assert scene['nodes'].shape == (16, 3) and scene['unit'] == 'm'
    np.testing.assert_array_equal(scene['nodes'][:11], plain['nodes'])
    np.testing.assert_allclose(scene['nodes'][11:], project['Model'].node_xyz[:5], atol=1e-6)
    assert scene['node_ids'].tolist() == [10 * k for k in range(1, 12)] + [1, 2, 3, 4, 5]
    assert scene['triangles'].shape == (2, 3) and scene['triangles'].min() == 11
    assert scene['lines'].shape == (5, 2) and scene['lines'].min() == 11
    assert scene['opacity'] == pytest.approx(0.3)
    np.testing.assert_array_equal(scene['points'][0]['xyz'], plain['points'][0]['xyz'])
    assert scene['arrows']['labels'] == plain['arrows']['labels']
    assert 'triangles' not in plain and 'opacity' not in plain


def test_a_model_with_no_unit_is_refused_and_nothing_moves(project):
    project.add('Bare Model', _model(length_unit=None))
    journal, before = list(project.journal), project['Found'].node_xyz.copy()
    for keep in (False, True):
        with pytest.raises(ProtocolError, match='Bare Model has no length unit, so its '
                                                'coordinates cannot be drawn with those of '
                                                'Known: define its units'):
            run(project, model='Bare Model', keep=keep)
    assert project.journal == journal and np.array_equal(project['Found'].node_xyz, before)


# ---- a sensor of one axis slid to where it is clicked --------------------------------------


def test_a_click_slides_the_nearest_one_axis_sensor_and_the_form_keeps_how_far(
        project, layout, validate):
    """The one-axis sensor whose line passes nearest the place clicked slides along its axis to
    it. What comes back holds how far, so the form keeps it, and the form run again does not
    act on the click twice."""
    views = run(project)
    wire_views(views, validate)
    pick = views[0]['pick']
    assert pick['op'] == OP.id and pick['target'] == 'point' and 'in_display' not in pick
    assert pick['hint'] == ('Click where a one-axis sensor sits and it slides along its axis '
                            'to there, or drag the arrow on one')
    assert pick['params']['keep'] is False and pick['params']['seen'] == '0, 0, 0'
    before = _nodes(views[1])[90]
    x, y, z = (float(value) for value in layout.position[90])
    journal = list(project.journal)
    clicked = run(project, **{**pick['params'], 'x': x, 'y': y, 'z': z})
    wire_views(clicked, validate)
    assert project.journal == journal, 'a click previews'
    after = _nodes(clicked[1])[90]
    assert after[-1] == 'slid along its Z to where it was put'
    assert np.linalg.norm(np.array(after[2:5], dtype=float) - layout.position[90]) < 5 * ERROR
    assert np.linalg.norm(np.array(before[2:5], dtype=float) - layout.position[90]) > 0.02
    kept = clicked[0]['pick']['params']
    assert kept['slides'].startswith('90: ') and kept['seen'] != '0, 0, 0'
    assert kept['handle'] == 90, 'the sensor clicked to its place has the arrow'
    assert _rows(clicked[-1])['One-axis sensors'][0].endswith('Slid: 90')
    # the form holds those params now: run again, the click is not acted on again
    again = run(project, **{**kept, 'x': x, 'y': y, 'z': z})
    assert again[0]['pick']['params']['slides'] == kept['slides']
    assert _nodes(again[1])[90] == after
    # and Apply moves the layout with the sensor where it was slid to
    run(project, **{**kept, 'x': x, 'y': y, 'z': z, 'keep': True})
    where = dict(zip(project['Found'].node_id.tolist(), project['Found'].node_xyz, strict=True))
    assert np.linalg.norm(where[90] - layout.position[90]) < 5 * ERROR


def test_a_place_already_seen_is_not_a_click_and_slides_are_nodes_and_distances(project, layout):
    x, y, z = (float(value) for value in layout.position[90])
    views = run(project, x=x, y=y, z=z, seen=f'{x:.9g}, {y:.9g}, {z:.9g}')
    assert _nodes(views[1])[90][-1] == 'anywhere along its Z'
    assert views[0]['pick']['params']['slides'] == ''
    with pytest.raises(ProtocolError, match="'90 0.05' is not a node and how far it is slid"):
        run(project, slides='90 0.05')
    assert _rows(run(project, slides='90: 0.05')[-1])['One-axis sensors'][0].endswith('Slid: 90')


def test_the_arrow_on_a_one_axis_sensor_slides_it_and_no_other_way(project, layout, validate):
    """One arrow, along the sensor's axis, with nothing to turn: a drag of it slides the
    sensor it is on by that much. It starts on the first one-axis sensor and goes to the one
    a click put in its place."""
    views = run(project)
    gizmo = views[0]['gizmo']
    assert 'turn' not in gizmo and gizmo['slide']['values'] == {'x': 'slide_by'}
    assert gizmo['slide']['op'] == OP.id and gizmo['slide']['params']['handle'] == 90
    assert gizmo['slide']['params']['keep'] is False
    before = _nodes(views[1])[90]
    assert np.allclose(gizmo['origin'], np.array(before[2:5], dtype=float), atol=1e-5)
    axes = np.array(gizmo['axes'])
    assert np.allclose(axes @ axes.T, np.eye(3), atol=1e-9), 'three axes at right angles'
    dragged = run(project, **{**gizmo['slide']['params'], 'slide_by': 0.03})
    wire_views(dragged, validate)
    after = _nodes(dragged[1])[90]
    moved = np.array(after[2:5], dtype=float) - np.array(before[2:5], dtype=float)
    assert np.allclose(moved, 0.03 * axes[0], atol=1e-5), 'along the arrow, by what it was dragged'
    kept = dragged[0]['pick']['params']
    assert kept['slides'] == '90: 0.03' and kept['handle'] == 90
    # the form holds what the drag left and not the drag: run again, nothing slides further
    assert _nodes(run(project, **kept)[1])[90] == after
    # a second drag adds to the first, and a click near another sensor moves the arrow to it
    twice = run(project, **{**dragged[0]['gizmo']['slide']['params'], 'slide_by': -0.01})
    assert twice[0]['pick']['params']['slides'] == '90: 0.02'
    x, y, z = (float(value) for value in layout.position[100])
    clicked = run(project, **{**twice[0]['pick']['params'], 'x': x, 'y': y, 'z': z})
    assert clicked[0]['gizmo']['slide']['params']['handle'] == 100
    assert clicked[0]['pick']['params']['slides'].startswith('90: 0.02, 100: ')


def test_with_no_sensor_of_one_axis_there_is_nothing_to_click_or_drag():
    triads = Layout(kinds=('XYZ',) * 5)
    out = Project()
    out.add('Found', found(triads))
    out.add('Known', triads.geometry(FOUR))
    scene, *_rest = run(out)
    assert 'pick' not in scene and 'gizmo' not in scene
    with pytest.raises(ProtocolError, match='no sensor of one axis'):
        run(out, slide_by=0.1)


# ---- when it is offered ----------------------------------------------------------------------


def _row(project, *names):
    return next((row for row in action_table(project, list(names), {})['rows']
                 if row['id'] == OP.id), None)


def test_it_waits_for_a_layout_and_the_geometry_to_align_it_to(project):
    """Every object it uses is picked. The two fill it whichever is picked first, since only
    one of them is a layout read from motion."""
    for names in (('Found', 'Known'), ('Known', 'Found')):
        row = _row(project, *names)
        assert row['ready'] and row['verb'] == 'Align Layout' and 'roles' not in row
        assert row['fill']['layout'] == 'Found' and row['fill']['known'] == 'Known'
        assert 'model' in row['omit'], 'nothing is picked to draw behind, and it is not asked'
    assert not (_row(project, 'Found') or {'ready': False})['ready']
    project.add('Another', Layout().geometry(FOUR))
    assert not (_row(project, 'Known', 'Another') or {'ready': False})['ready']


def test_a_geometry_that_could_play_two_parts_is_asked_about(project, layout):
    """With a third geometry only the person knows which holds the nodes and which is the
    model drawn behind, and with two layouts which of them moves."""
    project.add('Model', _model())
    row = _row(project, 'Found', 'Known', 'Model')
    assert row['ready'] and row['roles'] == ['known', 'model']
    assert row['fill']['layout'] == 'Found' and not {'known', 'model'} & set(row.get('omit', ()))
    project.add('Second', found(layout, 1))
    row = _row(project, 'Found', 'Second')
    assert row['ready'] and row['roles'] == ['layout', 'known']
    # one aligned to the other, node by node, with no truth between them
    assert _rows(run(project, known='Second')[-1])['Mirror image'][1] == 'pass'
