"""A geometry's bare and measured nodes drawn as point layers."""

import numpy as np

from hertzforge import Project
from hertzforge.core.geometry import Geometry
from hertzforge.io.point_files import points_geometry
from hertzforge.service import scans, show

from .conftest import wire_views


def _project():
    project = Project()
    rng = np.random.default_rng(3)
    project.add('Cloud', points_geometry(rng.uniform(0, 100, (9000, 3)) * [1, 1, 0.05]))
    project.add('Probed', points_geometry(
        [[10, 0, 5], [10, 4, 5], [10, 2, 9], [0, 12, 5], [50, 50, 2]],
        length_unit='mm', features=['31_1', '31_2'], feature_of=[0, 0, 0, 1, -1]))
    return project


def test_measured_points_are_drawn_in_their_features_colors(validate):
    project = _project()
    (view,) = show.show(project, ['Probed'], {}, None)['views']
    wire, arrays = wire_views([view], validate)
    assert wire['views'][0]['points'][0]['xyz']['$array'] in arrays
    assert view['view'] == 'shape3d' and view['unit'] == 'm' and len(view['nodes']) == 5
    (layer,) = view['points']
    assert layer['xyz'].dtype == np.float32 and layer['xyz'].shape == (5, 3)
    assert layer['colors'].dtype == np.uint8 and layer['size'] == scans.PROBED_SIZE
    np.testing.assert_allclose(layer['xyz'][2], [0.010, 0.002, 0.009], rtol=1e-6)
    # a feature's points share a color, another feature's differ, a point in none is gray
    colors = layer['colors']
    assert (colors[0] == colors[1]).all() and (colors[0] != colors[3]).any()
    assert tuple(colors[4]) == scans.BARE_COLOR


def test_a_cloud_is_colored_by_height_along_its_thin_axis():
    project = _project()
    (view,) = show.show(project, ['Cloud'], {}, None)['views']
    (layer,) = view['points']
    assert view['unit'] == 'undefined' and layer['size'] == scans.CLOUD_SIZE
    height = project['Cloud'].node_xyz[:, 2]
    low, high = layer['colors'][np.argmin(height)], layer['colors'][np.argmax(height)]
    assert tuple(low) == (68, 1, 84) and tuple(high) == (253, 231, 37)


def test_two_geometries_shown_together_keep_their_points():
    project = _project()
    (view,) = show.show(project, ['Cloud', 'Probed'], {}, None)['views']
    assert [len(layer['xyz']) for layer in view['points']] == [9000, 5]


def test_only_nodes_no_line_face_or_solid_uses_are_points():
    """A node on a beam is drawn by the beam; a brick's inside node is
    used by the brick though only its skin is drawn; a node alone is a
    point."""
    corners = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]]
    geometry = Geometry(node_id=np.arange(1, 12),
                        node_xyz=[*corners, [3, 0, 0], [4, 0, 0], [5, 5, 5]], length_unit='m')
    geometry.add_beams([9, 10])
    geometry.add_element(list(range(1, 9)), elem_type=115)
    assert scans.undrawn_rows(geometry).tolist() == [10]
    project = Project()
    project.add('Model', geometry)
    (view,) = show.show(project, ['Model'], {}, None)['views']
    (layer,) = view['points']
    np.testing.assert_allclose(layer['xyz'], [[5, 5, 5]])
    assert tuple(layer['colors'][0]) == scans.BARE_COLOR
    # every node on an element: no layer at all
    plain = Geometry(node_id=[1, 2], node_xyz=[[0, 0, 0], [1, 0, 0]], length_unit='m')
    plain.add_beams([1, 2])
    assert scans.layers(plain) == ([], '')


def test_a_large_cloud_is_drawn_every_nth_point(monkeypatch):
    monkeypatch.setattr(scans, 'DRAWN_POINTS', 4000)
    project = _project()
    shown = show.show(project, ['Cloud'], {}, None)
    assert len(shown['views'][0]['points'][0]['xyz']) == 3000
    assert shown['views'][0]['note'] == 'every 3th point of 9,000 is drawn'


def test_points_are_in_the_display_unit_with_the_nodes():
    """The points travel in the unit the nodes travel in: both in inches
    under an inch system, not the nodes in inches and the points in meters."""
    from hertzforge.service import display_units

    project = _project()
    (view,) = show.show(project, ['Probed'], {}, None)['views']
    inch = next(name for name in display_units.systems() if name.startswith('in'))
    display_units.convert([view], inch)
    assert view['unit'] == 'in'
    np.testing.assert_allclose(view['points'][0]['xyz'], view['nodes'], rtol=1e-6)
    np.testing.assert_allclose(view['nodes'][2], np.array([10, 2, 9]) / 25.4, rtol=1e-6)


