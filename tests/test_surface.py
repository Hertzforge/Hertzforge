"""Remove Internal Nodes (`core.surface`, `Project.remove_internal_nodes`): the nodes inside each element group
dropped, its solids replaced by their outer faces, and its shape sets cut to the nodes kept.

Every expected node set is worked out from coordinates, not from faces: a node of a block
stays when it lies on that block's box, which is what being on the outside of a group of
bricks filling a box means."""

from __future__ import annotations

import itertools

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.data import TimeHistory
from hertzforge.core.geometry import Geometry, element_family
from hertzforge.core.mesh import assemble, block, plane
from hertzforge.core.shapes import ShapeSet
from hertzforge.core.surface import _edges, stored_bytes, surface

BOXES = {'A': ((0.0, 0.0, 0.0), (3.0, 3.0, 3.0)), 'B': ((3.0, 0.0, 0.0), (6.0, 3.0, 3.0))}


def _blocks(size: float = 1.0) -> list[Geometry]:
    return [block(low, [high[0] - low[0], 0, 0], [0, high[1] - low[1], 0],
                  [0, 0, high[2] - low[2]], size, name)
            for name, (low, high) in BOXES.items()]


def _model() -> Geometry:
    """Two groups of bricks sharing the face x = 3, and a group of plates at z = 1 inside
    the first, sharing its nodes there."""
    return assemble(*_blocks(), plane([0, 0, 1], [3, 0, 0], [0, 3, 0], 1.0, 'mid'))


def _on_box(xyz: np.ndarray, name: str) -> np.ndarray:
    low, high = (np.asarray(c) for c in BOXES[name])
    inside = np.all((xyz >= low - 1e-9) & (xyz <= high + 1e-9), axis=1)
    edge = np.any(np.isclose(xyz, low) | np.isclose(xyz, high), axis=1)
    return inside & edge


def _expected(geometry: Geometry, *, plate_z: float | None = 1.0) -> set[int]:
    xyz = geometry.node_xyz
    keep = _on_box(xyz, 'A') | _on_box(xyz, 'B')
    if plate_z is not None:
        keep |= np.isclose(xyz[:, 2], plate_z) & (xyz[:, 0] <= 3 + 1e-9)
    return set(geometry.node_id[keep].tolist())


def _shapes(geometry: Geometry, modes: int = 3, seed: int = 1) -> ShapeSet:
    dofs = [f'{n}{d}+' for n in geometry.node_id for d in 'XYZ']
    values = np.random.default_rng(seed).standard_normal((modes, len(dofs)))
    return ShapeSet(np.arange(1, modes + 1) * 10.0, [0.01] * modes, dofs, values)


def _project(geometry: Geometry, shapes: ShapeSet) -> Project:
    project = Project()
    project.add('Model', geometry)
    project.add('Modes', shapes)
    project.link('Model', 'Modes')
    return project


def test_the_nodes_inside_each_group_go_and_the_shared_face_stays():
    geometry = _model()
    made, report = surface(geometry)
    assert set(made.node_id.tolist()) == _expected(geometry)
    # block A loses its z = 2 interior nodes (z = 1 is the plate's), B all eight of its own
    assert report['removed'] == 4 + 8 == geometry.num_nodes - made.num_nodes
    assert report['held'] == 0
    shared = geometry.node_id[np.isclose(geometry.node_xyz[:, 0], 3.0)]
    assert set(shared.tolist()) <= set(made.node_id.tolist())
    # each block's 54 outer faces, the shared face counted in each group, in its own group
    groups = dict(zip(made.group_id.tolist(), made.group_name))
    faces = [groups[int(g)] for g, code in zip(made.elem_group, made.elem_type)
             if int(code) == 44]
    assert faces.count('A') == 54 and faces.count('B') == 54
    assert report['solids'] == 54 and report['faces'] == 108
    # the plates kept as they were, their ids and nodes
    plates = geometry.elements_in('mid')
    assert set(plates) <= set(made.elem_id.tolist())
    assert not any(element_family(int(c)) in ('hexes', 'tetras', 'wedges')
                   for c in made.elem_type)
    assert geometry.num_nodes == 7 * 4 * 4, 'the model given is not changed'


