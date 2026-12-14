"""Several coordinate systems turned and moved together as one rigid body
(`Geometry.move_coordinate_systems`), the nodes placed in them carried along."""
import numpy as np
import pytest
from scipy.spatial.transform import Rotation

import hertzforge
from hertzforge.rotate import rotation_about


def _geometry():
    """Systems 0 (turned and off the origin), 5 and 7, with nodes placed in each, in
    system 1, which the geometry does not have (held in global), and in system 1 again."""
    tilted = Rotation.from_euler('zy', [25, 40], degrees=True).as_matrix()
    g = hertzforge.Geometry(node_id=[1, 2, 3, 4, 5, 6],
                            node_xyz=np.random.default_rng(1).normal(size=(6, 3)),
                            cs_id=[0], cs_matrix=[np.vstack([tilted, [0.2, 0.3, 0.4]])])
    g.add_coordinate_system(origin=[1, 2, 3], cs_id=5,
                            rotation=Rotation.from_euler('z', 30, degrees=True).as_matrix())
    g.add_coordinate_system(origin=[-1, 0, 2], rotation=np.eye(3), cs_id=7)
    g.set_node_placement([0, 1], 5)
    g.set_node_placement([2], 0)
    g.set_node_placement([3], 7)
    return g


def _frame(g, cs):
    return g.cs_matrix[list(g.cs_id).index(cs)].copy()


def test_the_whole_geometry_turns_about_a_turned_systems_own_axis():
    g = _geometry()
    xyz, frames, placed = g.node_xyz.copy(), g.cs_matrix.copy(), g.node_def_cs.copy()
    pivot = _frame(g, 0)
    turn = rotation_about(pivot[0], np.radians(-90))
    g.move_coordinate_systems(g.cs_id, rotation=turn, about=pivot[3], loose=True)
    assert np.allclose(g.node_xyz, pivot[3] + (xyz - pivot[3]) @ turn.T)
    for k in range(len(g.cs_id)):
        assert np.allclose(g.cs_matrix[k][:3], frames[k][:3] @ turn.T)
        assert np.allclose(g.cs_matrix[k][3], pivot[3] + turn @ (frames[k][3] - pivot[3]))
    assert np.array_equal(g.node_def_cs, placed)
    # about its own X: X stays, and Y goes where -Z was
    assert np.allclose(_frame(g, 0)[0], pivot[0])
    assert np.allclose(_frame(g, 0)[1], -pivot[2])


def test_systems_left_out_and_nodes_placed_in_none_stay_put():
    g = _geometry()
    xyz, seven = g.node_xyz.copy(), _frame(g, 7)
    pivot = _frame(g, 0)
    turn = rotation_about(pivot[2], np.radians(30))
    g.move_coordinate_systems([0, 5], rotation=turn, about=pivot[3])
    moved = [0, 1, 2]
    assert np.allclose(g.node_xyz[moved], pivot[3] + (xyz[moved] - pivot[3]) @ turn.T)
    assert np.allclose(g.node_xyz[3:], xyz[3:])
    assert np.allclose(_frame(g, 7), seven)
    # the two systems moved hold where they were relative to each other
    before = _geometry()
    assert np.allclose(_frame(g, 5)[3] - _frame(g, 0)[3],
                       turn @ (_frame(before, 5)[3] - _frame(before, 0)[3]))


def test_an_offset_moves_the_systems_named_and_their_nodes():
    g = _geometry()
    xyz, five = g.node_xyz.copy(), _frame(g, 5)
    g.move_coordinate_systems([5, 7], offset=[0.0, 0.0, 0.5])
    assert np.allclose(_frame(g, 5)[:3], five[:3])
    assert np.allclose(_frame(g, 5)[3], five[3] + [0, 0, 0.5])
    assert np.allclose(g.node_xyz[[0, 1, 3]], xyz[[0, 1, 3]] + [0, 0, 0.5])
    assert np.allclose(g.node_xyz[[2, 4, 5]], xyz[[2, 4, 5]])


def test_moving_nothing_or_by_what_is_not_a_rotation_is_refused():
    g = _geometry()
    with pytest.raises(KeyError, match='no coordinate system 9'):
        g.move_coordinate_systems([0, 9], offset=[1, 0, 0])
    with pytest.raises(ValueError, match='name the coordinate systems'):
        g.move_coordinate_systems([], offset=[1, 0, 0])
    with pytest.raises(ValueError, match='determinant'):
        g.move_coordinate_systems([0], rotation=np.diag([1.0, 1.0, -1.0]))
    with pytest.raises(ValueError, match='orthonormal'):
        g.move_coordinate_systems([0], rotation=2 * np.eye(3))
