"""What the project tree opens an object into (`project.children`): a geometry's parts,
families and element
groups; a data object's grid of records with their quantity icons; a
shape set's modes; a channel table's channels."""

from __future__ import annotations

import asyncio
from pathlib import Path

import numpy as np
import pytest

from hertzforge.core.channel_table import ChannelTable
from hertzforge.core.data import Frf, TimeHistory
from hertzforge.core.shapes import ShapeSet
from hertzforge.project import Project
from hertzforge.service import frames, projects, tree
from hertzforge.service.protocol import ProtocolError

from .test_server import _session

PLATE = Path(__file__).resolve().parents[2] / 'testdata' / 'plate'


@pytest.fixture
def plate():
    state, _ = projects.import_file(None, {'path': str(PLATE / 'modal.nc4')})
    projects.import_file(state, {'path': str(PLATE / 'modal_spectra.nc4')})
    projects.import_file(state, {'path': str(PLATE / 'geometry.unv'),
                                 'units': {'length_unit': 'mm'}})
    return state


def named(state, kind):
    return next(name for name, obj in state.project.items() if projects.kind_of(obj) == kind)


def test_a_geometry_opens_into_its_parts_and_families(plate, validate):
    geometry = plate.project[named(plate, 'geometry')]
    held = tree.children(plate.project, named(plate, 'geometry'))
    validate(held, 'children')
    assert held['kind'] == 'geometry'
    parts = {p['id']: p['count'] for p in held['parts']}
    assert parts == {'nodes': len(geometry.node_id),
                     'coordinate_systems': len(geometry.cs_id)}
    # the Nodes row lists its nodes when opened, the first of a large model's
    listed = {p['id']: p.get('ids') for p in held['parts']}
    assert listed['nodes'] == [int(n) for n in geometry.node_id[:tree.LISTED]]
    assert listed['coordinate_systems'] == [int(cs) for cs in geometry.cs_id]
    # the coordinate systems row lists a line a system, and a group its elements
    systems = next(p for p in held['parts'] if p['id'] == 'coordinate_systems')
    assert len(systems['rows']) == len(geometry.cs_id)
    assert systems['rows'][0].startswith(f'CS {int(geometry.cs_id[0])}')
    for family in held['families']:
        for group in family['groups']:
            mine = [int(e) for e, g in zip(geometry.elem_id, geometry.elem_group, strict=True)
                    if int(g) == group['id']]
            assert group['elements'] == mine[:tree.LISTED]
    families = {f['id']: f for f in held['families']}
    # the six always, and points too: a ground starts from one
    assert set(families) >= {'beams', 'triangles', 'quads', 'tetras', 'wedges', 'hexes', 'points'}
    assert sum(f['count'] for f in held['families']) == len(geometry.elem_id)
    plates = families['quads']
    assert plates['count'] == len(geometry.elem_id) and plates['groups']
    assert sum(g['count'] for g in plates['groups']) == plates['count']
    assert all(g['label'] for g in plates['groups'])
    assert families['beams']['groups'] == [] and families['beams']['count'] == 0
    assert held['solids'] == [] and held['mates'] == []


def test_an_frf_opens_into_a_grid_of_response_over_reference(plate, validate):
    name = named(plate, 'frf')
    frf = plate.project[name]
    held = tree.children(plate.project, name)
    validate(held, 'children')
    assert held['kind'] == 'grid'
    assert len(held['rows']) * len(held['columns']) == frf.num_records, 'a full matrix'
    assert held['columns'] == list(dict.fromkeys(frf.reference_dof))
    assert [r['dof'] for r in held['rows']] == list(dict.fromkeys(frf.response_dof))
    assert sorted(i for row in held['cells'] for i in row) == list(range(frf.num_records))
    assert set(held['icons']) == {'acceleration/force'}, 'each cell wears its fraction'
    assert held['undefined'] == [] and 'role' not in held['rows'][0]


def test_time_data_opens_with_a_role_per_row(plate, validate):
    name = named(plate, 'time_history')
    history = plate.project[name]
    held = tree.children(plate.project, name)
    validate(held, 'children')
    assert held['columns'] == [''] and len(held['rows']) == history.num_records
    roles = {r['dof']: r['role'] for r in held['rows']}
    quantities = {r['dof']: r['quantity'] for r in held['rows']}
    assert all(role in ('reference', 'response', 'monitor') for role in roles.values())
    forces = [dof for dof, q in quantities.items() if q == 'force']
    assert forces and all(roles[dof] == 'reference' for dof in forces)
    assert all(icon in ('acceleration', 'force') for icon in held['icons'])


