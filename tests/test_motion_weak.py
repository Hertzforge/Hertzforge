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
    found = mg.recover(rocked, averagings=[FRAMES] * 3)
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


def test_rocking_in_step_with_the_drive_leaves_the_layout_a_guess(layout):
    """Three tests of one drive each, turning in step with it: to first order the positions
    are not in the data. The three weaker motions are bending, no layout gives them back,
    and the positions and directions are said to be a guess. Read as three translations, the
    directions are good to about the rocking's share."""
    tests = layout.table_tests(rocking=0.03)
    found = mg.recover(tests, averagings=[FRAMES] * 3)
    assert found.unclear and not found.relied and found.weak_rigid < 0.9
    assert all(one.placed for one in found.sensors) and not found.turned_only
    assert found.notes[-1].startswith('the positions are a guess and not to be relied on: the '
                                      'three weaker motions are ')
    assert layout.apart(found)[1] > 0.1, 'the positions are not in this data'
    # the directions are, and are given: those of the three translations, not of the guess
    assert found.notes[-2].startswith('the directions are read from the three strongest motions '
                                      'alone, which give them to about ')
    assert layout.apart(found)[0] < 4.0 < layout.apart(mg.fit_weak(found.motion))[0]
    alone = mg.fit_weak(found.motion)
    assert alone.notes[-1].startswith('the positions and directions are a guess')
    assert alone.notes[-1].endswith('Infer Orientations reads the directions alone, and mistakes '
                                    'in the DOFs, from tests that hardly turn the structure')
    turned = mg.recover_orientations(tests, averagings=[FRAMES] * 3)
    assert turned.turned_only and not turned.unclear
    assert layout.apart(replace_positions(turned, found))[0] < 4.0


def replace_positions(turned, placed):
    """`turned` with the positions of `placed`, so its directions can be read by `apart`."""
    where = {one.node: one.position for one in placed.sensors}
    return dataclasses.replace(turned, sensors=tuple(
        dataclasses.replace(one, position=where[one.node]) for one in turned.sensors))


def test_better_directions_leave_a_sensor_of_one_axis_on_the_line_the_fit_found(layout):
    """Where a sensor of one axis is along its axis is open, so a fit may
    end with it several sizes out. Turned there by a degree, it would be on
    another line, centimeters to meters from the one the data gave."""
    def made(turned_by, out_along):
        turn = Rotation.from_rotvec(np.radians(turned_by) * np.array([0.6, 0.0, 0.8]))
        return [mg.Sensor(node, tuple('XYZ'.index(axis) for axis in layout.kinds[node]),
                          layout.frame[node] @ (turn if k % 2 else turn.inv()).as_matrix(),
                          layout.position[node] + (out_along * layout.frame[node][
                              'XYZ'.index(layout.kinds[node][0])]
                              if len(layout.kinds[node]) == 1 else 0.0), 0.0)
                for k, node in enumerate(layout.nodes)]

    fitted = made(0.0, 5.0)
    motion = mg.rigid_motion([layout.history()], averagings=[FRAMES])
    better = mg._better_turned(fitted, mg.Recovered(tuple(made(1.0, 0.0)), motion, 1e-4, 1), True)
    assert better is not None
    middle = np.mean([layout.position[one.node] for one in fitted if not one.slides], axis=0)
    slides = [one for one in better if one.slides]
    assert slides
    for one in slides:
        ended = mg.slid_toward(one.position, one.frame[one.axes[0]], middle)
        off = np.linalg.norm(np.cross(ended - layout.position[one.node],
                                      layout.frame[one.node][one.axes[0]]))
        assert off < 2e-3, f'{one.node} is {1000 * off:.1f} mm off its line'
    for one, was in zip(better, fitted, strict=True):
        if not one.slides:
            np.testing.assert_array_equal(one.position, was.position)


def test_too_few_channels_to_tell_leaves_the_positions_a_guess():
    """Nine channels hold nine numbers in their weaker motions for seven positions: a
    layout fits them whatever they are, 99.9 % here, so that share is not relied on."""
    small = Layout(kinds=('XYZ', 'XYZ', 'XY', 'Z'))
    tests = [small.table_test(axis, rocking=0.01, own=1.0) for axis in range(3)]
    found = mg.recover(tests, averagings=[FRAMES] * 3)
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


def test_the_project_makes_a_geometry_of_a_guess_all_the_same(layout):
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


def test_the_misfit_is_what_the_layout_leaves_of_the_weighted_motions(layout, rocked):
    """Worked out here from the sensors as they were placed: the share of the six motions,
    each times its amplitude, that the lines of the layout do not span."""
    found = mg.recover(rocked, averagings=[FRAMES] * 3)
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


@pytest.mark.parametrize('seed', range(4))
def test_weak_rocking_is_found_from_any_seed(layout, rocked, seed):
    """The weak motions are a thousandth of the strong ones, and a start fitted by amplitude
    alone often turns the sensors right and leaves them in a wrong minimum."""
    found = mg.recover(rocked, averagings=[FRAMES] * 3, seed=seed)
    assert found.relied and layout.apart(found)[1] < 0.012


def test_a_wrong_label_is_named_where_the_table_rocks_and_leaves_a_guess_where_it_hardly_does(
        layout, rocked):
    """At 1 % rocking six motions stand clear and the label is named. At 0.3 % the misfit is
    too small to say so: the layout is a guess, the note says a label may be why, and the
    directions, read alone, name it."""
    swapped = {'20X+': '20Y+', '20Y+': '20X+'}
    more = [layout.table_test(axis, rocking=0.01, own=1.0) for axis in range(3)]
    found = mg.recover([_relabeled(one, swapped) for one in more], averagings=[FRAMES] * 3)
    assert found.relied and found.sensor(20).note == 'left-handed as labeled'
    wrong = [_relabeled(one, swapped) for one in rocked]
    found = mg.recover(wrong, averagings=[FRAMES] * 3)
    assert not found.relied and 'or a DOF is labeled wrong' in found.notes[-1]
    turned = mg.recover_orientations(wrong, averagings=[FRAMES] * 3)
    assert [(one.node, one.note) for one in turned.sensors if one.note] == [
        (20, 'left-handed as labeled')]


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
    found = mg.recover(tests, averagings=[FRAMES] * 3)
    assert found.unclear and found.weak_rigid > mg.WEAK_RIGID
    assert found.relied is relied
    assert ('there are too few channels to tell' in found.notes[-1]) is not relied


def test_channels_along_one_direction_are_placed_as_a_guess():
    """Eight sensors of one axis, all along Z: nothing says how they are turned, and what
    is given is said to be a guess, of the directions too."""
    flat = Layout(kinds=('Z',) * 8)
    flat.frame = {node: np.eye(3) for node in flat.nodes}
    found = mg.recover(flat.table_tests(), averagings=[FRAMES] * 3)
    assert found.unclear and not found.relied and len(found.sensors) == 8
    assert all(one.placed for one in found.sensors)
    assert found.notes[-1].startswith('the positions and directions are a guess')
    with pytest.raises(mg.NotClear, match='do not settle how the sensors are turned|Nor do three'):
        mg.recover_orientations(flat.table_tests(), averagings=[FRAMES] * 3)
