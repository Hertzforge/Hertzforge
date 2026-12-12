"""The reciprocal shapes a fit publishes (`core.reciprocal_shapes.reciprocal_fit`,
`ModalFitSession._reciprocal_shapes`): with the poles held, the one value per DOF and mode
whose residues phi_j phi_k (psi_j psi_k / A for a complex mode) best give back every FRF.

The solve is checked against plants it must recover exactly, and under noise and weights
against a least squares of the same model over every unknown at once, which shares none of
its projection or its Jacobian.
"""

from __future__ import annotations

import numpy as np
import pytest
from scipy.optimize import least_squares
from test_modal_fit_close_modes import BOUNDS, CALIBRATION, _plant

from hertzforge.core.data import Frf
from hertzforge.core.modal_fit import ModalFitSession
from hertzforge.core.reciprocal_shapes import _span, reciprocal_fit
from hertzforge.core.shapes import ShapeSet

LINES = np.linspace(40.0, 160.0, 241)
POLES = ((60.0, 0.01), (100.0, 0.02), (104.0, 0.015))
#: responses 0 and 3 are the drive points of references 0 and 1; reference 2 is not measured
DRIVE = {0: 0, 3: 1}


def _basis(complex_modes):
    """(lines, modes, columns) as `ModalFitSession._basis` builds it, for accelerance."""
    w = 2 * np.pi * LINES
    out = []
    for frequency, zeta in POLES:
        wr = 2 * np.pi * frequency
        if not complex_modes:
            out.append(((1j * w) ** 2 / (wr ** 2 - w ** 2 + 2j * zeta * wr * w))[:, None])
            continue
        pole = -zeta * wr + 1j * wr * np.sqrt(1 - zeta ** 2)
        first = (1j * w) ** 2 / (1j * w - pole)
        second = (1j * w) ** 2 / (1j * w - np.conj(pole))
        out.append(np.stack([first + second, 1j * (first - second)], axis=1))
    return np.stack(out, axis=1)


def _terms():
    w = 2 * np.pi * LINES
    return np.stack([np.ones_like(w, dtype=complex), (-(w ** 2) / (w ** 2).max()).astype(complex)],
                    axis=1)


def _truth(complex_modes, rng):
    """(shapes at 6 responses, participation at 3 references, modal A or None)."""
    shapes = rng.standard_normal((3, 6))
    lone = rng.standard_normal(3)            # the reference that is not a response
    if not complex_modes:
        return shapes, np.stack([shapes[:, 0], shapes[:, 3], lone], axis=1), None
    shapes = shapes * np.exp(1j * rng.uniform(-0.6, 0.6, shapes.shape))
    lone = lone * np.exp(1j * rng.uniform(-0.6, 0.6, 3))
    modal_a = np.array([2j * 2 * np.pi * f * np.sqrt(1 - z ** 2) for f, z in POLES])
    at = np.stack([shapes[:, 0], shapes[:, 3], lone], axis=1)
    return shapes, at / modal_a[:, None], modal_a


def _frfs(basis, shapes, participation, tails):
    """(lines, responses, references): the model, with each FRF's residual terms."""
    out = np.einsum('lt,tjk->ljk', _terms(), tails).astype(complex)
    for r in range(basis.shape[1]):
        residue = np.outer(shapes[r], participation[r])
        parts = [residue] if basis.shape[2] == 1 else [residue.real, residue.imag]
        for c, part in enumerate(parts):
            out += basis[:, r, c][:, None, None] * part[None]
    return out


def _case(complex_modes, seed=0):
    rng = np.random.default_rng(seed)
    basis = _basis(complex_modes)
    shapes, participation, modal_a = _truth(complex_modes, rng)
    tails = 0.3 * rng.standard_normal((2, 6, 3))
    return basis, shapes, participation, modal_a, _frfs(basis, shapes, participation, tails), rng


def _same(found, truth):
    """The largest error of shapes that are free in sign, mode by mode, over the truth's size."""
    worst = 0.0
    for a, b in zip(found, truth):
        worst = max(worst, min(np.abs(a - b).max(), np.abs(a + b).max()) / np.abs(b).max())
    return worst


@pytest.mark.parametrize('complex_modes', [False, True])
def test_an_exact_reciprocal_plant_comes_back_from_a_start_a_fifth_off(complex_modes):
    """Close modes, complex shapes and cross terms, a reference that is not a response and
    residual terms on every FRF: the model's own data gives the model back."""
    basis, shapes, participation, modal_a, target, rng = _case(complex_modes)
    start = participation * (1 + 0.2 * rng.standard_normal(participation.shape))
    found, at_responses, before, after = reciprocal_fit(
        basis, _terms(), target, None, DRIVE, start, modal_a)
    assert before > 1e-3 and after < 1e-18 * before
    assert _same(at_responses, shapes) < 1e-7
    assert _same(found, participation) < 1e-7


