"""Nodes placed and measured in cylindrical and spherical coordinate systems.

A node placed in a cylindrical system is at (R, theta, Z) of that system,
theta in degrees, and one measured in it moves along the radial,
tangential and axial directions where it is, so nodes around a ring each
have their own directions. Add Node took typed (R, theta, Z) as global X,
Y and Z, and the arrows, the animation and the exports turned every node
of a cylindrical system by the system's fixed axes. The truths here are
built from the system's axes by hand, not from the code under test.
"""

from __future__ import annotations

import numpy as np
import pytest

import hertzforge
from hertzforge.core.geometry import Geometry

#: the cylindrical (and spherical) system is turned about a slanted axis
#: and moved off the global origin, so no axis lines up with a global one
ORIGIN = np.array([0.3, -0.2, 0.5])
ANGLES = [0.0, 45.0, 90.0, 135.0, 180.0, 225.0, 270.0, 315.0]


def _turn(axis, degrees):
    """A rotation's rows, the turned X, Y and Z, by Rodrigues' formula."""
    axis = np.asarray(axis, dtype=float) / np.linalg.norm(axis)
    angle = np.radians(degrees)
    k = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    matrix = np.eye(3) + np.sin(angle) * k + (1 - np.cos(angle)) * k @ k
    return matrix.T


AXES = _turn([1.0, 2.0, 0.5], 37.0)


def _ring(kind=1):
    """Global system 1, a turned and moved system 2 of `kind`, eight nodes around a ring
    in it (101-108), at R = 0.1 and Z = 0.04 in a cylinder, and one on its axis (200)."""
    geometry = Geometry([1], [[0.0, 0.0, 0.0]], length_unit='m')
    geometry.add_coordinate_system(origin=ORIGIN, rotation=AXES, cs_id=2, cs_type=kind)
    for k, angle in enumerate(ANGLES):
        # a cylinder's (R, theta, Z); a sphere's (r, theta = 70 from +Z, phi)
        local = [0.1, angle, 0.04] if kind == 1 else [0.1, 70.0, angle]
        geometry.add_node(local, node_id=101 + k, def_cs=2, disp_cs=2, local=True)
    geometry.add_node([0.0, 30.0, 0.02], node_id=200, def_cs=2, disp_cs=2, local=True)
    return geometry


def _cylinder_truth(r, theta, z):
    """The point, and its radial, tangential and axial directions, from the axes."""
    a = np.radians(theta)
    radial = np.cos(a) * AXES[0] + np.sin(a) * AXES[1]
    point = ORIGIN + r * radial + z * AXES[2]
    return point, np.array([radial, np.cross(AXES[2], radial), AXES[2]])


def test_a_ring_in_a_turned_cylinder_is_placed_at_r_theta_z():
    geometry = _ring()
    for k, theta in enumerate(ANGLES):
        point, _ = _cylinder_truth(0.1, theta, 0.04)
        assert geometry.node_xyz[1 + k] == pytest.approx(point, abs=1e-12), theta
    local = geometry.node_local_xyz(range(1, 9))
    assert local[:, 0] == pytest.approx(0.1)
    assert local[:, 1] == pytest.approx(ANGLES), 'read around the circle from 0 to 360'

    assert local[:, 2] == pytest.approx(0.04)


def test_each_node_of_the_ring_is_measured_radially_tangentially_and_axially():
    geometry = _ring()
    axes = geometry.displacement_axes(range(1, 9))
    for k, theta in enumerate(ANGLES):
        _, truth = _cylinder_truth(0.1, theta, 0.04)
        assert axes[k] == pytest.approx(truth, abs=1e-12), theta
        assert geometry.dof_direction(f'{101 + k}X+') == pytest.approx(truth[0], abs=1e-12)
        assert geometry.dof_direction(f'{101 + k}Y-') == pytest.approx(-truth[1], abs=1e-12)
    assert not np.allclose(axes[0], axes[2]), 'nodes around the ring point their own ways'


def test_a_node_on_the_axis_takes_the_systems_own_directions():
    """theta means nothing at R = 0: the node reads at theta 0 and is measured along the
    system's own X, Y and Z, not along directions made of rounding."""
    geometry = _ring()
    row = int(np.flatnonzero(geometry.node_id == 200)[0])
    assert geometry.node_xyz[row] == pytest.approx(ORIGIN + 0.02 * AXES[2], abs=1e-12)
    assert geometry.node_local_xyz([row])[0] == pytest.approx([0.0, 0.0, 0.02], abs=1e-12)
    assert geometry.displacement_axes([row])[0] == pytest.approx(AXES, abs=1e-12)