def test_a_kept_node_inside_a_group_stays_as_a_loose_node():
    geometry = _model()
    inside = int(geometry.node_id[np.flatnonzero(
        np.all(np.isclose(geometry.node_xyz, [4.0, 1.0, 2.0]), axis=1))[0]])
    made, report = surface(geometry, keep=[inside, 10 ** 9])
    assert inside in made.node_id.tolist() and report['held'] == 1
    assert report['removed'] == 11
    assert not any(inside in conn.tolist() for conn in made.elem_conn)


def test_the_faces_point_out_of_their_solid():
    """Each face is the solid's face in its own order, so its normal points away from the
    solid it came from, as Mesh Solids as Shells draws a surface."""
    geometry = assemble(*_blocks())
    made, _report = surface(geometry)
    for conn, group in zip(made.elem_conn, made.elem_group):
        xyz = made.node_xyz[made.node_index(conn)]
        normal = np.cross(xyz[1] - xyz[0], xyz[2] - xyz[0])
        name = made.group_name[made.group_id.tolist().index(int(group))]
        low, high = (np.asarray(c) for c in BOXES[name])
        center = xyz.mean(axis=0)
        assert np.dot(normal, center - (low + high) / 2) > 0


def _quadratic(geometry: Geometry, code: int, seed: int = 0) -> Geometry:
    """The solids given a midside node on each edge, shared between the solids that share
    the edge, listed after the corners in a shuffled order: which edge a node is on is read
    from where it is."""
    rng = np.random.default_rng(seed)
    xyz = list(geometry.node_xyz)
    ids = list(geometry.node_id.tolist())
    made: dict[tuple[int, int], int] = {}
    conns = []
    for conn in geometry.elem_conn:
        conn = [int(n) for n in conn]
        middles = []
        for a, b in _edges(len(conn)).tolist():
            key = tuple(sorted((conn[a], conn[b])))
            if key not in made:
                made[key] = max(ids) + 1
                ids.append(made[key])
                xyz.append(0.5 * (geometry.node_xyz[geometry.node_index([key[0]])[0]]
                                  + geometry.node_xyz[geometry.node_index([key[1]])[0]]))
            middles.append(made[key])
        conns.append(conn + [middles[k] for k in rng.permutation(len(middles))])
    return Geometry(ids, np.asarray(xyz), elem_conn=conns,
                    elem_type=[code] * len(conns), elem_group=geometry.elem_group,
                    group_id=geometry.group_id, group_name=geometry.group_name)


def test_a_quadratic_brick_keeps_the_midside_nodes_of_its_outer_faces():
    geometry = _quadratic(assemble(*_blocks()), 116)
    made, report = surface(geometry)
    assert set(made.node_id.tolist()) == _expected(geometry, plate_z=None)
    assert sorted(set(made.elem_type.tolist())) == [45]
    assert report['faces'] == 108
    for conn in made.elem_conn:
        xyz = made.node_xyz[made.node_index(conn)]
        corners = xyz[:4]
        assert np.allclose(xyz[4:], 0.5 * (corners + np.roll(corners, -1, axis=0))), (
            'each midside node sits on the edge it follows')


def _cubes(geometry: Geometry) -> list[tuple[np.ndarray, int]]:
    """Each brick's eight corners by offset from its lowest corner, (dx, dy, dz) as bits."""
    out = []
    for conn, group in zip(geometry.elem_conn, geometry.elem_group):
        xyz = geometry.node_xyz[geometry.node_index(conn)]
        bits = np.round((xyz - xyz.min(axis=0)) / np.ptp(xyz, axis=0)).astype(int)
        by = {tuple(b): int(n) for b, n in zip(bits.tolist(), conn)}
        out.append((by, int(group)))
    return out


