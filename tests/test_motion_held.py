"""A known geometry's nodes given as it has them (`core.motion_geometry.hold`):
each sensor it holds at its node and measured in its coordinate system,
whatever the data says of it, with what the data says kept beside it, on
the layouts `test_motion_geometry` makes."""

import numpy as np
import pytest
from scipy.spatial.transform import Rotation
from test_motion_geometry import FRAMES, Layout

from hertzforge import Project
from hertzforge.core import motion_geometry as mg

FOUR = (10, 20, 30, 40)


@pytest.fixture(scope='module')
def layout():
    return Layout()


@pytest.fixture(scope='module')
def tests(layout):
    """One random test whose six motions stand clear, which places every sensor alone, and
    three table tests whose rocking is too small for six to stand clear."""
    return {'placed': [layout.history()],
            'table': [layout.table_test(axis, rocking=0.003, own=1.0) for axis in range(3)]}


def _turned(frame, degrees):
    """`frame`'s axes (rows) turned `degrees` about the global Z."""
    return frame @ Rotation.from_euler('z', degrees, degrees=True).as_matrix().T


def _found(layout, tests, kind, geometry):
    project = Project()
    names = [project.add(f'Test {k}', one) for k, one in enumerate(tests[kind])]
    project.add('Known', geometry)
    return project.motion_sensors(*names, known='Known')


def _axes(geometry, node):
    return np.array([geometry.dof_direction(f'{node}{axis}+') for axis in 'XYZ'])


def _oriented(layout, tests, nodes):
    """A project of the table tests, `nodes` as the geometry Known, and the name of the
    orientations made on it, in which every other sensor has no position."""
    project = Project()
    names = [project.add(f'Table {k}', one) for k, one in enumerate(tests['table'])]
    known = project.add('Known', layout.geometry(nodes)) if nodes else None
    return project, names, project.orientations_from_motion(*names, known=known)


def _same_places(found, expected):
    assert found.held == expected.held
    for one in expected.sensors:
        np.testing.assert_allclose(found.sensor(one.node).position, one.position, atol=1e-3)


@pytest.mark.parametrize('missing', [(110,), (50, 60, 70, 80, 90, 100, 110)])
def test_sensors_infer_orientations_did_not_place_are_placed_from_the_data(layout, tests, missing):
    """One such sensor alone, or seven, has blank coordinates in the geometry made. As the known
    geometry it gives what the nodes that were known give, and a note names the others."""
    nodes = [node for node in layout.nodes if node not in missing]
    project, names, made = _oriented(layout, tests, nodes)
    assert project[made].without_position() == list(missing)
    known = project.motion_sensors(*names, known='Known')
    found = project.motion_sensors(*names, known=made)
    assert known.held == tuple(nodes)
    _same_places(found, known)
    (note,) = set(found.notes) - set(known.notes)
    assert note.startswith('1 sensor (110) has blank coordinates in' if len(missing) == 1
                           else '7 sensors (50, 60, 70, 80, 90, 100, ...) have blank')
    assert note.endswith('placed from the data')


def _on_the_origin(layout, nodes, node):
    geometry = layout.geometry(nodes)
    geometry.node_xyz[:] = geometry.node_xyz - layout.position[node]
    return geometry


def test_a_node_really_at_the_origin_is_known_beside_one_without_a_position(layout, tests):
    project = Project()
    names = [project.add(f'Table {k}', one) for k, one in enumerate(tests['table'])]
    project.add('Known', _on_the_origin(layout, FOUR, 10))
    made = project.orientations_from_motion(*names, known='Known')
    assert 10 not in project[made].blank_xyz and not project[made].node_xyz[0].any()
    found = project.motion_sensors(*names, known=made)
    assert found.held == FOUR and not found.sensor(10).position.any()
    _same_places(found, project.motion_sensors(*names, known='Known'))
    # and in a geometry with no blank coordinates
    alone = _found(layout, tests, 'placed', _on_the_origin(layout, FOUR, 10))
    assert alone.held == FOUR and not any('blank' in one for one in alone.notes)


