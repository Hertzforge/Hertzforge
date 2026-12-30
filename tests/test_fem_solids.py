"""Solid elements: the hexahedron with incompatible modes, the wedge and
the tetrahedron (2026-09-30, for the Frame-Wing example — a
half-inch ladder frame that beams describe poorly and plates not at
all).

What is pinned: a brick's volume and mass; rigid motions strain nothing,
distorted or not; a constant strain is exact on a distorted brick (the
patch test the incompatible modes were given Taylor's form to pass); a
bar of bricks one element deep bends like the beam element, which a
plain trilinear brick cannot do; one flat brick through a thin plate
deflects as the plate does; a plate of bricks one element thick
vibrates like the plate element; the rotations only solids touch are
grounded; dense and sparse agree; a solid block builds from a geometry
and comes back out of one.
"""

from __future__ import annotations

import numpy as np
import pytest
from test_fem import ALUMINUM

from hertzforge.core import fem
from hertzforge.core.fem import (
    GroupProperties,
    Material,
    Model,
    Section,
    _hex_matrices,
    _solid_volume,
    _tet_matrices,
    _wedge_matrices,
)

CUBE = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0],
                 [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], float) * 0.01


def _rigid(xyz):
    """Six rigid motions over these nodes, three translations per node."""
    out = np.zeros((3 * len(xyz), 6))
    for i, x in enumerate(xyz):
        out[3 * i:3 * i + 3, :3] = np.eye(3)
        out[3 * i:3 * i + 3, 3:] = [[0, x[2], -x[1]], [-x[2], 0, x[0]],
                                    [x[1], -x[0], 0]]
    return out


@pytest.mark.parametrize('distort', [0.0, 0.002])
def test_a_brick_weighs_its_volume_and_strains_nothing_when_rigid(distort):
    rng = np.random.default_rng(1)
    xyz = CUBE + rng.uniform(-distort, distort, CUBE.shape)
    stiffness, mass = _hex_matrices(ALUMINUM, xyz)
    volume = _solid_volume(xyz)
    assert mass.sum() / 3 == pytest.approx(ALUMINUM.density * volume, rel=1e-12)
    assert np.abs(stiffness @ _rigid(xyz)).max() < 1e-9 * np.abs(stiffness).max()
    assert np.allclose(stiffness, stiffness.T)


def test_a_distorted_brick_carries_a_constant_strain_exactly():
    """The patch test: u = eps x on a brick that is not a parallelepiped
    stores exactly V eps^2 (lambda + 2 mu) — Taylor's form of the
    incompatible modes, with the bubble strains taken from the centroid."""
    rng = np.random.default_rng(1)
    xyz = CUBE + rng.uniform(-0.002, 0.002, CUBE.shape)
    stiffness, _mass = _hex_matrices(ALUMINUM, xyz)
    u = np.zeros(24)
    u[0::3] = 1e-3 * xyz[:, 0]
    E, nu = ALUMINUM.youngs_modulus, ALUMINUM.poissons_ratio
    lame = E * nu / ((1 + nu) * (1 - 2 * nu))
    energy = _solid_volume(xyz) * 1e-6 * (lame + 2 * ALUMINUM.shear_modulus)
    assert u @ stiffness @ u == pytest.approx(energy, rel=1e-10)


def test_the_wedge_and_the_tetrahedron_agree_with_themselves():
    wedge = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0],
                      [0, 0, 1], [1, 0, 1], [0, 1, 1]], float) * 0.01
    tet = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], float) * 0.01
    for xyz, matrices in ((wedge, _wedge_matrices), (tet, _tet_matrices)):
        stiffness, mass = matrices(ALUMINUM, xyz)
        assert mass.sum() / 3 == pytest.approx(
            ALUMINUM.density * _solid_volume(xyz), rel=1e-12)
        assert np.abs(stiffness @ _rigid(xyz)).max() < 1e-9 * np.abs(stiffness).max()
    assert _solid_volume(wedge) == pytest.approx(0.5e-6)
    assert _solid_volume(tet) == pytest.approx(1e-6 / 6)


#: a straight element of each family, unit size
_FAMILIES = {
    8: CUBE / 0.01,
    6: np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [0, 1, 1]], float),
    4: np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], float),
}

_FAMILIES[10] = np.vstack([_FAMILIES[4]] + [
    (_FAMILIES[4][a] + _FAMILIES[4][b]) / 2
    for a, b in ((0, 1), (1, 2), (0, 2), (0, 3), (1, 3), (2, 3))])


