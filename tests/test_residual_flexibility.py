"""The residual flexibility of a solved shape set: what the modes the solve
did not reach add to the response to a force.

The truth is the dense solve of the same model, every mode it has: the
residual is the sum over the modes above the set's last of
phi phi^T / (m omega^2), which uses no static solve at all. On a test
geometry it is that sum read through the same projection the modes are
read through.
"""

from __future__ import annotations

import numpy as np
import pytest
from test_fem import ALUMINUM

import hertzforge
from hertzforge.core import fem
from hertzforge.core.correlate import project_shapes
from hertzforge.core.fem import GroupProperties, Model
from hertzforge.core.shapes import ShapeSet

SOLVED = 12


def _plate(nx=6, ny=4, width=1.2, height=0.8):
    """A free rectangular plate: no two of its low modes share a frequency,
    so where the solve stops is the same in any solver."""
    model = fem.Model('plate')
    for j in range(ny + 1):
        for i in range(nx + 1):
            model.add_node(1 + j * (nx + 1) + i, i * width / nx, j * height / ny, 0.0)
    for j in range(ny):
        for i in range(nx):
            n = 1 + j * (nx + 1) + i
            model.add_plate((n, n + 1, n + nx + 2, n + nx + 1), ALUMINUM, 0.01)
    geometry = model.geometry()
    geometry.group_properties = {int(geometry.group_id[0]): GroupProperties(ALUMINUM, 0.01)}
    return geometry


def _solved():
    project = hertzforge.Project()
    project.add('Plate', _plate())
    shapes = project.solve_modes('Plate', num_modes=SOLVED)
    return project, shapes


def _left_out(project, shapes):
    """The dense solve's elastic modes above the set's last, as a set."""
    every = Model.from_geometry(project['Plate'], name='Plate').eigensolution(solver='dense')
    top = project[shapes].frequency.max()
    above = np.flatnonzero(every.frequency > top)
    assert every.frequency[above[0]] > 1.01 * top, 'the cut falls between two modes'
    assert np.allclose(every.modal_mass, 1.0)
    return ShapeSet(every.frequency[above], every.damping[above], every.coordinate,
                    np.real(np.asarray(every.shape_matrix))[above], mass_unit='kg')


def _flexibility(rows, columns, frequency):
    """sum_r rows_r columns_r^T / omega_r^2, the modes' mass 1."""
    return (rows.T / (2 * np.pi * frequency) ** 2) @ columns


def _close(a, b, rtol):
    return np.abs(a - b).max() <= rtol * np.abs(b).max()


def test_it_is_the_flexibility_of_every_mode_the_solve_did_not_reach():
    project, shapes = _solved()
    forces = ['18Z+', '1Z+', '33RX+', '9X+']
    residual = project.residual_flexibility(shapes, forces)
    out = _left_out(project, shapes)
    phi = np.asarray(out.shape_matrix)
    at = [list(out.coordinate).index(f) for f in forces]
    truth = _flexibility(phi, phi[:, at], out.frequency)
    assert residual.shape == (len(out.coordinate), 4)
    assert _close(residual, truth, 1e-8)
    # at a drive point every mode left out can only add to it
    assert residual[at[0], 0] > 0 and residual[at[1], 1] > 0
    negative = project.residual_flexibility(shapes, ['1Z-'])
    assert _close(negative[:, 0], -residual[:, 1], 1e-14)


def test_a_column_is_computed_once_and_kept(monkeypatch):
    project, shapes = _solved()
    calls = []
    real = Model.static_deflections

    def counted(self, forces, *args, **kwargs):
        calls.append(list(forces))
        return real(self, forces, *args, **kwargs)

    monkeypatch.setattr(Model, 'static_deflections', counted)
    first = project.residual_flexibility(shapes, ['18Z+', '1Z+'])
    again = project.residual_flexibility(shapes, ['1Z-', '18Z+', '25Z+'])
    assert calls == [['18Z+', '1Z+'], ['25Z+']], 'only the new force is solved'
    assert np.array_equal(again[:, 0], -first[:, 1])
    assert np.array_equal(again[:, 1], first[:, 0])