def test_a_node_whose_coordinate_is_cleared_is_placed_from_the_data(layout, tests):
    """A known node 20 cm off, once cleared, is where the data puts it, as if not known."""
    geometry = layout.geometry((*FOUR, 50))
    geometry.node_xyz[4] = geometry.node_xyz[4] + [0.2, 0.0, 0.0]
    wrong = _found(layout, tests, 'placed', geometry)
    assert wrong.held == (*FOUR, 50) and not wrong.relied
    geometry.set_node_coordinate(4, 1, None)
    found = _found(layout, tests, 'placed', geometry)
    assert found.relied
    _same_places(found, _found(layout, tests, 'placed', layout.geometry(FOUR)))


@pytest.mark.parametrize('kind', ['placed', 'table'])
def test_a_known_node_far_from_where_the_data_puts_it_is_named_and_not_relied_on(
        layout, tests, kind):
    right = _found(layout, tests, kind, layout.geometry())
    assert right.relied and not any('not to be relied on' in note for note in right.notes)
    geometry = layout.geometry()
    row = list(geometry.node_id).index(110)
    geometry.node_xyz[row] = 0.0           # with coordinates, so known, and not there
    found = _found(layout, tests, kind, geometry)
    assert 110 in found.held and not found.relied
    (note,) = [note for note in found.notes if 'not to be relied on' in note]
    assert 'the data puts sensor 110 ' in note and 'sensor 10 ' not in note


def test_orientations_with_no_positions_are_refused_as_the_known_geometry(layout, tests):
    project, names, made = _oriented(layout, tests, None)
    with pytest.raises(ValueError, match=r'have blank coordinates in Table 0 Orientations\. That '
                                         r'leaves fewer than two known positions'):
        project.motion_sensors(*names, known=made)


def test_a_sensor_with_no_position_has_none_in_the_orientations_made_on_it(layout, tests):
    project, names, made = _oriented(layout, tests, FOUR)
    again = project.orientations_from_motion(*names, known=made)
    assert project[again].blank_xyz == project[made].blank_xyz != {}


@pytest.mark.parametrize('kind', ['placed', 'table'])
def test_a_known_node_keeps_its_place_and_coordinate_system(layout, tests, kind):
    """The geometry has node 10 a centimeter from where the data puts it and measures node
    20 five degrees turned. Each of the four is where the geometry has it and turned as it
    has it, to the last digit, and the five degrees are read in the channels of node 20."""
    geometry = layout.geometry(FOUR, frames={20: _turned(layout.frame[20], 5.0)})
    geometry.node_xyz[0] = geometry.node_xyz[0] + [0.01, 0.0, 0.0]
    found = _found(layout, tests, kind, geometry)
    assert found.held == FOUR and found.framed and found.length_unit == 'm'
    for row, node in enumerate(FOUR):
        one = found.sensor(node)
        assert np.array_equal(one.position, geometry.node_xyz[row]), node
        assert np.array_equal(one.frame, _axes(geometry, node)), node
        assert one.reversed == ()
    turned = [found.off[f'20{axis}+'] for axis in 'XYZ']
    assert 3.0 < max(turned) < 5.5, 'as far as the turn takes an axis of node 20'
    # the centimeter at node 10 turns the frame that the one move of them all sets by about a
    # degree, which every other channel reads
    assert max(angle for dof, angle in found.off.items() if not dof.startswith('20')) < 2.0
    assert found.agree == (12, 12), 'five degrees is within the 15 a channel agrees by'
    # how far the data puts each from its node is said. The one move of them all spreads the
    # centimeter node 10 is wrong by over the four
    assert set(found.from_node) == set(FOUR)
    assert 0.003 < max(found.from_node.values()) < 0.01
    # the sensors the geometry does not hold are placed by the data, near where they are
    off = {node: np.linalg.norm(found.sensor(node).position - layout.position[node])
           for node in layout.nodes if node not in FOUR and not found.sensor(node).slides}
    assert max(off.values()) < 0.03
    # and are said to be off by about as much. The centimeter the geometry has wrong is not in it
    assert {one.node for one in found.sensors if one.error is None} == set(FOUR)
    # a one-axis sensor's is where it is put on its line, however far along it the fit ended
    assert max(one.error for one in found.sensors if one.error is not None) < 0.03
    if kind == 'table':
        assert found.relied and 0.25 < np.median(list(off.values())) / found.position_error < 4.0