@pytest.mark.parametrize('nodes', sorted(_FAMILIES))
def test_a_family_built_all_at_once_is_the_one_element_functions(nodes):
    """`_solid_matrices_many` builds every element of a kind in one set
    of array calls, the isotropic product B^T D B folded into the
    gradients and the brick's bubble modes condensed out in a batch; the
    one-element functions are the reference, and on fifty distorted
    elements of each family, scaled over a factor of four, both matrices
    agree to 1e-12 of their largest entry."""
    rng = np.random.default_rng(nodes)
    base = _FAMILIES[nodes]
    xyz = ((base[None] + rng.uniform(-0.1, 0.1, (50,) + base.shape))
           * rng.uniform(0.005, 0.02, (50, 1, 1)))
    stiffness, mass = fem._solid_matrices_many(ALUMINUM, xyz)
    assert stiffness.shape == mass.shape == (50, 3 * nodes, 3 * nodes)
    for e in range(50):
        k, m = fem._solid_matrices(ALUMINUM, xyz[e])
        assert np.abs(stiffness[e] - k).max() <= 1e-12 * np.abs(k).max()
        assert np.abs(mass[e] - m).max() <= 1e-12 * np.abs(m).max()


def test_the_solid_chunks_come_back_in_order_from_the_threads():
    """`_batches` builds the solids' chunks on a thread pool, a few at
    a time: the chunks come back in the order they were given, on more
    than one thread, and one chunk alone stays on the caller's."""
    import threading

    seen = []
    # work this quick lets one pool thread drain every job before another
    # starts, so the first two jobs wait for each other: they can only meet
    # on two threads, and a serial `_on_threads` times out here
    pair = threading.Barrier(2, timeout=10)

    def work(job):
        seen.append(threading.get_ident())
        if job < 2:
            pair.wait()
        return job * 2

    assert list(fem._on_threads(work, list(range(20)), threads=4)) == [2 * q for q in range(20)]
    assert len(set(seen)) > 1
    seen.clear()
    assert list(fem._on_threads(work, [7])) == [14]
    assert seen == [threading.get_ident()]


def _bar_of_bricks(length=0.5, depth=0.02, along=25, deep=1):
    """A bar meshed with bricks, `deep` through its depth and its width."""
    model = Model()
    xs = np.linspace(0, length, along + 1)
    ys = np.linspace(0, depth, deep + 1)
    ids = {}
    for k, z in enumerate(ys):
        for j, y in enumerate(ys):
            for i, x in enumerate(xs):
                ids[i, j, k] = model.add_node(len(ids) + 1, x, y, z)
    for k in range(deep):
        for j in range(deep):
            for i in range(along):
                model.add_solid([ids[i, j, k], ids[i + 1, j, k],
                                 ids[i + 1, j + 1, k], ids[i, j + 1, k],
                                 ids[i, j, k + 1], ids[i + 1, j, k + 1],
                                 ids[i + 1, j + 1, k + 1], ids[i, j + 1, k + 1]],
                                ALUMINUM)
    return model


def test_one_layer_of_bricks_bends_like_the_beam():
    """A free bar 25 to 1, one brick deep, against the beam element: the
    first bending pair within two percent (the beam is Euler-Bernoulli;
    the brick carries the little shear a bar this slender has). A plain
    trilinear brick puts the same mode about a third high."""
    bricks = _bar_of_bricks()
    shapes = bricks.eigensolution(num_modes=10)
    assert int(np.sum(shapes.frequency == 0.0)) == 6
    beam = Model()
    for i, x in enumerate(np.linspace(0, 0.5, 26)):
        beam.add_node(i + 1, x, 0, 0)
    beam.add_chain(range(1, 27), ALUMINUM, Section.rectangle('bar', 0.02, 0.02))
    reference = beam.eigensolution(num_modes=10).frequency
    bending = shapes.frequency[6:8]
    assert bending == pytest.approx(reference[6:8], rel=0.02), (
        bending, reference[6:8])
    # the rotations of every node are grounded: only solids touch them
    assert bricks.dangling_rotations() == bricks.node_ids


