import numpy as np
import pytest
from conftest import fixture_path

import hertzforge
from hertzforge.core.geometry import Geometry

PLATE_NPZ = fixture_path('plate', 'geometry.npz')

PLATE_EXO = fixture_path('plate', 'geometry.exo')

#: the survey display model: the modal run's nodes and its drawn lines
#: — element groups of two-node line elements with no properties, what a
#: traceline is since 2026-09-30; the meshed plate has faces instead
SURVEY_NPZ = fixture_path('plate', 'test_geometry.npz')


def test_import_without_units_is_unitless():
    """Sources that do not declare units import raw, for the user to define."""
    for path in (PLATE_NPZ, PLATE_EXO):
        geo = hertzforge.import_file(path)
        assert not geo.units_defined
        assert geo.length_unit is None
        lo, hi = geo.extent
        assert np.allclose(hi - lo, [0.3048, 0.3048, 0.0])  # raw file values


def test_define_units_converts_to_si():
    geo = hertzforge.import_file(PLATE_NPZ)
    geo.define_units('m')
    assert geo.units_defined
    lo, hi = geo.extent
    assert np.allclose(hi - lo, [0.3048, 0.3048, 0.0])


def test_define_units_reinterprets_not_rescales():
    """A wrong guess can be corrected without reimporting."""
    a = hertzforge.import_file(PLATE_NPZ)
    a.define_units('in')      # wrong guess
    a.define_units('m')       # corrected
    b = hertzforge.import_file(PLATE_NPZ, length_unit='m')
    assert np.allclose(a.node_xyz, b.node_xyz)


def test_import_sdynpy_npz():
    geo = hertzforge.import_file(PLATE_NPZ, length_unit='m')
    assert geo.num_nodes == 169
    assert not geo.drawn_lines(), 'the meshed plate draws faces'
    assert len(geo.elem_conn) == 144
    lo, hi = geo.extent
    assert np.allclose(hi - lo, [0.3048, 0.3048, 0.0])


def test_import_exodus():
    geo = hertzforge.import_file(PLATE_EXO, length_unit='m')
    assert geo.num_nodes == 169
    assert len(geo.elem_conn) == 144
    assert all(int(t) == 94 for t in geo.elem_type)  # quadshell4
    assert all(len(c) == 4 for c in geo.elem_conn)


def test_npz_and_exodus_agree():
    """Both exports of the same demo geometry must land on identical nodes."""
    a = hertzforge.import_file(PLATE_NPZ, length_unit='m')
    b = hertzforge.import_file(PLATE_EXO, length_unit='m')
    assert np.array_equal(a.node_id, b.node_id)
    assert np.allclose(a.node_xyz, b.node_xyz)


def test_length_unit_conversion_on_import():
    meters = hertzforge.import_file(PLATE_NPZ, length_unit='m')
    inches = hertzforge.import_file(PLATE_NPZ, length_unit='in')
    assert np.allclose(inches.node_xyz, meters.node_xyz * 0.0254)


def test_survey_display_import():
    geo = hertzforge.import_file(SURVEY_NPZ, length_unit='m')
    assert geo.num_nodes > 0
    lines = geo.drawn_lines()
    assert lines, 'the survey model is drawn lines'
    assert all(geo.is_drawn_line(line['group']) for line in lines)
    drawn = {line['group'] for line in lines}
    assert all(int(code) == 21 for code, group in zip(geo.elem_type, geo.elem_group)
               if int(group) in drawn), 'two-node beams'


def test_save_load_round_trip(tmp_path):
    geo = hertzforge.import_file(PLATE_EXO, length_unit='m')
    path = str(tmp_path / 'plate.hforge')
    geo.save(path)
    again = hertzforge.Geometry.load(path)
    assert again == geo


def test_native_import_dispatch(tmp_path):
    geo = hertzforge.import_file(PLATE_NPZ, length_unit='m')
    path = str(tmp_path / 'plate.hforge')
    hertzforge.save(geo, path)
    assert hertzforge.import_file(path) == geo


def test_validation_rejects_bad_connectivity():
    with pytest.raises(ValueError, match='unknown node ids'):
        hertzforge.Geometry(node_id=[1, 2], node_xyz=[[0, 0, 0], [1, 0, 0]],
                      elem_conn=[np.array([1, 99])])