def test_a_spherical_system_places_and_measures_by_r_theta_phi():
    """Spherical: r, theta from +Z and phi about Z, degrees, measured radially, along
    theta and along phi, a right-handed set."""
    geometry = _ring(kind=2)
    for k, phi in enumerate(ANGLES):
        t, p = np.radians(70.0), np.radians(phi)
        radial = (np.sin(t) * np.cos(p) * AXES[0] + np.sin(t) * np.sin(p) * AXES[1]
                  + np.cos(t) * AXES[2])
        assert geometry.node_xyz[1 + k] == pytest.approx(ORIGIN + 0.1 * radial, abs=1e-12)
        across = np.cross(AXES[2], radial)
        across /= np.linalg.norm(across)
        truth = np.array([radial, np.cross(across, radial), across])
        axes = geometry.displacement_axes([1 + k])[0]
        assert axes == pytest.approx(truth, abs=1e-12), phi
        assert np.linalg.det(axes) == pytest.approx(1.0)
        assert geometry.node_local_xyz([1 + k])[0] == pytest.approx(
            [0.1, 70.0, phi], abs=1e-9)


def test_the_animation_and_the_arrows_move_each_node_its_own_way():
    """A shape of 1 along every node's X is the ring swelling: each node moves out along
    its own radius, and its arrow points there."""
    from hertzforge.deform import node_displacements
    from hertzforge.drawing.viz.geometry import dof_arrow_vectors

    geometry = _ring()
    dofs = [f'{101 + k}X+' for k in range(8)]
    moved = node_displacements(geometry, dofs, np.ones(8))
    arrows = dof_arrow_vectors(geometry, dofs)
    for k, theta in enumerate(ANGLES):
        _, truth = _cylinder_truth(0.1, theta, 0.04)
        assert moved[1 + k] == pytest.approx(truth[0], abs=1e-12), theta
        assert arrows[k][1] == pytest.approx(truth[0], abs=1e-12)


def test_an_exodus_file_carries_each_nodes_own_directions(tmp_path):
    """Exodus values are global: a radial value goes out along the node's radius."""
    from hertzforge.io.exodus import _rotate_records

    geometry = _ring()
    entries = [(101 + k, 'disp', d, 3 * k + j) for k in range(8)
               for j, d in enumerate(('X+', 'Y+', 'Z+'))]
    values = np.zeros((1, 24))
    values[0, 0::3] = 1.0
    turned = _rotate_records(values, geometry, entries)
    for k, theta in enumerate(ANGLES):
        _, truth = _cylinder_truth(0.1, theta, 0.04)
        assert turned[0, 3 * k:3 * k + 3] == pytest.approx(truth[0], abs=1e-12)


def test_a_universal_file_keeps_the_cylinder_and_its_r_theta_z(tmp_path):
    from hertzforge.io import unv

    geometry = _ring()
    path = tmp_path / 'ring.unv'
    unv.save(geometry, path)
    text = path.read_text()
    assert '         2         1' in text, 'system 2 written as cylindrical, type 1'
    back = unv.load(path, length_unit='m')
    if isinstance(back, dict):
        back = next(obj for obj in back.values() if isinstance(obj, Geometry))
    order = [int(np.flatnonzero(back.node_id == n)[0]) for n in geometry.node_id]
    assert back.node_xyz[order] == pytest.approx(geometry.node_xyz, abs=1e-9)
    assert back.displacement_axes(order) == pytest.approx(geometry.displacement_axes(),
                                                         abs=1e-9)


# ---- the service: Add Node and the node tables -----------------------------------


@pytest.fixture
def project():
    made = hertzforge.Project()
    geometry = Geometry([1, 2], [[0.0, 0.0, 0.0], [0.5, 0.0, 0.0]], length_unit='m')
    geometry.add_coordinate_system(origin=ORIGIN, rotation=AXES, cs_id=2, cs_type=1)
    made.add('Geometry', geometry)
    return made


def _run(project, op_id, values, system):
    """An operation run as the server runs it: typed lengths taken from the display
    system to meters, the operation run in that system."""
    from hertzforge.service import display_units
    from hertzforge.service.ops_geometry import OPERATIONS

    op = next(o for o in OPERATIONS if o.id == op_id)
    values = op.resolve({'geometry': 'Geometry', **values},
                        objects={'Geometry': 'geometry'}, verbs={})
    values = display_units.typed_lengths(op.params, values, system, project['Geometry'])
    views = display_units.running_in(system, op.run, project, values)
    return display_units.convert(views, system)


