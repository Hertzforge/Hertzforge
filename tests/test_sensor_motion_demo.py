"""Infer Geometry on the BARC: fourteen sensors of one, two and three axes
placed from responses the package computes itself (`demo.sensor_motion`)."""

import numpy as np
import pytest

from hertzforge.core import motion_geometry as mg
from hertzforge.demo import sensor_motion

#: four sensors of three axes that are not in a plane
KNOWN = (1, 2, 3, 5)


def _truth(project):
    truth = project[sensor_motion.TRUE]
    return {int(node): xyz for node, xyz in zip(truth.node_id, truth.node_xyz, strict=True)}


def _some_nodes(project):
    from hertzforge import Geometry

    truth = _truth(project)
    return project.add('Four Known', Geometry(node_id=list(KNOWN),
                                              node_xyz=[truth[node] for node in KNOWN],
                                              length_unit='in'))


def _worst(project, recovered):
    """The worst position error, m: of a one-axis sensor, its line's
    distance from the true place."""
    truth = _truth(project)
    worst = 0.0
    for one in recovered.sensors:
        gap = one.position - truth[one.node]
        if one.slides:
            along = one.frame[one.axes[0]]
            gap = gap - (gap @ along) * along
        worst = max(worst, float(np.linalg.norm(gap)))
    return worst


def _axes_off(project, recovered):
    """The worst angle, degrees, between a measured axis and the true one."""
    truth = project[sensor_motion.TRUE]
    worst = 0.0
    for one in recovered.sensors:
        for axis in one.axes:
            true = truth.dof_direction(f'{one.node}{"XYZ"[axis]}+')
            worst = max(worst, float(np.degrees(np.arccos(np.clip(one.frame[axis] @ true, -1, 1)))))
    return worst


@pytest.fixture(scope='module')
def random_test():
    return sensor_motion.project()


@pytest.fixture(scope='module')
def axis_tests():
    return sensor_motion.project(sensor_motion.AXIS_TESTS)


def test_one_random_test_places_every_sensor(random_test):
    """All twelve drives running: the fourteen sensors come back within a
    quarter of a millimeter on a structure 0.2 m tall, and their axes within
    a quarter of a degree, from four known nodes and the responses."""
    project = random_test
    known = _some_nodes(project)
    history = project['BARC Random']
    assert set(history.ordinate_dim) == {'acceleration'} and len(history.response_dof) == 28
    found = project.motion_sensors('BARC Random', known=known)
    assert [len(one.axes) for one in found.sensors] == [3] * 5 + [2] * 4 + [1] * 5
    low, high = found.motion.band
    # below the first elastic mode, 194 Hz
    modes = np.asarray(project['BARC Modes'].frequency)
    assert modes[modes > 1.0][0] == pytest.approx(194.4, abs=0.5)
    assert low < 20 and 60 < high < 150
    assert not found.image_open and found.length_unit == 'in' and not found.notes
    assert _worst(project, found) < 0.25e-3 and _axes_off(project, found) < 0.25
    assert found.misfit < mg.GOOD_MISFIT


def test_the_geometry_made_draws_the_data_where_the_sensors_are(random_test):
    project = random_test
    made = project.geometry_from_motion('BARC Random', known=sensor_motion.TRUE, name='Found')
    geometry, truth = project[made], project[sensor_motion.TRUE]
    assert geometry.node_id.tolist() == list(sensor_motion.SENSORS)
    rows = truth.node_index(geometry.node_id)
    # every node is known here, the one-axis sensors' too, so each is slid to its place
    np.testing.assert_allclose(geometry.node_xyz, truth.node_xyz[rows], atol=0.25e-3)
    assert not geometry.missing_dofs(project['BARC Random'].response_dof)
    project.remove(made)


def test_single_axis_tests_place_the_sensors_only_together(axis_tests):
    """Three tests, each driving along one global axis, move the free BARC in
    three rigid motions apiece. One is placed as a guess, which the result
    says, and so are two that share a motion: X and Z both turn it about Y.
    X and Y together hold five, which place every sensor of two axes or
    more, and the three read together place the sensors as well as one test
    of all six."""
    project = axis_tests
    names = list(sensor_motion.AXIS_TESTS)
    known = _some_nodes(project)
    for picked in ([names[0]], [names[1]], [names[0], names[2]]):
        guess = project.motion_sensors(*picked, known=known)
        assert guess.unclear.startswith('six rigid motions do not stand clear')
        assert not guess.relied
    five = project.motion_sensors(*names[:2], known=known)
    assert five.unclear.startswith('six rigid motions do not stand clear') and five.relied
    truth = _truth(project)
    off = {one.node: np.linalg.norm(one.position - truth[one.node]) for one in five.sensors
           if not one.slides}
    assert max(off.values()) < 0.25e-3 and five.position_error < 0.25e-3
    found = project.motion_sensors(*names, known=known)
    assert _worst(project, found) < 0.25e-3 and _axes_off(project, found) < 0.25


def test_four_triaxial_sensors_fit_from_random_starts_and_nothing_is_said(random_test):
    """Four tri-axial sensors, twelve channels: the fit is good and no DOF
    is said to be wrong."""
    from hertzforge.core.data import parse_dof

    history = random_test['BARC Random']
    rows = [row for row, dof in enumerate(history.response_dof) if parse_dof(dof)[0] in (1, 2, 3, 4)]
    motion = mg.rigid_motion([history], records=[rows])
    found = mg.fit_poses(motion)
    assert found.misfit < mg.GOOD_MISFIT and found.starts >= 1
    assert not found.notes and not found.left_out
    assert [(one.node, one.axes, one.reversed, one.note) for one in found.sensors] == [
        (node, (0, 1, 2), (), '') for node in (1, 2, 3, 4)]


def test_four_triaxial_sensors_fit_from_any_basis_of_their_motion(random_test):
    """The fit reads the subspace the motion spans, not the basis it is
    given for it, which the last digits of the data set. The result must
    not depend on which basis is given, nor the starts it takes: while
    they did, now and then a basis had every start end in a wrong
    minimum."""
    from dataclasses import replace

    from scipy.stats import special_ortho_group

    from hertzforge.core.data import parse_dof

    history = random_test['BARC Random']
    rows = [row for row, dof in enumerate(history.response_dof) if parse_dof(dof)[0] in (1, 2, 3, 4)]
    motion = mg.rigid_motion([history], records=[rows])
    misfits, starts, said = [], [], []
    for seed in range(24):
        turn = special_ortho_group.rvs(mg.MOTIONS, random_state=seed)
        found = mg.fit_poses(replace(motion, basis=motion.basis @ turn))
        misfits.append(found.misfit)
        starts.append(found.starts)
        said.extend(found.notes + found.left_out)
    assert max(misfits) < mg.GOOD_MISFIT, misfits
    assert len(set(starts)) == 1, starts
    assert said == []


def test_four_triaxial_sensors_fit_from_any_seed(random_test):
    """A start finds the layout of four tri-axial sensors three times in
    ten and ends in a wrong minimum the rest, at a misfit of 0.14 or more
    where the layout's is 0.0013. The search goes on past those."""
    from hertzforge.core.data import parse_dof

    history = random_test['BARC Random']
    rows = [row for row, dof in enumerate(history.response_dof) if parse_dof(dof)[0] in (1, 2, 3, 4)]
    motion = mg.rigid_motion([history], records=[rows])
    found = [mg.fit_poses(motion, seed=seed) for seed in range(20)]
    assert max(one.misfit for one in found) < mg.GOOD_MISFIT
    assert not any(one.notes for one in found) and max(one.starts for one in found) > 5