def test_the_others_are_where_the_fit_put_them_whatever_the_geometry_holds(layout, tests):
    """The known nodes set the frame and the size, and nothing is fitted to them: the sensors
    the geometry does not hold are where one move of the whole layout puts them, to the
    last digit, and the misfit is the fit's own."""
    moved = mg.place(mg.recover(tests['placed'], averagings=[FRAMES]),
                     known=layout.known(FOUR), length_unit='m')
    found = mg.hold(moved, {node: layout.frame[node] for node in FOUR}, layout.known(FOUR))
    assert found.misfit == moved.misfit and found.starts == moved.starts
    for one, was in zip(found.sensors, moved.sensors, strict=True):
        if one.node in FOUR:
            assert found.from_node[one.node] == pytest.approx(
                np.linalg.norm(was.position - layout.position[one.node]))
            assert found.from_node[one.node] < 0.0015, 'on a layout 0.6 m across'
        else:
            np.testing.assert_array_equal(one.position, was.position)
            np.testing.assert_array_equal(one.frame, was.frame)
    assert moved.held == () and moved.off == {} and moved.from_node == {}


def test_a_channel_the_geometry_has_wrong_is_said_and_moves_no_other_sensor(layout, tests):
    """The geometry measures node 20 with its axes taken round a quarter turn, its X where
    the sensor's Y is, so the X channel reads along the geometry's Y. The sensor is given the geometry's axes, the channel is
    named, and every other sensor is where it is with the geometry right."""
    right = _found(layout, tests, 'placed', layout.geometry(FOUR))
    quarter = Rotation.from_euler('z', 90, degrees=True).as_matrix()
    geometry = layout.geometry(FOUR, frames={20: quarter @ layout.frame[20]})
    wrong = _found(layout, tests, 'placed', geometry)
    assert np.array_equal(wrong.sensor(20).frame, _axes(geometry, 20))
    assert wrong.off['20X+'] > 85.0 and wrong.agree == (10, 12)
    assert '20X+ reads along 20Y+ of the geometry' in wrong.notes
    assert 'X reads along Y+' in wrong.sensor(20).note
    for one in right.sensors:
        if one.node != 20:
            np.testing.assert_allclose(wrong.sensor(one.node).position, one.position,
                                       atol=1e-9, err_msg=str(one.node))
            np.testing.assert_allclose(wrong.sensor(one.node).frame, one.frame, atol=1e-9)
    # an axis the geometry has reversed: the sensor takes the geometry's left-handed set, and
    # its Z channel still reads the way the data has it, against the geometry's Z
    flipped = layout.frame[30] * np.array([[1.0], [1.0], [-1.0]])
    geometry = layout.geometry(FOUR, frames={30: flipped})
    reversed_z = _found(layout, tests, 'placed', geometry)
    one = reversed_z.sensor(30)
    assert np.array_equal(one.frame, _axes(geometry, 30)) and one.reversed == (2,)
    np.testing.assert_allclose(one.frame, flipped, atol=1e-12)
    assert one.reads_along(2) @ right.sensor(30).reads_along(2) > 0.9999
    assert '30Z+ reads opposite to its direction in the geometry: its polarity is reversed' in (
        reversed_z.notes)


