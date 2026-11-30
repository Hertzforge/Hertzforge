"""Sensors placed on six motions that do not stand clear
(`core.motion_geometry.fit_weak`): what Infer Geometry gives where it
once refused, on the layouts `test_motion_geometry` makes."""

import dataclasses

import numpy as np
import pytest
from scipy.spatial.transform import Rotation
from test_motion_geometry import FRAMES, Layout, _relabeled

from hertzforge import Project
from hertzforge.core import motion_geometry as mg


@pytest.fixture(scope='module')
def layout():
    return Layout()


@pytest.fixture(scope='module')
def history(layout):
    return layout.history()

@pytest.fixture(scope='module')
def rocked(layout):
    """Three table tests whose rocking, 0.3 % of the translation 0.3 m out, is a motion of
    its own: near the noise, so six motions do not stand clear."""
    return [layout.table_test(axis, rocking=0.003, own=1.0) for axis in range(3)]


def test_rocking_of_its_own_places_the_sensors_where_six_do_not_stand_clear(layout, rocked):
    """Refused before for want of a gap. The three weaker motions are the table turning, the
    layout gives them back as rigid motion, and the positions rest on them."""
    found = mg.recover(rocked, averagings=[FRAMES] * 3, turned=False)
    assert found.unclear.startswith('six rigid motions do not stand clear in ')
    assert 'the sixth strongest motion is 3.3 times the seventh' in found.unclear
    assert found.motion.band == pytest.approx((1.5, 17.5)), 'the lowest bands it moves in'
    assert found.relied and found.weak_rigid > 0.999 and not found.turned_only
    assert found.notes[-1].startswith('the sensors are placed on the six strongest motions '
                                      'all the same. The three weaker ones are ')
    assert found.notes[-1].endswith('% rigid motion of this layout, and the positions rest on '
                                    'them')
    angle, median, worst = layout.apart(found)
    assert angle < 0.5 and median < 0.012 and worst < 0.02, 'on a layout 0.6 m across'
    # a size and an image are given as to any layout that was placed
    sized = mg.place(found, span=1.2, length_unit='m')
    assert sized.length_unit == 'm' and sized.unclear == found.unclear and sized.relied


def test_rocking_in_step_with_the_drive_leaves_the_positions_a_guess(layout):
    """Three tests of one drive each, turning in step with it: to first order the positions
    are not in the data. The three weaker motions are bending, no layout gives them back,
    and the positions are said to be a guess. The directions are the ones the three
    strongest motions give, good to about the rocking's share."""
    tests = layout.table_tests(rocking=0.03)
    found = mg.recover(tests, averagings=[FRAMES] * 3, turned=False)
    assert found.unclear and not found.relied and found.weak_rigid < 0.9
    assert all(one.placed for one in found.sensors) and not found.turned_only
    assert found.notes[-1].startswith('the positions are a guess and not to be relied on: the '
                                      'three weaker motions are ')
    assert found.notes[-1].endswith('The directions are those the three strongest motions give '
                                    'as translations')
    angle, median, _worst = layout.apart(found)
    assert angle < 4.0, 'the directions hold, to about twice the rocking'"'"'s share'
    assert median > 0.1, 'and the positions do not'
    # read as turned, for a geometry that holds the nodes, they are the same directions
    turned = mg.recover(tests, averagings=[FRAMES] * 3)
    assert turned.turned_only and not turned.unclear
    assert layout.apart(replace_positions(turned, found))[0] < 4.0


def replace_positions(turned, placed):
    """`turned` with the positions of `placed`, so its directions can be read by `apart`."""
    where = {one.node: one.position for one in placed.sensors}
    return dataclasses.replace(turned, sensors=tuple(
        dataclasses.replace(one, position=where[one.node]) for one in turned.sensors))


