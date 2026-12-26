"""The rms von Mises stress of a model's elements under a random response, and two compared
(`core.element_stress`).

What is pinned: the rms a force CPSD gives is the one found by drawing the forces and forming each
element's von Mises stress instant by instant, with complex cross terms between the forces and
damped modes that overlap, which a wrong conjugate or a wrong form fails; the forces and their modal
response CPSD give one answer; a band is clipped as a channel's rms is; elements are matched by
place and not by number; the scores are weighted by volume; and an input with nothing in it, or
something that is not a number, is refused or counted by name.
"""

from __future__ import annotations

import copy

import numpy as np
import pytest
from test_element_shapes import _cells

from hertzforge.core import element_shapes as es
from hertzforge.core import element_stress as est
from hertzforge.core import field_to_lab as ftl
from hertzforge.core.data import Psd
from hertzforge.core.fem import Model
from hertzforge.core.modal_response import modal_response_density
from hertzforge.core.shapes import ShapeSet
from hertzforge.core.stress_scalars import modal_stress, von_mises

DRIVES = ['1Z+', '18Y+', '33Z+']


@pytest.fixture(scope='module')
def model():
    """The bar of bricks, wedges and tetrahedra, its elastic modes and their stress shapes, with
    heavy damping and frequencies brought together so that neighbors respond in one line."""
    geometry = _cells()
    solved = Model.from_geometry(geometry).eigensolution(num_modes=12)
    solved = ShapeSet(np.r_[np.zeros(6), 100.0 + 6.0 * np.arange(6)], np.full(12, 0.05),
                      solved.coordinate, solved.shape_matrix, mass_unit='kg')
    return geometry, solved, es.element_shapes(geometry, solved)


def _forces(f, seed=5, scale=1.0):
    """A force CPSD with complex cross terms, the same at every line but for a rising level."""
    rng = np.random.default_rng(seed)
    a = rng.normal(size=(3, 3)) + 1j * rng.normal(size=(3, 3))
    matrix = scale * (a.conj() @ a.T) * (1.0 + f / 200.0)[:, None, None]
    rows = [x for x in DRIVES for _ in DRIVES]
    columns = [y for _ in DRIVES for y in DRIVES]
    return Psd(f, matrix.reshape(len(f), -1).T, response_dof=rows, reference_dof=columns,
               ordinate_dim='force**2/frequency'), matrix


def _drawn(solved, read, f, matrix, modes, draws=40_000, seed=9):
    """The mean square of each stress point's von Mises stress over instants drawn at random:
    the forces' phasors at each line from their CPSD, S_ab = E[conj(F_a) F_b], each mode answered
    by its own equation, and the tensor summed before its von Mises stress is taken."""
    rng = np.random.default_rng(seed)
    df = f[1] - f[0]
    lookup = solved._dof_lookup()
    phi = np.array([[solved.shape_matrix[m, lookup[d[:-1]][0]] * lookup[d[:-1]][1]
                     for d in DRIVES] for m in modes])
    w, wn = 2 * np.pi * f, 2 * np.pi * solved.frequency[modes]
    q = np.zeros((len(modes), draws))
    for k in range(len(f)):
        root = np.linalg.cholesky(matrix[k].conj())              # E[F F^H] is the conjugate
        z = (rng.normal(size=(3, draws)) + 1j * rng.normal(size=(3, draws))) / np.sqrt(2)
        force = np.sqrt(2 * df) * root @ z
        h = 1 / (wn ** 2 - w[k] ** 2 + 2j * 0.05 * wn * w[k])
        q += np.real(h[:, None] * (phi @ force))
    square = np.zeros(read.num_points)
    shapes = read.tensors('stress', modes=modes)
    for at in range(0, draws, 2000):
        square += (von_mises(modal_stress(shapes, q[:, at:at + 2000])) ** 2).sum(axis=0)
    return square / draws