def test_display_units():
    geo = hertzforge.import_file(PLATE_NPZ, length_unit='m')
    disp = hertzforge.IN_LBF_S.from_si(geo.node_xyz, 'length')
    assert disp[:, 0].max() == pytest.approx(12.0), 'a 12 inch plate'
    disp_mm = hertzforge.MMKS.from_si(geo.node_xyz, 'length')
    assert disp_mm[:, 0].max() == pytest.approx(304.8)


def test_unitless_geometry_is_not_converted_or_mislabeled():
    """A unit-less geometry must draw raw values and say units are undefined."""
    from hertzforge.drawing.viz.geometry import display_points

    geo = hertzforge.import_file(PLATE_NPZ)
    points, label = display_points(geo, hertzforge.IN_LBF_S)
    assert np.array_equal(points, geo.node_xyz)   # no scaling applied
    assert label == '[units undefined]'


def test_defined_geometry_converts_and_labels():
    from hertzforge.drawing.viz.geometry import display_points

    geo = hertzforge.import_file(PLATE_NPZ, length_unit='m')
    points, label = display_points(geo, hertzforge.IN_LBF_S)
    assert np.allclose(points, geo.node_xyz / 0.0254)
    assert label == '[in]'
    assert points[:, 0].max() == pytest.approx(12.0)


def test_delete_nodes_takes_referencing_entities_with_them():
    """An element naming a deleted node cannot survive."""
    geo = hertzforge.import_file(SURVEY_NPZ, length_unit='m')
    nodes_before = geo.num_nodes
    elements_before = len(geo.elem_conn)
    report = geo.delete_nodes([int(geo.node_id[0])])
    assert report['nodes'] == 1
    assert report['elements'] > 0
    assert geo.num_nodes == nodes_before - 1
    assert len(geo.elem_conn) == elements_before - report['elements']
    geo.validate()          # must still be self-consistent


def test_delete_elements_by_id():
    """By id, like every other group — an element's id names it here the
    same way it does in the file it came from."""
    geo = hertzforge.import_file(PLATE_EXO, length_unit='m')
    before = len(geo.elem_conn)
    doomed = [int(geo.elem_id[0]), int(geo.elem_id[5])]
    kept = [list(map(int, geo.elem_conn[i])) for i in range(before)
            if i not in (0, 5)]
    assert geo.delete_elements(doomed) == {'elements': 2}
    assert len(geo.elem_conn) == before - 2
    assert [list(map(int, c)) for c in geo.elem_conn] == kept
    assert len(geo.elem_id) == len(geo.elem_conn)
    assert doomed[0] not in geo.elem_id.tolist()


def test_an_id_that_is_not_there_is_ignored_not_an_error():
    """Deleting twice is not a failure, the same as for nodes."""
    geo = hertzforge.import_file(SURVEY_NPZ, length_unit='m')
    first = int(geo.elem_id[0])
    assert geo.delete_elements([first]) == {'elements': 1}
    assert geo.delete_elements([first]) == {'elements': 0}


def test_ids_that_other_data_points_at_must_be_unique():
    """Connectivity names nodes by id; a node names its systems by id."""
    identity = np.vstack([np.eye(3), np.zeros(3)])
    with pytest.raises(ValueError, match='duplicate coordinate system ids'):
        hertzforge.Geometry(node_id=[1, 2], node_xyz=np.zeros((2, 3)),
                      cs_id=[4, 4], cs_name=['', ''], cs_type=[0, 0],
                      cs_matrix=[identity, identity], length_unit='m')


def test_a_line_that_lifted_the_pen_is_one_block_of_several_runs():
    """A UNV trace line that lifts the pen arrives as one element group of
    two-node line elements holding its runs — and deleting the element group
    takes the whole thing, gaps and all. `drawn_lines` gives the runs
    back as they were (2026-09-30)."""
    geo = hertzforge.Geometry(node_id=[1, 2, 3, 4], node_xyz=np.zeros((4, 3)),
                                  length_unit='m')
    (group,) = geo.attach_drawn_lines([('frame', 3, [[1, 2], [3, 4]])])
    assert len(geo.elem_conn) == 2 and geo.is_drawn_line(group)
    assert geo.drawn_lines() == [{'group': group, 'name': 'frame',
                                  'color': 3, 'chains': [[1, 2], [3, 4]]}]
    assert geo.delete_groups([group]) == {'groups': 1, 'elements': 2,
                                          'nodes': 4}
    assert not geo.drawn_lines()