def test_too_few_channels_to_tell_leaves_the_positions_a_guess():
    """Nine channels hold nine numbers in their weaker motions for seven positions: a
    layout fits them whatever they are, 99.9 % here, so that share is not relied on."""
    small = Layout(kinds=('XYZ', 'XYZ', 'XY', 'Z'))
    tests = [small.table_test(axis, rocking=0.01, own=1.0) for axis in range(3)]
    found = mg.recover(tests, averagings=[FRAMES] * 3, turned=False)
    assert found.unclear and found.weak_rigid > mg.WEAK_RIGID and not found.relied
    assert 'there are too few channels to tell' in found.notes[-1]


def test_the_six_motions_are_read_strongest_first_in_the_lowest_bands(layout):
    """Where six do not stand clear they are read in the lowest bands the data moves in,
    where the bending is least, and put in the order of their strength: the directions
    rest on the first three."""
    tests = layout.table_tests(rocking=0.03)
    motion = mg.rigid_motion(tests, averagings=[FRAMES] * 3, turned=False)
    assert motion.count == 6 and motion.without_six and motion.six is motion.basis
    assert motion.band == pytest.approx((1.5, 17.5))
    assert np.all(np.diff(motion.weights) <= 0) and motion.weights[2] > 20 * motion.weights[3]
    assert np.allclose(motion.six.T @ motion.six, np.eye(6), atol=1e-9)
    # read as turned, the same tests are three motions over the band they stay the same in
    turned = mg.rigid_motion(tests, averagings=[FRAMES] * 3)
    assert turned.count == 3 and turned.six is None and turned.band[1] > 40.0
    # a band that is given is read the same two ways
    given = mg.rigid_motion(tests, (10.0, 40.0), averagings=[FRAMES] * 3, turned=False)
    assert given.count == 6 and given.band == (9.5, 39.5)
    assert given.without_six.startswith('six rigid motions do not stand clear in 9.5 to 39.5 Hz')
    assert mg.rigid_motion(tests, (10.0, 40.0), averagings=[FRAMES] * 3).count == 3


def test_six_clear_motions_are_read_as_before_and_say_nothing_of_it(layout, history):
    found = mg.recover([history], averagings=[FRAMES])
    assert found.unclear == '' and found.relied and found.weak_rigid is None
    with pytest.raises(ValueError, match='six motions stand clear, which `fit_poses` reads'):
        mg.fit_weak(found.motion)


def test_the_project_places_table_tests_without_a_geometry_and_turns_them_with_one(layout):
    project = Project()
    names = []
    for axis, test in zip('XYZ', layout.table_tests(rocking=0.03), strict=True):
        names.append(project.add(f'Table {axis}', test))
    found = project.motion_sensors(*names)
    assert found.unclear and not found.relied and not found.turned_only
    made = project.geometry_from_motion(*names)
    assert project[made].num_nodes == len(layout.nodes), 'a geometry is made all the same'
    sized = project.motion_sensors(*names, span=0.5)
    assert sized.length_unit == 'm' and not sized.relied
    project.add('Layout', layout.geometry())
    turned = project.motion_sensors(*names, known='Layout')
    assert turned.turned_only and turned.agree == (24, 24) and not turned.unclear


def test_the_misfit_is_what_the_layout_leaves_of_the_weighted_motions(layout, rocked):
    """Worked out here from the sensors as they were placed: the share of the six motions,
    each times its amplitude, that the lines of the layout do not span."""
    found = mg.recover(rocked, averagings=[FRAMES] * 3, turned=False)
    motion = found.motion
    lines = []
    for channel in motion.channels:
        along = found.reads_along(channel)
        lines.append(np.concatenate([along, np.cross(found.sensor(channel.node).position, along)]))
    q, _r = np.linalg.qr(np.array(lines))
    weighted = motion.six * (motion.weights / motion.weights[0])
    left = weighted - q @ (q.T @ weighted)
    assert found.misfit == pytest.approx(np.linalg.norm(left) / np.linalg.norm(weighted), rel=1e-6)
    assert found.weak_rigid == pytest.approx(
        1.0 - np.sum(left[:, 3:] ** 2) / np.sum(weighted[:, 3:] ** 2), rel=1e-6)
    assert 1e-5 < found.misfit < 0.002


