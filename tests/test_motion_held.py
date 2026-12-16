"""A known geometry's nodes kept as it has them (`core.motion_geometry.hold`):
each sensor it holds at its node and measured in its coordinate system,
whatever the data says of it, both where the data places every sensor
and in tests on a table, on the layouts `test_motion_geometry` makes."""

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
    # the sensors the geometry does not hold are placed by the data, near where they are
    for node in layout.nodes:
        if node not in FOUR and not found.sensor(node).slides:
            assert np.linalg.norm(found.sensor(node).position - layout.position[node]) < 0.03


def test_where_the_data_places_every_sensor_the_others_are_placed_against_the_held(layout, tests):
    """With the known nodes where they are, the others are found as well as the one move of
    them all found them, and the misfit is no worse: holding the four costs nothing."""
    geometry = layout.geometry(FOUR)
    found = _found(layout, tests, 'placed', geometry)
    moved = mg.place(mg.recover(tests['placed'], averagings=[FRAMES]),
                     known=layout.known(FOUR), length_unit='m')
    point, line, _angle = layout.errors(found)
    was_point, was_line, _was = layout.errors(moved)
    assert point < 0.0015 and line < 0.0015, 'on a layout 0.6 m across'
    assert point < 1.1 * was_point and line < 1.1 * was_line
    assert found.misfit < 1.1 * moved.misfit
    assert moved.held == () and moved.off == {}


def test_a_channel_the_geometry_has_wrong_is_said_and_moves_no_other_sensor(layout, tests):
    """The geometry measures node 20 with its axes taken round a quarter turn, its X where
    the sensor's Y is, so the X channel reads along the geometry's Y. The sensor is given the geometry's axes, the channel is
    named, and every other sensor is where it is with the geometry right: the held sensors
    are fitted with the directions the data gives them."""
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