def test_a_run_of_beams_chains_back_into_its_line():
    """Four nodes in a row make three segments in one element group, read back
    as the one chain they were; an element group with a section is structure,
    not a drawn line."""
    from hertzforge.core.fem import GroupProperties, Material, Section

    geo = hertzforge.Geometry(node_id=[1, 2, 3, 4], node_xyz=np.zeros((4, 3)),
                                  length_unit='m')
    group = geo.add_beams([1, 2, 3, 4], color=2)
    assert [list(map(int, c)) for c in geo.elem_conn] == [[1, 2], [2, 3], [3, 4]]
    assert list(geo.elem_type) == [21, 21, 21]
    assert geo.drawn_lines()[0]['chains'] == [[1, 2, 3, 4]]
    geo.group_properties[group] = GroupProperties(
        Material('al', 70e9, 2700.0, 0.33),
        section=Section('rod', 1e-4, 1e-9, 1e-9, 2e-9))
    assert not geo.is_drawn_line(group) and not geo.drawn_lines()


def test_a_rigid_element_on_four_nodes_is_not_a_drawn_line(tmp_path):
    """A rigid element (122) joins however many nodes it was given, though
    its type entry says two: on four nodes it is not a line, and a UNV
    round trip keeps all four rather than writing the first two as a
    beam."""
    from hertzforge import io

    geo = hertzforge.Geometry(node_id=[1, 2, 3, 4],
                              node_xyz=[[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
                              length_unit='m')
    geo.add_element([1, 2, 3, 4], elem_type=122)
    assert not geo.is_drawn_line(int(geo.elem_group[0]))
    assert geo.drawn_lines() == []
    path = tmp_path / 'rigid.unv'
    io.export_file(geo, path, format='unv')
    back = hertzforge.import_file(str(path))
    assert back.elem_type.tolist() == [122]
    assert [list(map(int, c)) for c in back.elem_conn] == [[1, 2, 3, 4]]


def test_the_delete_methods_take_one_id_as_their_docstrings_say():
    """Each says 'int or sequence of int': a lone id deletes as a list of
    one does."""
    geo = hertzforge.import_file(PLATE_EXO, length_unit='m')
    node = int(geo.node_id[0])
    assert geo.delete_nodes(node)['nodes'] == 1
    element = int(geo.elem_id[0])
    assert geo.delete_elements(element) == {'elements': 1}
    assert geo.delete_elements(np.int64(geo.elem_id[0]), nodes=True)['elements'] == 1
    group = geo.add_group('spare')
    assert geo.delete_groups(group)['groups'] == 1
    cs = geo.add_coordinate_system(origin=[1.0, 0.0, 0.0], name='spare')
    assert geo.delete_coordinate_systems(cs)['coordinate_systems'] == 1
    geo.validate()


def test_an_element_is_not_put_in_an_empty_group_made_for_another_family():
    """An empty element group made for quads holds quads, as
    `move_elements` reads it: a beam is neither put in it by default nor
    accepted in it by name."""
    geo = hertzforge.Geometry(node_id=[1, 2, 3, 4], node_xyz=np.eye(4, 3),
                              length_unit='m')
    quads = geo.add_group('skin', family='quads')
    row = geo.add_element([1, 2])
    assert int(geo.elem_group[row]) != quads, 'the beam went in its own group'
    with pytest.raises(ValueError, match=f'element group {quads} holds quads'):
        geo.add_element([2, 3], group=quads)
    row = geo.add_element([1, 2, 3, 4])
    assert int(geo.elem_group[row]) == quads, 'a quad goes in the group made for it'


def test_many_elements_are_not_put_in_an_empty_group_made_for_another_family():
    """`add_elements` keeps the rule `add_element` keeps, and a refused call
    adds nothing."""
    geo = hertzforge.Geometry(node_id=[1, 2, 3, 4], node_xyz=np.eye(4, 3),
                              length_unit='m')
    quads = geo.add_group('skin', family='quads')
    with pytest.raises(ValueError, match=f'element group {quads} would hold beams and quads'):
        geo.add_elements([[1, 2], [2, 3]], [21, 21], [quads, quads])
    assert len(geo.elem_conn) == 0
    geo.add_elements([[1, 2, 3, 4]], [44], [quads])
    assert geo.elem_group.tolist() == [quads]


def test_a_quad8s_mesh_size_is_its_shortest_edge_not_a_bricks():
    """Align Meshes' reach reads a brick's middle edge from its first
    corner; a quad8 has eight nodes too, and is read by its shortest
    edge as every other element is."""
    xyz = [[0, 0, 0], [1, 0, 0], [2, 0, 0], [2, 1, 0], [2, 2, 0], [1, 2, 0], [0, 2, 0],
           [0, 1, 0]]
    geo = hertzforge.Geometry(node_id=range(1, 9), node_xyz=xyz, length_unit='m')
    geo.add_element(range(1, 9), elem_type=45)
    assert geo.node_spacing() == pytest.approx(1.0)
    assert geo.align_reach() == pytest.approx(0.5)


def test_geometries_of_different_size_are_unequal():
    """Two and three nodes, and one and two coordinate systems, raised a broadcast error in place
    of False."""
    two, three = (hertzforge.Geometry(node_id=range(1, n + 1), node_xyz=np.eye(3)[:n],
                                      length_unit='m') for n in (2, 3))
    assert two != three
    assert three != two
    turned = hertzforge.Geometry(node_id=range(1, 4), node_xyz=np.eye(3), length_unit='m',
                                 cs_id=[1, 2], cs_name=['a', 'b'], cs_type=[0, 0],
                                 cs_matrix=np.zeros((2, 4, 3)))
    assert turned != three


def test_equality_reads_what_a_native_save_keeps(tmp_path):
    """Two geometries alike but for an element group's name, properties
    or family, a part's solids, a mate, the view, a sensor's choice or
    the mass properties are not equal; one carrying all of those reads
    back equal from a native save."""
    import copy

    from hertzforge.core import mates, solids
    from hertzforge.core.fem import GroupProperties, Material, Section
    from hertzforge.core.geometry import View
    from hertzforge.core.rigid import MassProperties

    geo = hertzforge.import_file(PLATE_EXO, length_unit='m')
    group = int(geo.group_id[0])
    geo.group_name[0] = 'plate'
    geo.group_properties[group] = GroupProperties(
        Material('al', 70e9, 2700.0, 0.33), thickness=0.003)
    beams = geo.add_group('frame', family='beams')
    geo.group_properties[beams] = GroupProperties(
        Material('al', 70e9, 2700.0, 0.33), section=Section('rod', 1e-4, 1e-9, 1e-9, 2e-9))
    block = solids.add_block(geo, (0, 0, 0), (0.1, 0.1, 0.1), name='block')
    geo.group_solids[group] = (block,)
    nodes = geo.node_id.tolist()
    mates.add(geo, (group, group), nodes[:2], nodes[2:4], name='seam')
    geo.view = View(eye=(0, -1, 0))
    geo.sensor_choices = {'A1': {'node': nodes[0]}}
    geo.blank_xyz = {nodes[1]: 'xyz'}
    geo.mass_properties = MassProperties((0.0, 0.0, 0.1))

    changes = [lambda g: g.group_name.__setitem__(0, 'other'),
               lambda g: g.group_properties.pop(group),
               lambda g: g.group_family.clear(),
               lambda g: g.group_solids.clear(),
               lambda g: g.solids.clear(),
               lambda g: g.mates.clear(),
               lambda g: setattr(g, 'view', None),
               lambda g: g.sensor_choices.clear(),
               lambda g: g.blank_xyz.clear(),
               lambda g: setattr(g, 'mass_properties', None)]
    for change in changes:
        other = copy.deepcopy(geo)
        change(other)
        assert other != geo

    path = str(tmp_path / 'kept.hforge')
    geo.save(path)
    assert hertzforge.Geometry.load(path) == geo


def _blanked():
    geo = hertzforge.Geometry(node_id=[1, 2, 3], node_xyz=[[0, 0, 0], [0, 0, 0], [1, 2, 3]],
                              length_unit='m')
    geo.blank_xyz = {1: 'xyz', 2: 'xyz'}
    return geo


def test_a_node_has_a_position_once_none_of_its_coordinates_is_blank():
    geo = _blanked()
    geo.set_node_coordinate(0, 0, 0.0)
    geo.set_node_coordinate(0, 2, 0.5)
    assert geo.blank_xyz[1] == 'y' and geo.without_position() == [1, 2]
    geo.set_node_coordinate(0, 1, 0.25)
    assert geo.without_position() == [2]
    assert geo.node_xyz[0].tolist() == [0.0, 0.25, 0.5]
    geo.nodes[1].xyz = [0.0, 0.1, 0.0]
    assert geo.without_position() == []
    geo.set_node_coordinate(2, 1, None)
    assert geo.without_position() == [3] and geo.node_xyz[2].tolist() == [1.0, 2.0, 3.0]
    geo.set_node_local_xyz(2, [4, 5, 6])
    assert geo.without_position() == []


def test_a_radius_cleared_leaves_the_angle_as_it_was():
    geo = hertzforge.Geometry(node_id=[1], node_xyz=[[0, 0, 0]], length_unit='m')
    geo.set_node_placement(0, geo.add_coordinate_system(cs_type=1))
    geo.set_node_local_xyz(0, [2.0, 30.0, 1.0])
    geo.set_node_coordinate(0, 0, None)
    assert geo.blank_xyz == {1: 'x'}
    geo.set_node_coordinate(0, 0, 3.0)
    assert geo.without_position() == []
    np.testing.assert_allclose(geo.node_local_xyz()[0], [3.0, 30.0, 1.0])


def test_blank_coordinates_follow_the_ids_of_their_nodes():
    geo = _blanked()
    geo.renumber_node(0, 9)
    assert geo.blank_xyz == {2: 'xyz', 9: 'xyz'}
    geo.delete_nodes([9])
    assert geo.blank_xyz == {2: 'xyz'}


def test_a_merge_and_a_copy_keep_blank_coordinates():
    import copy

    from hertzforge.core.merge import merge

    other = hertzforge.Geometry(node_id=[11, 12], node_xyz=[[0, 0, 0], [0, 1, 0]],
                                length_unit='m')
    assert merge([_blanked(), other]).blank_xyz == {1: 'xyz', 2: 'xyz'}
    assert copy.deepcopy(_blanked()).blank_xyz == {1: 'xyz', 2: 'xyz'}


def test_nodes_with_blank_coordinates_are_not_merged_for_being_drawn_at_one_point():
    geo = _blanked()
    assert geo.coincident_nodes(1e-6) == {}
    geo.blank_xyz.clear()
    assert geo.coincident_nodes(1e-6) == {2: 1}


def test_a_file_with_no_blank_coordinates_kept_opens_with_none(tmp_path):
    import h5py

    path = str(tmp_path / 'older.hforge')
    _blanked().save(path)
    assert hertzforge.Geometry.load(path).blank_xyz == {1: 'xyz', 2: 'xyz'}
    with h5py.File(path, 'a') as f:
        holder = next(g for g in f.values() if 'blank_xyz' in g.attrs)
        del holder.attrs['blank_xyz']
    assert hertzforge.Geometry.load(path).blank_xyz == {}


def test_delete_coordinate_system_reassigns_its_nodes():
    identity = np.vstack([np.eye(3), np.zeros(3)])
    geo = hertzforge.Geometry(node_id=[1, 2], node_xyz=[[0, 0, 0], [1, 0, 0]],
                        node_def_cs=[1, 9], node_disp_cs=[9, 9],
                        cs_id=[1, 9], cs_name=['', 'extra'], cs_type=[0, 0],
                        cs_matrix=[identity, identity], length_unit='m')
    report = geo.delete_coordinate_systems([9])
    assert report['coordinate_systems'] == 1
    assert report['nodes_reassigned'] == 3
    assert set(geo.node_def_cs.tolist()) == {1}
    assert set(geo.node_disp_cs.tolist()) == {1}


def test_the_last_coordinate_system_cannot_be_deleted():
    geo = hertzforge.import_file(PLATE_NPZ, length_unit='m')
    with pytest.raises(ValueError, match='at least one coordinate system'):
        geo.delete_coordinate_systems(geo.cs_id.tolist())


def test_deleting_nothing_is_harmless():
    geo = hertzforge.import_file(PLATE_NPZ, length_unit='m')
    assert geo.delete_nodes([999999])['nodes'] == 0
    assert geo.num_nodes == 169


def test_add_node_and_coordinate_system():
    geo = hertzforge.import_file(PLATE_EXO, length_unit='m')
    nodes = geo.num_nodes
    new_id = geo.add_node([0.5, 0.25, 0.0])
    assert new_id == int(geo.node_id[:-1].max()) + 1
    assert geo.num_nodes == nodes + 1
    cs_id = geo.add_coordinate_system(origin=[1.0, 0.0, 0.0], name='shaker')
    assert geo.cs_name[-1] == 'shaker'
    assert np.allclose(geo.cs_matrix[-1][3], [1.0, 0.0, 0.0])
    assert cs_id not in geo.cs_id[:-1]
    geo.validate()


def test_element_type_follows_the_node_count():
    geo = hertzforge.import_file(PLATE_EXO, length_unit='m')
    for nodes, expected in [([101, 102], 21), ([101, 102, 103], 41),
                            ([101, 102, 103, 104], 44)]:
        geo.add_element(nodes)
        assert int(geo.elem_type[-1]) == expected
    with pytest.raises(ValueError, match='no default element type for 5 nodes'):
        geo.add_element([101, 102, 103, 104, 105])   # no default for five
    geo.validate()


def test_added_entities_must_reference_real_nodes():
    geo = hertzforge.import_file(PLATE_EXO, length_unit='m')
    with pytest.raises(ValueError, match='unknown nodes'):
        geo.add_beams([101, 999999])
    with pytest.raises(ValueError, match='unknown nodes'):
        geo.add_element([101, 999999, 103])


def test_a_line_needs_two_nodes():
    geo = hertzforge.import_file(PLATE_EXO, length_unit='m')
    with pytest.raises(ValueError, match='a line needs at least two nodes'):
        geo.add_beams([101])


def test_renumbering_a_node_carries_its_connectivity_across():
    geo = hertzforge.import_file(PLATE_EXO, length_unit='m')
    old = int(geo.node_id[0])
    holders = [i for i, conn in enumerate(geo.elem_conn)
               if old in [int(n) for n in conn]]
    assert holders, 'the plate should have elements on its first node'

    geo.renumber_node(0, 9999)
    assert int(geo.node_id[0]) == 9999
    for i in holders:
        assert 9999 in [int(n) for n in geo.elem_conn[i]]
        assert old not in [int(n) for n in geo.elem_conn[i]]
    geo.validate()


def test_a_node_cannot_take_an_id_another_node_holds():
    geo = hertzforge.import_file(PLATE_EXO, length_unit='m')
    with pytest.raises(ValueError, match='already exists'):
        geo.renumber_node(0, int(geo.node_id[1]))
    assert int(geo.node_id[0]) != int(geo.node_id[1])


def test_renumbering_a_coordinate_system_repoints_its_nodes():
    geo = hertzforge.import_file(PLATE_EXO, length_unit='m')
    old = int(geo.cs_id[0])
    users = geo.node_def_cs == old
    assert users.any()

    geo.renumber_coordinate_system(0, 42)
    assert int(geo.cs_id[0]) == 42
    assert (geo.node_def_cs[users] == 42).all()
    assert not (geo.node_disp_cs == old).any()


def test_the_plate_ships_fully_meshed():
    """The demonstration article is quads throughout — its drawing and
    its structure are the same 144 elements."""
    geo = hertzforge.import_file(PLATE_NPZ)
    assert len(geo.elem_conn) == 144, 'a 12 x 12 mesh of quads'
    assert all(len(conn) == 4 for conn in geo.elem_conn)
    assert {int(code) for code in geo.elem_type} == {44}, 'quad elements'
    geo.validate()


def test_a_geometry_declaration_can_be_withdrawn():
    import numpy as np

    geometry = hertzforge.import_file(PLATE_NPZ)
    raw = geometry.node_xyz.copy()
    raw_origins = geometry.cs_matrix[:, 3, :].copy()
    geometry.define_units('in')
    assert geometry.units_defined
    geometry.undefine_units()
    assert not geometry.units_defined and geometry.length_unit is None
    assert np.allclose(geometry.node_xyz, raw)
    assert np.allclose(geometry.cs_matrix[:, 3, :], raw_origins), \
        'coordinate system origins come back too'


def test_an_id_must_be_a_whole_number():
    """`1.7` is not node 1 with a rounding error — it is a caller who
    computed an id, and truncating it quietly is how that becomes
    somebody else's afternoon three weeks later."""
    from hertzforge.core.geometry import Geometry

    xyz = [[0, 0, 0], [1, 0, 0], [2, 0, 0]]
    with pytest.raises(ValueError, match='whole numbers'):
        Geometry(node_id=[1.7, 2.9, 3.1], node_xyz=xyz)
    with pytest.raises(ValueError, match='whole numbers'):
        Geometry(node_id=[1, 2, 3], node_xyz=xyz,
                 elem_conn=[[1, 2, 3]], elem_type=[41], elem_id=[2.5])
    # a whole number that arrived as a float is still a whole number
    assert list(Geometry(node_id=[1.0, 2.0, 3.0], node_xyz=xyz).node_id) \
        == [1, 2, 3]


def test_an_id_may_arrive_as_text_because_every_format_writes_it_that_way():
    from hertzforge.core.geometry import Geometry

    xyz = [[0, 0, 0], [1, 0, 0], [2, 0, 0]]
    geometry = Geometry(node_id=['1', '2', '3'], node_xyz=xyz)
    assert list(geometry.node_id) == [1, 2, 3]
    assert geometry.node_id.dtype == np.int64, 'stored as the type it claims'
    with pytest.raises(ValueError, match='whole numbers'):
        Geometry(node_id=['x', 'y', 'z'], node_xyz=xyz)


def test_a_duplicate_id_says_which_one():
    """The old message named the kind and left you to find it in four
    hundred nodes."""
    from hertzforge.core.geometry import Geometry

    xyz = [[0, 0, 0], [1, 0, 0], [2, 0, 0]]
    with pytest.raises(ValueError, match='duplicate node ids: 7'):
        Geometry(node_id=[7, 7, 9], node_xyz=xyz)


def test_element_ids_are_still_allowed_to_repeat():
    """Deliberate: nothing refers to them."""
    from hertzforge.core.geometry import Geometry

    xyz = [[0, 0, 0], [1, 0, 0], [2, 0, 0]]
    geometry = Geometry(node_id=[1, 2, 3], node_xyz=xyz,
                        elem_conn=[[1, 2], [2, 3]], elem_id=[4, 4],
                        elem_type=[21, 21])
    assert list(geometry.elem_id) == [4, 4]


def test_a_mixed_block_is_split_by_family_on_arrival():
    """One element group, one family (2026-09-30): a source with no element groups lands
    every element in one, and the element group is split so each family has
    its own, named for it beside the old name."""
    from hertzforge.core.geometry import Geometry, element_family

    xyz = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]]
    geometry = Geometry(node_id=[1, 2, 3, 4], node_xyz=xyz,
                        elem_conn=[[1, 2, 3, 4], [1, 2, 3], [1, 2]],
                        elem_type=[44, 41, 21], group_id=[1], group_name=['part'])
    assert not geometry.mixed_groups()
    assert sorted(geometry.group_name) == ['part', 'part beams', 'part triangles']
    for code, group in zip(geometry.elem_type, geometry.elem_group):
        row = list(geometry.group_id).index(int(group))
        assert element_family(int(code)) in ('quads', geometry.group_name[row].split()[-1])
    with pytest.raises(ValueError, match='holds quads'):
        geometry.add_element([1, 2], group=1)


