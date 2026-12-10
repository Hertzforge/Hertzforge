"""Fitting complex modes (`ModalFitSession.set_complex`).

The plants here are built in the first-order form a non-proportionally damped structure has, each
mode's pole and its conjugate carrying residue psi_j psi_k / A and its conjugate, with modal A =
2i w_d. A real-mode fit cannot hold such a mode: part of it stays in the residual. A complex fit
must recover the poles, the shapes and their scale, and its published set must give the
measurement back through `ShapeSet.synthesize_frf`.
"""

from __future__ import annotations

import numpy as np
import pytest

import hertzforge
from hertzforge.core.data import Frf, MultipleCoherence
from hertzforge.core.modal_fit import ModalFitSession

RESPONSES = ['1Z+', '2Z+', '3Z+', '4Z+', '5Z+', '6Z+']
REFERENCES = ['1Z+', '4Z+']
FIRST = np.array([1.0, 0.6, -0.4, 0.8, -0.9, 0.3])
SECOND = np.array([0.5, -0.9, 0.7, 0.3, 0.4, -0.6])
TURN = np.array([0.0, 1.0, -0.5, 0.3, -1.0, 0.8])


def modal_a(frequency, damping):
    return 2j * 2 * np.pi * frequency * np.sqrt(1 - damping ** 2)


def mac(a, b):
    return abs(np.vdot(a, b)) ** 2 / (np.vdot(a, a).real * np.vdot(b, b).real)


def plant(spread=45.0, second=51.0, damping=0.01, power=2, references=REFERENCES, noise=0.0,
          lines=(30.0, 80.0, 2501)):
    """Two complex modes, at 50 Hz and `second`, each DOF of each shape turned by `spread`
    times TURN degrees (the second mode's turns reversed), in the first-order form."""
    f = np.linspace(*lines)
    s = 2j * np.pi * f
    modes = []
    for frequency, shape, sign in ((50.0, FIRST, 1.0), (second, SECOND, -1.0)):
        psi = shape * np.exp(1j * np.deg2rad(sign * spread * TURN))
        modes.append((frequency, damping, psi))
    rng = np.random.default_rng(5)
    rows, response, reference = [], [], []
    for j, out in enumerate(RESPONSES):
        for ref in references:
            k = RESPONSES.index(ref)
            h = np.zeros(len(f), dtype=complex)
            for frequency, zeta, psi in modes:
                wr = 2 * np.pi * frequency
                pole = -zeta * wr + 1j * wr * np.sqrt(1 - zeta ** 2)
                r = psi[j] * psi[k] / modal_a(frequency, zeta)
                h += s ** power * (r / (s - pole) + np.conj(r) / (s - np.conj(pole)))
            rows.append(h)
            response.append(out)
            reference.append(ref)
    rows = np.array(rows)
    if noise:
        rows = rows + noise * np.abs(rows).max() * (rng.normal(size=rows.shape)
                                                    + 1j * rng.normal(size=rows.shape))
    dims = {0: 'length/force', 1: 'velocity/force', 2: 'acceleration/force'}
    return Frf(f, rows, response_dof=response, reference_dof=reference,
               ordinate_dim=dims[power]), modes


def fitted(frf, complex_modes, refine=True, **kwargs):
    session = ModalFitSession(frf, complex_modes=complex_modes, **kwargs)
    for _ in range(2):
        session.suggest()
        session.confirm()
    if refine:
        session.refine_residues()
    return session


def leftover(session):
    return float(np.linalg.norm(session.residual_matrix()) / np.linalg.norm(session.matrix))


@pytest.mark.parametrize('spread', [20.0, 45.0])
def test_a_complex_fit_recovers_close_complex_modes_that_a_real_fit_cannot(spread):
    # modes 1 Hz apart at 1 %, two half-power widths: Refine fits them together
    frf, truth = plant(spread)
    real = fitted(frf, False)
    assert leftover(real) > 0.1
    session = fitted(frf, True)
    assert leftover(session) < 1e-3
    for mode, (frequency, damping, psi) in zip(session.modes, truth):
        assert mode['frequency'] == pytest.approx(frequency, abs=1e-3)
        assert mode['damping'] == pytest.approx(damping, rel=1e-3)
        assert mac(mode['shape'], psi) > 0.9999


