"""The modal phase collinearity (MPC) a fit reads for each mode: how nearly the complex shape the
residual gave at the mode's line is a real normal mode. A real-mode fit leaves the rest of a
complex mode in the residual, so this is the number that says when that happens."""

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
