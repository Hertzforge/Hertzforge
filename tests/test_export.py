"""Anything hertzforge can read, it can write — and reading it back agrees.

Round trips are the point of these tests: an exporter that writes a file
nobody can read again is worse than no exporter.
"""

import pathlib

import numpy as np
import pytest
from conftest import fixture_path

import hertzforge
from hertzforge.io.exporters import keeps_comments


def plate(name):
    return fixture_path('plate', name)


def survey(name):
    return fixture_path('plate', name)


DATA_FILES = [
    ('frfs.npz', {'response_unit': 'm/s**2', 'reference_unit': 'N'}),
    ('time.npz', {'ordinate_unit': 'm/s**2'}),
    ('psd.npz', {'ordinate_unit': 'm/s**2'}),
    ('spectrum.npz', {'ordinate_unit': 'm/s**2'}),
]


def same_geometry(a, b, elements=True, tracelines=True):
    assert np.array_equal(a.node_id, b.node_id)
    assert np.allclose(a.node_xyz, b.node_xyz)
    if tracelines:
        # the drawn lines, as their runs: a format that keeps lines
        # apart from elements writes them after the elements, so the
        # element order may differ while the lines are the same
        ours = sorted(tuple(map(tuple, line['chains']))
                      for line in a.drawn_lines())
        theirs = sorted(tuple(map(tuple, line['chains']))
                        for line in b.drawn_lines())
        assert ours == theirs
    if elements and a.drawn_lines():
        ours = sorted((int(t), tuple(int(n) for n in c))
                      for t, c in zip(a.elem_type, a.elem_conn))
        theirs = sorted((int(t), tuple(int(n) for n in c))
                        for t, c in zip(b.elem_type, b.elem_conn))
        assert ours == theirs
        return
    if elements:
        assert np.array_equal(np.asarray(a.elem_type, dtype=int),
                              np.asarray(b.elem_type, dtype=int))
        assert all(np.array_equal(x, y)
                   for x, y in zip(a.elem_conn, b.elem_conn))
    b.validate()


def test_every_object_type_has_somewhere_to_go():
    geometry = hertzforge.import_file(survey('geometry.npz'))
    shapes = hertzforge.import_file(survey('shapes.npy'))
    data = hertzforge.import_file(plate('frfs.npz'))
    for obj in (geometry, shapes, data):
        assert hertzforge.io.exporters(obj), f'{type(obj).__name__} cannot be written'


def test_an_exporter_says_what_it_cannot_take():
    data = hertzforge.import_file(plate('frfs.npz'))
    with pytest.raises(ValueError, match='exodus cannot write'):
        hertzforge.export_file(data, '/tmp/unused.exo', format='exodus')


def test_an_unknown_suffix_names_the_ones_that_would_work(tmp_path):
    shapes = hertzforge.import_file(survey('shapes.npy'))
    with pytest.raises(ValueError, match='sdynpy_shapes'):
        hertzforge.export_file(shapes, str(tmp_path / 'shapes.nonsense'))