def test_a_plate_of_bricks_vibrates_like_the_plate():
    """A thin free plate, a hundred to one, meshed 16 x 16 one brick
    thick, against the plate element on the same grid: the first seven
    elastic modes within 1.5 % (measured: 0.3 % on the bending pairs,
    1.3 % on the twisting pair). A second layer of bricks changes
    nothing — the thickness is one brick's business — while the in-plane
    mesh is what converges, an 8 x 8 grid of bricks sitting 18 % high on
    the twisting pair where the plate element is already there."""
    from test_fem import square_plate

    plate = square_plate(16)   # the plate element's mesh
    reference = plate.eigensolution(num_modes=13).frequency[6:13]
    found = _brick_plate(16).eigensolution(num_modes=13).frequency[6:13]
    assert found == pytest.approx(reference, rel=0.015), (found, reference)


def _brick_plate(n, side=1.0, thickness=0.01):
    """A free square plate meshed `n` x `n` bricks, one through the
    thickness."""
    bricks = Model()
    grid = np.linspace(0, side, n + 1)
    ids = {}
    for k, z in enumerate((0.0, thickness)):
        for j, y in enumerate(grid):
            for i, x in enumerate(grid):
                ids[i, j, k] = bricks.add_node(len(ids) + 1, x, y, z)
    for j in range(n):
        for i in range(n):
            bricks.add_solid([ids[i, j, 0], ids[i + 1, j, 0], ids[i + 1, j + 1, 0],
                              ids[i, j + 1, 0], ids[i, j, 1], ids[i + 1, j, 1],
                              ids[i + 1, j + 1, 1], ids[i, j + 1, 1]], ALUMINUM)
    return bricks


#: the same plate as a solid 1/100 as thick as it is wide, lambda^2 of its first
#: six elastic modes by a Ritz solution in products of Legendre polynomials to
#: degree 12, worked apart from this code: thickness takes 0.02 to 0.2 percent
#: off the thin plate's table (2026-12-28)
FREE_SQUARE_SLAB = [13.4439, 19.5890, 24.2595, 34.7402, 34.7402, 61.0259]


def test_a_plate_of_bricks_matches_the_classical_values():
    """The brick held to the free plate's own frequencies, not only to the
    plate element (Brandon, 2026-10-11): six rigid modes and the elastic
    ones from above, closing as the mesh is refined. Measured:
    0.3/0.5/0.7/0.7/0.7/2.3 percent at 16 x 16, 0.2/0.2/0.3/0.3/0.3/1.0
    at 24 x 24."""
    from test_fem import plate_lambdas

    coarse = _brick_plate(16).eigensolution(num_modes=12)
    assert int(np.sum(coarse.frequency == 0.0)) == 6
    coarse = plate_lambdas(coarse, 1.0, 0.01, ALUMINUM, 6)
    for computed, exact, room in zip(coarse, FREE_SQUARE_SLAB,
                                     (1.004, 1.01, 1.01, 1.01, 1.01, 1.03)):
        assert exact <= computed <= exact * room, (
            f'lambda^2 {computed:.3f} against {exact}')
    fine = plate_lambdas(_brick_plate(24).eigensolution(num_modes=12),
                         1.0, 0.01, ALUMINUM, 6)
    assert np.all((FREE_SQUARE_SLAB <= fine) & (fine < coarse)), fine
    assert np.all(fine <= np.array(FREE_SQUARE_SLAB) * 1.012), fine


def test_dense_and_sparse_agree_on_solids():
    model = _bar_of_bricks(along=10)
    dense = model.eigensolution(num_modes=12, solver='dense').frequency
    sparse = model.eigensolution(num_modes=12, solver='sparse').frequency
    assert sparse == pytest.approx(dense, rel=1e-7, abs=1e-6)


def test_a_solid_is_refused_flat_inverted_or_rigid():
    model = Model()
    for node, xyz in enumerate(CUBE, 1):
        model.add_node(node, *xyz)
    for node, xyz in enumerate(CUBE[:4] * [1, 1, 0] + [0.02, 0, 0], 9):
        model.add_node(node, *xyz)                  # four more, all flat
    with pytest.raises(ValueError, match='no volume'):
        model.add_solid([1, 2, 3, 4, 9, 10, 11, 12], ALUMINUM)
    with pytest.raises(ValueError, match='not rigid'):
        model.add_solid(range(1, 9), fem.RIGID)
    with pytest.raises(ValueError, match='eight, six, four or ten'):
        model.add_solid(range(1, 6), ALUMINUM)


