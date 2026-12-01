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


# ---- the sensors a known geometry does not hold ----------------------------------------------


FOUR = (10, 20, 30, 40)


def _set_at(layout, tests, nodes, positions=None):
    """The sensors as three translations turn them, set at `nodes` of the layout as a
    geometry that holds those would set them, and the six strongest motions."""
    turned = mg.turn(mg.recover(tests, averagings=[FRAMES] * 3),
                     frames={node: layout.frame[node] for node in nodes},
                     positions=positions or layout.known(nodes), length_unit='m')
    return turned, mg.rigid_motion(tests, averagings=[FRAMES] * 3, turned=False)


def _spread(layout, nodes):
    points = np.array([layout.position[node] for node in nodes])
    middle = points.mean(axis=0)
    return middle, float(np.sqrt(np.mean(np.sum((points - middle) ** 2, axis=1))))


def test_the_sensors_a_geometry_does_not_hold_are_placed_with_its_nodes_held(layout, rocked):
    """Three translations turn every sensor and place none. The rocking under them places
    the seven the geometry does not hold, in its frame at its size, with its four nodes
    where it has them."""
    turned, six = _set_at(layout, rocked, FOUR)
    assert turned.turned_only and sum(one.placed for one in turned.sensors) == 4
    found = mg.place_others(turned, six)
    assert not found.turned_only and found.framed and found.length_unit == 'm'
    assert found.as_turned is turned and found.motion is six
    assert found.relied and found.weak_rigid > 0.999 and found.misfit < 0.002
    assert found.starts == mg.WEAK_STARTS + 1, 'each sensor from the middle and four places more'
    assert found.unclear.startswith('six rigid motions do not stand clear in ')
    for node in FOUR:
        assert np.array_equal(found.sensor(node).position, layout.position[node])
        assert np.array_equal(found.sensor(node).frame, turned.sensor(node).frame)
    point, line, angle = layout.errors(found)
    assert point < 0.03 and line < 0.015, 'on a layout 0.6 m across, in the geometry\'s frame'
    assert angle < 0.2, 'the held sensors keep their axes, and the others are turned to them'
    assert not any(note.endswith('left without a place') for note in found.notes)
    assert found.notes[-1].startswith('every sensor the known geometry does not hold is '
                                      'placed on the six strongest motions, with the ones it '
                                      'holds kept at their nodes. The three weaker motions are ')
    assert found.notes[-1].endswith('% rigid motion of this layout, and the positions rest on '
                                    'them')
    # a sensor of one axis is on its line at the point nearest the middle of the held nodes
    middle, _size = _spread(layout, FOUR)
    for node in (90, 100, 110):
        one = found.sensor(node)
        assert abs((middle - one.position) @ one.frame[one.axes[0]]) < 1e-9


@pytest.mark.parametrize(('rocking', 'shift'), [
    (0.03, (0.0, 0.0, 0.0)),
    # a table that only translates: fitted with nothing to keep them near, these positions
    # run thousands of times the layout's size away
    (0.0, (0.0, 0.0, 0.0)),
    # and with the geometry far from its origin, where the reach is still about its nodes
    (0.0, (5.0, -3.0, 2.0)),
])
def test_without_rotation_the_others_are_a_guess_near_the_held_nodes(layout, rocking, shift):
    """Rocking in step with the drive is not in the weaker motions, which are bending and
    noise: a position fitted to those is a guess. It is said, the directions are the ones
    the three translations gave, and the guess stays within reach of the held nodes."""
    held = {node: layout.position[node] + np.array(shift) for node in FOUR}
    turned, six = _set_at(layout, layout.table_tests(rocking=rocking), FOUR, held)
    found = mg.place_others(turned, six)
    assert not found.relied and found.weak_rigid < 0.9 and not found.turned_only
    assert all(one.placed for one in found.sensors) and found.framed
    middle, size = _spread(layout, FOUR)
    reach = mg.GUESS_REACH * size
    for one, was in zip(found.sensors, turned.sensors, strict=True):
        assert np.array_equal(one.frame, was.frame), 'as the three translations turned it'
        away = one.position - middle - shift
        if one.node in FOUR:
            assert np.array_equal(one.position, held[one.node])
        elif one.slides:
            # slid along its axis to the point nearest the middle, which is no further off
            assert np.linalg.norm(away) <= np.sqrt(3) * reach
        else:
            assert np.abs(away).max() <= reach + 1e-9
    worst = max(np.linalg.norm(one.position - shift - layout.position[one.node])
                for one in found.sensors if not one.slides)
    assert worst > 0.05, 'the positions are not in this data'
    assert found.notes[-1].startswith('the position of every sensor the known geometry does '
                                      'not hold is a guess and not to be relied on: the three '
                                      'weaker motions are ')
    assert found.notes[-1].endswith('The directions are those the three strongest motions give '
                                    'as translations')