def test_positions_are_found_with_the_directions_held(layout):
    """`_refine_places` on exact rigid motion with every sensor turned as it is: the
    positions it finds leave nothing, from any start."""
    groups = mg._sensors_of(mg.motion_channels(layout.history())[0])
    basis = np.linalg.svd(layout.lines(), full_matrices=False)[0]
    turns = np.array([Rotation.from_matrix(layout.frame[node].T).as_rotvec() for node in groups])
    start = np.random.default_rng(2).standard_normal((len(groups), 3))
    poses = mg._refine_places(basis, groups, turns, start, 200)
    assert np.array_equal(poses.reshape(-1, 6)[:, :3], turns)
    assert np.linalg.norm(mg._left_over(basis, groups, poses)) < 1e-6


def test_a_left_handed_sensor_and_a_channel_not_square_to_its_node_are_said(layout):
    """What the three strongest motions say of the labels is kept where the sensors are
    placed on six: a set of three axes that is left-handed as labeled, and a channel that
    is not square to the others of its node, which is left out of its sensor."""
    tests = layout.table_tests(rocking=0.03)
    swapped = {'20X+': '20Y+', '20Y+': '20X+'}
    found = mg.recover([_relabeled(one, swapped) for one in tests], averagings=[FRAMES] * 3,
                       turned=False)
    odd = found.sensor(20)
    assert found.unclear and odd.note == 'left-handed as labeled' and odd.reversed == (2,)
    assert [one.node for one in found.sensors if one.note] == [20]
    assert any(note.startswith('sensor 20: its X, Y and Z are a left-handed set as labeled')
               for note in found.notes)
    crossed = {'40Z+': '90Z+', '90Z+': '40Z+'}
    found = mg.recover([_relabeled(one, crossed) for one in tests], averagings=[FRAMES] * 3,
                       turned=False)
    assert found.left_out == ('40Z+',) and found.sensor(40).axes == (0, 1)
    assert found.sensor(40).note == '40Z+ left out' and found.sensor(90).note == ''
    assert any('40Z+ does not read at right angles to 40X+ and 40Y+' in note
               for note in found.notes)
    assert all(one.placed for one in found.sensors)


@pytest.mark.parametrize(('kinds', 'relied'), [
    # 24 channels hold 54 numbers in their weaker motions. Five of three axes, two of two
    # and five of one are 27 positions, half of it: just enough
    (('XYZ',) * 5 + ('XY', 'YZ') + ('X', 'Y', 'Z', 'X', 'Y'), True),
    # four of each are 28: one too many
    (('XYZ',) * 4 + ('XY', 'YZ', 'XZ', 'XY') + ('X', 'Y', 'Z', 'X'), False),
])
def test_the_weaker_motions_must_hold_twice_the_positions_fitted(kinds, relied):
    """A sensor of two axes or more is three positions and one of one axis two, less the
    four the motion cannot give (the shift and the size)."""
    some = Layout(kinds=kinds)
    tests = [some.table_test(axis, rocking=0.003, own=1.0) for axis in range(3)]
    found = mg.recover(tests, averagings=[FRAMES] * 3, turned=False)
    assert found.unclear and found.weak_rigid > mg.WEAK_RIGID
    assert found.relied is relied
    assert ('there are too few channels to tell' in found.notes[-1]) is not relied


def test_channels_that_do_not_settle_the_directions_are_placed_and_say_so():
    """Eight sensors of one axis, all along Z: the three strongest motions cannot say how
    they are turned. They are placed all the same, and the note says neither the positions
    nor the directions are settled."""
    flat = Layout(kinds=('Z',) * 8)
    flat.frame = {node: np.eye(3) for node in flat.nodes}
    found = mg.recover(flat.table_tests(), averagings=[FRAMES] * 3, turned=False)
    assert found.unclear and not found.relied and len(found.sensors) == 8
    assert all(one.placed for one in found.sensors)
    assert found.notes[-1].endswith('The channels do not settle the directions either')
