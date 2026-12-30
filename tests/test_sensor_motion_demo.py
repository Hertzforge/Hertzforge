"""Infer Geometry on the BARC: fourteen sensors of one, two and three axes
placed from responses the package computes itself (`demo.sensor_motion`)."""

import numpy as np
import pytest

from hertzforge.core import geometry_alignment as ga
from hertzforge.core import motion_geometry as mg
from hertzforge.demo import barc, sensor_motion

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


def _aligned(project, names, known):
    """What the histories give, moved onto the known nodes as Align Layout moves it."""
    found = project.motion_sensors(*names)
    layout = mg.assemble(found)
    move = ga.align(layout, project[known])
    assert not move.image_open and move.used == KNOWN
    return mg._moved(found, move.rotation, move.scale, move.shift, length_unit=move.length_unit)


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
    """The one random test, and in the same project the three single-axis
    ones, so the brick model is meshed and solved once."""
    return sensor_motion.project({**sensor_motion.RANDOM_TEST, **sensor_motion.AXIS_TESTS})


@pytest.fixture(scope='module')
def axis_tests(random_test):
    return random_test


def _off_the_faces(project):
    """The sensors that are not flat on an outer face of the bricks: {node:
    what is wrong}. Around a point inside an outer face every brick is
    behind it and none in front; at an edge some of them are missing."""
    model, truth = project['BARC'], project[sensor_motion.TRUE]
    at = dict(zip(model.node_id.tolist(), model.node_xyz / barc.INCH, strict=True))
    bricks = np.array([[at[node] for node in nodes] for nodes in model.elem_conn
                       if len(nodes) == 8])
    low, high = bricks.min(axis=1), bricks.max(axis=1)

    def filled(point):
        return bool(((point > low) & (point < high)).all(axis=1).any())

    wrong = {}
    step = barc.SIZE / 8
    for node in sensor_motion.SENSORS:
        point = truth.node_xyz[int(truth.node_index([node])[0])] / barc.INCH
        normal = truth.dof_direction(f'{node}Z+')
        across = [axis for axis in np.eye(3) if abs(axis @ normal) < 1e-9]
        if len(across) != 2:
            wrong[node] = 'Z+ is not along a face normal'
            continue
        around = [point + step * (i * across[0] + j * across[1]) for i in (-1, 1) for j in (-1, 1)]
        if not all(filled(one - step * normal) for one in around):
            wrong[node] = 'not all bricks behind it'
        elif any(filled(one + step * normal) for one in around):
            wrong[node] = 'a brick in front of it'
    return wrong


def test_every_sensor_is_flat_on_an_outer_face(random_test):
    """Each sensor's node is inside an outer face of the bricks, at the point
    asked for, with Z+ along the outward normal, and the forces are at the
    box's corners."""
    project = random_test
    truth = project[sensor_motion.TRUE]
    assert _off_the_faces(project) == {}
    placed = _truth(project)
    for node, (point, normal, _axes, _turned) in sensor_motion.SENSORS.items():
        np.testing.assert_allclose(placed[node] / barc.INCH, point, atol=1e-9)
        np.testing.assert_allclose(truth.dof_direction(f'{node}Z+'), normal, atol=1e-12)
    for node, point in enumerate(barc.DRIVES.values(), start=sensor_motion.DRIVE_IDS):
        np.testing.assert_allclose(placed[node] / barc.INCH, point, atol=1e-9)


def test_no_mode_is_above_half_the_sample_rate(random_test):
    """A mode above it would alias into the band the sensors are placed from."""
    history = random_test['BARC Random']
    rate = 1.0 / float(history.abscissa[1] - history.abscissa[0])
    assert np.max(random_test['BARC Modes'].frequency) < rate / 2


def test_one_random_test_places_every_sensor(random_test):
    """All twelve drives running: the fourteen sensors come back within a
    quarter of a millimeter on a structure 0.2 m tall, and their axes within
    a quarter of a degree, from four known nodes and the responses."""
    project = random_test
    known = _some_nodes(project)
    history = project['BARC Random']
    assert set(history.ordinate_dim) == {'acceleration'} and len(history.response_dof) == 28
    found = _aligned(project, ['BARC Random'], known)
    assert [len(one.axes) for one in found.sensors] == [3] * 5 + [2] * 4 + [1] * 5
    low, high = found.motion.band
    # below the first elastic mode, 191 Hz
    modes = np.asarray(project['BARC Modes'].frequency)
    assert modes[modes > 1.0][0] == pytest.approx(191.2, abs=0.5)
    assert low < 20 and 60 < high < 150
    assert found.length_unit == 'in' and not found.notes
    assert _worst(project, found) < 0.25e-3 and _axes_off(project, found) < 0.25
    assert found.misfit < mg.GOOD_MISFIT


def test_the_geometry_made_draws_the_data_where_the_sensors_are(random_test):
    project = random_test
    made = project.geometry_from_motion('BARC Random', name='Found')
    project.align_layout(made, sensor_motion.TRUE)
    geometry, truth = project[made], project[sensor_motion.TRUE]
    assert geometry.node_id.tolist() == list(sensor_motion.SENSORS)
    rows = truth.node_index(geometry.node_id)
    # every node is known here, the one-axis sensors' too, so each is put at its place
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
        guess = project.motion_sensors(*picked)
        assert guess.unclear.startswith('six rigid motions do not stand clear')
        assert not guess.relied
    five = _aligned(project, names[:2], known)
    assert five.unclear.startswith('six rigid motions do not stand clear') and five.relied
    truth = _truth(project)
    off = {one.node: np.linalg.norm(one.position - truth[one.node]) for one in five.sensors
           if not one.slides}
    assert max(off.values()) < 0.25e-3 and five.position_error < 0.25e-3
    found = _aligned(project, names, known)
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
    where the layout's is 0.0018. The search goes on past those."""
    from hertzforge.core.data import parse_dof

    history = random_test['BARC Random']
    rows = [row for row, dof in enumerate(history.response_dof) if parse_dof(dof)[0] in (1, 2, 3, 4)]
    motion = mg.rigid_motion([history], records=[rows])
    found = [mg.fit_poses(motion, seed=seed) for seed in range(20)]
    assert max(one.misfit for one in found) < mg.GOOD_MISFIT
    assert not any(one.notes for one in found) and max(one.starts for one in found) > 5