def test_the_rms_is_the_one_found_by_drawing_the_forces(model):
    """Tolerance: 40,000 independent draws read a mean square to 1 / sqrt(40000 / 2), 0.7 %, at
    one sigma for one Gaussian component, so the rms to 0.35 %. Fourteen elements share the
    draws; 1.5 % is four sigma. The same forces conjugated are out by far more, which is what
    says the convention is read."""
    _geometry, solved, read = model
    f = np.arange(80.0, 151.0, 2.0)
    forces, matrix = _forces(f)
    modes = np.arange(6, 12)
    square = _drawn(solved, read, f, matrix, modes)
    truth = np.array([np.sqrt(np.average(square[rows], weights=read.weight[rows]))
                      for rows in (read.rows_of(e)[1:] for e in read.elements)])
    c, band = est.covariance_of_forces(forces, solved, range(12))
    got = est.element_stress(read, c, band)
    assert np.abs(got.rms / truth - 1).max() < 0.015
    turned = copy.copy(forces)
    turned.ordinate = forces.ordinate.conj()
    other = est.element_stress(read, est.covariance_of_forces(turned, solved, range(12))[0], band)
    assert np.abs(other.rms / truth - 1).max() > 0.05
    # the elements and what they weigh are the set's
    np.testing.assert_array_equal(got.element, read.elements)
    assert got.volume.sum() == pytest.approx(read.weight.sum())
    np.testing.assert_array_equal(got.xyz, read.xyz[read.point == 0])


def test_the_forces_and_their_modal_responses_give_one_stress(model, monkeypatch):
    _geometry, solved, read = model
    monkeypatch.setattr(est, 'LINES', 7)                 # summed in parts, the last one short
    monkeypatch.setattr(est, 'CHUNK', 1)                 # eight stress points at a time
    f = np.arange(80.0, 151.0, 2.0)
    forces, _matrix = _forces(f)
    elastic = list(range(6, 12))
    responses = modal_response_density(forces, solved, modes=elastic, quantity='displacement')
    a, band = est.covariance_of_responses(responses, elastic)
    b, _band = est.covariance_of_forces(forces, solved, elastic)
    np.testing.assert_allclose(a, b, rtol=1e-12)
    part = read.kept(elastic)
    got = est.element_stress(part, a, band)
    # against the reading at each place on its own, volume averaged by hand
    at = ftl.rms_stress(f, responses.ordinate.T.reshape(len(f), 6, 6), part.stress)
    for k, element in enumerate(read.elements):
        rows = read.rows_of(element)
        assert got.rms[k] ** 2 == pytest.approx(
            read.weight[rows] @ at[rows] ** 2 / read.weight[rows].sum(), rel=1e-10)


def test_a_rigid_body_mode_is_left_out_with_its_unbounded_displacement(model):
    """Down to 0 Hz, where a rigid mode's displacement is not finite, and with round-off in the
    rigid modes' strain made large enough to see: the elastic modes' stress alone is read."""
    _geometry, solved, read = model
    f = np.arange(0.0, 151.0, 2.0)
    forces, _matrix = _forces(f)
    with np.errstate(all='ignore'):
        c, band = est.covariance_of_forces(forces, solved, range(12))
    assert not np.isfinite(c[:6, :6]).all()
    loud = read.kept(None)
    loud.strain[:6] = read.strain[6:12]
    got = est.element_stress(loud, c, band)
    want = est.element_stress(read.kept(range(6, 12)), c[6:, 6:], band)
    np.testing.assert_array_equal(got.rms, want.rms)
    with pytest.raises(ValueError, match='every mode of the set is at 0 Hz'):
        est.element_stress(read.kept(range(6)), np.eye(6), band)


def test_a_band_holds_the_hertz_a_channels_rms_does(model):
    _geometry, solved, _read = model
    f = np.arange(80.0, 151.0, 2.0)
    forces, _matrix = _forces(f)
    responses = modal_response_density(forces, solved, modes=[6], quantity='displacement')
    for band in (None, (100.0, 120.0), (100.5, 101.0), (0.0, 100.0)):
        c, read = est.covariance_of_responses(responses, [6], band)
        assert c[0, 0] == pytest.approx(responses.area(0, *(band or (None, None))), rel=1e-12)
    assert read == (79.0, 100.0), 'the band read is the part the density has'
    # a line at 0 Hz has half its bin below 0 Hz, which no band says
    from_zero = _forces(np.arange(0.0, 151.0, 2.0))[0]
    assert est.covariance_of_forces(from_zero, solved, range(6, 12))[1] == (0.0, 151.0)
    for band in ((200.0, 300.0), (120.0, 100.0), (np.nan, 100.0)):
        with pytest.raises(ValueError, match='no line from 200 to 300 Hz|lower frequency'):
            est.covariance_of_forces(forces, solved, [6], band)