def test_modes_of_a_model_that_has_changed_are_refused():
    project, shapes = _solved()
    project.residual_flexibility(shapes, ['18Z+'])
    plate = project['Plate']
    group = next(iter(plate.group_properties))
    plate.group_properties = {group: GroupProperties(ALUMINUM, 0.012)}
    with pytest.raises(ValueError, match='not the modes of Plate as it stands'):
        project.residual_flexibility(shapes, ['18Z+'])


def test_a_set_with_no_model_behind_it_is_refused():
    project, shapes = _solved()
    project.add('Typed', ShapeSet([10.0], [0.01], ['1Z+'], np.ones((1, 1)), mass_unit='kg'))
    with pytest.raises(ValueError, match='not solved from a finite element model'):
        project.residual_flexibility('Typed', ['1Z+'])
    project.link('Plate', 'Typed')
    with pytest.raises(ValueError, match='does not have the DOFs of the model of Plate'):
        project.residual_flexibility('Typed', ['1Z+'])
    project.remove('Plate')
    with pytest.raises(ValueError, match="solved on 'Plate', which is no longer"):
        project.residual_flexibility(shapes, ['1Z+'])


def test_at_a_test_geometry_it_is_read_through_the_modes_projection():
    """Test nodes a millimeter from model nodes, one measured in a turned
    frame: each reference channel's force acts at its matched model node
    along the channel's own direction, and the deflections are read at the
    channels as the modes are, so the result is the left-out modes'
    flexibility read through that same projection."""
    project, shapes = _solved()
    project.link('Plate', shapes)
    plate = project['Plate']
    test = hertzforge.Geometry(
        node_id=[101, 102, 103],
        node_xyz=[[0.401, 0.2, 0.0], [1.0, 0.601, 0.0], [0.2, 0.4, 0.001]],
        node_disp_cs=[5, 0, 0], cs_id=[5], cs_type=[0], cs_name=['turned'],
        cs_matrix=[[[0, 0, 1], [0, 1, 0], [-1, 0, 0], [0, 0, 0]]])
    test.define_units('m')
    project.add('Test', test)
    project.add('Channels', hertzforge.ChannelTable({
        'channel': [1, 2, 3, 4],
        'node': ['101', '102', '101', '103'],
        'direction': ['X+', 'Z-', 'Y+', 'Z+'],
        'role': ['reference', 'reference', 'response', 'response'],
        'unit': ['N', 'N', 'g', 'g'],
        'channel_type': ['force', 'force', 'acceleration', 'acceleration']}))
    project.link('Test', 'Channels')
    references = ['101X+', '102Z-']
    residual = project._residual_at_table(shapes, 'Channels', references)
    assert residual.description == references
    target = ShapeSet([], [], residual.coordinate, np.zeros((0, len(residual.coordinate))))
    seen, _report = project_shapes(_left_out(project, shapes), plate, target, test)
    phi = np.asarray(seen.shape_matrix)
    at = [list(seen.coordinate).index(r) for r in references]
    truth = _flexibility(phi, phi[:, at], seen.frequency)
    # the residual is about a hundredth of the static deflection it is taken from, so
    # the static solve's round-off (a part in 1e9) is a part in 1e7 of it
    assert _close(np.asarray(residual.shape_matrix).T, truth, 1e-7)
    # the turned frame puts 101X along the plate's normal: the drive point bends
    assert residual.shape_matrix[0][list(residual.coordinate).index('101X+')] > 0


def test_a_set_with_no_record_of_its_solve_is_read_on_its_geometrys_model():
    """A file written before Solve Modes kept its recipe: the set linked to
    the geometry it was solved on is that geometry's, once its modes are
    checked to be that model's modes; modes of another model are refused."""
    project, shapes = _solved()
    truth = project.residual_flexibility(shapes, ['18Z+'])
    modes = project[shapes]
    project.add('Older', ShapeSet(modes.frequency, modes.damping, modes.coordinate,
                                  modes.shape_matrix, mass_unit='kg'))
    project.link('Plate', 'Older')
    assert 'Older' not in project.provenance
    assert _close(project.residual_flexibility('Older', ['18Z+']), truth, 1e-8)
    project.add('Thicker', _plate())
    plate = project['Thicker']
    plate.group_properties = {next(iter(plate.group_properties)):
                              GroupProperties(ALUMINUM, 0.012)}
    project.add('Unlinked', ShapeSet(modes.frequency, modes.damping, modes.coordinate,
                                     modes.shape_matrix, mass_unit='kg'))
    project.link('Thicker', 'Unlinked')
    with pytest.raises(ValueError, match='not the modes of Thicker as it stands'):
        project.residual_flexibility('Unlinked', ['18Z+'])