def _thin_sheet(kind, thickness, across=8):
    """A free square sheet 1 m wide, one solid through its thickness."""
    if kind == 'hex':
        return _brick_plate(across, thickness=thickness)
    model = Model()
    ticks, layers = 2 * across + 1, 3
    node = {}
    for k in range(layers):
        for j in range(ticks):
            for i in range(ticks):
                node[i, j, k] = len(node) + 1
    used = set()
    solids = []
    for j in range(across):
        for i in range(across):
            corner = np.array([2 * i, 2 * j, 0])
            # six tetrahedra about the brick's diagonal, one per order of
            # the axes, which meet their neighbors' edges
            for order in ((0, 1, 2), (1, 2, 0), (2, 0, 1), (0, 2, 1), (2, 1, 0), (1, 0, 2)):
                at = [corner]
                for axis in order:
                    at.append(at[-1] + 2 * np.eye(3, dtype=int)[axis])
                if np.linalg.det(np.array(at[1:]) - at[0]) < 0:
                    at[2], at[3] = at[3], at[2]
                mids = [(at[a] + at[b]) // 2 for a, b in
                        ((0, 1), (1, 2), (0, 2), (0, 3), (1, 3), (2, 3))]
                solids.append([node[tuple(int(v) for v in p)] for p in at + mids])
    for solid in solids:
        used.update(solid)
    for (i, j, k), n in node.items():
        if n in used:
            model.add_node(n, i / (ticks - 1), j / (ticks - 1), thickness * k / (layers - 1))
    for solid in solids:
        model.add_solid(solid, ALUMINUM)
    return model


@pytest.mark.parametrize('kind, thickness, solver', [
    ('tet10', 1e-3, 'dense'), ('tet10', 1e-3, 'sparse'),
    ('hex', 3e-4, 'dense'), ('hex', 3e-4, 'sparse'),
    ('hex', 1e-4, 'dense'), ('hex', 1e-4, 'sparse')])
def test_a_very_thin_sheet_of_solids_keeps_its_bending_modes(kind, thickness, solver):
    """Its bending is a part in 1e13 of the stiffness its elements hold
    moved whole, and its first modes were given as 0 Hz. Six are rigid,
    and the rest fall with the thickness, as a sheet's do."""
    thick = _thin_sheet(kind, 3e-3).eigensolution(num_modes=8, solver='dense').frequency
    thin = _thin_sheet(kind, thickness).eigensolution(num_modes=8, solver=solver).frequency
    assert int(np.sum(thin == 0.0)) == 6
    # a coarse mesh stiffens as it thins, so the scaling is loose
    ratio = thin[6:] / thick[6:] / (thickness / 3e-3)
    assert np.all((ratio > 0.9) & (ratio < 1.6)), ratio


@pytest.mark.parametrize('solver', ['dense', 'sparse'])
@pytest.mark.parametrize('thickness', [1 / 3000, 1 / 10000])
@pytest.mark.parametrize('kind, across', [('hex', 8), ('tet10', 4)])
def test_a_very_thin_sheets_modes_are_not_mixed_by_round_off(kind, across, thickness, solver):
    """A sheet's bending frequencies are in proportion to its thickness, so
    the same mesh ten or more times thicker gives them. The solver's
    round-off passes the first of them here, and had mixed the bending modes
    with the rigid ones: a rigid mode at 0.3 Hz, and the first bending mode
    4 % low or worse."""
    known = _thin_sheet(kind, 1 / 300, across).eigensolution(num_modes=10, solver='dense')
    model = _thin_sheet(kind, thickness, across)
    try:
        modes = model.eigensolution(num_modes=10, solver=solver)
    except ValueError as refusal:
        # SuperLU, on a machine with no other factorization, cannot factor
        # the thinnest sheet, and says so
        assert solver == 'sparse' and 'elements too thin' in str(refusal)
        return
    assert int(np.sum(modes.frequency == 0.0)) == 6
    assert modes.frequency[6:] == pytest.approx(known.frequency[6:] * 300 * thickness, rel=2e-3)
    # the first three, which are apart from their neighbors, as shapes too
    up = [k for k, dof in enumerate(modes.coordinate) if str(dof).endswith('Z+')
          and 'R' not in str(dof)]
    for mode in (6, 7, 8):
        a, b = modes.shape_matrix[mode, up], known.shape_matrix[mode, up]
        assert (a @ b) ** 2 / ((a @ a) * (b @ b)) > 0.99999