def test_two_channels_at_one_point_are_two_rows_and_unknowns_are_told_apart(validate):
    history = TimeHistory(
        abscissa=np.linspace(0, 1, 8), ordinate=np.zeros((3, 8)),
        response_dof=['101Z+', '101Z+', '101Z+'], ordinate_unit=['m/s**2', 'N', None],
        ordinate_dim=['acceleration', 'force', 'unknown'])
    held = tree.grid(history)
    validate(held, 'children')
    assert [r['label'] for r in held['rows']] == ['101Z+', '101Z+', '101Z+']
    assert [r['quantity'] for r in held['rows']] == ['acceleration', 'force', 'unknown']
    assert held['icons'] == ['acceleration', 'force', ''] and held['undefined'] == [2]
    plain = TimeHistory(
        abscissa=np.linspace(0, 1, 8), ordinate=np.zeros((2, 8)),
        response_dof=['101Z+', '101Z+'], ordinate_unit=[None, None])
    labels = [r['label'] for r in tree.grid(plain)['rows']]
    assert labels == ['101Z+', '101Z+ #2'], 'the channel order breaks the tie, and says so'


def test_a_sparse_matrix_keeps_its_holes():
    frf = Frf(abscissa=np.linspace(1, 100, 5), ordinate=np.ones((3, 5), dtype=complex),
              response_dof=['1Z+', '2Z+', '1Z+'], reference_dof=['1Z+', '1Z+', '2Z+'],
              ordinate_unit=['m/s**2/N'] * 3)
    held = tree.grid(frf)
    assert held['columns'] == ['1Z+', '2Z+']
    assert held['cells'] == [[0, 2], [1, -1]]


def test_a_shape_set_opens_into_its_modes_and_a_table_into_its_channels(validate):
    project = Project()
    shapes = ShapeSet(frequency=[10.0, 25.5], damping=[0.01, 0.02],
                      shape_matrix=np.ones((2, 3)), coordinate=['1Z+', '2Z+', '3Z+'],
                      description=['bending', ''])
    project.add('Modes', shapes)
    held = tree.children(project, 'Modes')
    validate(held, 'children')
    assert held == {'kind': 'modes', 'modes': [
        {'index': 1, 'frequency': 10.0, 'damping': 0.01, 'description': 'bending'},
        {'index': 2, 'frequency': 25.5, 'damping': 0.02, 'description': ''}]}
    table = ChannelTable({'channel': [1, 2], 'node': [1, 2], 'direction': ['Z+', 'X-'],
                          'unit': ['g', 'lbf'], 'channel_type': ['acceleration', 'force']})
    project.add('Channels', table)
    held = tree.children(project, 'Channels')
    validate(held, 'children')
    assert held == {'kind': 'channels', 'channels': [
        {'dof': '1Z+', 'quantity': 'acceleration'}, {'dof': '2X-', 'quantity': 'force'}]}


def test_the_summary_says_what_each_object_holds(plate, validate):
    summary = projects.summary(plate)
    validate(summary, 'project')
    by_kind = {o['kind']: o for o in summary['objects']}
    assert 'nodes' in by_kind['geometry']['holds']
    assert 'banded' not in by_kind['frf']


def test_a_bandwidth_that_is_not_a_number_is_on_lines_wherever_it_is_asked():
    """One rule for "is this banded" (`core.report.is_banded`): a
    bandwidth that is not a number is no band, for the tree's icon, the
    report's bindings and the drawn shape of a curve alike. The report
    and the plot read any bandwidth at all as a band."""
    from hertzforge.core.data import Psd
    from hertzforge.core.report import is_banded
    from hertzforge.drawing.plot import drawing_shape

    f = np.linspace(10.0, 100.0, 10)
    psd = Psd(f, np.ones((1, 10)), response_dof=['1Z+'], ordinate_dim=['acceleration**2/frequency'],
              ordinate_unit=['m**2/s**4/Hz'])
    psd.bandwidth = float('nan')
    assert not is_banded(psd)
    assert drawing_shape(psd, tagged=True) == 'line'
    project = Project()
    project.add('Level', psd)
    (entry,) = projects.summary(projects.OpenProject(project))['objects']
    assert 'banded' not in entry
    psd.bandwidth = np.full(10, 2.0)
    assert is_banded(psd) and drawing_shape(psd, tagged=True) == 'steps'
    assert projects.summary(projects.OpenProject(project))['objects'][0]['banded'] is True