def _split(geometry: Geometry, into: str) -> Geometry:
    """The bricks split into conforming tetrahedra (six a cube, along its main diagonal)
    or wedges (two a cube, along the same diagonal of each z face)."""
    conns, groups = [], []
    for by, group in _cubes(geometry):
        if into == 'tetras':
            for order in itertools.permutations(range(3)):
                step, path = [0, 0, 0], [by[(0, 0, 0)]]
                for axis in order:
                    step[axis] = 1
                    path.append(by[tuple(step)])
                conns.append(path)
                groups.append(group)
        else:
            for tri in (((0, 0), (1, 0), (1, 1)), ((0, 0), (1, 1), (0, 1))):
                conns.append([by[(x, y, 0)] for x, y in tri] + [by[(x, y, 1)] for x, y in tri])
                groups.append(group)
    code = 111 if into == 'tetras' else 112
    return Geometry(geometry.node_id, geometry.node_xyz, elem_conn=conns,
                    elem_type=[code] * len(conns), elem_group=groups,
                    group_id=geometry.group_id, group_name=geometry.group_name)


def test_tetrahedra_and_their_quadratic_form_give_triangles():
    linear = _split(assemble(*_blocks()), 'tetras')
    made, report = surface(linear)
    assert set(made.node_id.tolist()) == _expected(linear, plate_z=None)
    assert sorted(set(made.elem_type.tolist())) == [41]
    assert report['faces'] == 2 * 6 * 9 * 2
    quadratic = _quadratic(linear, 118, seed=3)
    made, report = surface(quadratic)
    assert set(made.node_id.tolist()) == _expected(quadratic, plate_z=None)
    assert sorted(set(made.elem_type.tolist())) == [42]


def test_wedges_give_triangles_and_quadrilaterals_in_groups_of_one_family():
    geometry = _split(assemble(*_blocks()), 'wedges')
    made, report = surface(geometry)
    assert set(made.node_id.tolist()) == _expected(geometry, plate_z=None)
    # per block: top and bottom 9 squares as 18 triangles each, four sides of 9 quads
    assert report['faces'] == 2 * (36 + 36)
    families = {}
    for code, group in zip(made.elem_type, made.elem_group):
        families.setdefault(int(group), set()).add(element_family(int(code)))
    assert all(len(f) == 1 for f in families.values())
    assert len(made.group_id) == 4


def test_a_solid_whose_midside_nodes_do_not_sit_on_its_edges_keeps_all_its_nodes():
    """A node beyond the corners that cannot be put on one edge is kept, never guessed
    away, and the faces of that solid are drawn by their corners."""
    geometry = _quadratic(assemble(*_blocks()), 116)
    corner = next(k for k, conn in enumerate(geometry.elem_conn)
                  if np.allclose(geometry.node_xyz[geometry.node_index(conn[:8])].min(axis=0),
                                 0.0))
    conn = geometry.elem_conn[corner]
    # two midside nodes of one brick on the same edge's midpoint
    geometry.node_xyz[geometry.node_index([conn[9]])[0]] = geometry.node_xyz[
        geometry.node_index([conn[8]])[0]]
    made, _report = surface(geometry)
    assert set(conn.tolist()) <= set(made.node_id.tolist())
    assert 44 in made.elem_type.tolist() and 45 in made.elem_type.tolist()


def test_a_shape_set_keeps_its_surface_values_unchanged():
    geometry = _model()
    shapes = _shapes(geometry)
    shapes.shape_matrix[1, 5] = np.nan
    cut = shapes.at_nodes(_expected(geometry))
    kept = [k for k, dof in enumerate(shapes.coordinate)
            if int(dof[:-2]) in _expected(geometry)]
    assert cut.coordinate == [shapes.coordinate[k] for k in kept]
    np.testing.assert_array_equal(cut.shape_matrix, shapes.shape_matrix[:, kept])
    assert np.array_equal(cut.frequency, shapes.frequency)
    assert shapes.num_dofs == 3 * geometry.num_nodes, 'the set given is not changed'
    assert len(cut.dof_nodes) == cut.num_dofs


def _inside(geometry: Geometry) -> int:
    return int(geometry.node_id[np.flatnonzero(
        np.all(np.isclose(geometry.node_xyz, [4.0, 1.0, 2.0]), axis=1))[0]])