def _one_of_each():
    from hertzforge.core.data import Frf, Specification, TimeHistory
    from hertzforge.core.shapes import ShapeSet

    f = np.arange(1.0, 20.0)
    return {
        'geometry': hertzforge.Geometry(node_id=[1, 2, 3, 4], node_xyz=[
            [0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], elem_id=[1], elem_type=[94],
            elem_conn=[[1, 2, 3, 4]]),
        'shapes': ShapeSet([10.0], [0.01], ['1X+', '2X+'], [[1.0, 2.0]], mass_unit='kg'),
        'frf': Frf(f, np.ones((1, 19), complex), response_dof=['1X+'], reference_dof=['2X+'],
                   ordinate_dim='acceleration/force'),
        'time': TimeHistory(np.arange(200) / 100.0, np.ones((1, 200)), response_dof=['1X+'],
                            ordinate_dim='acceleration'),
        'specification': Specification(f, np.ones((1, 19)), response_dof=['1X+'],
                                       ordinate_dim='acceleration**2/frequency')}


@pytest.mark.parametrize('kind', ['geometry', 'shapes', 'frf', 'time', 'specification'])
def test_a_suffix_in_capitals_picks_the_format_and_the_file_keeps_its_name(tmp_path, kind):
    """`A.UNV` was refused for its suffix, and `A.MAT` became `A.MAT.mat`; NumPy adds a second
    suffix to a path in capitals by itself."""
    obj = _one_of_each()[kind]
    written = 0
    for exporter in hertzforge.io.exporters(obj):
        if exporter.name == 'exodus' and kind != 'geometry':
            continue  # it needs a geometry beside the data
        folder = tmp_path / exporter.name
        folder.mkdir()
        name = 'A' + exporter.suffix.upper()
        hertzforge.export_file(obj, str(folder / name))
        assert [each.name for each in folder.iterdir()] == [name], exporter.name
        assert keeps_comments(obj, name) == keeps_comments(obj, name.lower())
        if exporter.suffix != '.csv':  # delimited text states no unit an import could go by
            assert hertzforge.import_file(str(folder / name)) is not None, exporter.name
        written += 1
    assert written >= 4


def test_a_project_file_in_capitals_keeps_its_name(tmp_path):
    """`RUN.HFORGE` was saved as `RUN.HFORGE.hforge`, `RUN.MAT` as `RUN.MAT.hforge`, and
    `RUN.VDYN` was written where `RUN.vdyn` is refused."""
    project = hertzforge.Project('p')
    project.add('H', _one_of_each()['frf'])
    for name in ('RUN.HFORGE', 'RUN.MAT', 'RUN.H5', 'RUN.HDF5'):
        folder = tmp_path / name
        folder.mkdir()
        assert project.save(str(folder / name)) == str(folder / name)
        assert [each.name for each in folder.iterdir()] == [name]
        back = hertzforge.Project.open(str(folder / name))
        assert np.allclose(back['H'].ordinate, project['H'].ordinate)
    hertzforge.save(project['H'], str(tmp_path / 'H.HFORGE'))
    assert 'H.HFORGE' in [each.name for each in tmp_path.iterdir()]
    for save in (project.save, project.save_copy, lambda path: hertzforge.save(project['H'], path)):
        with pytest.raises(ValueError, match='Hertzforge saves .hforge files'):
            save(str(tmp_path / 'RUN.VDYN'))
    project.import_file(str(tmp_path / 'H.HFORGE'))
    assert project.left_out_of('x.H5') == project.left_out_of('x.h5') != []


def test_rattlesnake_is_read_only():
    """Its files record a controller run hertzforge was never part of."""
    assert any(i.name == 'rattlesnake' for i in hertzforge.io.importers())
    assert not any(e.name == 'rattlesnake' for e in hertzforge.io.exporters())


def test_geometry_round_trips_through_sdynpy_npz(tmp_path):
    source = hertzforge.import_file(survey('geometry.npz'))
    path = str(tmp_path / 'out.npz')
    hertzforge.export_file(source, path, format='sdynpy_geometry')
    same_geometry(source, hertzforge.import_file(path))


def test_geometry_keeps_its_coordinate_systems_through_sdynpy(tmp_path):
    source = hertzforge.import_file(survey('geometry.npz'))
    source.add_coordinate_system(origin=[0.1, 0.0, 0.0], name='second')
    source.add_coordinate_system(origin=[0.0, 0.1, 0.0], name='third')
    source.cs_type[:] = [0, 1, 2]
    path = str(tmp_path / 'cs.npz')
    hertzforge.export_file(source, path, format='sdynpy_geometry')
    back = hertzforge.import_file(path)
    assert np.array_equal(source.cs_id, back.cs_id)
    assert np.array_equal(source.cs_type, back.cs_type)
    assert np.allclose(source.cs_matrix, back.cs_matrix)


@pytest.mark.parametrize(('name', 'units'), DATA_FILES)
def test_data_round_trips_through_sdynpy_npz(tmp_path, name, units):
    source = hertzforge.import_file(plate(name), **units)
    path = str(tmp_path / 'out.npz')
    hertzforge.export_file(source, path, format='sdynpy_data')
    back = hertzforge.import_file(path, **units)
    assert type(back) is type(source)
    assert back.num_records == source.num_records
    assert np.allclose(back.abscissa, source.abscissa)
    assert np.allclose(back.ordinate, source.ordinate)
    assert back.response_dof == source.response_dof
    assert back.reference_dof == source.reference_dof


def test_shapes_round_trip_through_sdynpy_npy(tmp_path):
    source = hertzforge.import_file(survey('shapes.npy'), mass_unit='kg')
    path = str(tmp_path / 'out.npy')
    hertzforge.export_file(source, path, format='sdynpy_shapes')
    back = hertzforge.import_file(path, mass_unit='kg')
    assert back.num_shapes == source.num_shapes
    assert np.allclose(back.frequency, source.frequency)
    assert np.allclose(back.damping, source.damping)
    assert list(back.coordinate) == list(source.coordinate)
    assert np.allclose(np.real(back.shape_matrix),
                       np.real(source.shape_matrix))


def test_complex_shapes_keep_their_phase_through_sdynpy_npy(tmp_path):
    """The layout has a complex form; only the real part was written,
    the phase of every mode dropped without a word (2026-10-13)."""
    from hertzforge.core.shapes import ShapeSet

    source = ShapeSet(frequency=[10.0], damping=[0.01],
                      coordinate=['1X+', '2X+'],
                      shape_matrix=[[1 + 2j, 3 - 1j]], modal_mass=[2 + 1j])
    path = str(tmp_path / 'complex.npy')
    hertzforge.export_file(source, path, format='sdynpy_shapes')
    back = hertzforge.import_file(path)
    assert back.is_complex
    assert back.shape_matrix == pytest.approx(source.shape_matrix)
    assert back.modal_mass == pytest.approx(source.modal_mass)
    real = ShapeSet(frequency=[10.0], damping=[0.01], coordinate=['1X+'],
                    shape_matrix=[[1.0]], modal_mass=[2 + 1j])
    with pytest.raises(ValueError, match='complex modal mass'):
        hertzforge.export_file(real, str(tmp_path / 'mixed.npy'),
                                   format='sdynpy_shapes')


def test_a_typed_description_survives_as_the_files_comment(tmp_path):
    """The formats have one comment field where hertzforge has two."""
    source = hertzforge.import_file(survey('shapes.npy'))
    source.description[0] = 'first bending'
    path = str(tmp_path / 'described.npy')
    hertzforge.export_file(source, path, format='sdynpy_shapes')
    assert hertzforge.import_file(path).comment[0] == 'first bending'


def test_geometry_round_trips_through_exodus(tmp_path):
    source = hertzforge.import_file(plate('geometry.exo'))
    path = str(tmp_path / 'out.exo')
    hertzforge.export_file(source, path, format='exodus')
    same_geometry(source, hertzforge.import_file(path), tracelines=False)


def test_exodus_carries_the_coordinate_systems_as_frames(tmp_path):
    """Exodus defines coordinate frames — an id, an origin, a point on
    the local Z axis, a point in the local XZ plane, and a tag — and
    nothing in the format refers to them, so the *definitions* round
    trip and the *assignment* does not (Brandon asked, 2026-09-12:
    the module had said the format has no coordinate systems at all)."""
    import netCDF4
    from scipy.spatial.transform import Rotation

    source = hertzforge.import_file(plate('geometry.exo'))
    turned = Rotation.from_euler('z', 30, degrees=True).as_matrix()
    local = source.add_coordinate_system(origin=[0.1, 0.2, 0.3],
                                         rotation=turned, name='turned')
    barrel = source.add_coordinate_system(origin=[0.0, 0.5, 0.0],
                                          cs_type=1, name='barrel')
    first = int(source.node_id[0])
    source.node_disp_cs[0] = local
    path = str(tmp_path / 'frames.exo')
    hertzforge.export_file(source, path, format='exodus')

    with netCDF4.Dataset(path) as ds:
        ids = list(ds.variables['frame_ids'][:])
        coords = np.asarray(ds.variables['frame_coordinates'][:]).reshape(-1, 9)
        tags = [t.decode() for t in ds.variables['frame_tags'][:]]
    assert ids == [1, local, barrel]
    assert tags == ['R', 'R', 'C']
    row = coords[ids.index(local)]
    assert np.allclose(row[0:3], [0.1, 0.2, 0.3]), 'the origin'
    assert np.allclose(row[3:6] - row[0:3], turned[2]), 'a point on Z'
    assert np.allclose(row[6:9] - row[0:3], turned[0]), 'a point in XZ'

    back = hertzforge.import_file(path)
    assert list(back.cs_id) == [1, local, barrel]
    assert list(back.cs_type) == [0, 0, 1]
    assert np.allclose(back.cs_matrix, source.cs_matrix)
    assert back.cs_name == ['', '', ''], 'a frame carries no name'
    # no exodus node or variable can name a frame; the assignment rides
    # as a named node set instead (the next test), so it comes back
    i = list(back.node_id).index(first)
    assert back.node_disp_cs[i] == local and back.node_def_cs[i] == 1


def test_exodus_node_sets_carry_which_node_is_in_which_system(tmp_path):
    """Nothing in exodus lets a node name a frame, but a *node set* is
    standard, named, and shown harmlessly by every exodus tool — so a
    set per local system, named for it, carries the assignment: which
    nodes are placed in it (`def_cs_<id>`) and which are measured in it
    (`disp_cs_<id>`). The global system needs no set. Those sets are
    markers, not instrumented nodes, so the import dialog's list of
    node sets leaves them out."""
    import netCDF4

    source = hertzforge.import_file(plate('geometry.exo'))
    local = source.add_coordinate_system(origin=[0.1, 0.0, 0.0])
    other = source.add_coordinate_system(origin=[0.0, 0.1, 0.0], cs_type=1)
    source.node_disp_cs[:3] = local
    source.node_def_cs[1:4] = other
    source.node_disp_cs[10] = other
    path = str(tmp_path / 'assigned.exo')
    hertzforge.export_file(source, path, format='exodus')

    with netCDF4.Dataset(path) as ds:
        names = [''.join(c.decode() for c in row if c).strip()
                 for row in ds.variables['ns_names'][:]]
        members = {name: list(ds.variables[f'node_ns{i + 1}'][:])
                   for i, name in enumerate(names)}
    assert set(names) == {f'disp_cs_{local}', f'def_cs_{other}',
                          f'disp_cs_{other}'}
    assert members[f'disp_cs_{local}'] == [1, 2, 3], '1-based indices'
    assert members[f'def_cs_{other}'] == [2, 3, 4]
    assert members[f'disp_cs_{other}'] == [11]

    back = hertzforge.import_file(path)
    assert np.array_equal(back.node_disp_cs, source.node_disp_cs)
    assert np.array_equal(back.node_def_cs, source.node_def_cs)
    from hertzforge.io.exodus import result_summary
    assert result_summary(path)['node_sets'] == [], \
        'markers are not offered as instrumented nodes'


def test_an_exodus_whose_frames_are_all_local_still_gets_a_global_system(
        tmp_path):
    """A file from elsewhere may define frames and none of them the
    identity; the nodes still need a global system to be placed in."""
    import netCDF4

    source = hertzforge.import_file(plate('geometry.exo'))
    path = str(tmp_path / 'local.exo')
    hertzforge.export_file(source, path, format='exodus')
    with netCDF4.Dataset(path, 'a') as ds:
        ds.variables['frame_ids'][:] = np.array([7], dtype=np.int32)
        ds.variables['frame_coordinates'][:] = np.array(
            [1.0, 0, 0, 1, 0, 1, 2, 0, 0])
    back = hertzforge.import_file(path)
    assert list(back.cs_id) == [1, 7]
    assert np.allclose(back.cs_matrix[0], np.vstack([np.eye(3),
                                                     np.zeros(3)]))
    assert np.allclose(back.cs_matrix[1, 3], [1.0, 0, 0])
    assert set(back.node_def_cs) == {1} and set(back.node_disp_cs) == {1}


def test_exodus_writes_drawn_lines_as_beam_blocks(tmp_path):
    """Exodus has no traceline; a drawn line is a block of two-node
    beams here and goes out as that block, and comes back as it."""
    source = hertzforge.import_file(plate('test_geometry.npz'))
    assert source.drawn_lines()
    path = str(tmp_path / 'beams.exo')
    hertzforge.export_file(source, path, format='exodus')
    back = hertzforge.import_file(path)
    assert len(back.elem_conn) == len(source.elem_conn)
    beams = sum(1 for code in source.elem_type if int(code) == 21)
    assert sum(1 for code in back.elem_type if int(code) == 21) == beams
    assert len(back.drawn_lines()) == len(source.drawn_lines())
    back.validate()


def test_geometry_round_trips_through_unv(tmp_path):
    source = hertzforge.import_file(survey('geometry.npz'))
    path = str(tmp_path / 'out.unv')
    hertzforge.export_file(source, path, format='unv')
    same_geometry(source, hertzforge.import_file(path))


@pytest.mark.parametrize(('name', 'units'), DATA_FILES)
def test_data_round_trips_through_unv(tmp_path, name, units):
    source = hertzforge.import_file(plate(name), **units)
    path = str(tmp_path / 'out.unv')
    hertzforge.export_file(source, path, format='unv')
    back = hertzforge.import_file(path)
    assert type(back) is type(source)
    assert back.num_records == source.num_records
    assert np.allclose(back.abscissa, source.abscissa)
    assert np.allclose(back.ordinate, source.ordinate, rtol=1e-4)
    assert back.response_dof == source.response_dof
    assert back.reference_dof == source.reference_dof


def test_unv_declares_units_only_when_they_are_known(tmp_path):
    """A file that says SI is making a claim; only make it when it is true."""
    declared = hertzforge.import_file(plate('frfs.npz'), response_unit='m/s**2',
                                reference_unit='N')
    path = str(tmp_path / 'declared.unv')
    hertzforge.export_file(declared, path, format='unv')
    assert hertzforge.import_file(path).units_defined
    assert set(hertzforge.import_file(path).ordinate_dim) == {'acceleration/force'}

    unitless = hertzforge.import_file(plate('frfs.npz'))
    path = str(tmp_path / 'unitless.unv')
    hertzforge.export_file(unitless, path, format='unv')
    back = hertzforge.import_file(path)
    assert not back.units_defined, 'a unit-less object must not claim units'
    assert set(back.ordinate_dim) == {'unknown'}


def test_the_native_format_is_the_one_that_keeps_everything(tmp_path):
    """Which is why Save and Load use it, and export is for other tools."""
    source = hertzforge.import_file(plate('frfs.npz'), response_unit='m/s**2',
                              reference_unit='N')
    path = str(tmp_path / 'kept.hforge')
    hertzforge.save(source, path)
    back = hertzforge.load(path)
    assert back.units_defined
    assert back.ordinate_unit == source.ordinate_unit
    assert back.reference_unit == source.reference_unit
    assert np.allclose(back.ordinate, source.ordinate)


def test_shapes_round_trip_through_unv(tmp_path):
    """Dataset 55 carries frequency, damping and modal mass as well."""
    source = hertzforge.import_file(survey('shapes.npy'), mass_unit='kg')
    path = str(tmp_path / 'modes.unv')
    hertzforge.export_file(source, path, format='unv')
    back = hertzforge.import_file(path)
    assert back.num_shapes == source.num_shapes
    assert back.num_dofs == source.num_dofs
    assert list(back.coordinate) == list(source.coordinate)
    assert np.allclose(back.frequency, source.frequency, rtol=1e-4)
    assert np.allclose(back.damping, source.damping, rtol=1e-4)
    assert np.allclose(back.modal_mass, source.modal_mass, rtol=1e-4)
    assert np.allclose(np.real(back.shape_matrix),
                       np.real(source.shape_matrix), rtol=1e-3)


def test_shapes_round_trip_through_exodus(tmp_path):
    """Exodus stores a mode per time step, the frequency as its time —
    always riding a geometry, because the file is a mesh with results."""
    source = hertzforge.import_file(survey('shapes.npy'), mass_unit='kg')
    mesh = hertzforge.import_file(survey('geometry.npz'))
    path = str(tmp_path / 'modes.exo')
    hertzforge.export_file(source, path, format='exodus', geometry=mesh)
    back = hertzforge.import_file(path)
    shapes = back['shapes']
    assert shapes.num_shapes == source.num_shapes
    # atol: coincident frequencies are deliberately nudged a hair apart
    # (1e-9 of the top frequency) so ParaView keeps every mode as its
    # own time step — at the plate's span that hair is microhertz
    assert np.allclose(shapes.frequency, source.frequency, atol=1e-3)
    for dof in ('101X+', '707Y+', '1313Z+'):
        assert (shapes.shape_matrix[0, shapes.coordinate.index(dof)]
                == pytest.approx(float(np.real(
                    source.shape_matrix[0, source.coordinate.index(dof)]))))


def test_exodus_can_carry_the_mesh_with_the_modes(tmp_path):
    source = hertzforge.import_file(survey('shapes.npy'))
    mesh = hertzforge.import_file(survey('geometry.npz'))
    path = str(tmp_path / 'both.exo')
    hertzforge.io.exodus.save(source, path, geometry=mesh)
    back = hertzforge.import_file(path)
    assert set(back) == {'geometry', 'shapes'}
    assert back['geometry'].num_nodes == mesh.num_nodes
    assert np.allclose(back['geometry'].node_xyz, mesh.node_xyz)


def test_exodus_carries_damping_and_modal_mass_as_global_variables(
        tmp_path):
    """A global variable is a scalar per time step, and a step is a
    mode — exactly where a mode's damping and modal mass belong. They
    were lost until 2026-09-12 (the earlier test said so plainly);
    now the modal round trip is whole, and ParaView ignores them."""
    import netCDF4

    source = hertzforge.import_file(survey('shapes.npy'), mass_unit='kg')
    source.damping[:] = np.linspace(0.01, 0.05, source.num_shapes)
    source.modal_mass[:] = np.linspace(1.5, 3.0, source.num_shapes)
    mesh = hertzforge.import_file(survey('geometry.npz'))
    path = str(tmp_path / 'damped.exo')
    hertzforge.export_file(source, path, format='exodus', geometry=mesh)
    with netCDF4.Dataset(path) as ds:
        names = [''.join(c.decode() for c in row if c).strip()
                 for row in ds.variables['name_glo_var'][:]]
    assert names == ['Damping', 'ModalMass']
    back = hertzforge.import_file(path)['shapes']
    assert np.allclose(back.damping, source.damping)
    assert np.allclose(back.modal_mass, source.modal_mass)


def test_a_complex_shape_round_trips_through_exodus(tmp_path):
    """The real part stays DispX, so ParaView still assembles its Disp
    vector and animates; the imaginary part rides beside it as
    DispX_IM, the pairing the spectrum export already uses, and the
    reader puts the two back together. A real shape set writes no
    _IM variables at all — nothing for a ParaView user to wonder at."""
    import netCDF4

    def variable_names(path):
        with netCDF4.Dataset(path) as ds:
            return [''.join(c.decode() for c in row if c).strip()
                    for row in ds.variables['name_nod_var'][:]]

    mesh = hertzforge.import_file(survey('geometry.npz'))
    real = hertzforge.import_file(survey('shapes.npy'), mass_unit='kg')
    plain = str(tmp_path / 'real.exo')
    hertzforge.export_file(real, plain, format='exodus', geometry=mesh)
    assert not any(n.endswith('_IM') for n in variable_names(plain))

    source = hertzforge.import_file(survey('shapes.npy'), mass_unit='kg')
    turned = np.exp(1j * np.linspace(0.0, 1.0, source.num_shapes))
    source.shape_matrix = source.shape_matrix * turned[:, np.newaxis]
    assert np.iscomplexobj(source.shape_matrix)
    path = str(tmp_path / 'complex.exo')
    hertzforge.export_file(source, path, format='exodus', geometry=mesh)
    names = variable_names(path)
    assert 'DispX' in names and 'DispX_IM' in names
    back = hertzforge.import_file(path)['shapes']
    assert np.iscomplexobj(back.shape_matrix)
    for dof in ('101X+', '707Y+', '1313Z+'):
        assert back.shape_matrix[2, back.coordinate.index(dof)] == \
            pytest.approx(source.shape_matrix[2, source.coordinate.index(dof)])


def test_a_geometry_only_exodus_still_reads_as_one_object(tmp_path):
    """Adding shapes must not change what a mesh-only file returns."""
    source = hertzforge.import_file(plate('geometry.exo'))
    path = str(tmp_path / 'mesh.exo')
    hertzforge.export_file(source, path, format='exodus')
    assert isinstance(hertzforge.import_file(path), hertzforge.Geometry)


def test_shapes_can_be_written_to_every_format_that_holds_them():
    shapes = hertzforge.import_file(survey('shapes.npy'))
    names = {e.name for e in hertzforge.io.exporters(shapes)}
    assert names == {'sdynpy_shapes', 'unv', 'exodus', 'adf_shapes', 'matlab', 'escdf'}


def turned_survey(axis=2, angle=np.pi / 2):
    """The plate with a second frame a quarter turn round, and the
    first grid row displaced in it — the multi-frame case the airplane
    fixture used to ship with, built here instead of shipped."""
    from hertzforge.rotate import rotate_frame

    geometry = hertzforge.import_file(survey('geometry.npz'), length_unit='m')
    turned = geometry.add_coordinate_system(origin=[0.0, 0.0, 0.0],
                                            name='turned frame')
    geometry.cs_matrix[-1] = rotate_frame(geometry.cs_matrix[-1], axis, angle)
    first_row = [i for i, n in enumerate(geometry.node_id)
                 if int(n) // 100 == 1]
    geometry.node_disp_cs[first_row] = turned
    geometry.validate()
    return geometry, turned


def test_shapes_are_rotated_into_the_global_frame_for_exodus(tmp_path):
    """A value left in a node's own frame would read back as global."""
    geometry, frame = turned_survey()
    shapes = hertzforge.import_file(survey('shapes.npy'))
    path = str(tmp_path / 'global.exo')
    hertzforge.io.exodus.save(shapes, path, geometry=geometry)
    written = hertzforge.import_file(path)['shapes']

    dofs = list(shapes.coordinate)
    turned = int(next(n for n, c in zip(geometry.node_id, geometry.node_disp_cs)
                      if int(c) == frame))
    x, y = dofs.index(f'{turned}X+'), dofs.index(f'{turned}Y+')
    local = np.real(shapes.shape_matrix[3][[x, y]])
    globals_ = written.shape_matrix[3][[x, y]]
    assert np.allclose(globals_, [-local[1], local[0]]) or \
        np.allclose(globals_, [local[1], -local[0]]), 'a quarter turn'
    assert np.isclose(np.hypot(*local), np.hypot(*globals_)), 'same magnitude'


def test_a_node_already_in_the_global_frame_is_left_alone(tmp_path):
    geometry, frame = turned_survey()
    shapes = hertzforge.import_file(survey('shapes.npy'))
    path = str(tmp_path / 'mixed.exo')
    hertzforge.io.exodus.save(shapes, path, geometry=geometry)
    written = hertzforge.import_file(path)['shapes']

    dofs = list(shapes.coordinate)
    plain = int(next(n for n, c in zip(geometry.node_id, geometry.node_disp_cs)
                     if int(c) != frame))
    column = dofs.index(f'{plain}X+')
    assert np.isclose(np.real(shapes.shape_matrix[3][column]),
                      written.shape_matrix[3][column])


def test_without_a_geometry_shapes_are_refused(tmp_path):
    """The shapes alone say neither what frame they are in nor what mesh
    they deflect — a mesh-less modal exodus was a file ParaView could do
    nothing with, so it is refused rather than written."""
    shapes = hertzforge.import_file(survey('shapes.npy'))
    with pytest.raises(ValueError, match='needs a geometry'):
        hertzforge.export_file(shapes, str(tmp_path / 'asis.exo'),
                         format='exodus')


def test_unv_writes_the_coordinate_systems_the_nodes_refer_to(tmp_path):
    """Dataset 2420, without which local directions mean nothing."""
    from hertzforge.rotate import rotate_frame

    source = hertzforge.import_file(survey('geometry.npz'), length_unit='m')
    source.add_coordinate_system(origin=[0.1, 0.0, 0.0], name='second')
    source.add_coordinate_system(origin=[0.0, 0.1, 0.0], name='third')
    source.cs_type[:] = [0, 1, 2]
    source.cs_matrix[1] = rotate_frame(source.cs_matrix[1], 2, np.pi / 2)
    source.cs_name[1] = 'edge frame'

    path = str(tmp_path / 'frames.unv')
    hertzforge.export_file(source, path, format='unv')
    back = hertzforge.import_file(path, length_unit='m')

    assert np.array_equal(back.cs_id, source.cs_id)
    assert np.array_equal(back.cs_type, source.cs_type)
    assert list(back.cs_name) == list(source.cs_name)
    assert np.allclose(back.cs_matrix, source.cs_matrix)
    assert np.array_equal(back.node_disp_cs, source.node_disp_cs)
    assert np.array_equal(back.node_def_cs, source.node_def_cs)


def test_unv_shapes_stay_in_their_own_frames(tmp_path):
    """Unlike exodus: dataset 55 means the node's displacement system, and
    the systems are written alongside, so nothing has to be flattened."""
    source = hertzforge.import_file(survey('shapes.npy'))
    path = str(tmp_path / 'local.unv')
    hertzforge.export_file(source, path, format='unv')
    back = hertzforge.import_file(path)
    assert np.allclose(np.real(back.shape_matrix),
                       np.real(source.shape_matrix), rtol=1e-3)


def test_a_geometry_with_no_named_systems_round_trips_too(tmp_path):
    source = hertzforge.import_file(survey('geometry.npz'), length_unit='m')
    path = str(tmp_path / 'plain.unv')
    hertzforge.export_file(source, path, format='unv')
    back = hertzforge.import_file(path, length_unit='m')
    assert list(back.cs_name) == list(source.cs_name), 'a blank name is a name'
    same_geometry(source, back)


def test_an_exodus_with_a_mesh_and_modes_imports_both(tmp_path):
    mesh = hertzforge.import_file(survey('geometry.npz'), length_unit='m')
    shapes = hertzforge.import_file(survey('shapes.npy'))
    path = str(tmp_path / 'modal.exo')
    hertzforge.io.exodus.save(shapes, path, geometry=mesh)

    result = hertzforge.import_file(path)
    assert set(result) == {'geometry', 'shapes'}
    assert isinstance(result['geometry'], hertzforge.Geometry)
    assert result['shapes'].num_shapes == shapes.num_shapes
    assert result['geometry'].num_nodes == mesh.num_nodes


SYSTEMS = ['m-kg-N-s', 'mm-kg-N-s', 'in-slinch-lbf-s', 'ft-slug-lbf-s']

#: the plate file's raw values are meters; reading them as inches makes
#: a deliberately silly 0.3048-inch article whose numbers expose which
#: system an export was written in
RAW = 0.3048


def inch_plate():
    """The plate's meter-valued file read as inches, on purpose."""
    return hertzforge.import_file(plate('geometry.exo'), length_unit='in')


@pytest.mark.parametrize('system', SYSTEMS)
def test_a_unv_round_trips_whatever_system_it_was_written_in(tmp_path, system):
    """It declares its units, so the numbers come home to the same SI."""
    source = inch_plate()
    path = str(tmp_path / f'{system}.unv')
    hertzforge.export_file(source, path, format='unv',
                     unit_system=hertzforge.units.SYSTEMS[system])
    back = hertzforge.import_file(path)
    assert back.units_defined
    assert np.allclose(back.node_xyz, source.node_xyz), system


@pytest.mark.parametrize(('system', 'expected'), [
    ('m-kg-N-s', RAW * 0.0254), ('mm-kg-N-s', RAW * 25.4),
    ('in-slinch-lbf-s', RAW),
])
def test_the_silent_formats_hold_the_numbers_you_were_looking_at(
        tmp_path, system, expected):
    """sdynpy records no units, so what it holds is what you asked for."""
    source = inch_plate()
    path = str(tmp_path / 'out.npz')
    hertzforge.export_file(source, path, format='sdynpy_geometry',
                     unit_system=hertzforge.units.SYSTEMS[system])
    with np.load(path, allow_pickle=True) as archive:
        assert archive['node']['coordinate'][:, 0].max() == pytest.approx(
            expected, rel=1e-9)


def test_exodus_follows_the_same_rule(tmp_path):
    source = inch_plate()
    path = str(tmp_path / 'out.exo')
    hertzforge.export_file(source, path, format='exodus',
                     unit_system=hertzforge.units.SYSTEMS['in-slinch-lbf-s'])
    assert hertzforge.import_file(path).node_xyz[:, 0].max() == pytest.approx(RAW)


def test_data_is_converted_too(tmp_path):
    source = hertzforge.import_file(plate('frfs.npz'), response_unit='m/s**2',
                              reference_unit='N')
    path = str(tmp_path / 'data.unv')
    hertzforge.export_file(source, path, format='unv',
                     unit_system=hertzforge.units.SYSTEMS['in-slinch-lbf-s'])
    back = hertzforge.import_file(path)
    assert np.allclose(back.ordinate, source.ordinate, rtol=1e-4), \
        'declared units bring it back to the same SI'


def test_the_164_says_which_system_the_file_is_in(tmp_path):
    source = inch_plate()
    path = str(tmp_path / 'inches.unv')
    hertzforge.export_file(source, path, format='unv',
                     unit_system=hertzforge.units.SYSTEMS['in-slinch-lbf-s'])
    text = pathlib.Path(path).read_text(encoding='utf-8')
    header = text.split('   164')[1].splitlines()[1]
    assert header.strip().startswith('7'), 'code 7 is inch (pound f)'
    assert 'Inch' in header
    factors = text.split('   164')[1].splitlines()[2].replace('D', 'E').split()
    assert float(factors[0]) == pytest.approx(1 / 0.0254, rel=1e-9), \
        'inches per meter'
    assert float(factors[1]) == pytest.approx(1 / 4.4482216152605, rel=1e-9), \
        'pounds force per newton'


def test_a_unitless_object_ignores_the_unit_system(tmp_path):
    """There is no factor to convert it by, so nothing is applied."""
    source = hertzforge.import_file(plate('geometry.exo'))      # no units declared
    assert not source.units_defined
    path = str(tmp_path / 'raw.unv')
    hertzforge.export_file(source, path, format='unv',
                     unit_system=hertzforge.units.SYSTEMS['in-slinch-lbf-s'])
    text = pathlib.Path(path).read_text(encoding='utf-8')
    assert '\n   164\n' not in text, 'nothing to declare'
    back = hertzforge.import_file(path)
    assert not back.units_defined
    assert np.allclose(back.node_xyz, source.node_xyz), 'values untouched'


def test_without_a_system_the_stored_values_go_out(tmp_path):
    """Scripting default: what is stored is what is written."""
    source = inch_plate()
    path = str(tmp_path / 'stored.npz')
    hertzforge.export_file(source, path, format='sdynpy_geometry')
    with np.load(path, allow_pickle=True) as archive:
        assert archive['node']['coordinate'][:, 0].max() == pytest.approx(
            RAW * 0.0254, rel=1e-9)


def test_a_format_without_units_holds_g_when_the_display_is_in_g(tmp_path):
    """A file that cannot say its units holds the numbers on screen, g
    included; picking a display system that suits the reader is the
    user's call."""
    source = hertzforge.import_file(plate('time.npz'), ordinate_unit='g')
    in_g = hertzforge.units.SYSTEMS['in-slinch-lbf-s (g)']
    plain = hertzforge.units.SYSTEMS['in-slinch-lbf-s']

    written = {}
    for system in (in_g, plain):
        path = str(tmp_path / f'{system.name}.npz')
        hertzforge.export_file(source, path, format='sdynpy_data',
                         unit_system=system)
        with np.load(path, allow_pickle=True) as archive:
            written[system.name] = np.abs(archive['data']['ordinate']).max()
    assert written[in_g.name] == pytest.approx(
        np.abs(source.display_ordinate(in_g)).max(), rel=1e-9), 'g'
    assert written[plain.name] == pytest.approx(
        np.abs(source.display_ordinate(plain)).max(), rel=1e-9), 'in/s**2'
    assert written[in_g.name] == pytest.approx(
        written[plain.name] * 0.0254 / 9.80665, rel=1e-6)


def test_an_frf_without_units_in_the_file_holds_g_per_volt(tmp_path):
    source = hertzforge.import_file(plate('frfs.npz'), response_unit='g',
                                    reference_unit='V')
    in_g = hertzforge.units.SYSTEMS['in-slinch-lbf-s (g)']
    path = str(tmp_path / 'frfs.npz')
    hertzforge.export_file(source, path, format='sdynpy_data', unit_system=in_g)
    with np.load(path, allow_pickle=True) as archive:
        ordinate = archive['data']['ordinate']
    assert np.allclose(ordinate.reshape(source.ordinate.shape),
                       source.display_ordinate(in_g))
    assert np.allclose(np.abs(ordinate).ravel(),
                       np.abs(source.ordinate).ravel() / 9.80665)


def test_unv_writes_the_coherent_system_it_can_declare(tmp_path):
    source = hertzforge.import_file(plate('time.npz'), ordinate_unit='g')
    in_g = hertzforge.units.SYSTEMS['in-slinch-lbf-s (g)']
    path = str(tmp_path / 'g.unv')
    hertzforge.export_file(source, path, format='unv', unit_system=in_g)
    back = hertzforge.import_file(path)
    assert np.allclose(back.ordinate, source.ordinate, rtol=1e-4)


def test_the_status_line_names_what_each_format_holds():
    from hertzforge.io.exporters import units_written

    in_g = hertzforge.units.SYSTEMS['in-slinch-lbf-s (g)']
    for format in ('sdynpy_data', 'sdynpy_geometry', 'exodus', 'matlab'):
        assert units_written(format, in_g) == 'in-slinch-lbf-s (g)', format
    for format in ('unv', 'unv_binary'):
        assert units_written(format, in_g) == 'in-slinch-lbf-s', format


def test_the_164_names_the_coherent_system(tmp_path):
    source = inch_plate()
    path = str(tmp_path / 'g.unv')
    hertzforge.export_file(source, path, format='unv',
                     unit_system=hertzforge.units.SYSTEMS['in-slinch-lbf-s (g)'])
    header = pathlib.Path(path).read_text(encoding='utf-8').split('   164')[1].splitlines()[1]
    assert header.strip().startswith('7'), 'inch (pound f), not user-defined'


def test_shapes_ride_a_geometry_through_exodus(tmp_path):
    """ParaView wants a mesh with results: one time step per mode, the
    frequency as the step's time, over the geometry's own mesh."""
    geometry = hertzforge.import_file(survey('geometry.npz'))
    shapes = hertzforge.import_file(survey('shapes.npy'))
    path = str(tmp_path / 'modal.exo')
    hertzforge.export_file(shapes, path, format='exodus', geometry=geometry)
    back = hertzforge.import_file(path)
    assert set(back) == {'geometry', 'shapes'}
    assert back['geometry'].num_nodes == geometry.num_nodes
    assert np.allclose(back['shapes'].frequency, shapes.frequency,
                       atol=1e-3)
    # a shape value survives the trip: node 101 X, first mode
    source_column = shapes.coordinate.index('101X+')
    returned = back['shapes']
    got = returned.shape_matrix[0, returned.coordinate.index('101X+')]
    assert got == pytest.approx(
        float(np.real(shapes.shape_matrix[0, source_column])))


def test_coincident_mode_frequencies_stay_distinct_time_steps(tmp_path):
    """ParaView collapses duplicate time values, so six rigid-body modes
    at exactly 0 Hz read back as one; the written times separate them by
    a hair."""
    import netCDF4

    geometry = hertzforge.import_file(survey('geometry.npz'))
    shapes = hertzforge.import_file(survey('shapes.npy'))
    assert (shapes.frequency == 0.0).sum() > 1, 'the fixture has the case'
    path = str(tmp_path / 'rigid.exo')
    hertzforge.export_file(shapes, path, format='exodus', geometry=geometry)
    with netCDF4.Dataset(path) as ds:
        times = np.asarray(ds.variables['time_whole'][:])
    assert len(np.unique(times)) == shapes.num_shapes, 'no two collapse'
    assert (np.diff(times) > 0).all(), 'strictly increasing'
    assert np.allclose(times, shapes.frequency, atol=1e-3), (
        'still readable as frequencies')


def _stated_target(project):
    """The controller's own target with its pairs stated independent."""
    from hertzforge.core.author import SpecificationDraft

    project.import_file(plate('random.nc4'))
    draft = SpecificationDraft.from_specification(
        project['Specification']).with_all_pairs(0.0)
    project.author_specification('Specification', draft, replace=True)
    return project['Specification']


def test_autos_alone_go_out_with_zeros_and_come_back_as_autos(tmp_path):
    """Most random tests run on autospectra alone (Brandon,
    2026-09-05): the controller's own targets carry zeros off the
    diagonal, so that is what is written — and `held` says they were
    placeholders, so nothing comes back claiming independence."""
    project = hertzforge.Project('t')
    project.import_file(plate('random.nc4'))
    spec = project['Specification']
    assert 'rattlesnake_specification' in [
        e.name for e in hertzforge.io.exporters(spec)]
    out = tmp_path / 'spec.npz'
    hertzforge.export_file(spec, str(out),
                               format='rattlesnake_specification')
    with np.load(out) as d:
        assert d['cpsd'].shape == (1025, 8, 8)
        assert np.all(d['cpsd'][:, ~np.eye(8, dtype=bool)] == 0)
        assert np.array_equal(d['held'], np.eye(8, dtype=bool))
    back = hertzforge.import_file(str(out))
    assert back.num_records == 8, 'placeholders, not statements'
    assert back.response_dof == spec.response_dof


def test_the_target_goes_out_as_the_controller_reads_it(tmp_path):
    project = hertzforge.Project('t')
    spec = _stated_target(project)
    out = tmp_path / 'spec.npz'
    hertzforge.export_file(spec, str(out),
                               format='rattlesnake_specification')
    with np.load(out) as d:
        assert set(d.files) == {'f', 'cpsd', 'dof', 'held', 'coordinate',
                                'warning_lower', 'warning_upper',
                                'abort_lower', 'abort_upper'}
        assert d['held'].all(), 'every pair stated'
        assert np.array_equal(d['f'], spec.abscissa)
        cpsd = d['cpsd']
        # the whole sheet written back gives the object the sheet's
        # lines — the band, 726 of the controller's 1025 (2026-09-06)
        assert cpsd.shape == (726, 8, 8) and cpsd.dtype == np.complex128
        autos = [i for i in range(spec.num_records)
                 if spec.response_dof[i] == spec.reference_dof[i]]
        for k, i in enumerate(autos):
            assert np.allclose(cpsd[:, k, k], spec.ordinate[i])
        assert np.all(cpsd[:, ~np.eye(8, dtype=bool)] == 0), 'stated zeros'
        assert d['warning_upper'].shape == (726, 8)
        assert np.allclose(d['abort_lower'][:, 0],
                           spec.limits['abort_lower'][autos[0]], equal_nan=True)
        coordinate = d['coordinate']
        assert coordinate.shape == (8, 8, 2)
        assert coordinate.dtype.names == ('node', 'direction')
        assert tuple(coordinate[0, 1, 0]) == (101, 3), 'response 101Z+'
        assert tuple(coordinate[0, 1, 1]) == (104, 3), 'reference 104Z+'
        assert list(d['dof']) == [spec.response_dof[i] for i in autos]


def test_the_target_round_trips_with_its_stated_zeros(tmp_path):
    project = hertzforge.Project('t')
    spec = _stated_target(project)
    out = tmp_path / 'spec.npz'
    hertzforge.export_file(spec, str(out),
                               format='rattlesnake_specification')
    assert any(i.name == 'rattlesnake_specification' and i.sniff(str(out))
               for i in hertzforge.io.importers())
    back = hertzforge.import_file(str(out), ordinate_unit='m/s**2')
    assert isinstance(back, hertzforge.Specification)
    assert back.num_records == 64, 'a stated zero is a cross term, kept'
    pairs = {(r, f): i for i, (r, f) in enumerate(
        zip(back.response_dof, back.reference_dof))}
    for i, (r, f) in enumerate(zip(spec.response_dof, spec.reference_dof)):
        assert np.allclose(back.ordinate[pairs[(r, f)]], spec.ordinate[i])
    for name, values in spec.limits.items():
        for i, (r, f) in enumerate(zip(spec.response_dof, spec.reference_dof)):
            assert np.allclose(back.limits[name][pairs[(r, f)]], values[i],
                               equal_nan=True), name
    assert back.ordinate_dim[0] == 'acceleration**2/frequency'


def test_a_hermitian_half_is_completed_and_the_units_are_the_systems(tmp_path):
    """A specification holding one of each pair writes the conjugate for
    the other, as the transform allows. Values go out in the system asked
    for, g included, since the controller reads the target in each
    channel's own unit and the file cannot say which; a coherent system
    writes what it always did."""
    from hertzforge.core.author import SpecificationDraft
    from hertzforge.io.exporters import units_written

    draft = SpecificationDraft.at_dofs(['1Z+', '2Z+']).with_all_pairs(
        0.5, 30.0)
    spec = draft.make()
    keep = [i for i, (r, f) in enumerate(zip(spec.response_dof,
                                              spec.reference_dof))
            if not (r == '2Z+' and f == '1Z+')]
    half = hertzforge.Specification(
        spec.abscissa, spec.ordinate[keep],
        response_dof=[spec.response_dof[i] for i in keep],
        reference_dof=[spec.reference_dof[i] for i in keep],
        ordinate_dim=[spec.ordinate_dim[i] for i in keep],
        **{k: v[keep] for k, v in spec.limits.items()})
    assert half.num_records == 3
    out = tmp_path / 'half.npz'
    system = hertzforge.units.SYSTEMS['in-slinch-lbf-s (g)']
    hertzforge.export_file(half, str(out),
                               format='rattlesnake_specification',
                               unit_system=system)
    with np.load(out) as d:
        cpsd = d['cpsd']
        assert np.allclose(cpsd[:, 1, 0], np.conj(cpsd[:, 0, 1]))
        assert d['held'].all(), 'a Hermitian half is the whole pair'
        # the band-average BARC's response specification went out in
        # (in/s^2)^2/Hz with (g) asked for, 149064 times g^2/Hz, and the
        # controller would have read it in g (2026-10-31)
        factor = 1.0 / 9.80665 ** 2
        assert np.allclose(cpsd[:, 0, 0], np.real(spec.ordinate[0]) * factor), \
            'g^2/Hz, the system asked for, not its coherent in/s^2'
        assert np.allclose(d['abort_upper'][:, 0],
                           spec.limits['abort_upper'][0] * factor)
    coherent = tmp_path / 'coherent.npz'
    hertzforge.export_file(half, str(coherent),
                               format='rattlesnake_specification',
                               unit_system=system.coherent)
    inch = (0.0254 ** 2) ** -1
    with np.load(coherent) as d:
        assert np.allclose(d['cpsd'][:, 0, 0], np.real(spec.ordinate[0]) * inch)
        assert np.allclose(d['abort_upper'][:, 0],
                           spec.limits['abort_upper'][0] * inch)
    assert units_written('rattlesnake_specification', system) == system.name


def test_a_modal_specification_writes_no_coordinate(tmp_path):
    """A modal coordinate has no node and no direction to write, so the
    controller gets the matrix in order and no coordinate array — and
    the dof list brings it back by name."""
    from hertzforge.core.author import SpecificationDraft

    spec = SpecificationDraft.at_dofs(['M1', 'M2'],
                                      'acceleration').with_all_pairs(1.0).make()
    out = tmp_path / 'modal.npz'
    hertzforge.export_file(spec, str(out),
                               format='rattlesnake_specification')
    with np.load(out) as d:
        assert 'coordinate' not in d.files
        assert list(d['dof']) == ['M1', 'M2']
    back = hertzforge.import_file(str(out))
    assert back.response_dof[:2] == ['M1', 'M1']
    assert back.num_records == 4


def test_a_controllers_own_file_reads_placeholders_as_autos(tmp_path):
    """A file without a dof list is the controller's or sdynpy's: an
    off-diagonal all zero or NaN is its placeholder, not a statement,
    and the channels come from the coordinate diagonal."""
    coordinate = np.zeros((2, 2, 2), dtype=[('node', '<u8'),
                                            ('direction', 'i1')])
    for i, node in enumerate((101, 104)):
        for j, other in enumerate((101, 104)):
            coordinate[i, j, 0] = (node, 3)
            coordinate[i, j, 1] = (other, 3)
    f = np.arange(20.0, 60.0, 10.0)
    cpsd = np.zeros((4, 2, 2), dtype=complex)
    cpsd[:, 0, 0] = 1.0
    cpsd[:, 1, 1] = 2.0
    out = tmp_path / 'controller.npz'
    np.savez(out, f=f, cpsd=cpsd, coordinate=coordinate,
             warning_upper=np.full((4, 2), 3.0))
    back = hertzforge.import_file(str(out))
    assert back.num_records == 2
    assert back.response_dof == ['101Z+', '104Z+']
    assert np.allclose(back.limits['warning_upper'], 3.0)
    assert set(back.limits) == {'warning_upper'}
    cpsd[:, 0, 1] = 0.5j
    np.savez(out, f=f, cpsd=cpsd, coordinate=coordinate)
    assert hertzforge.import_file(str(out)).num_records == 4, \
        'one meaningful number and every pair is read'
    # the controller's own file names no channels: they are its order
    np.savez(out, f=f, cpsd=cpsd)
    bare = hertzforge.import_file(str(out))
    assert bare.response_dof == ['1', '1', '2', '2']
    assert bare.reference_dof == ['1', '2', '1', '2']
    np.savez(out, f=f, cpsd=cpsd[:, :1, :])
    with pytest.raises(ValueError, match='not \\(lines, n, n\\)'):
        hertzforge.import_file(str(out))


def test_an_exodus_frame_tag_this_reader_does_not_know_reads_as_rectangular(
        tmp_path):
    """The tags are R, C and S; a spherical frame comes back spherical,
    and a tag from a tool with its own vocabulary is read as
    rectangular rather than refused — the frame's axes are still
    there to place nodes with."""
    import netCDF4

    source = hertzforge.import_file(plate('geometry.exo'))
    source.add_coordinate_system(origin=[0.1, 0.0, 0.0], cs_type=2)
    path = str(tmp_path / 'tags.exo')
    hertzforge.export_file(source, path, format='exodus')
    with netCDF4.Dataset(path) as ds:
        assert [t.decode() for t in ds.variables['frame_tags'][:]] == ['R', 'S']
    assert list(hertzforge.import_file(path).cs_type) == [0, 2]
    with netCDF4.Dataset(path, 'a') as ds:
        ds.variables['frame_tags'][1] = b'Z'
    assert list(hertzforge.import_file(path).cs_type) == [0, 0]


def test_an_exodus_frame_with_a_point_on_its_origin_is_refused_by_name(
        tmp_path):
    import netCDF4

    source = hertzforge.import_file(plate('geometry.exo'))
    frame = source.add_coordinate_system(origin=[0.1, 0.0, 0.0])
    path = str(tmp_path / 'degenerate.exo')
    hertzforge.export_file(source, path, format='exodus')
    with netCDF4.Dataset(path, 'a') as ds:
        coords = np.asarray(ds.variables['frame_coordinates'][:]).reshape(-1, 9)
        coords[1, 3:6] = coords[1, 0:3]          # the Z point on the origin
        ds.variables['frame_coordinates'][:] = coords.ravel()
    with pytest.raises(ValueError, match=f'frame {frame} .*on its origin'):
        hertzforge.import_file(path)
    with netCDF4.Dataset(path, 'a') as ds:
        coords = np.asarray(ds.variables['frame_coordinates'][:]).reshape(-1, 9)
        coords[1, 3:6] = coords[1, 0:3] + [0, 0, 1]
        coords[1, 6:9] = coords[1, 0:3] + [0, 0, 2]   # the XZ point on Z
        ds.variables['frame_coordinates'][:] = coords.ravel()
    with pytest.raises(ValueError, match=f'frame {frame} .*on its Z axis'):
        hertzforge.import_file(path)


def test_an_assignment_set_naming_a_frame_that_is_not_there_is_ignored(
        tmp_path):
    """A node set called `def_cs_9999` in a file whose frames never
    defined 9999 is somebody else's set: the nodes stay global."""
    import netCDF4

    source = hertzforge.import_file(plate('geometry.exo'))
    local = source.add_coordinate_system(origin=[0.1, 0.0, 0.0])
    source.node_def_cs[:3] = local
    path = str(tmp_path / 'stray.exo')
    hertzforge.export_file(source, path, format='exodus')
    with netCDF4.Dataset(path, 'a') as ds:
        width = ds.variables['ns_names'].shape[1]
        ds.variables['ns_names'][0] = np.array(
            list('def_cs_9999'.ljust(width, '\0')), dtype='S1')
    back = hertzforge.import_file(path)
    assert set(back.node_def_cs) == {1}, 'nobody is placed in a frame the file lacks'


def test_a_full_grid_of_frfs_is_written_as_a_matrix(tmp_path):
    """Responses down the rows and references across, as a controller
    reading a system's FRFs wants, in the order the FRF lists them."""
    from hertzforge.io.sdynpy_data import dof_string

    source = hertzforge.import_file(plate('frfs.npz'))
    responses = list(dict.fromkeys(source.response_dof))
    references = list(dict.fromkeys(source.reference_dof))
    assert len(references) > 1
    path = str(tmp_path / 'frfs.npz')
    hertzforge.export_file(source, path, format='sdynpy_data')
    with np.load(path, allow_pickle=True) as archive:
        records = archive['data']
    assert records.shape == (len(responses), len(references))
    first = records[0, 1]['coordinate']
    assert dof_string(
        first['node'][1], first['direction'][1]) == references[1]
    back = hertzforge.import_file(path)
    order = [list(zip(source.response_dof, source.reference_dof)).index(pair)
             for pair in zip(back.response_dof, back.reference_dof)]
    assert np.allclose(back.ordinate, source.ordinate[order])


def test_frfs_short_of_a_full_grid_stay_one_row(tmp_path):
    some = hertzforge.import_file(plate('frfs.npz'))
    some.delete_records([some.num_records - 1])
    path = str(tmp_path / 'some.npz')
    hertzforge.export_file(some, path, format='sdynpy_data')
    with np.load(path, allow_pickle=True) as archive:
        assert archive['data'].shape == (some.num_records,)
#: a display system off its coherent base in length and mass, which the
#: (g) systems, differing only in acceleration, cannot catch
MM_LB = hertzforge.units.SI.with_units(length='mm', mass='lb')


def test_geometry_is_written_in_the_display_length(tmp_path):
    source = inch_plate()
    path = str(tmp_path / 'mm.npz')
    hertzforge.export_file(source, path, format='sdynpy_geometry',
                           unit_system=MM_LB)
    with np.load(path, allow_pickle=True) as archive:
        assert archive['node']['coordinate'][:, 0].max() == pytest.approx(
            RAW * 25.4, rel=1e-9)


def test_shapes_are_written_in_the_display_mass(tmp_path):
    source = hertzforge.import_file(survey('shapes.npy'), mass_unit='kg')
    path = str(tmp_path / 'lb.npy')
    hertzforge.export_file(source, path, format='sdynpy_shapes',
                           unit_system=MM_LB)
    back = hertzforge.import_file(path)
    assert np.allclose(np.real(back.shape_matrix),
                       np.real(source.shape_matrix) * np.sqrt(0.45359237))


def test_frfs_with_one_pair_written_twice_stay_one_row(tmp_path):
    """One pair repeated and another missing still counts responses times
    references; only the check that every pair is unique keeps it flat."""
    some = hertzforge.import_file(plate('frfs.npz'))
    last = some.num_records - 1
    some.response_dof[last] = some.response_dof[0]
    some.reference_dof[last] = some.reference_dof[0]
    assert len(set(some.response_dof)) * len(set(some.reference_dof)) == \
        some.num_records
    path = str(tmp_path / 'twice.npz')
    hertzforge.export_file(some, path, format='sdynpy_data')
    with np.load(path, allow_pickle=True) as archive:
        assert archive['data'].shape == (some.num_records,)
