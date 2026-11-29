"""Sensors placed on six motions that do not stand clear
(`core.motion_geometry.fit_weak`): what Infer Geometry gives where it
once refused, on the layouts `test_motion_geometry` makes."""

import dataclasses

import numpy as np
import pytest
from test_motion_geometry import FRAMES, Layout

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
    """Three table tests whose rocking, 0.6 % of the translation 0.3 m out, is a motion of
    its own: under the bending in the band, so six motions do not stand clear."""
    return [layout.table_test(axis, rocking=0.006, own=1.0) for axis in range(3)]


def test_rocking_of_its_own_places_the_sensors_where_six_do_not_stand_clear(layout, rocked):
    """Refused before for want of a gap. The three weaker motions are the table turning, the
    layout gives them back as rigid motion, and the positions rest on them."""
    found = mg.recover(rocked, averagings=[FRAMES] * 3, turned=False)
    assert found.unclear.startswith('six rigid motions do not stand clear in ')
    assert 'the sixth strongest motion is 4.5 times the seventh' in found.unclear
    assert found.relied and found.weak_rigid > 0.999 and not found.turned_only
    assert found.notes[-1].startswith('the sensors are placed on the six strongest motions '
                                      'all the same. The three weaker ones are 99.')
    angle, median, worst = layout.apart(found)
    assert angle < 2.0 and median < 0.006 and worst < 0.02, 'on a layout 0.6 m across'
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


def test_weaker_rocking_still_is_a_guess_with_the_directions_of_the_strong_motions(layout):
    """Rocking of its own at 0.3 %, under the bending: three motions stand clear and six
    do not. With no geometry to place them, the sensors are placed on the six strongest,
    and their directions rest on the three strongest of the six, which are put first."""
    tests = [layout.table_test(axis, rocking=0.003, own=1.0) for axis in range(3)]
    motion = mg.rigid_motion(tests, averagings=[FRAMES] * 3)
    assert motion.count == 3 and motion.without_six and motion.six.shape == (24, 6)
    assert np.all(np.diff(motion.weights) <= 0) and motion.weights[2] > 20 * motion.weights[3]
    assert np.allclose(motion.six.T @ motion.six, np.eye(6), atol=1e-9)
    found = mg.recover(tests, averagings=[FRAMES] * 3, turned=False)
    assert found.unclear and not found.relied and not found.turned_only
    angle, median, _worst = layout.apart(found)
    assert angle < 2.0 and median > 0.05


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