def _measured(project: Project, node: int) -> None:
    t = np.arange(16) / 16.0
    project.add('Test', TimeHistory(abscissa=t, ordinate=np.zeros((1, 16)),
                                    response_dof=[f'{node}Z+'], ordinate_dim=['acceleration']))


def test_a_geometry_picked_alone_gives_its_surface_alone():
    """Only what is picked is reduced: the set linked with the geometry is left as it was,
    and nothing is made from it."""
    geometry = _model()
    project = _project(geometry, _shapes(geometry))
    done = project.remove_internal_nodes('Model')
    assert done['geometry'] == 'Model surface' and done['shapes'] is None
    assert set(project) == {'Model', 'Modes', 'Model surface'}
    assert project.object_group_of('Model surface') in (None, [], ['Model surface'])
    assert set(project.object_group_of('Model')) == {'Model', 'Modes'}
    assert 'dofs' not in done and done['bytes'] == stored_bytes(geometry)
    assert set(project['Model surface'].node_id.tolist()) == _expected(geometry)


def test_a_geometry_and_a_set_picked_give_both_linked():
    geometry = _model()
    project = _project(geometry, _shapes(geometry))
    project.add('Other', _shapes(geometry, seed=2))
    project.link('Model', 'Other')
    inside = _inside(geometry)
    _measured(project, inside)
    done = project.remove_internal_nodes('Model', 'Modes')
    assert done['geometry'] == 'Model surface' and done['shapes'] == 'Modes surface'
    assert set(project.object_group_of('Model surface')) == {'Model surface', 'Modes surface'}
    assert 'Other surface' not in project, 'a set not picked is not reduced'
    kept = set(project['Model surface'].node_id.tolist())
    assert kept == _expected(geometry) | {inside} and done['held'] == 1
    assert {int(dof[:-2]) for dof in project['Modes surface'].coordinate} == kept
    assert done['dofs'] == (3 * 112, 3 * len(kept))
    assert project['Model'].num_nodes == 112 and project['Modes'].num_dofs == 3 * 112


def test_the_modes_given_are_the_ones_kept():
    geometry = _model()
    project = _project(geometry, _shapes(geometry))
    done = project.remove_internal_nodes('Model', 'Modes', modes=[0, 2])
    cut = project['Modes surface']
    assert list(cut.frequency) == [10.0, 30.0]
    kept = [k for k, dof in enumerate(project['Modes'].coordinate)
            if int(dof[:-2]) in set(project['Model surface'].node_id.tolist())]
    np.testing.assert_array_equal(cut.shape_matrix,
                                  project['Modes'].shape_matrix[[0, 2]][:, kept])
    assert done['dofs'] == (3 * 112, 3 * 100)


def test_the_models_own_sets_do_not_hold_the_inside():
    """The shape sets on the geometry name every node, picked or not; they are the model's
    own, so they are not data that keeps a node."""
    geometry = _model()
    project = _project(geometry, _shapes(geometry))
    for picked in (None, 'Modes'):
        _made, _cut, report = project.surface_of('Model', picked)
        assert report['held'] == 0 and report['removed'] == 12


def test_a_set_on_another_geometry_is_refused():
    geometry = _model()
    project = _project(geometry, _shapes(geometry))
    other = block([0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], 0.5, 'small')
    project.add('Small', other)
    with pytest.raises(ValueError, match='Modes names node .*, which Small does not have'):
        project.remove_internal_nodes('Small', 'Modes')
    with pytest.raises(TypeError, match="'Model' is not a shape set"):
        project.remove_internal_nodes('Small', 'Model')
    assert 'Small surface' not in project


def test_a_geometry_of_no_solids_is_refused():
    project = Project()
    project.add('Plate', plane([0, 0, 0], [1, 0, 0], [0, 1, 0], 0.25, 'p'))
    with pytest.raises(ValueError, match='Plate has no solid elements'):
        project.remove_internal_nodes('Plate')
    project.add('Modes', _shapes(project['Plate']))
    with pytest.raises(TypeError, match='not a geometry'):
        project.remove_internal_nodes('Modes')
    assert 'remove_internal_nodes' not in [verb for verb, _words in project.verbs('Plate')]
    project.add('Model', _model())
    assert 'remove_internal_nodes' in [verb for verb, _words in project.verbs('Model')]