@pytest.mark.parametrize(('positions', 'said'), [
    ({10: [0.1, 0.2, 0.3], 20: [0.5, 0.2, 0.3]}, '2 of the sensors, and three'),
    # in a line that does not pass through the origin
    ({10: [0.1, 0.2, 0.3], 20: [0.5, 0.2, 0.3], 30: [1.1, 0.2, 0.3]},
     '3 of the sensors, in a line, and three'),
    # at one point, which is a line too: numbers whose mean is exact, so the spread is zero
    ({10: [0.5, 0.25, 1.0], 20: [0.5, 0.25, 1.0], 30: [0.5, 0.25, 1.0]},
     '3 of the sensors, in a line, and three'),
])
def test_held_nodes_that_set_no_frame_leave_the_others_without_a_place(layout, rocked, positions,
                                                                       said):
    turned, six = _set_at(layout, rocked, tuple(positions), positions)
    found = mg.place_others(turned, six)
    assert found.turned_only and found.as_turned is None
    assert [one.node for one in found.sensors if one.placed] == list(positions)
    assert found.notes[-1] == ('every sensor the known geometry does not hold is left without a '
                               f'place: it holds {said} that are not in a line are needed to '
                               'set the frame the others are placed in')
    assert sum(note.endswith('so turned and left without a place') for note in found.notes) == 0


def test_the_held_nodes_set_the_frame_wherever_and_however_large_it_is(layout, rocked):
    """The fit is made about the middle of the held nodes, in units of their spread, so a
    geometry far from its origin places the others where one about it does, and one whose
    nodes are a thousandth as far apart sets a frame as well."""
    turned, six = _set_at(layout, rocked, FOUR)
    here = mg.place_others(turned, six)
    shift = np.array([5.0, -3.0, 2.0])
    turned, six = _set_at(layout, rocked, FOUR,
                          {node: layout.position[node] + shift for node in FOUR})
    there = mg.place_others(turned, six)
    assert there.relied
    for one, other in zip(here.sensors, there.sensors, strict=True):
        np.testing.assert_allclose(other.position - shift, one.position, atol=1e-5)
    turned, six = _set_at(layout, rocked, FOUR,
                          {node: 1e-3 * layout.position[node] for node in FOUR})
    small = mg.place_others(turned, six)
    assert small.relied and not small.turned_only
    for one, other in zip(here.sensors, small.sensors, strict=True):
        np.testing.assert_allclose(1e3 * other.position, one.position, atol=1e-6)


def test_the_others_are_placed_the_same_from_every_start():
    """Twelve sensors of one axis and one of three, against three that are held. Placed alone
    with its axes free, a sensor of one axis fits the held ones about as well from hundreds
    of sizes away, turned another way: from three starts in twelve one of them was left
    there, and the layout gave under 90 % of the weaker motions back. With the axes the
    translations gave, every start comes to one layout."""
    some = Layout(kinds=('XYZ',) * 4 + tuple('XYZ'[k % 3] for k in range(12)))
    tests = [some.table_test(axis, rocking=0.003, own=1.0) for axis in range(3)]
    turned, six = _set_at(some, tests, (10, 20, 30))
    first = mg.place_others(turned, six)
    assert first.relied and some.errors(first)[0] < 0.03
    for seed in (15, 20, 23):
        found = mg.place_others(turned, six, seed=seed)
        assert found.weak_rigid > 0.998, seed
        for one, other in zip(first.sensors, found.sensors, strict=True):
            np.testing.assert_allclose(other.position, one.position, atol=1e-4)