def test_a_node_no_element_draws_is_numbered_with_the_rest():
    """A measured geometry with four nodes joined by beams and six alone: every node reaches the
    view with its id, so Node Numbers writes them all. The loose ones come after the drawn
    ones, so the lines still join the nodes they did."""
    geometry = Geometry(node_id=[7, 1, 2, 3, 4, 5, 6, 8, 9, 10],
                        node_xyz=[[float(k), 0, k % 3] for k in range(10)], length_unit='m')
    geometry.add_beams([1, 2, 3, 4])
    project = Project()
    project.add('Measured', geometry)
    (view,) = show.show(project, ['Measured'], {}, None)['views']
    ids = [int(i) for i in view['node_ids']]
    assert sorted(ids) == list(range(1, 11))
    assert ids[:4] == [1, 2, 3, 4]
    joined = sorted(tuple(sorted(ids[r] for r in pair)) for pair in np.asarray(view['lines']).reshape(-1, 2))
    assert joined == [(1, 2), (2, 3), (3, 4)]
    np.testing.assert_allclose(np.asarray(view['nodes'])[ids.index(7)], [0, 0, 0])
    np.testing.assert_allclose(np.asarray(view['nodes'])[ids.index(10)], [9, 0, 0])


def test_a_cloud_beside_a_mesh_is_not_sent_as_numbered_nodes():
    """Past `PROBED_POINTS` loose nodes are a scan, drawn as points only: projecting each of them
    every frame for a number no one can read is not done."""
    rng = np.random.default_rng(5)
    count = scans.PROBED_POINTS + 10
    geometry = Geometry(node_id=np.arange(1, count + 3), node_xyz=rng.uniform(0, 1, (count + 2, 3)),
                        length_unit='m')
    geometry.add_beams([1, 2])
    project = Project()
    project.add('Scan', geometry)
    (view,) = show.show(project, ['Scan'], {}, None)['views']
    assert [int(i) for i in view['node_ids']] == [1, 2]
    assert len(view['points'][0]['xyz']) == count


def _measured_with_motion():
    """Four nodes joined by beams and six alone, a mode and a time history measured at node 2
    on a beam and node 9 alone."""
    from hertzforge.core.data import TimeHistory
    from hertzforge.core.shapes import ShapeSet

    geometry = Geometry(node_id=[7, 1, 2, 3, 4, 5, 6, 8, 9, 10],
                        node_xyz=[[float(k), 0, k % 3] for k in range(10)], length_unit='m')
    geometry.add_beams([1, 2, 3, 4])
    project = Project()
    project.add('Measured', geometry)
    project.add('Modes', ShapeSet([5.0], [0.0], ['2Z+', '9Z+'], [[1.0, 2.0]]))
    time = np.arange(8) / 100.0
    project.add('Run', TimeHistory(time, np.vstack([np.sin(30 * time), 2 * np.sin(30 * time)]),
                                   ['2Z+', '9Z+'], ordinate_dim='length'))
    return project


def test_a_mode_moves_the_nodes_no_element_uses():
    """A mode on the geometry sends every node, so node 9, alone, is numbered and moves with
    it; the beams still join the nodes they did."""
    (view,) = show.show(_measured_with_motion(), ['Measured', 'Modes'], {}, None)['views']
    ids = [int(i) for i in view['node_ids']]
    assert sorted(ids) == list(range(1, 11)) and ids[:4] == [1, 2, 3, 4]
    shape = np.asarray(view['modes'][0]['shape']).reshape(len(ids), 3)
    np.testing.assert_allclose(shape[ids.index(9)], [0, 0, 2])
    np.testing.assert_allclose(shape[ids.index(2)], [0, 0, 1])
    joined = sorted(tuple(sorted(ids[r] for r in pair)) for pair in np.asarray(view['lines']).reshape(-1, 2))
    assert joined == [(1, 2), (2, 3), (3, 4)]


def test_a_time_history_moves_the_nodes_no_element_uses():
    """A time history played on the geometry moves node 9, alone, as well as node 2 on a beam."""
    stage = next(v for v in show.show(_measured_with_motion(), ['Measured', 'Run'], {}, None)['views']
                 if v['view'] == 'shape3d')
    ids = [int(i) for i in stage['node_ids']]
    assert sorted(ids) == list(range(1, 11))
    moved = sorted(ids[int(r)] for r in stage['motion']['node'])
    assert moved == [2, 9]