def test_a_node_in_a_cylindrical_system_is_held_with_the_cylinders_directions(layout, tests):
    """Node 20 measured in a cylinder whose axis is 0.1 m from it, at theta 90: radially,
    tangentially and axially there, which is the sensor's true frame. The cylinder's own
    X, Y and Z are not, so a sensor held to those would read 90 degrees off."""
    geometry = layout.geometry(FOUR)
    frame = np.asarray(layout.frame[20])
    geometry.cs_type = np.array([0, 0, 1, 0, 0])
    geometry.cs_matrix[2] = np.vstack([-frame[1], frame[0], frame[2],
                                       layout.position[20] - 0.1 * frame[0]])
    found = _found(layout, tests, 'placed', geometry)
    assert found.held == FOUR and {'20X+', '20Y+', '20Z+'} <= set(found.off), 'compared'
    assert np.array_equal(found.sensor(20).position, geometry.node_xyz[1])
    angles = np.degrees(np.arccos(np.clip(np.sum(found.sensor(20).frame * frame, axis=1),
                                          -1.0, 1.0)))
    assert angles.max() < 0.25, 'held to the cylinder\'s directions at the node'


def test_sensors_not_in_the_geometrys_frame_are_not_held(layout, tests):
    recovered = mg.recover(tests['placed'], averagings=[FRAMES])
    with pytest.raises(ValueError, match="not in the known geometry's frame"):
        mg.hold(recovered, {10: layout.frame[10]}, layout.known(FOUR))
    # two known nodes give the size alone, so nothing is held
    project = Project()
    project.add('Test', tests['placed'][0])
    project.add('Two', layout.geometry((10, 20)))
    found = project.motion_sensors('Test', known='Two')
    assert found.held == () and not found.framed


def _worst_angle(layout, placed):
    return max(np.degrees(np.arccos(min(1.0, abs(placed.sensor(node).frame['XYZ'.index(axis)]
                                                 @ layout.frame[node]['XYZ'.index(axis)]))))
               for node in layout.nodes for axis in layout.kinds[node])


def test_the_known_directions_turn_a_layout_whose_positions_are_uncertain():
    """Rocking of 0.1 % leaves the positions tens of millimeters off, and
    the turn that brings them nearest their nodes is then several degrees
    wrong. The directions, which are good, set it, and a node the geometry
    has turned the wrong way does not."""
    layout = Layout(seed=11)
    found = mg.recover([layout.table_test(axis, rocking=0.001, own=1.0) for axis in range(3)],
                       averagings=[FRAMES] * 3)
    assert found.unclear and found.relied
    known, axes = layout.known(FOUR), {node: layout.frame[node] for node in FOUR}
    assert _worst_angle(layout, mg.place(found, known=known)) > 5.0
    assert _worst_angle(layout, mg.place(found, known=known, frames=axes)) < 1.5
    wrong = {**axes, 20: _turned(axes[20], 40.0)}
    assert _worst_angle(layout, mg.place(found, known=known, frames=wrong)) < 1.5
    # directions that agree under no one turn set nothing
    none = {node: Rotation.random(random_state=node).as_matrix() for node in FOUR}
    assert np.allclose(mg.place(found, known=known, frames=none).sensor(50).frame,
                       mg.place(found, known=known).sensor(50).frame)


def test_the_known_directions_do_not_turn_a_layout_six_clear_motions_placed(layout, tests):
    found = mg.recover(tests['placed'], averagings=[FRAMES])
    known = layout.known(FOUR)
    tilted = {node: _turned(layout.frame[node], 5.0) for node in FOUR}
    with_axes, without = (mg.place(found, known=known, frames=frames)
                          for frames in (tilted, None))
    assert not found.unclear
    assert all(np.array_equal(a.position, b.position) and np.array_equal(a.frame, b.frame)
               for a, b in zip(with_axes.sensors, without.sensors, strict=True))