def test_a_very_thin_sheet_solved_whole_keeps_every_mode():
    """Separating the lowest modes leaves the set whole and mass-normal."""
    model = _thin_sheet('tet10', 1 / 10000, 4)
    modes = model.eigensolution()
    mass, _stiffness = model.matrices()
    product = modes.shape_matrix @ mass @ modes.shape_matrix.T
    assert modes.num_shapes == 3 * len(model.node_ids)
    assert np.abs(product - np.eye(modes.num_shapes)).max() < 1e-9


@pytest.mark.parametrize('solver', ['dense', 'sparse'])
def test_a_sheet_too_thin_for_its_solids_to_resolve_is_refused(solver):
    """At 1/30,000 the elements' own stiffness holds no digit of the
    bending, and bending modes were given as 0 Hz."""
    with pytest.raises(ValueError, match='too thin for their width'):
        _thin_sheet('hex', 1 / 30000).eigensolution(num_modes=10, solver=solver)


@pytest.mark.parametrize('solver', ['dense', 'sparse'])
@pytest.mark.parametrize('kind, across, thickness, bounce', [
    ('hex', 8, 1 / 100, 1.7), ('hex', 8, 1 / 1000, 0.17), ('hex', 8, 1 / 1000, 0.017),
    ('hex', 8, 1 / 3000, 0.055), ('tet10', 4, 1 / 1000, 0.17), ('tet10', 4, 1 / 3000, 0.055),
    # 1/2000 of the sheet's first bending frequency
    ('tet10', 4, 1 / 100, 0.017)])
def test_a_thin_sheets_soft_suspension_is_not_called_rigid(kind, across, thickness, bounce, solver):
    """On a soft vertical spring at each corner a sheet slides and turns at
    0 Hz, bounces at the root of the springs over the mass, and rocks at the
    root of three times that."""
    model = _thin_sheet(kind, thickness, across)
    corners = [n for n in model.node_ids
               if model._nodes[n][2] == 0.0 and set(model._nodes[n][:2]) <= {0.0, 1.0}]
    assert len(corners) == 4
    for node in corners:
        model.add_spring(f'{node}Z+', None, model.total_mass * (2 * np.pi * bounce) ** 2 / 4)
    frequency = model.eigensolution(num_modes=8, solver=solver).frequency
    assert np.array_equal(frequency[:3], np.zeros(3))
    # the sheet's own bending lowers them by its share, under half a percent
    assert frequency[3:6] == pytest.approx(bounce * np.sqrt([1.0, 3.0, 3.0]), rel=5e-3)


def _block_with_a_flap(thickness):
    """A free block, 0.2 x 0.5 x 0.1 m, with a sheet 0.5 m square standing
    out from its lower edge, all of bricks that share their nodes. The block
    is a thousand times denser, so that it stays still."""
    dense = Material('dense', ALUMINUM.youngs_modulus, 1000 * ALUMINUM.density,
                     ALUMINUM.poissons_ratio)
    model = Model()
    x = np.concatenate([np.linspace(0.0, 0.2, 3), np.linspace(0.2, 0.7, 9)[1:]])
    y, z = np.linspace(0.0, 0.5, 9), (0.0, thickness, 0.05, 0.1)
    cells = [(i, j, k) for i in range(10) for j in range(8) for k in range(3) if i < 2 or k == 0]
    node = {}
    for i, j, k in cells:
        corners = [(i + a, j + b, k + c) for c in (0, 1) for a, b in ((0, 0), (1, 0), (1, 1), (0, 1))]
        for at in corners:
            if at not in node:
                node[at] = len(node) + 1
                model.add_node(node[at], x[at[0]], y[at[1]], z[at[2]])
        model.add_solid([node[at] for at in corners], dense if i < 2 else ALUMINUM)
    return model


@pytest.mark.parametrize('solver', ['dense', 'sparse'])
@pytest.mark.parametrize('thickness', [1 / 3000, 1 / 6000])
def test_a_thin_flap_on_a_thick_block_keeps_its_modes(thickness, solver):
    """A free assembly of thin solids beside thick ones: the block stays
    still, so the flap's modes are in proportion to its thickness."""
    known = _block_with_a_flap(1 / 1000).eigensolution(num_modes=10, solver='dense')
    modes = _block_with_a_flap(thickness).eigensolution(num_modes=10, solver=solver)
    assert int(np.sum(modes.frequency == 0.0)) == 6
    assert modes.frequency[6:] == pytest.approx(known.frequency[6:] * 1000 * thickness, rel=2e-3)