@pytest.mark.parametrize('system', ['m-kg-N-s', 'in-slinch-lbf-s'])
def test_add_node_takes_r_theta_z_in_its_placement_system(project, system):
    """R and Z typed in the display unit, theta in degrees whatever the unit."""
    inch = 0.0254 if system.startswith('in') else 1.0
    for k, theta in enumerate(ANGLES):
        _run(project, 'project.add_node',
             {'x': 0.1 / inch, 'y': theta, 'z': 0.04 / inch, 'id': 101 + k,
              'placement_cs': 2, 'displacement_cs': 2}, system)
    geometry = project['Geometry']
    for k, theta in enumerate(ANGLES):
        point, truth = _cylinder_truth(0.1, theta, 0.04)
        row = int(np.flatnonzero(geometry.node_id == 101 + k)[0])
        assert geometry.node_xyz[row] == pytest.approx(point, abs=1e-12), theta
        assert geometry.displacement_axes([row])[0] == pytest.approx(truth, abs=1e-12)
    assert 'local=True' in project.journal[-1]


def test_the_node_tables_are_one_for_each_kind_of_placement(project):
    """Cartesian nodes in X, Y, Z; cylindrical ones in R, theta and Z, theta in degrees
    while R and Z are put in inches."""
    geometry = project['Geometry']
    geometry.add_node([0.1, 90.0, 0.04], node_id=101, def_cs=2, disp_cs=2, local=True)
    views = _run(project, 'project.view_entities', {'kind': 'nodes'}, 'in-slinch-lbf-s')
    tables = [view for view in views if view['view'] == 'table']
    assert [table['columns'][1:4] for table in tables] == [
        ['X [in]', 'Y [in]', 'Z [in]'], ['R [in]', 'θ [°]', 'Z [in]']]
    cartesian, cylindrical = tables
    assert (cartesian['pane'], cylindrical['pane']) == ('nodes.cartesian', 'nodes.cylindrical'), \
        'each folds apart from the other'
    assert [row[0] for row in cartesian['rows']] == ['1', '2']
    assert [row[0] for row in cylindrical['rows']] == ['101']
    assert [float(c) for c in cylindrical['rows'][0][1:4]] == pytest.approx(
        [0.1 / 0.0254, 90.0, 0.04 / 0.0254], rel=1e-5)
    assert 'y' not in cylindrical['edit']['to_si'], 'theta is not taken back as a length'
    assert cylindrical['edit']['params']['placement'] == 'cylindrical'

    # row 1 of the cylindrical table is node 101, not the geometry's first node
    _run(project, 'project.set_entity_cell',
         {'kind': 'nodes', 'placement': 'cylindrical', 'row': 1, 'column': 'y',
          'value': '180'}, 'in-slinch-lbf-s')
    row = int(np.flatnonzero(geometry.node_id == 101)[0])
    assert geometry.node_local_xyz([row])[0] == pytest.approx([0.1, 180.0, 0.04])
    assert geometry.node_xyz[0] == pytest.approx([0.0, 0.0, 0.0])


def test_a_geometry_of_cartesian_nodes_keeps_its_one_table(project):
    views = _run(project, 'project.view_entities', {'kind': 'nodes'}, 'm-kg-N-s')
    tables = [view for view in views if view['view'] == 'table']
    assert len(tables) == 1 and tables[0]['columns'][1] == 'X [m]'
    assert 'placement' not in tables[0]['edit']['params']


def test_a_model_reads_each_nodes_shapes_in_its_own_directions():
    """A finite element model built on the geometry takes each node's DOFs along the
    node's own radial, tangential and axial directions."""
    from hertzforge.core.fem import _displacement_frames

    geometry = _ring()
    frames = _displacement_frames(geometry)
    assert 1 not in frames, 'node 1 is measured in global X, Y and Z'
    for k, theta in enumerate(ANGLES):
        _, truth = _cylinder_truth(0.1, theta, 0.04)
        assert frames[101 + k] == pytest.approx(truth, abs=1e-12), theta


def test_a_click_places_a_node_where_it_lands():
    """A click lands at a global point; Add Node reads its coordinates in the placement
    system, so the click places the node in the global system, even when the first
    system is a cylinder."""
    from hertzforge.service.ops_geometry import _pick

    project = hertzforge.Project()
    geometry = Geometry([1], [[0.0, 0.0, 0.0]], node_def_cs=[3], node_disp_cs=[3],
                        cs_id=[3, 1], cs_type=[1, 0], length_unit='m',
                        cs_matrix=[np.vstack([AXES, ORIGIN]),
                                   np.vstack([np.eye(3), np.zeros(3)])])
    project.add('Geometry', geometry)
    clicked = _pick('Geometry', geometry, 'nodes', None)
    assert clicked['params']['placement_cs'] == 1
    _run(project, 'project.add_node', {**clicked['params'], 'x': 0.2, 'y': -0.1, 'z': 0.3,
                                       'id': 50}, 'm-kg-N-s')
    row = int(np.flatnonzero(geometry.node_id == 50)[0])
    assert geometry.node_xyz[row] == pytest.approx([0.2, -0.1, 0.3])