def _brute(basis, target, root, modal_a, shapes0, lone0):
    """The same model minimized over every shape value and residual term at once, by a
    numeric Jacobian: the independent answer."""
    lines, modes, columns = basis.shape
    complex_modes = columns == 2
    weight = np.ones((lines, 6)) if root is None else root

    def unpack(x):
        size = modes * 6
        if complex_modes:
            shapes = (x[:size] + 1j * x[size:2 * size]).reshape(modes, 6)
            lone = x[2 * size:2 * size + modes] + 1j * x[2 * size + modes:2 * size + 2 * modes]
            rest = x[2 * size + 2 * modes:]
            at = np.stack([shapes[:, 0], shapes[:, 3], lone], axis=1) / modal_a[:, None]
        else:
            shapes = x[:size].reshape(modes, 6)
            lone = x[size:size + modes]
            rest = x[size + modes:]
            at = np.stack([shapes[:, 0], shapes[:, 3], lone], axis=1)
        return shapes, at, rest.reshape(2, 6, 3)

    def left(x):
        shapes, at, tails = unpack(x)
        miss = (target - _frfs(basis, shapes, at, tails)) * weight[:, :, None]
        return np.concatenate([miss.real.ravel(), miss.imag.ravel()])

    x0 = ([shapes0.real.ravel(), shapes0.imag.ravel(), lone0.real, lone0.imag]
          if complex_modes else [shapes0.ravel(), lone0])
    found = least_squares(left, np.concatenate([*x0, np.zeros(36)]), xtol=1e-14, ftol=1e-14,
                          gtol=1e-14, max_nfev=2000)
    return unpack(found.x)[0]


@pytest.mark.parametrize('complex_modes', [False, True])
@pytest.mark.parametrize('weighted', [False, True])
def test_under_noise_and_weights_it_is_the_least_squares_of_the_whole_model(complex_modes,
                                                                            weighted):
    """Noise on every FRF and, weighted, each response believed differently line by line:
    the projected solve and its Jacobian land where a plain least squares over every
    unknown lands, from either side."""
    basis, shapes, participation, modal_a, target, rng = _case(complex_modes, seed=4)
    target = target + 0.03 * np.abs(target).mean() * (
        rng.standard_normal(target.shape) + 1j * rng.standard_normal(target.shape))
    root = rng.uniform(0.2, 1.0, (len(LINES), 6)) if weighted else None
    found, at_responses, before, after = reciprocal_fit(
        basis, _terms(), target, root, DRIVE, participation, modal_a)
    lone = found[:, 2] * (modal_a if complex_modes else 1.0)
    assert after <= before
    assert _same(at_responses, shapes) < 0.2, 'the noise moved the answer, not broke it'
    for nudge in (1.0, 1.01):
        brute = _brute(basis, target, root, modal_a, at_responses * nudge, lone)
        assert _same(at_responses, brute) < 1e-5


def test_a_dead_response_comes_out_zero_and_the_rest_are_unmoved():
    basis, shapes, participation, modal_a, target, _rng = _case(False)
    target[:, 2, :] = 0.0
    _found, at_responses, _before, after = reciprocal_fit(
        basis, _terms(), target, None, DRIVE, participation, modal_a)
    assert np.abs(at_responses[:, 2]).max() < 1e-9
    keep = [0, 1, 3, 4, 5]
    assert _same(at_responses[:, keep], shapes[:, keep]) < 1e-7 and after < 1e-12


def test_every_response_a_drive_point_is_still_solved():
    """Two references, each measured at the other: no row is linear, all four are products."""
    basis, shapes, participation, _modal_a, target, rng = _case(False)
    pair = target[:, [0, 3], :2]
    start = participation[:, :2] * (1 + 0.1 * rng.standard_normal((3, 2)))
    found, at_responses, _before, after = reciprocal_fit(
        basis, _terms(), pair, None, {0: 0, 1: 1}, start)
    assert after < 1e-18 and _same(at_responses, shapes[:, [0, 3]]) < 1e-7
    assert _same(found, participation[:, :2]) < 1e-7


def test_no_residual_terms_is_a_fit_of_the_modes_alone():
    basis, shapes, participation, modal_a, _target, rng = _case(False)
    target = _frfs(basis, shapes, participation, np.zeros((2, 6, 3)))
    none = np.zeros((len(LINES), 0), dtype=complex)
    start = participation * (1 + 0.1 * rng.standard_normal(participation.shape))
    _found, at_responses, _before, after = reciprocal_fit(
        basis, none, target, None, DRIVE, start, modal_a)
    assert _same(at_responses, shapes) < 1e-7 and after < 1e-12