def _framed_geometry():
    """Node 101 measured in a frame turned 30° about Z, node 102 in the
    global one, node 103 in a cylindrical one."""
    c, s = np.cos(np.radians(30.0)), np.sin(np.radians(30.0))
    turned = [[c, s, 0.0], [-s, c, 0.0], [0.0, 0.0, 1.0], [0.0, 0.0, 0.0]]
    identity = [[1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0], [0, 0, 0]]
    return hertzforge.Geometry(
        node_id=[101, 102, 103], node_xyz=np.zeros((3, 3)),
        node_disp_cs=[2, 1, 3], cs_id=[1, 2, 3], cs_name=['', '', ''],
        cs_type=[0, 0, 1], cs_matrix=[identity, turned, identity])


def test_a_dofs_direction_reads_through_its_nodes_frame():
    """'101X+' at a node measured in a turned frame is not global X: the
    report's grid reads which global axis a channel is nearest and how
    far off (Brandon, 2026-09-19)."""
    geometry = _framed_geometry()
    c, s = np.cos(np.radians(30.0)), np.sin(np.radians(30.0))
    assert np.allclose(geometry.dof_direction('101X+'), [c, s, 0.0])
    assert np.allclose(geometry.dof_direction('101Y-'), [s, -c, 0.0])
    assert np.allclose(geometry.dof_direction('101RZ+'), [0.0, 0.0, 1.0]), \
        'a rotational DOF points along its axis'
    assert np.allclose(geometry.dof_direction('102Z+'), [0.0, 0.0, 1.0])
    assert geometry.dof_direction('103X+') is not None, \
        'a cylindrical frame is read at the node (tests/test_curvilinear_systems.py)'
    assert geometry.dof_direction('999X+') is None, 'no such node'
    assert geometry.dof_direction('101') is None, 'no axis'
    bare = hertzforge.Geometry(node_id=[7], node_xyz=[[0, 0, 0]])
    assert np.allclose(bare.dof_direction('7Y+'), [0.0, 1.0, 0.0]), \
        'a geometry with only the default frame measures in the global one'