# ---- added where the forces are known: Expand at a channel table --------------------


def _channels(**changes):
    columns = {'channel': [1, 2, 3, 4],
               'node': ['18', '18', '1', '33'],
               'direction': ['Z+', 'Z+', 'Z+', 'Z-'],
               'role': ['reference', 'response', 'response', 'response'],
               'unit': ['N', 'g', 'g', 'g'],
               'channel_type': ['force', 'acceleration', 'acceleration', 'acceleration']}
    columns.update(changes)
    return hertzforge.ChannelTable(columns)


def _expanded(project, shapes, quantity, residual):
    elastic = [k for k, f in enumerate(project[shapes].frequency) if f > 0.0]
    modal = project.synthesize_modal_frfs(shapes, sample_rate=512.0, frame_length=64,
                                          quantity=quantity, modes=elastic, residual=residual)
    return project[project.expand(modal, 'Channels')]


@pytest.mark.parametrize('quantity, power', [('displacement', 0), ('acceleration', 2)])
def test_expand_adds_it_turned_into_the_modal_frfs_quantity(quantity, power):
    project, shapes = _solved()
    project.add('Channels', _channels())
    plain = _expanded(project, shapes, quantity, residual=False)
    full = _expanded(project, shapes, quantity, residual=True)
    assert full.transform_report.flexibility_of == shapes
    assert plain.transform_report.flexibility_of is None
    assert full.response_dof == ['18Z+', '1Z+', '33Z-'] == plain.response_dof
    out = _left_out(project, shapes)
    phi = np.asarray(out.shape_matrix)
    where = list(out.coordinate)
    rows = [where.index(d) for d in ('18Z+', '1Z+', '33Z+')]
    truth = _flexibility(phi[:, rows], phi[:, [where.index('18Z+')]], out.frequency)[:, 0]
    truth[2] = -truth[2]                                  # 33Z- reads the other way
    omega = 2 * np.pi * full.abscissa
    turn = (1j * omega) ** power
    added = full.ordinate - plain.ordinate
    assert _close(added, truth[:, np.newaxis] * turn[np.newaxis, :], 1e-7)
    if power == 0:
        # at 0 Hz, the elastic modes and the residual are the model's static deflection
        static = Model.from_geometry(project['Plate']).static_deflections(['18Z+'])
        dofs = Model.from_geometry(project['Plate']).dof_strings()
        expected = static[[dofs.index('18Z+'), dofs.index('1Z+'), dofs.index('33Z+')], 0]
        expected[2] = -expected[2]
        assert _close(full.ordinate[:, 0].real, expected, 1e-8)


def test_expand_with_the_residual_reads_no_strain_gauge():
    project, shapes = _solved()
    project.add('Channels', _channels(channel_type=['force', 'acceleration', 'acceleration',
                                                    'strain'], unit=['N', 'g', 'g', 'ue']))
    modal = project.synthesize_modal_frfs(shapes, sample_rate=512.0, frame_length=64,
                                          residual=True)
    with pytest.raises(ValueError, match='not read at a strain gauge'):
        project.expand(modal, 'Channels')