def test_the_span_leaves_out_what_is_numerically_dependent():
    """The projections are onto a design's columns. A column that is zero, or a multiple
    of another to round-off, is no direction of its own: kept, it would take out of the
    residual something the design cannot reach."""
    full = np.zeros((6, 3))
    full[0, 0], full[1, 1] = 1.0, 5e-16          # the second is below 6 eps of the first
    assert _span(full).shape == (6, 1)
    assert abs(abs(_span(full)[0, 0]) - 1.0) < 1e-12
    full[1, 1] = 1e-6
    assert _span(full).shape == (6, 2)
    assert _span(np.zeros((6, 3))).shape == (6, 0)
    assert _span(np.zeros((6, 0))).shape == (6, 0)


def test_what_cannot_be_solved_is_refused():
    basis, _shapes, participation, _modal_a, target, _rng = _case(False)
    assert reciprocal_fit(basis, _terms(), target, None, {}, participation) is None, \
        'no drive point: nothing ties a shape to its participation'
    assert reciprocal_fit(basis[:2], _terms()[:2], target[:2], None, DRIVE,
                          participation) is None, 'two lines for five columns'
    # one mode and one term: two columns, which one line's real and imaginary parts
    # already fit whatever the FRF is; two lines say something
    for count, solved in ((1, False), (2, True)):
        fit = reciprocal_fit(basis[:count, :1], _terms()[:count, :1], target[:count], None,
                             DRIVE, participation[:1])
        assert (fit is not None) is solved, f'{count} lines'
    assert reciprocal_fit(basis[:, :0], _terms(), target, None, DRIVE,
                          participation[:0]) is None, 'no modes'


# ---- published through a fit ------------------------------------------------------------

def _weak(noise, seed=7):
    """(truth, noisy FRF, noise-free matrix of the five in-band modes): the plate-like plant
    with three modes placed near a shaker's node, so that shaker barely excites them."""
    truth, frf = _plant()
    shapes = np.array(truth.shape_matrix, dtype=float)
    column = {dof: i for i, dof in enumerate(truth.coordinate)}
    shapes[3, column['201Z+']], shapes[3, column['202Z+']] = 0.03, -0.02
    shapes[1, column['203Z+']] = 0.02
    shapes[5, column['201Z+']] = 0.05
    truth = ShapeSet(truth.frequency, truth.damping, list(truth.coordinate), shapes)
    lines = np.asarray(frf.abscissa)
    pairs = list(frf.response_dof), list(frf.reference_dof)
    rows = truth.synthesize_frf(lines, *pairs, power=2)
    rng = np.random.default_rng(seed)
    noisy = rows + noise * np.abs(rows).mean() * (
        rng.standard_normal(rows.shape) + 1j * rng.standard_normal(rows.shape))
    inside = ShapeSet(np.asarray(truth.frequency)[1:6], np.asarray(truth.damping)[1:6],
                      list(truth.coordinate), shapes[1:6])
    clean = Frf(lines, inside.synthesize_frf(lines, *pairs, power=2), response_dof=pairs[0],
                reference_dof=pairs[1])
    return truth, Frf(lines, noisy, response_dof=pairs[0], reference_dof=pairs[1]), clean


def _fitted(frf, complex_modes=False):
    session = ModalFitSession(frf, complex_modes=complex_modes)
    for _ in range(5):
        session.suggest(BOUNDS)
        session.confirm()
    session.refine_residues()
    return session


def _alone(session, shapes):
    """The FRF matrix a set with these shapes resynthesizes: residues phi_j phi_k."""
    responses = len(session.responses)
    at = [session.coordinate.index(dof) for dof in session.references]
    out = np.zeros_like(session.matrix)
    for mode, shape in zip(session.modes, shapes):
        out += session._mode_scalars(mode)[:, None, None] * np.outer(shape[:responses],
                                                                     shape[at])[None]
    return out


def _miss(session, shapes, against):
    band = (session.frequencies >= BOUNDS[0]) & (session.frequencies <= BOUNDS[1])
    return float(np.linalg.norm((against - _alone(session, shapes))[band])
                 / np.linalg.norm(against[band]))


def _shape_errors(session, shapes, truth):
    column = {dof: i for i, dof in enumerate(truth.coordinate)}
    at = [column[dof] for dof in session.coordinate]
    out = []
    for mode, shape in zip(session.modes, shapes):
        true = truth.shape_matrix[int(np.argmin(np.abs(truth.frequency - mode['frequency']))), at]
        out.append(min(np.linalg.norm(shape - true), np.linalg.norm(shape + true))
                   / np.linalg.norm(true))
    return np.array(out)