def test_one_sensor_not_held_is_placed_among_the_rest(layout, rocked):
    """With every sensor but one held, that one is placed where the table rocks on its own,
    and is a guess where it only translates: the held nodes do not vouch for it."""
    turned, six = _set_at(layout, rocked, tuple(layout.nodes[:-1]))
    found = mg.place_others(turned, six)
    assert found.relied and found.sensor(110).placed
    still, six = _set_at(layout, layout.table_tests(), tuple(layout.nodes[:-1]))
    guess = mg.place_others(still, six)
    assert not guess.relied and guess.sensor(110).placed


def test_six_motions_that_stand_clear_are_fitted_as_they_are(layout, rocked):
    """Where the six motions read to place the others do stand clear, they have no order or
    amplitudes to count them by: they are fitted as they are, and nothing is said to be
    unclear."""
    turned, six = _set_at(layout, rocked, FOUR)
    clear = dataclasses.replace(six, basis=six.six, six=None, weights=None, without_six='')
    found = mg.place_others(turned, clear)
    assert found.unclear == '' and all(one.placed for one in found.sensors)
    lines = []
    for channel in clear.channels:
        along = found.reads_along(channel)
        lines.append(np.concatenate([along, np.cross(found.sensor(channel.node).position, along)]))
    q, _r = np.linalg.qr(np.array(lines))
    left = clear.basis - q @ (q.T @ clear.basis)
    assert found.misfit == pytest.approx(np.linalg.norm(left) / np.linalg.norm(clear.basis),
                                         rel=1e-6)


def test_the_fit_with_some_held_finds_the_rest_and_keeps_within_reach(layout):
    """`_held_fit` on exact rigid motion: one sensor's rotation and place found with the
    others held, and with a reach its place kept inside it."""
    groups = mg._sensors_of(mg.motion_channels(layout.history())[0])
    basis = np.linalg.svd(layout.lines(), full_matrices=False)[0]
    truth = np.array([np.concatenate([Rotation.from_matrix(layout.frame[node].T).as_rotvec(),
                                      layout.position[node]]) for node in groups])
    start = truth.copy()
    start[4] += [0.1, -0.1, 0.05, 0.05, -0.04, 0.03]
    poses, left = mg._held_fit(basis, groups, start, [4], [4], 200)
    assert left < 1e-7 and np.allclose(poses, truth, atol=1e-6)
    poses, left = mg._held_fit(basis, groups, start, [4], [4], 200, reach=1.0)
    assert left < 1e-6 and np.allclose(poses, truth, atol=1e-5)
    reach = 0.5 * float(np.abs(truth[4, 3:]).max())
    poses, left = mg._held_fit(basis, groups, start, [4], [4], 200, reach=reach)
    assert np.abs(poses[4, 3:]).max() <= reach and left > 1e-3
    assert np.array_equal(np.delete(poses, 4, axis=0), np.delete(truth, 4, axis=0))


def test_what_has_no_other_sensor_to_place_is_refused(layout, rocked):
    turned, six = _set_at(layout, rocked, FOUR)
    with pytest.raises(ValueError, match='placed by six rigid motions already'):
        mg.place_others(mg.place_others(turned, six), six)
    everyone, _six = _set_at(layout, rocked, tuple(layout.nodes))
    with pytest.raises(ValueError, match='every sensor is at its node in the known geometry'):
        mg.place_others(everyone, six)
    other = mg.rigid_motion([_relabeled(one, {'110Y+': '120Y+'}) for one in rocked],
                            averagings=[FRAMES] * 3, turned=False)
    with pytest.raises(ValueError, match='not of the channels the sensors were turned by'):
        mg.place_others(turned, other)


