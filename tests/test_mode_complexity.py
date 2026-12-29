"""The modal phase collinearity (MPC) a fit reads for each mode: how nearly the complex shape the
residual gave at the mode's line is a real normal mode. A real-mode fit leaves the rest of a
complex mode in the residual, so this is the number that says when that happens. Refine reads it
again with the neighbors fitted beside it, because a close one turns the phases."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.data import Frf
from hertzforge.core.modal_fit import ModalFitSession, phase_collinearity

RESPONSES = ['1Z+', '2Z+', '3Z+', '4Z+', '5Z+', '6Z+']
REFERENCES = ['1Z+', '4Z+']
SHAPE = np.array([1.0, 0.6, -0.4, 0.8, -0.9, 0.3])


def test_a_real_shape_at_any_phase_is_one_and_quadrature_halves_are_zero():
    assert phase_collinearity(SHAPE) == pytest.approx(1.0)
    assert phase_collinearity(SHAPE * np.exp(0.7j)) == pytest.approx(1.0)
    assert phase_collinearity(np.array([1.0, 1.0j])) == pytest.approx(0.0, abs=1e-15)
    # two equal halves 45 degrees apart: |1 + i|^2 / 2^2
    assert phase_collinearity(np.array([1.0, np.exp(0.25j * np.pi)])) == pytest.approx(
        abs(1 + 1j) ** 2 / 4)
    assert np.isnan(phase_collinearity(np.zeros(3)))


def plant(phases_deg):
    """One accelerance mode at 50 Hz, 1 % damping, its shape SHAPE with each DOF turned by
    the phase given, complex modes in the first-order form a non-proportionally damped
    structure gives: residue phi_j phi_k / (2 i omega_d) with its conjugate pole."""
    f = np.linspace(30.0, 70.0, 801)
    s = 2j * np.pi * f
    shape = SHAPE * np.exp(1j * np.deg2rad(phases_deg))
    wr, z = 2 * np.pi * 50.0, 0.01
    pole = -z * wr + 1j * wr * np.sqrt(1 - z ** 2)
    rows, response, reference = [], [], []
    for j, out in enumerate(RESPONSES):
        for ref in REFERENCES:
            k = RESPONSES.index(ref)
            residue = shape[j] * shape[k] / (2j * pole.imag)
            h = residue / (s - pole) + np.conj(residue) / (s - np.conj(pole))
            rows.append(s ** 2 * h)
            response.append(out)
            reference.append(ref)
    return Frf(f, np.array(rows), response_dof=response, reference_dof=reference,
               ordinate_dim='acceleration/force'), shape


def test_a_real_mode_reads_one():
    frf, _shape = plant(np.zeros(6))
    session = ModalFitSession(frf)
    assert session.confirm(50.0, 0.01)['mpc'] == pytest.approx(1.0, abs=1e-6)


@pytest.mark.parametrize('spread', [20.0, 45.0])
def test_a_complex_mode_reads_its_shapes_collinearity(spread):
    # a lone mode's line holds only the mode, so the reading is the true shape's MPC, and it
    # falls as the phases spread
    phases = spread * np.array([0.0, 1.0, -0.5, 0.3, -1.0, 0.8])
    frf, shape = plant(phases)
    session = ModalFitSession(frf)
    mpc = session.confirm(50.0, 0.01)['mpc']
    assert mpc == pytest.approx(phase_collinearity(shape), abs=0.01)
    assert mpc < 0.95


def test_a_coherence_weighted_fit_reads_it_from_the_band():
    # with coherence the shape comes from each channel's weighted least squares over the band,
    # and its complexity is read from that shape the same way
    from hertzforge.core.data import MultipleCoherence

    phases = 20.0 * np.array([0.0, 1.0, -0.5, 0.3, -1.0, 0.8])
    frf, shape = plant(phases)
    gamma = np.full((len(RESPONSES), len(frf.abscissa)), 0.95)
    session = ModalFitSession(frf, coherence=MultipleCoherence(frf.abscissa, gamma,
                                                               response_dof=RESPONSES))
    assert session.weights is not None
    assert session.confirm(50.0, 0.01)['mpc'] == pytest.approx(phase_collinearity(shape),
                                                                abs=0.01)


OTHER = np.array([0.5, -0.9, 0.7, 1.0, 0.4, -0.6])
PHASES = 40.0 * np.array([0.0, 1.0, -0.5, 0.3, -1.0, 0.8])


def pair(phases_deg, noise=0.0):
    """Two accelerance modes half a half-power bandwidth apart, 50 and 50.5 Hz at 1 % damping,
    the phases given turned one way in the first shape and the other way in the second."""
    f = np.linspace(30.0, 70.0, 801)
    s = 2j * np.pi * f
    turn = np.exp(1j * np.deg2rad(phases_deg))
    shapes = [SHAPE * turn, OTHER / turn]
    drives = [RESPONSES.index(ref) for ref in REFERENCES]
    h = np.zeros((len(f), len(RESPONSES), len(REFERENCES)), dtype=complex)
    for hz, shape in zip((50.0, 50.5), shapes):
        wr = 2 * np.pi * hz
        pole = -0.01 * wr + 1j * wr * np.sqrt(1 - 0.01 ** 2)
        residue = np.outer(shape, shape[drives]) / (2j * pole.imag)
        h += (s ** 2 / (s - pole))[:, None, None] * residue
        h += (s ** 2 / (s - np.conj(pole)))[:, None, None] * np.conj(residue)
    rng = np.random.default_rng(3)
    h += noise * np.abs(h).mean() * (rng.standard_normal(h.shape)
                                     + 1j * rng.standard_normal(h.shape)) / np.sqrt(2)
    return Frf(f, h.reshape(len(f), -1).T,
               response_dof=[out for out in RESPONSES for _ in REFERENCES],
               reference_dof=[ref for _ in RESPONSES for ref in REFERENCES],
               ordinate_dim='acceleration/force'), shapes


def fitted(frf, **options):
    """The pair confirmed at its poles: (each mode's reading then, the session refined)."""
    session = ModalFitSession(frf, **options)
    for hz in (50.0, 50.5):
        session.confirm(hz, 0.01)
    before = [mode['mpc'] for mode in session.modes]
    for _ in range(3):
        session.refine_residues()
    return before, session


def even_coherence(frf):
    from hertzforge.core.data import MultipleCoherence
    # each response trusted differently, so the weights cannot cancel out
    gamma = np.linspace(0.6, 0.98, len(RESPONSES))[:, None] * np.ones(len(frf.abscissa))
    return MultipleCoherence(frf.abscissa, gamma, response_dof=RESPONSES)


@pytest.mark.parametrize('weighted', [False, True])
def test_refine_reads_a_close_real_pair_as_real(weighted):
    # confirmed one at a time each holds part of the other, whose phase differs from its own
    frf, _shapes = pair(np.zeros(6), noise=0.02)
    before, session = fitted(frf, coherence=even_coherence(frf) if weighted else None)
    assert min(before) < 0.95
    assert [mode['mpc'] for mode in session.modes] == pytest.approx([1.0, 1.0], abs=0.002)


def test_the_refined_reading_counts_each_line_at_its_coherence():
    # one response is bad over the lines of the peak, and its coherence says so there
    from hertzforge.core.data import MultipleCoherence

    frf, _shapes = pair(np.zeros(6))
    bad = np.abs(frf.abscissa - 50.0) < 0.3
    values = np.array(frf.ordinate)
    rows = [k for k, dof in enumerate(frf.response_dof) if str(dof) == '2Z+']
    values[np.ix_(rows, np.flatnonzero(bad))] *= 3j
    gamma = np.full((len(RESPONSES), len(bad)), 0.99)
    gamma[1, bad] = 1e-4
    frf = Frf(frf.abscissa, values, response_dof=frf.response_dof,
              reference_dof=frf.reference_dof, ordinate_dim='acceleration/force')
    _before, session = fitted(frf, coherence=MultipleCoherence(frf.abscissa, gamma,
                                                               response_dof=RESPONSES))
    assert [mode['mpc'] for mode in session.modes] == pytest.approx([1.0, 1.0], abs=0.002)


@pytest.mark.parametrize('weighted', [False, True])
def test_refine_still_reads_a_close_complex_pair_as_complex_in_a_real_fit(weighted):
    # the poles of a real fit are not the pair's own, so the reading is not its true value,
    # but it stays well away from a real pair's
    frf, shapes = pair(PHASES, noise=0.02)
    _before, session = fitted(frf, coherence=even_coherence(frf) if weighted else None)
    assert max(phase_collinearity(shape) for shape in shapes) < 0.75
    assert max(mode['mpc'] for mode in session.modes) < 0.95


def test_a_refined_complex_fit_reads_its_own_shapes():
    frf, shapes = pair(PHASES, noise=0.02)
    before, session = fitted(frf, complex_modes=True)
    true = [phase_collinearity(shape) for shape in shapes]
    assert max(abs(a - b) for a, b in zip(before, true)) > 0.05
    assert [mode['mpc'] for mode in session.modes] == pytest.approx(true, abs=0.01)
    published = session.shape_set()
    order = [list(published.coordinate).index(dof) for dof in RESPONSES]
    assert [phase_collinearity(row[order]) for row in published.shape_matrix] == pytest.approx(
        true, abs=0.01)


def test_refine_gives_an_adopted_mode_a_reading():
    frf, _shapes = pair(np.zeros(6))
    _before, session = fitted(frf)
    edit = ModalFitSession(frf)
    edit.adopt(session.shape_set())
    assert all(mode.get('mpc') is None for mode in edit.modes)
    edit.refine_residues()
    assert [mode['mpc'] for mode in edit.modes] == pytest.approx([1.0, 1.0], abs=1e-3)


def test_too_few_lines_to_solve_keep_the_reading_confirm_gave():
    # three lines and three unknowns a record: the solve would fit any phases
    f = np.array([49.5, 50.0, 50.5, 51.0])
    whole, _shape = plant(20.0 * np.array([0.0, 1.0, -0.5, 0.3, -1.0, 0.8]))
    rows = [np.interp(f, whole.abscissa, row.real) + 1j * np.interp(f, whole.abscissa, row.imag)
            for row in whole.ordinate]
    session = ModalFitSession(Frf(f, np.array(rows), response_dof=whole.response_dof,
                                  reference_dof=whole.reference_dof,
                                  ordinate_dim='acceleration/force'))
    read = session.confirm(49.5, 0.002)['mpc']
    assert session._bands()[0][1] - session._bands()[0][0] == 3
    session.refine_residues()
    assert session.modes[0]['mpc'] == read