@pytest.mark.parametrize('power', [0, 1, 2])
def test_the_published_set_gives_the_measurement_back(power):
    # the scale, the shapes and modal A together: a set scaled wrong or with its phases
    # conjugated synthesizes something else
    frf, truth = plant(power=power)
    shapes = fitted(frf, True).shape_set()
    assert shapes.is_complex and not shapes.unscaled
    synthesized = shapes.synthesize_frf(frf.abscissa, frf.response_dof, frf.reference_dof,
                                        power=power)
    assert np.linalg.norm(synthesized - frf.ordinate) < 1e-3 * np.linalg.norm(frf.ordinate)
    for m, (frequency, damping, psi) in enumerate(truth):
        # the shape is psi up to its sign, at its modal A
        k = int(np.argmax(np.abs(psi)))
        sign = shapes.shape_matrix[m, k] / psi[k]
        assert abs(sign) == pytest.approx(1.0, rel=1e-3)
        assert abs(abs(np.angle(sign)) % np.pi) < 1e-3 or abs(abs(np.angle(sign)) - np.pi) < 1e-3
        assert shapes.modal_mass[m] == pytest.approx(modal_a(frequency, damping), rel=1e-3)


def test_a_real_mode_fitted_as_complex_comes_out_mass_normalized_and_real():
    # modal A at 2i w_d is what makes this so; the neighbor's tail at each mode's line, which
    # a complex fit takes up as a little phase, is all that is not real
    frf, truth = plant(spread=0.0, second=75.0)
    session = fitted(frf, True, refine=False)
    for mode, (_frequency, _damping, phi) in zip(session.modes, truth):
        shape = mode['shape'] * np.sign(mode['shape'][0].real)
        assert np.max(np.abs(shape.imag)) < 0.01 * np.max(np.abs(shape))
        assert np.allclose(shape.real, phi, atol=2e-3)


@pytest.mark.parametrize('indicator', ['cmif', 'qmif'])
@pytest.mark.parametrize('power', [0, 1, 2])
def test_the_factored_synthesis_curve_is_the_synthesis_matrixs(indicator, power):
    # a complex mode is two factors, and its quadrature part combines their scalars: checked
    # against the singular values of the matrix built in full
    from hertzforge.core.modal_fit import quadrature

    frf, _truth = plant(power=power)
    session = fitted(frf, True, refine=False)
    session.set_indicator(indicator)
    matrix = session.synthesis_matrix()
    if indicator == 'qmif':
        matrix = quadrature(matrix, power)
    full = np.linalg.svd(matrix, compute_uv=False).T
    assert np.allclose(session.synthesis_singular_values(), full,
                       atol=1e-9 * float(full.max()))


@pytest.mark.parametrize('frequency, damping', [(4.0, 0.2), (16.0, 0.1), (40.0, 0.1)])
def test_a_complex_mode_never_raises_the_whole_residual(frequency, damping):
    # modes placed where the plate survey's FRFs hold none: a band fit there says nothing of the
    # lines above, where a complex mode's accelerance grows with frequency. Unscaled, the 4 Hz
    # one took the whole residual to 4.4 times what it was
    from conftest import fixture_path

    session = ModalFitSession(hertzforge.import_file(fixture_path('plate', 'frfs.npz')),
                              complex_modes=True)
    before = float(np.linalg.norm(session.residual_matrix()))
    session.confirm(frequency, damping)
    assert np.linalg.norm(session.residual_matrix()) <= before


def test_a_coherence_weighted_complex_fit_recovers_the_modes():
    frf, truth = plant()
    gamma = np.full((len(RESPONSES), len(frf.abscissa)), 0.95)
    gamma[2] = 0.5
    coherence = MultipleCoherence(frf.abscissa, gamma, response_dof=RESPONSES)
    session = fitted(frf, True, coherence=coherence)
    assert session.weights is not None
    for mode, (frequency, _damping, psi) in zip(session.modes, truth):
        assert mode['frequency'] == pytest.approx(frequency, abs=1e-3)
        assert mac(mode['shape'], psi) > 0.9999
    assert leftover(session) < 1e-3