def _node_row(geometry):
    """Add Node's row in the action table, with a geometry's Nodes picked in the tree, checked
    against the protocol's schema."""
    import json
    from pathlib import Path

    from jsonschema import Draft202012Validator

    from hertzforge.service.actions import actions

    made = hertzforge.Project()
    made.add('Geometry', geometry)
    table = actions(made, ['Geometry'], {},
                    {'name': 'Geometry', 'kind': 'part:nodes', 'id': 'nodes'})['table']
    column = next(c for c in table['columns'] if c.get('current'))
    row = next(r for r in column['rows'] if r['id'] == 'project.add_node')
    schema = json.loads((Path(__file__).parents[1] / 'schema' / 'protocol.schema.json')
                        .read_text(encoding='utf-8'))
    Draft202012Validator({'$defs': schema['$defs'], '$ref': '#/$defs/actionRow'}).validate(row)
    return row


DEGREES = {'unit': '°', 'step': 1.0}
CYLINDRICAL = {'x': {'label': 'R'}, 'y': {'label': 'θ', **DEGREES}, 'z': {'label': 'Z'}}
SPHERICAL = {'x': {'label': 'R'}, 'y': {'label': 'θ from Z', **DEGREES},
             'z': {'label': 'φ', **DEGREES}}


def test_the_add_node_form_names_its_fields_by_the_placement_system():
    """R, an angle in degrees and Z in the cylindrical system, two angles in the spherical
    one; the cartesian system keeps X, Y and Z, and so says nothing."""
    geometry = Geometry([1], [[0.0, 0.0, 0.0]], length_unit='m')
    first = int(geometry.cs_id[0])
    geometry.add_coordinate_system(cs_id=5, cs_type=1)
    geometry.add_coordinate_system(cs_id=7, cs_type=2)
    fields = _node_row(geometry)['fields']
    assert fields == {'placement_cs': {'5': CYLINDRICAL, '7': SPHERICAL}}
    assert str(first) not in fields['placement_cs']


def test_the_form_names_the_system_a_zero_stands_for():
    """Placement CS 0 is the first system where none is numbered 0, so a geometry whose
    first is cylindrical asks for R, theta and Z before anything is typed."""
    geometry = Geometry([1], [[0.0, 0.0, 0.0]], length_unit='m', cs_id=[4], cs_type=[1],
                        cs_matrix=[np.vstack([np.eye(3), np.zeros(3)])],
                        node_def_cs=[4], node_disp_cs=[4])
    assert _node_row(geometry)['fields'] == {
        'placement_cs': {'0': CYLINDRICAL, '4': CYLINDRICAL}}


def test_cartesian_systems_leave_the_form_as_it_is():
    geometry = Geometry([1], [[0.0, 0.0, 0.0]], length_unit='m')
    geometry.add_coordinate_system(origin=ORIGIN, rotation=AXES, cs_id=2)
    assert 'fields' not in _node_row(geometry)


def test_the_form_and_the_node_tables_use_the_same_names(project):
    """A coordinate is called the same thing where it is typed and where it is read."""
    from hertzforge.service.ops_geometry import entity_columns

    geometry = project['Geometry']
    geometry.add_coordinate_system(cs_id=7, cs_type=2)
    fields = _node_row(geometry)['fields']['placement_cs']
    for cs, placement in (('2', 'cylindrical'), ('7', 'spherical')):
        heads = entity_columns(geometry, 'nodes', placement)[1:4]
        assert heads == [f"{fields[cs][p]['label']} [{fields[cs][p].get('unit', 'm')}]"
                         for p in 'xyz']


def test_only_the_table_the_node_went_into_says_it_was_added(project):
    """Beside a cartesian table, the cylindrical one names the node; the other does not."""
    views = _run(project, 'project.add_node',
                 {'x': 0.1, 'y': 45.0, 'z': 0.0, 'id': 9, 'placement_cs': 2}, 'm-kg-N-s')
    titles = [v['title'] for v in views if v['view'] == 'table']
    assert titles == ['Nodes of Geometry (cartesian placement)',
                      'Nodes of Geometry: added node 9 (cylindrical placement)']