def test_node_index_refuses_an_id_the_geometry_lacks():
    # searchsorted answers where a missing id would go, which is some
    # other node's row (15 lands on 20's) or one past the end (40)
    g = Geometry(np.array([10, 30, 20]), np.zeros((3, 3)))
    assert g.node_index([20, 10]).tolist() == [2, 0]
    for missing in ([15], [40], [10, 99]):
        with pytest.raises(KeyError, match=str(missing[-1])):
            g.node_index(missing)


@pytest.mark.parametrize('fmt', ['sdynpy_geometry', 'unv', 'escdf', 'nastran',
                                 'exodus', 'matlab'])
def test_a_geometry_with_drawn_lines_saves_and_reads_back(tmp_path, fmt):
    """`drawn_lines` names its element group 'group' since blocks became
    element groups (2026-10-08); the sdynpy, UNV and ESCDF writers still
    asked for 'block' and raised KeyError on any geometry with
    tracelines (Brandon, 2026-10-16). No test saved one."""
    from hertzforge import io

    geo = hertzforge.import_file(SURVEY_NPZ)
    assert geo.drawn_lines(), 'the survey model is drawn lines'
    suffix = next(e.suffix for e in io.exporters(geo) if e.name == fmt)
    path = tmp_path / f'survey{suffix}'
    io.export_file(geo, path, format=fmt)
    back = hertzforge.import_file(str(path))
    if isinstance(back, dict):
        back = next(obj for obj in back.values() if hasattr(obj, 'node_id'))
    assert sorted(back.node_id.tolist()) == sorted(geo.node_id.tolist())
    if fmt in ('sdynpy_geometry', 'unv', 'escdf'):
        assert sum(len(line['chains']) for line in back.drawn_lines()) == \
            sum(len(line['chains']) for line in geo.drawn_lines()), \
            'every run of every drawn line comes back'


def test_a_set_of_points_has_the_extent_of_its_farthest_from_the_mean():
    from hertzforge.core.geometry import point_extent

    assert point_extent([[0, 0, 0], [2, 0, 0]]) == pytest.approx(1.0)
    assert point_extent([[0, 0, 0], [0, 6, 0], [0, 0, 0]]) == pytest.approx(4.0)
    # none, or all at one place, is 1, so a length scaled by it is never zero
    assert point_extent(np.zeros((0, 3))) == 1.0
    assert point_extent([[3, 4, 5]]) == 1.0
