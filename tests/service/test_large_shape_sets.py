"""Showing the modes of a model whose shape set holds millions of DOFs. Only the nodes the
model's elements use are drawn, so only their DOFs' columns of the shape matrix are read: a
set of 49 modes over 17 million DOFs is 6.7 GB, and copying it to draw 14 nodes held the show
for longer than the shell waited."""

from __future__ import annotations

import tracemalloc

import numpy as np
import pytest

import hertzforge as hz
from hertzforge.core import fem
from hertzforge.core.geometry import Geometry
from hertzforge.core.shapes import ShapeSet
from hertzforge.service import projects
from hertzforge.service.mode_pairs import translations


def _model(along: int, modes: int, seed: int = 0):
    """A grid of `along` by `along` by 2 nodes with two hex bricks in one corner, every other
    node bare, and `modes` random modes over every node's X, Y and Z."""
    i, j, k = np.meshgrid(np.arange(along), np.arange(along), np.arange(2), indexing='ij')
    xyz = np.column_stack([i.ravel(), j.ravel(), k.ravel()]).astype(float) * 0.01
    ids = np.arange(1, len(xyz) + 1)

    def at(a, b, c):
        return (a * along + b) * 2 + c + 1

    bricks = [[at(a, b, 0), at(a + 1, b, 0), at(a + 1, b + 1, 0), at(a, b + 1, 0),
               at(a, b, 1), at(a + 1, b, 1), at(a + 1, b + 1, 1), at(a, b + 1, 1)]
              for a, b in ((0, 0), (1, 1))]
    steel = fem.Material('steel', youngs_modulus=200e9, density=7850, poissons_ratio=0.3)
    model = Geometry(ids, xyz, elem_type=[115] * 2, elem_conn=bricks, group_id=[1],
                     group_name=['Body'], length_unit='m',
                     group_properties={1: fem.GroupProperties(steel)})
    dofs = [f'{n}{a}+' for n in ids for a in 'XYZ']
    shapes = ShapeSet(np.linspace(20, 2000, modes), np.full(modes, 0.01), dofs,
                      np.random.default_rng(seed).standard_normal((modes, len(dofs))))
    project = hz.Project('Large Modes')
    project.add('Model', model)
    project.add('Modes', shapes)
    project.link('Model', 'Modes')
    return projects.OpenProject(project), bricks


@pytest.fixture(scope='module')
def large():
    # 80,000 nodes, 60 modes over 240,000 DOFs: a shape matrix of 115 MB
    return _model(200, 60)


def test_the_modes_are_drawn_on_the_elements_nodes_with_their_own_values(large):
    state, bricks = large
    shapes = state.project['Modes']
    geometry = state.project.geometry_for('Modes')[0]
    view, = projects.show(state, {'objects': [geometry, 'Modes'], 'records': {}})['views']
    assert view['view'] == 'shape3d'
    drawn = sorted({n for brick in bricks for n in brick})
    assert sorted(view['node_ids'].tolist()) == drawn, 'the bricks\' 14 nodes, no bare one'
    assert len(view['modes']) == shapes.num_shapes == 60
    # node id n holds DOFs 3(n-1) .. 3(n-1)+2, X Y Z
    columns = 3 * (view['node_ids'].astype(np.int64) - 1)[:, None] + np.arange(3)
    for mode in (view['modes'][0], view['modes'][37], view['modes'][-1]):
        expected = shapes.shape_matrix[mode['index'] - 1][columns]
        np.testing.assert_allclose(mode['shape'], expected, rtol=1e-6)


def test_showing_them_never_copies_the_shape_matrix(large):
    state, _ = large
    matrix = state.project['Modes'].shape_matrix
    geometry = state.project.geometry_for('Modes')[0]
    projects.show(state, {'objects': [geometry, 'Modes'], 'records': {}})
    tracemalloc.start()
    try:
        projects.show(state, {'objects': [geometry, 'Modes'], 'records': {}})
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    # the DOFs' own tables are a few bytes a DOF; a copy of the matrix is 480 bytes a DOF
    assert peak < matrix.nbytes / 4, f'peak {peak / 1e6:.0f} MB, matrix {matrix.nbytes / 1e6:.0f} MB'


def test_picked_modes_and_complex_values_are_taken_after_the_drawn_columns():
    state, _ = _model(6, 5, seed=3)
    geometry, shapes = state.project['Model'], state.project['Modes']
    rows = np.array([0, 7, 30, 71])
    complex_values = shapes.shape_matrix + 1j * shapes.shape_matrix[::-1]
    moved = translations(geometry, shapes, complex_values, rows, [4, 1])
    assert moved.shape == (2, 4, 3) and np.iscomplexobj(moved)
    columns = 3 * rows[:, None] + np.arange(3)
    np.testing.assert_allclose(moved[0], complex_values[4][columns])
    np.testing.assert_allclose(moved[1], complex_values[1][columns])
    one = translations(geometry, shapes, shapes.shape_matrix, rows, 2)
    np.testing.assert_allclose(one, shapes.shape_matrix[2][columns])