def test_modes_a_shaker_barely_excites_are_published_closer_to_the_truth():
    """Three modes near one shaker's node and 20 % noise. The fit scales each mode from its
    drive points; the published shapes are solved from every FRF, and come out closer to
    the plant in every mode's worst case and as a set resynthesized alone."""
    truth, frf, clean = _weak(noise=0.2)
    session = _fitted(frf)
    own = np.array([mode['shape'] for mode in session.modes])
    published = session._reciprocal_shapes()
    assert np.array_equal(session.shape_set().shape_matrix, published)
    before, after = _shape_errors(session, own, truth), _shape_errors(session, published, truth)
    assert before.max() > 0.03, 'the fit\'s own shapes are visibly off, or this checks nothing'
    assert np.all(after < before)
    exact = ModalFitSession(clean).matrix
    assert _miss(session, published, exact) < 0.4 * _miss(session, own, exact)


def test_a_gauge_error_is_spread_and_the_set_alone_misses_by_half_as_much():
    """Shakers read 35 % and 20 % high: no reciprocal model gives those FRFs back, and the
    published one is the nearest for the poles, half as far as the fit's own shapes read
    alone."""
    _truth, frf = _plant()
    rows = np.asarray(frf.ordinate) * np.array(
        [CALIBRATION[ref] for ref in frf.reference_dof])[:, None]
    rng = np.random.default_rng(7)
    rows = rows + 0.02 * np.abs(rows).mean() * (
        rng.standard_normal(rows.shape) + 1j * rng.standard_normal(rows.shape))
    session = _fitted(Frf(frf.abscissa, rows, response_dof=list(frf.response_dof),
                          reference_dof=list(frf.reference_dof)))
    own = np.array([mode['shape'] for mode in session.modes])
    published = session._reciprocal_shapes()
    assert _miss(session, own, session.matrix) > 0.17
    assert _miss(session, published, session.matrix) < 0.105


def test_with_no_drive_point_the_fits_own_shapes_are_published():
    """References that are not responses: nothing ties a shape's size to its participation,
    so there is no reciprocal solve and the set is the fit's, unscaled as before."""
    _truth, frf = _plant()
    keep = [i for i, dof in enumerate(frf.response_dof) if not dof.startswith('20')]
    session = ModalFitSession(frf, keep)
    for _ in range(5):
        session.suggest(BOUNDS)
        session.confirm()
    assert session._reciprocal_shapes() is None
    published = session.shape_set()
    assert published.unscaled
    np.testing.assert_array_equal(published.shape_matrix,
                                  np.array([mode['shape'] for mode in session.modes]))


def test_a_mode_outside_the_measured_band_keeps_its_shape():
    """An adopted mode below the first line: the measurement says nothing of it, so the
    solve leaves it as the set gave it and takes its tail off the FRFs first."""
    truth, frf = _plant()
    session = ModalFitSession(frf)
    session.adopt(truth)
    published = session.shape_set()
    below = int(np.argmin(truth.frequency))
    assert truth.frequency[below] < session.frequencies[0]
    row = int(np.argmin(published.frequency))
    np.testing.assert_array_equal(published.shape_matrix[row], truth.shape_matrix[below])
    others = [r for r in range(truth.num_shapes) if r != below]
    np.testing.assert_allclose(published.shape_matrix[others], truth.shape_matrix[others],
                               atol=1e-6)


def test_a_shape_the_solve_would_blow_up_is_held_at_the_fits():
    """A drive-point FRF of the wrong sign, as noise leaves one where a shaker sits on a
    mode's node: its residue would be a negative square, which no shape has. A least
    squares free to shrink the shape there grows it everywhere else without bound, so
    the mode is held at the fit's shape; the mode beside it is still solved."""
    lines = np.linspace(20.0, 120.0, 801)
    dofs = ['1Z+', '2Z+', '3Z+', '4Z+']
    truth = ShapeSet([50.0, 90.0], [0.01, 0.01], dofs, [[0.4, 1.0, -0.7, 0.5],
                                                         [0.8, -0.6, 0.9, 0.3]])
    rows = truth.synthesize_frf(lines, dofs, ['1Z+'] * 4, power=2)
    first = ShapeSet([50.0], [0.01], dofs, [[0.4, 1.0, -0.7, 0.5]])
    rows[0] -= 2.0 * first.synthesize_frf(lines, ['1Z+'], ['1Z+'], power=2)[0]
    session = ModalFitSession(Frf(lines, rows, response_dof=dofs, reference_dof=['1Z+'] * 4,
                                  ordinate_dim=['acceleration/force'] * 4))
    for _ in range(2):
        session.suggest()
        session.confirm()
    assert [round(mode['frequency']) for mode in session.modes] == [50, 90]
    own = np.array([mode['shape'] for mode in session.modes])
    published = session._reciprocal_shapes()
    np.testing.assert_array_equal(published[0], own[0])
    assert _same(published[1:], truth.shape_matrix[1:]) < 1e-3
    assert not np.array_equal(published[1], own[1]), 'the mode it can solve is solved'