@pytest.mark.parametrize('kind', ['hex', 'tet10'])
def test_modes_that_are_not_mixed_are_left_as_solved(kind):
    model = _thin_sheet(kind, 0.02, 4)
    eigenvalues, shapes, stiffness = model._dense_modes(())
    after, turned = model._separated(eigenvalues, shapes, stiffness, whole=True)
    assert after is eigenvalues and turned is shapes


def test_a_very_thin_sheets_static_deflection_holds_its_first_modes():
    """The deflection under a force is the sum of every bending mode's, so
    it is at least the first ones' own; taken as rigid, those were left
    out of it."""
    model = _thin_sheet('tet10', 1e-3)
    shapes = model.eigensolution(num_modes=10, solver='dense')
    drive = f'{model.node_ids[0]}Z+'
    row = list(shapes.coordinate).index(drive)
    elastic = shapes.frequency > 0.0
    assert int(np.sum(elastic)) == 4
    held = np.sum(shapes.shape_matrix[elastic, row] ** 2
                  / (2 * np.pi * shapes.frequency[elastic]) ** 2)
    whole = float(model.static_deflections([drive])[row, 0])
    assert held < whole < 1.5 * held


def test_inertia_on_a_node_only_solids_touch_is_refused():
    model = _bar_of_bricks(along=4)
    model.add_mass(1, 0.01, inertia=(1e-6, 0, 0))
    with pytest.raises(ValueError, match='rotary inertia'):
        model.eigensolution(num_modes=8)


def test_a_solid_block_round_trips_through_a_geometry():
    model = _bar_of_bricks(along=6)
    model.solids[0].group = 'bar'
    for solid in model.solids:
        solid.group = 'bar'
    geometry = model.geometry()
    assert set(geometry.elem_type.tolist()) == {115}
    assert list(geometry.group_name) == ['bar']
    geometry.group_properties = {int(geometry.group_id[0]): GroupProperties(ALUMINUM)}
    assert geometry.group_properties[int(geometry.group_id[0])].kind == 'solid'
    rebuilt = Model.from_geometry(geometry)
    assert len(rebuilt.solids) == 6
    assert rebuilt.structural_mass == pytest.approx(model.structural_mass)
    assert rebuilt.eigensolution(num_modes=8).frequency == pytest.approx(
        model.eigensolution(num_modes=8).frequency)
    # and the wrong properties are refused by what the elements are
    geometry.group_properties = {int(geometry.group_id[0]):
                                 GroupProperties(ALUMINUM, thickness=0.01)}
    with pytest.raises(ValueError, match='holds solid elements, which take a material '
                                         'alone, and it has a thickness'):
        Model.from_geometry(geometry)


def test_a_node_nothing_touches_is_grounded_not_refused():
    """A deck's reference point — a grid no element names — used to
    refuse the whole model as 'connected to nothing'. Built from blocks
    it is grounded at solve time instead, and the modes are the
    structure's."""
    model = _bar_of_bricks(along=6)
    for solid in model.solids:
        solid.group = 'bar'
    reference = model.eigensolution(num_modes=8).frequency
    geometry = model.geometry()
    geometry.add_nodes([[0.25, 0.5, 0.5]])          # a point in space
    geometry.group_properties = {int(geometry.group_id[0]): GroupProperties(ALUMINUM)}
    rebuilt = Model.from_geometry(geometry)
    assert rebuilt.loose_nodes() == [int(geometry.node_id[-1])]
    shapes = rebuilt.eigensolution(num_modes=8)
    assert shapes.frequency == pytest.approx(reference)
    assert int(np.sum(shapes.frequency == 0.0)) == 6, 'no extra free body'