def test_what_cannot_be_read_is_refused_by_its_cause(model):
    _geometry, solved, read = model
    f = np.arange(80.0, 151.0, 2.0)
    forces, _matrix = _forces(f)
    faster = modal_response_density(forces, solved, modes=[6, 7], quantity='acceleration')
    with pytest.raises(ValueError, match='modal_acceleration.*as displacement'):
        est.covariance_of_responses(faster, [6, 7])
    moved = modal_response_density(forces, solved, modes=[6, 7], quantity='displacement')
    with pytest.raises(ValueError, match='no cross terms between M7 and M9'):
        est.covariance_of_responses(moved, [6, 7, 8])
    moved.ordinate[1, 5] = np.nan
    with pytest.raises(ValueError, match='M7 against M8 is not a number at 90 Hz'):
        est.covariance_of_responses(moved, [6, 7])
    assert np.isfinite(est.covariance_of_responses(moved, [6, 7], (100.0, 150.0))[0]).all()
    broken = copy.copy(forces)
    broken.ordinate = forces.ordinate.copy()
    broken.ordinate[4, 3] = np.nan
    with pytest.raises(ValueError, match=r'18Y\+ against 18Y\+ is not a number at 86 Hz'):
        est.covariance_of_forces(broken, solved, range(12))
    band = (80.0, 150.0)
    with pytest.raises(ValueError, match='covariance is .* 12 modes'):
        est.element_stress(read, np.eye(3), band)
    with pytest.raises(ValueError, match='not positive semidefinite'):
        est.element_stress(read, -np.eye(12), band)
    hollow = read.kept(None)
    hollow.strain[7, read.rows_of(read.elements[2])[3], 0] = np.nan
    with pytest.raises(ValueError, match=f'element {read.elements[2]} hold'):
        est.element_stress(hollow, np.eye(12), band)
    empty = es.ElementShapeSet([100.0], [0.01], [], [], np.zeros((0, 3)), [], np.zeros((1, 0, 6)),
                               [], [])
    with pytest.raises(ValueError, match='holds no elements'):
        est.element_stress(empty, np.eye(1), band)


def _stress(rms, volume=None, at=0.0, first=1):
    """Elements a meter apart along x from `at`, a cube of 0.1 m each unless told."""
    n = len(rms)
    xyz = np.zeros((n, 3))
    xyz[:, 0] = at + np.arange(n)
    return est.ElementStress(np.arange(first, first + n), xyz,
                             np.full(n, 1e-3) if volume is None else np.asarray(volume, float),
                             np.asarray(rms, float), (20.0, 2000.0))


def test_the_ratio_is_the_test_over_the_field_weighted_by_volume():
    volume = [1e-3, 3e-3, 1e-3]
    out = est.compare(_stress([2.0, 1.0, 1.0], volume), _stress([1.0, 1.0, 10.0], volume))
    double = 20 * np.log10(2)
    np.testing.assert_allclose(out.ratio_db, [double, 0.0, -20.0], atol=1e-12)
    assert out.mean_db == pytest.approx((double - 20) / 5)
    assert out.error_db == pytest.approx(np.sqrt((double ** 2 + 400) / 5))
    assert out.within == pytest.approx(3 / 5) and out.judged == 3
    # a ratio on the tolerance is within it
    edge = est.compare(_stress([2.0]), _stress([1.0]), tolerance_db=20 * np.log10(2.0))
    assert edge.within == 1.0
    for bad in (0.0, -3.0, np.nan):
        with pytest.raises(ValueError, match='above 0 dB'):
            est.compare(_stress([1.0]), _stress([1.0]), bad)


def test_elements_are_matched_by_place_and_volume_and_not_by_number():
    test = _stress([1.0, 2.0, 3.0, 4.0], first=1)
    turned = _stress([4.0, 3.0, 2.0, 1.0], first=101)
    field = est.ElementStress(turned.element, test.xyz[::-1], turned.volume, turned.rms, turned.band)
    out = est.compare(test, field)
    np.testing.assert_allclose(out.ratio_db, 0.0, atol=1e-12)
    np.testing.assert_array_equal(out.field_element, [104, 103, 102, 101])
    # the field reaches two of them and two the test has not got
    out = est.compare(test, _stress([3.0, 4.0, 9.0, 9.0], at=2.0, first=50))
    np.testing.assert_array_equal(out.element, [3, 4])
    np.testing.assert_allclose(out.ratio_db, 0.0, atol=1e-12)
    assert out.unmatched == (2, 2)
    # the same places with other elements in them are other elements
    with pytest.raises(ValueError, match='share no element'):
        est.compare(test, _stress([1.0] * 4, volume=[1.1e-3] * 4))
    with pytest.raises(ValueError, match='share no element'):
        est.compare(test, _stress([1.0] * 4, at=0.005))
    stacked = est.ElementStress(np.array([1, 2]), np.zeros((2, 3)), np.full(2, 1e-3), np.ones(2),
                                (20.0, 2000.0))
    with pytest.raises(ValueError, match='elements 1 and 2 are at one place'):
        est.compare(stacked, _stress([1.0]))