def test_a_left_handed_sensor_and_a_channel_left_out_are_placed_as_they_were_turned(layout,
                                                                                    rocked):
    """A set of three axes that is left-handed as labeled is fitted with its Z reversed, and
    a channel that is not square to its node is in no sensor: both as the three
    translations found them, or the lines fitted would not be the sensors'."""
    swapped = {'50X+': '50Y+', '50Y+': '50X+'}
    turned, six = _set_at(layout, [_relabeled(one, swapped) for one in rocked], FOUR)
    assert turned.sensor(50).reversed == (2,)
    found = mg.place_others(turned, six)
    assert found.relied and found.sensor(50).reversed == (2,)
    assert np.linalg.norm(found.sensor(50).position - layout.position[50]) < 0.03
    # 40Z+ and 90Z+ exchanged: the channel called 90Z+ measures at node 40, along its Z
    crossed = {'40Z+': '90Z+', '90Z+': '40Z+'}
    some = (10, 20, 30, 50)
    turned, six = _set_at(layout, [_relabeled(one, crossed) for one in rocked], some)
    found = mg.place_others(turned, six)
    assert found.left_out == ('40Z+',) and found.sensor(40).axes == (0, 1) and found.relied
    assert np.linalg.norm(found.sensor(40).position - layout.position[40]) < 0.03
    one = found.sensor(90)
    gap = layout.position[40] - one.position
    along = one.frame[2]
    assert np.linalg.norm(gap - (gap @ along) * along) < 0.03, 'its line passes through node 40'


def test_the_misfit_with_nodes_held_is_what_the_layout_leaves_of_the_weighted_motions(layout,
                                                                                      rocked):
    turned, six = _set_at(layout, rocked, FOUR)
    found = mg.place_others(turned, six)
    lines = []
    for channel in six.channels:
        along = found.reads_along(channel)
        lines.append(np.concatenate([along, np.cross(found.sensor(channel.node).position, along)]))
    q, _r = np.linalg.qr(np.array(lines))
    weighted = six.six * (six.weights / six.weights[0])
    left = weighted - q @ (q.T @ weighted)
    assert found.misfit == pytest.approx(np.linalg.norm(left) / np.linalg.norm(weighted), rel=1e-6)
    assert found.weak_rigid == pytest.approx(
        1.0 - np.sum(left[:, 3:] ** 2) / np.sum(weighted[:, 3:] ** 2), rel=1e-6)
    whole = np.linalg.norm(weighted[:3])
    assert found.sensor(10).misfit == pytest.approx(np.linalg.norm(left[:3]) / whole, rel=1e-6)


@pytest.mark.parametrize(('three_axes', 'one_axis', 'relied'), [
    # three held sensors of three axes and nine of one axis are 18 channels, which hold 36
    # numbers in their weaker motions, and 18 positions to fit: just enough
    (3, 9, True),
    # one more is 39 numbers and 20 positions
    (3, 10, False),
    # a fourth of three axes, not held, and twelve of one axis: 72 numbers and 27 positions
    (4, 12, True),
    # and thirteen: 75 numbers and 29 positions
    (4, 13, False),
])
def test_the_weaker_motions_must_hold_twice_the_positions_fitted_with_nodes_held(
        three_axes, one_axis, relied):
    """A sensor of one axis is two positions and one of more axes three. The held nodes give
    the shift and the size, so nothing is taken off the count as it is without them."""
    some = Layout(kinds=('XYZ',) * three_axes + tuple('XYZ'[k % 3] for k in range(one_axis)))
    tests = [some.table_test(axis, rocking=0.003, own=1.0) for axis in range(3)]
    turned, six = _set_at(some, tests, (10, 20, 30))
    found = mg.place_others(turned, six)
    assert found.weak_rigid > mg.WEAK_RIGID and found.relied is relied
    assert ('there are too few channels to tell' in found.notes[-1]) is not relied