def test_the_size_saved_is_what_the_file_saves(tmp_path):
    """The estimate against the files written: the full model and its set, then the
    surface and its set alone."""
    big = block([0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], 0.1, 'cube')
    project = _project(big, _shapes(big, modes=20))
    full = tmp_path / 'full.hforge'
    project.save(full)
    done = project.remove_internal_nodes('Model', 'Modes')
    del project['Model'], project['Modes']
    small = tmp_path / 'small.hforge'
    project.save(small)
    saved = full.stat().st_size - small.stat().st_size
    estimate = done['bytes'] - done['surface_bytes']
    assert abs(estimate - saved) < 0.05 * saved, (estimate, saved)
    assert done['bytes'] == stored_bytes(big) + stored_bytes(_shapes(big, modes=20))


def test_only_the_groups_given_lose_their_inside():
    """Block B alone: its eight inside nodes go and its bricks become faces; block A keeps
    every brick and every node, the face the two share included."""
    geometry = _model()
    a, b = (int(geometry.group_id[list(geometry.group_name).index(n)]) for n in 'AB')
    made, report = surface(geometry, groups=[b])
    gone = set(geometry.node_id.tolist()) - set(made.node_id.tolist())
    xyz = dict(zip(geometry.node_id.tolist(), geometry.node_xyz.tolist(), strict=True))
    assert len(gone) == report['removed'] == 8
    assert all(3 < xyz[n][0] < 6 and 0 < xyz[n][1] < 3 and 0 < xyz[n][2] < 3 for n in gone)
    bricks = np.asarray(geometry.elem_type) == 115
    assert report['solids'] == int((bricks & (geometry.elem_group == b)).sum())
    kept_bricks = (np.asarray(made.elem_type) == 115) & (made.elem_group == a)
    assert int(kept_bricks.sum()) == int((bricks & (geometry.elem_group == a)).sum())
    assert not ((np.asarray(made.elem_type) == 115) & (made.elem_group == b)).any()
    assert surface(geometry, groups=[a])[1]['removed'] == 4


def test_a_mate_stays_unless_a_group_it_joins_is_reduced():
    project = Project('p')
    name = project.new_geometry('Part', unit='in')
    for k, (center, widths, label) in enumerate((((0, 0, 0), (4, 2, 1), 'base'),
                                                 ((1.5, 0, 1), (1, 2, 1), 'post'),
                                                 ((0, 5, 0), (1, 1, 1), 'side'))):
        solid = project.add_solid_block(name, center, widths, name=label, unit='in')
        project.mesh_solids(name, [solid], 0.5, unit='in', apart=k > 0)
    project.mate_surfaces(name, ['post', 'base'])
    geometry = project[name]
    group = {n: int(geometry.group_id[list(geometry.group_name).index(n)])
             for n in ('base', 'post', 'side')}
    assert len(surface(geometry, groups=[group['side']])[0].mates) == 1
    assert surface(geometry, groups=[group['post']])[0].mates == []
    assert surface(geometry)[0].mates == []


def test_groups_picked_are_checked():
    geometry = _model()
    project = _project(geometry, _shapes(geometry))
    plates = int(geometry.group_id[list(geometry.group_name).index('mid')])
    with pytest.raises(ValueError, match='Model has no element group 99'):
        project.surface_of('Model', groups=[99])
    with pytest.raises(ValueError, match=f'element group {plates} of Model holds no solid'):
        project.surface_of('Model', groups=[plates])


def test_groups_and_a_set_picked_give_both_cut_to_those_groups():
    geometry = _model()
    project = _project(geometry, _shapes(geometry))
    b = int(geometry.group_id[list(geometry.group_name).index('B')])
    done = project.remove_internal_nodes('Model', 'Modes', groups=[b])
    assert done['removed'] == 8 and done['dofs'] == (3 * 112, 3 * 104)
    assert project.object_group_of('Model surface') == project.object_group_of('Modes surface')