def test_at_a_test_geometry_expand_adds_it_through_the_modes_projection():
    project, shapes = _solved()
    project.link('Plate', shapes)
    test = hertzforge.Geometry(
        node_id=[101, 102], node_xyz=[[0.401, 0.2, 0.0], [1.0, 0.601, 0.0]],
        node_disp_cs=[5, 0], cs_id=[5], cs_type=[0], cs_name=['turned'],
        cs_matrix=[[[0, 0, 1], [0, 1, 0], [-1, 0, 0], [0, 0, 0]]])
    test.define_units('m')
    project.add('Test', test)
    project.add('Channels', hertzforge.ChannelTable({
        'channel': [1, 2, 3], 'node': ['101', '101', '102'], 'direction': ['X+', 'X+', 'Z-'],
        'role': ['reference', 'response', 'response'], 'unit': ['N', 'g', 'g'],
        'channel_type': ['force', 'acceleration', 'acceleration']}))
    project.link('Test', 'Channels')
    plain = _expanded(project, shapes, 'acceleration', residual=False)
    full = _expanded(project, shapes, 'acceleration', residual=True)
    target = ShapeSet([], [], ['101X+', '102Z-'], np.zeros((0, 2)))
    seen, _report = project_shapes(_left_out(project, shapes), project['Plate'], target, test)
    phi = np.asarray(seen.shape_matrix)
    truth = _flexibility(phi, phi[:, [0]], seen.frequency)[:, 0]
    omega = 2 * np.pi * full.abscissa
    assert full.response_dof == ['101X+', '102Z-']
    assert _close(full.ordinate - plain.ordinate,
                  -truth[:, np.newaxis] * omega[np.newaxis, :] ** 2, 1e-7)


# ---- after the geometry is edited ---------------------------------------------------


def test_a_node_nothing_touches_added_after_the_solve_leaves_the_residual_as_it_was():
    """A node added to the geometry with no element on it (a point placed by
    hand) is grounded in the solve, so the model is the one the modes were
    solved on and its residual is read as before; the expansion at a
    channel table goes through."""
    project, shapes = _solved()
    project.add('Channels', _channels())
    before = project.residual_flexibility(shapes, ['18Z+', '1Z+'])
    project['Plate'].add_node([5.0, 5.0, 5.0], node_id=9999)
    after = project.residual_flexibility(shapes, ['18Z+', '1Z+'])
    assert _close(after, before, 1e-10)
    full = _expanded(project, shapes, 'displacement', residual=True)
    assert full.transform_report.flexibility_of == shapes


def test_a_node_nothing_touched_removed_after_the_solve_leaves_the_residual_as_it_was():
    """A node with no element on it when the modes were solved did not move
    in any mode; deleting it afterwards leaves the model as it was."""
    project = hertzforge.Project()
    project.add('Plate', _plate())
    project['Plate'].add_node([5.0, 5.0, 5.0], node_id=9999)
    shapes = project.solve_modes('Plate', num_modes=SOLVED)
    assert '9999Z+' in project[shapes].coordinate
    before = project.residual_flexibility(shapes, ['18Z+'])
    project['Plate'].delete_nodes([9999])
    project._residuals.clear()
    after = project.residual_flexibility(shapes, ['18Z+'])
    assert _close(after, before, 1e-10)
    assert after[list(project[shapes].coordinate).index('9999Z+'), 0] == 0.0


def test_an_element_removed_after_the_solve_is_named_and_expand_says_what_to_do():
    """A corner element deleted with its corner node changes the model: the
    refusal names the node the modes move at that the geometry lost, and
    Expand says to solve and synthesize again or to leave the residual out,
    which still expands the modes alone."""
    project, shapes = _solved()
    project.add('Channels', _channels())
    elastic = [k for k, f in enumerate(project[shapes].frequency) if f > 0.0]
    modal = project.synthesize_modal_frfs(shapes, sample_rate=512.0, frame_length=64,
                                          modes=elastic, residual=True)
    plate = project['Plate']
    corner = [int(e) for e, conn in zip(plate.elem_id, plate.elem_conn, strict=True)
              if 1 in conn]
    plate.delete_elements(corner, nodes=True)
    assert 1 not in plate.node_id
    with pytest.raises(ValueError, match=r'Plate Modes moves at node 1, which Plate no longer '
                                         r'has\): solve its modes again on Plate as it is now'):
        project.residual_flexibility(shapes, ['18Z+'])
    with pytest.raises(ValueError, match=r'synthesize the modal FRFs again from the new set; or '
                                         r'synthesize them without the Residual'):
        project.expand(modal, 'Channels')
    plain = project.synthesize_modal_frfs(shapes, sample_rate=512.0, frame_length=64,
                                          modes=elastic)
    assert project[project.expand(plain, 'Channels')].response_dof == ['18Z+', '1Z+', '33Z-']