def test_the_server_answers_children_and_refuses_an_unknown_name():
    async def check(client, socket):
        await socket.recv()        # hello
        # an import reports its progress as events before it answers
        await socket.send(frames.encode_text({'type': 'request', 'id': 99, 'method': 'project.import',
                                              'params': {'path': str(PLATE / 'modal_spectra.nc4')}}))
        while True:
            imported = frames.decode(await socket.recv())
            if imported.get('id') == 99:
                break
        frf = next(o['name'] for o in imported['result']['project']['objects']
                   if o['kind'] == 'frf')
        held = await client.call('project.children', {'name': frf})
        assert held['result']['kind'] == 'grid'
        missing = await client.call('project.children', {'name': 'nope'})
        assert missing['error']['code'] == 'not_found'

    asyncio.run(_session(check))


def test_children_needs_an_open_project():
    with pytest.raises(ProtocolError, match='none is open'):
        projects.children(None, {'name': 'x'})


def test_sine_objects_open_into_their_control_dofs(validate):
    """The rows under a sine specification or a level set are its control
    DOFs."""
    from hertzforge.core.sine import SineSweepSpecification, SineTone

    project = Project()
    tone = SineTone('Up', 0.5, [100.0, 500.0], [[2.0, 1.0]] * 2, [0], [100.0])
    project.add('Profile', SineSweepSpecification([tone], ['101Z+', '102Z+'],
                                                  ordinate_unit='m/s**2'))
    held = tree.children(project, 'Profile')
    validate(held, 'children')
    assert held == {'kind': 'channels', 'channels': [
        {'dof': '101Z+', 'quantity': 'acceleration'}, {'dof': '102Z+', 'quantity': 'acceleration'}]}


def test_every_object_that_holds_items_says_it_opens(plate, validate):
    """The shell opens the rows the summary marks, and keeps no list of kinds."""
    from hertzforge.core.prediction import Predictions
    from hertzforge.core.report import Report

    project = plate.project
    project.add('Empty Report', Report())
    filled = Report()
    filled.blocks.append({'kind': 'text', 'text': 'What the test was for, in a few words.'})
    project.add('Filled Report', filled)
    project.add('No Predictions', Predictions())
    listed = {entry['name']: entry for entry in projects.summary(plate)['objects']}
    for name in project:
        held = tree.children(project, name)
        validate(held, 'children')
        assert listed[name]['opens'] is (held['kind'] != 'none'), name
    assert listed['Filled Report']['opens'] and not listed['Empty Report']['opens']
    assert not listed['No Predictions']['opens']
    rows = tree.children(project, 'Filled Report')
    assert rows == {'kind': 'items', 'items': [
        {'label': 'Text', 'detail': 'What the test was for, in a few words.'}]}
    # picking a block shows what the report shows, not a refusal
    shown = projects.show(plate, {'objects': ['Filled Report'],
                                  'records': {'Filled Report': [0]}, 'part': None})
    assert shown['views']


def test_a_sine_specification_opens_onto_its_control_dofs():
    from hertzforge.core.sine import SineSweepSpecification

    project = Project()
    project.add('Sweep', SineSweepSpecification([], ['1X+', '2Y+', '3Z+']))
    assert tree.opens(project['Sweep'])
    held = tree.children(project, 'Sweep')
    assert [row['dof'] for row in held['channels']] == ['1X+', '2Y+', '3Z+']


def test_asds_are_one_column_and_cross_terms_a_matrix():
    from hertzforge.core.data import Psd

    f = np.arange(10.0, 60.0, 10.0)
    dofs = ['1X+', '2Y+', '3Z+']
    project = Project()
    # each record against itself: nothing to tell apart but the DOF
    project.add('Autos', Psd(f, np.ones((3, f.size)), dofs, dofs, ordinate_dim='acceleration',
                             ordinate_unit='g'))
    held = tree.children(project, 'Autos')
    assert held['columns'] == [''] and held['cells'] == [[0], [1], [2]]
    assert [row['dof'] for row in held['rows']] == dofs
    # with cross terms the references are the columns, as before
    pairs = [(a, b) for a in dofs for b in dofs]
    project.add('Matrix', Psd(f, np.ones((9, f.size)), [a for a, _b in pairs],
                              [b for _a, b in pairs], ordinate_dim='acceleration',
                              ordinate_unit='g'))
    full = tree.children(project, 'Matrix')
    assert full['columns'] == dofs and len(full['cells']) == 3 and len(full['cells'][0]) == 3