def test_with_no_drive_point_the_set_is_unscaled_and_still_resynthesizes():
    frf, _truth = plant(second=55.0, references=['1Z+'])
    frf.reference_dof = ['9Z+'] * len(frf.reference_dof)
    session = fitted(frf, True, refine=False)
    shapes = session.shape_set()
    assert shapes.unscaled
    synthesized = shapes.synthesize_frf(frf.abscissa, frf.response_dof, frf.reference_dof)
    assert np.linalg.norm(synthesized * (2j * np.pi * frf.abscissa) ** 2 - frf.ordinate) < (
        0.05 * np.linalg.norm(frf.ordinate))


def test_fit_modes_replays_a_complex_fit():
    frf, _truth = plant()
    project = hertzforge.Project()
    project.add('FRF', frf)
    session = ModalFitSession(frf, complex_modes=True)
    for frequency in (50.0, 51.0):
        session.confirm(frequency, 0.01)
    session.refine_residues()
    line = project.fit_replay_line('FRF', 'Modes', session)
    assert 'complex_modes=True' in line
    replayed = project[project.fit_modes('FRF', at=[(50.0, 0.01), (51.0, 0.01)], refine=1,
                                         complex_modes=True)]
    assert replayed.is_complex
    assert np.allclose(replayed.shape_matrix, session.shape_set().shape_matrix)


def test_refreshing_a_complex_fit_gives_complex_modes_again():
    frf, _truth = plant()
    project = hertzforge.Project()
    project.add('FRF', frf)
    session = ModalFitSession(project['FRF'], complex_modes=True)
    for frequency in (50.0, 51.0):
        session.confirm(frequency, 0.01)
    project.add('Modes', session.shape_set())
    project.fit_replay_line('FRF', 'Modes', session)
    project.refresh('Modes')
    assert project['Modes'].is_complex
    assert np.allclose(project['Modes'].shape_matrix, session.shape_set().shape_matrix)


def test_the_kind_cannot_change_under_confirmed_modes():
    frf, _truth = plant()
    session = ModalFitSession(frf)
    session.confirm(50.0, 0.01)
    with pytest.raises(ValueError, match='take them back to fit complex modes'):
        session.set_complex(True)
    session.modes.clear()
    session.set_complex(True)
    assert session.complex_modes


def test_a_complex_set_with_a_mode_at_0_hz_is_refused():
    from hertzforge.core.modal_fit import _adoption_refusal
    from hertzforge.core.shapes import ShapeSet

    shapes = ShapeSet([0.0, 50.0], [0.0, 0.01], RESPONSES,
                      np.stack([FIRST, SECOND]) * (1 + 0.1j), modal_mass=[1.0, 1.0])
    assert '0 Hz' in _adoption_refusal(shapes)


def test_the_damping_search_places_a_complex_modes_pole():
    # the search fits each trial pole with a complex participation; with a real one it put this
    # mode 0.03 Hz low, a line and a half, and Refine leaves a mode alone in its band as it is
    frf, truth = plant(second=75.0)
    session = ModalFitSession(frf, complex_modes=True)
    frequency, damping = session.suggest()
    assert frequency == pytest.approx(truth[0][0], abs=0.005)
    assert damping == pytest.approx(truth[0][1], rel=0.02)


def test_a_dead_channel_comes_out_zero_and_the_others_still_fit():
    frf, truth = plant()
    dead = [i for i, dof in enumerate(frf.response_dof) if dof == '3Z+']
    frf.ordinate = np.array(frf.ordinate, copy=True)
    frf.ordinate[dead] = 0.0
    session = fitted(frf, True)
    for mode, (_frequency, _damping, psi) in zip(session.modes, truth):
        assert abs(mode['shape'][2]) < 1e-9
        kept = [0, 1, 3, 4, 5]
        assert mac(mode['shape'][kept], psi[kept]) > 0.9999