@pytest.fixture(scope='module')
def tied():
    """A rod tied in its sleeve, half of whose bore's nodes lie between two of the rod's, so the
    model is solved with them moved onto the rod; the same parts untied; and the stress of each.
    The element ids of the untied parts are others."""
    from test_mate import INCH, _mated, _rod_in_sleeve

    geometry = _mated(_rod_in_sleeve(), tolerance=0.02 * INCH)
    solved = Model.from_geometry(geometry).eigensolution(num_modes=8)
    apart = copy.deepcopy(geometry)
    apart.mates = []
    apart.elem_id = np.asarray(geometry.elem_id)[::-1].copy()
    return geometry, apart, *(est.element_stress(
        es.element_shapes(g, solved, modes=[6, 7]), np.eye(2), (20.0, 2000.0))
        for g in (geometry, apart))


def test_a_stress_is_found_on_the_model_it_was_read_on_with_tied_parts(tied):
    geometry, _apart, stress, _bare = tied
    np.testing.assert_array_equal(est.elements_at(geometry, stress), stress.element)
    np.testing.assert_array_equal(est.elements_at(geometry, est.compare(stress, stress)),
                                  stress.element)
    # the case is one the geometry's own nodes do not answer
    untied = copy.deepcopy(geometry)
    untied.mates = []
    with pytest.raises(ValueError, match='read on a model of something else'):
        est.elements_at(untied, stress)


def test_a_stress_read_on_a_part_alone_is_found_where_it_is_tied(tied):
    """The part's elements are where the geometry has them, and a tie moves their nodes only in
    the model it is solved as."""
    geometry, apart, stress, bare = tied
    np.testing.assert_array_equal(est.elements_at(apart, bare), bare.element)
    np.testing.assert_array_equal(est.elements_at(geometry, bare), stress.element)
    # the comparison of the two leaves out the elements the tie made another shape of, and counts
    # them: it is drawn on either
    both = est.compare(stress, bare)
    assert both.unmatched[0] == both.unmatched[1] > 0
    np.testing.assert_array_equal(est.elements_at(geometry, both), both.element)
    np.testing.assert_array_equal(est.elements_at(apart, both), both.field_element)


def test_a_model_of_something_else_is_refused_tied_or_not(tied):
    """Every element, one beside the tie or one away from it, moved by 2 % of its size or made
    3 % larger: it is neither where the geometry has it nor where the tie puts it. The two are up
    to 1.5 % apart in volume here."""
    geometry, _apart, stress, bare = tied
    apart = np.abs(stress.volume / bare.volume - 1.0)
    assert 0.01 < apart.max() < 0.016
    size = np.cbrt(stress.volume)
    for one in (slice(None), int(np.argmax(apart)), int(np.argmin(apart))):
        moved, larger = copy.deepcopy(stress), copy.deepcopy(stress)
        moved.xyz[one, 2] += 0.02 * size[one]
        larger.volume[one] *= 1.03
        for other in (moved, larger):
            with pytest.raises(ValueError, match='read on a model of something else'):
                est.elements_at(geometry, other)


def test_an_element_with_no_field_stress_is_not_judged():
    out = est.compare(_stress([1.0, 2.0]), _stress([0.0, 2.0]))
    assert np.isnan(out.ratio_db[0]) and out.judged == 1 and out.within == 1.0
    nothing = est.compare(_stress([1.0, 2.0]), _stress([0.0, 0.0]))
    assert nothing.judged == 0
    assert np.isnan([nothing.error_db, nothing.mean_db, nothing.within]).all()
    # a test that never moves is judged, and it is as far below as can be
    silent = est.compare(_stress([0.0, 0.0]), _stress([1.0, 1.0]))
    assert silent.judged == 2 and silent.within == 0.0
    assert silent.error_db == np.inf and silent.mean_db == -np.inf


def test_forces_of_zero_strain_nothing(model):
    _geometry, solved, read = model
    forces, _matrix = _forces(np.arange(80.0, 151.0, 2.0), scale=0.0)
    c, band = est.covariance_of_forces(forces, solved, range(12))
    assert np.all(est.element_stress(read, c, band).rms == 0.0)
