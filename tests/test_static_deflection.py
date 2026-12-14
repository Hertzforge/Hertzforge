"""A model's static deflection under a unit force, the truth the residual
flexibility is measured from.

Each answer is checked against one that does not use the static solve: the
cantilever's tip against PL^3/3EI, and every model against the sum over all
of its elastic modes of phi phi^T f / omega^2, which the dense eigensolution
gives whole for a model this small. A free model has no static answer to an
unbalanced force; the solve balances it by inertia, and that is exactly the
elastic modes' sum, so the two must agree to round-off.
"""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import fem

STEEL = fem.Material('steel', youngs_modulus=200e9, density=7850, poissons_ratio=0.3)
BAR = fem.Section.rectangle('bar', 0.02, 0.03)


def _beam(elements=20, first=100, start=(0.0, 0.0, 0.0), model=None):
    model = model or fem.Model('beam')
    for i in range(elements + 1):
        model.add_node(first + i, start[0] + i / elements, start[1], start[2])
    model.add_chain(range(first, first + elements + 1), STEEL, BAR)
    return model


def _modal_sum(model, forces, fixed=()):
    """Every elastic mode's phi phi^T f / omega^2, from the dense solve."""
    shapes = model.eigensolution(fixed=fixed, solver='dense')
    phi = np.real(np.asarray(shapes.shape_matrix))
    elastic = shapes.frequency > 0.0
    omega2 = (2.0 * np.pi * shapes.frequency[elastic]) ** 2
    dofs = list(shapes.coordinate)
    columns = []
    for force in forces:
        k = dofs.index(force[:-1] + '+')
        sign = -1.0 if force.endswith('-') else 1.0
        columns.append(sign * (phi[elastic].T @ (phi[elastic, k] / omega2)))
    return np.column_stack(columns)


def _close(a, b, rtol):
    return np.abs(a - b).max() <= rtol * np.abs(b).max()


def test_a_cantilevers_tip_moves_pl3_over_3ei():
    model = _beam()
    tip = model.static_deflections(['120Y+', '120Z+'], fixed=['100'])
    dofs = model.dof_strings()
    # the default orientation puts the section's z along global Y: a Y
    # force bends it about its y axis, a Z force about its z axis
    assert tip[dofs.index('120Y+'), 0] == pytest.approx(1.0 / (3 * 200e9 * BAR.iy), rel=1e-9)
    assert tip[dofs.index('120Z+'), 1] == pytest.approx(1.0 / (3 * 200e9 * BAR.iz), rel=1e-9)
    assert _close(tip, _modal_sum(model, ['120Y+', '120Z+'], fixed=['100']), 1e-8)


def test_a_free_model_is_relieved_and_deflects_as_every_elastic_mode_sums():
    """No support, so no K^-1 f: the force is balanced by inertia, and the
    answer is the sum over all the elastic modes, a force read negative the
    negative of it."""
    model = _beam()
    forces = ['110Y+', '120Z-', '105X+', '113RX+']
    static = model.static_deflections(forces)
    assert static.shape == (model.num_dof, 4)
    assert _close(static, _modal_sum(model, forces), 1e-8)
    plus = model.static_deflections(['120Z+'])
    assert _close(plus[:, 0], -static[:, 1], 1e-12)


def test_parts_that_float_apart_are_each_relieved():
    """Three parts: eighteen motions strain nothing, more than the solve
    asks for at first, so it asks again until the motions it finds stop
    being all rigid."""
    model = _beam(elements=8)
    _beam(elements=8, first=200, start=(0.0, 0.5, 0.0), model=model)
    _beam(elements=8, first=300, start=(0.0, 1.0, 0.0), model=model)
    assert np.sum(model.eigensolution(solver='dense').frequency == 0.0) == 18
    forces = ['104Y+', '206Z+', '303X+']
    static = model.static_deflections(forces)
    assert _close(static, _modal_sum(model, forces), 1e-8)
    dofs = model.dof_strings()
    first = [i for i, d in enumerate(dofs) if d.startswith('1')]
    assert np.abs(static[first, 1]).max() < 1e-12 * np.abs(static[:, 1]).max(), \
        'a force on one part does not move the other'


def test_a_force_in_a_turned_frame_acts_along_that_frame():
    """A node measured in a turned displacement frame takes the force along
    its own axes and writes its deflection in them, as its shapes are."""
    model = _beam()
    turn = np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    model.displacement_frames = {110: turn}
    static = model.static_deflections(['110X+'])
    assert _close(static, _modal_sum(model, ['110X+']), 1e-8)
    plain = _beam().static_deflections(['110Y+'])
    dofs = model.dof_strings()
    # the frame's X is the global Y: the same bending, read at 110 in its frame
    assert static[dofs.index('115Y+'), 0] == pytest.approx(plain[dofs.index('115Y+'), 0], rel=1e-9)


def test_a_force_where_the_model_has_none_is_refused():
    model = _beam()
    with pytest.raises(ValueError, match='no degree of freedom 999X'):
        model.static_deflections(['999X+'])
    with pytest.raises(ValueError, match='100Y\\+ is held'):
        model.static_deflections(['100Y+'], fixed=['100'])