@pytest.mark.parametrize('n, lowest', [(4, 0.99), (8, 0.998)])
def test_one_flat_brick_through_a_thin_plate_deflects_as_the_plate(n, lowest):
    """A simply supported square plate of thickness 1/200 of its side under
    its own weight: 0.00406 q a^4 / D at the middle. On a quarter of it,
    4x4 bricks gave 0.41 of that with Wilson's modes alone."""
    side, thickness = 2.0, 0.01
    model = _brick_plate(n, side=side / 2, thickness=thickness)
    at = {node: np.array(model.position(node)) for node in model.node_ids}
    fixed = []
    for node, (x, y, z) in at.items():
        # the outer edges held on the lower face; the inner ones are symmetry's
        if (x == 0.0 or y == 0.0) and z == 0.0:
            fixed.append(f'{node}Z+')
        if x == 0.0:
            fixed.append(f'{node}Y+')
        if y == 0.0:
            fixed.append(f'{node}X+')
        if x == side / 2:
            fixed.append(f'{node}X+')
        if y == side / 2:
            fixed.append(f'{node}Y+')
    middle = next(node for node, p in at.items() if tuple(p) == (side / 2, side / 2, thickness))
    # the deflection at the middle under a load everywhere is, by
    # reciprocity, the sum of the deflection everywhere under one there
    static = model.static_deflections([f'{middle}Z+'], fixed=sorted(set(fixed)))[:, 0]
    dof = {name: row for row, name in enumerate(model.dof_strings())}
    pressure = 1.0
    share = pressure * (side / 2 / n) ** 2 / 4
    loaded = 0.0
    for node, (x, y, z) in at.items():
        if z == thickness:
            cells = (1 if x in (0.0, side / 2) else 2) * (1 if y in (0.0, side / 2) else 2)
            loaded += share * cells * static[dof[f'{node}Z+']]
    rigidity = ALUMINUM.youngs_modulus * thickness ** 3 / (12 * (1 - ALUMINUM.poissons_ratio ** 2))
    exact = 0.00406235 * pressure * side ** 4 / rigidity
    assert lowest < loaded / exact < 1.01


def test_a_brick_has_six_motions_that_strain_nothing_and_no_more():
    """The internal strains take stiffness away, and must not take away so
    much that a seventh motion is free; and whichever corner a brick is
    listed from, it is the same brick."""
    rng = np.random.default_rng(3)
    turned = [1, 2, 3, 0, 5, 6, 7, 4]
    tipped = [0, 4, 5, 1, 3, 7, 6, 2]
    for shape in ((1, 1, 1), (1, 1, 0.02), (1, 0.05, 0.05)):
        for distort in (0.0, 0.2):
            xyz = (CUBE / 0.01 + rng.uniform(-distort, distort, CUBE.shape)) * shape
            stiffness, _mass = _hex_matrices(ALUMINUM, xyz)
            values = np.linalg.eigvalsh(stiffness)
            assert np.all(np.abs(values[:6]) < 1e-12 * values[-1])
            assert values[6] > 1e-9 * values[-1]
            for order in (turned, tipped):
                rows = np.array([[3 * n, 3 * n + 1, 3 * n + 2] for n in order]).ravel()
                again, _mass = _hex_matrices(ALUMINUM, xyz[order])
                assert np.abs(again - stiffness[np.ix_(rows, rows)]).max() \
                    < 1e-10 * np.abs(stiffness).max()


def test_a_skewed_brick_still_bends():
    """One parallelogram brick deep, a cantilever 30 times as long as it
    is deep, of six bricks leaning 45 degrees, bends to 0.62 of the beam:
    what the internal strains are chosen over shears read on the
    midplanes for, which leave it 0.08."""
    length, depth, thick, lean = 6.0, 0.2, 0.1, 0.2
    model = Model()
    ids = {}
    for k in range(2):
        for j in range(2):
            for i in range(7):
                x = float(i)
                if 0 < i < 6:
                    x += lean * (j - 0.5)
                ids[i, j, k] = model.add_node(len(ids) + 1, x, depth * j, thick * k)
    for i in range(6):
        model.add_solid([ids[i, 0, 0], ids[i + 1, 0, 0], ids[i + 1, 1, 0], ids[i, 1, 0],
                         ids[i, 0, 1], ids[i + 1, 0, 1], ids[i + 1, 1, 1], ids[i, 1, 1]], ALUMINUM)
    fixed = [f'{ids[0, j, k]}{axis}+' for j in range(2) for k in range(2) for axis in 'XYZ']
    tip = [f'{ids[6, j, k]}Y+' for j in range(2) for k in range(2)]
    static = model.static_deflections(tip, fixed=fixed)
    dof = {name: row for row, name in enumerate(model.dof_strings())}
    moved = np.mean([static[dof[t]].mean() for t in tip])
    inertia = thick * depth ** 3 / 12
    assert 0.55 < moved / (length ** 3 / (3 * ALUMINUM.youngs_modulus * inertia)) < 1.0
