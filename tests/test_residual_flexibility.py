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
