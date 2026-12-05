"""The QMIF: the singular values of the quadrature part of an FRF matrix.

A lightly damped real mode puts its response at resonance in the quadrature part (imaginary in
receptance and accelerance, real in mobility), and the in-phase response of modes outside the band
falls in the other part. The QMIF is the CMIF of the quadrature part alone. These tests check it
against what it is for: an in-phase residual term added to a plant leaves the QMIF where it was
while it moves the CMIF, for each of the three quantities.
"""

from __future__ import annotations

import numpy as np
import pytest

import hertzforge
from hertzforge.core.data import Frf
from hertzforge.core.half_power import read_half_power
from hertzforge.core.modal_fit import ModalFitSession
from hertzforge.drawing.plot import cmif_curves

DIMENSIONS = {0: 'length/force', 1: 'velocity/force', 2: 'acceleration/force'}
RESPONSES = ['1Z+', '2Z+', '3Z+', '4Z+']
REFERENCES = ['1Z+', '3Z+']
MODES = ((50.0, 0.01, [1.0, 0.6, -0.4, 0.8]), (57.0, 0.01, [0.5, -0.9, 0.7, 0.3]))


def plant(power: int, residual: float = 0.0) -> Frf:
    """Two real modes measured as the `power` of i omega, four responses by two references,
    plus an in-phase residual term: a constant real matrix times (i omega)^power, which is real
    for receptance and accelerance and imaginary for mobility."""
    f = np.linspace(20.0, 90.0, 1401)
    omega = 2.0 * np.pi * f
    rows, response, reference = [], [], []
    rng = np.random.default_rng(3)
    extra = rng.normal(size=(len(RESPONSES), len(REFERENCES)))
    for j, out in enumerate(RESPONSES):
        for k, ref in enumerate(REFERENCES):
            value = np.zeros(len(f), dtype=complex)
            for frequency, damping, shape in MODES:
                w = 2.0 * np.pi * frequency
                value += (shape[j] * shape[RESPONSES.index(ref)] * (1j * omega) ** power
                          / (w ** 2 - omega ** 2 + 2j * damping * w * omega))
            # the residual is sized to the modes' own response, so it moves the CMIF visibly
            scale = np.abs(value).max()
            value += residual * scale * extra[j, k] * (1j * omega) ** power / (
                np.abs((1j * omega) ** power).max())
            rows.append(value)
            response.append(out)
            reference.append(ref)
    return Frf(f, np.array(rows), response_dof=response, reference_dof=reference,
               ordinate_dim=DIMENSIONS[power])


@pytest.mark.parametrize('power', [0, 1, 2])
def test_an_in_phase_residual_moves_the_cmif_and_leaves_the_qmif(power):
    # the part taken depends on the quantity: take the wrong one and the residual lands in the
    # QMIF, for mobility as for the other two
    clean, dirty = plant(power), plant(power, residual=0.3)
    qmif_clean, _x = cmif_curves(clean, unit_system=hertzforge.SI, indicator='qmif')
    qmif_dirty, _x = cmif_curves(dirty, unit_system=hertzforge.SI, indicator='qmif')
    np.testing.assert_allclose(qmif_dirty, qmif_clean, rtol=1e-9, atol=1e-12 * qmif_clean.max())
    cmif_clean, _x = cmif_curves(clean, unit_system=hertzforge.SI)
    cmif_dirty, _x = cmif_curves(dirty, unit_system=hertzforge.SI)
    assert np.max(np.abs(cmif_dirty - cmif_clean) / cmif_clean.max()) > 0.05


def test_the_qmif_peaks_at_each_mode_with_the_cmif_s_height():
    # at a lightly damped real mode's own line nearly all of its response is in quadrature
    frf = plant(2)
    qmif, x = cmif_curves(frf, unit_system=hertzforge.SI, indicator='qmif')
    cmif, _x = cmif_curves(frf, unit_system=hertzforge.SI)
    for frequency, _damping, _shape in MODES:
        line = int(np.argmin(np.abs(x - frequency)))
        assert qmif[0, line] == pytest.approx(cmif[0, line], rel=0.05)


def test_records_of_two_quantities_have_no_one_quadrature_part():
    frf = plant(2)
    frf.ordinate_dim[0] = 'velocity/force'
    with pytest.raises(ValueError, match='QMIF takes the quadrature part of one quantity'):
        cmif_curves(frf, unit_system=hertzforge.SI, indicator='qmif')
    with pytest.raises(ValueError, match="not 'nmif'"):
        cmif_curves(frf, unit_system=hertzforge.SI, indicator='nmif')


def test_the_quadrature_part_reads_its_damping_at_half_its_peak():
    # a single mode's quadrature part falls to 0.5 where its magnitude falls to 0.707; read at
    # 0.707 its width, and the damping, come out about 0.64 of the truth
    f = np.linspace(80.0, 120.0, 8001)
    omega, w, damping = 2.0 * np.pi * f, 2.0 * np.pi * 100.0, 0.02
    h = 1.0 / (w ** 2 - omega ** 2 + 2j * damping * w * omega)
    half = read_half_power(f, np.abs(h.imag), 100.0, fraction=0.5)
    assert half.damping == pytest.approx(damping, rel=0.02)
    assert half.level == pytest.approx(0.5 * half.height)
    default = read_half_power(f, np.abs(h.imag), 100.0)
    assert default.damping < 0.8 * damping
    assert read_half_power(f, np.abs(h), 100.0).damping == pytest.approx(damping, rel=0.02)


def test_a_fit_drawn_on_the_qmif_follows_it_everywhere_it_reads():
    session = ModalFitSession(plant(2, residual=0.3))
    session.confirm()
    session.suggest()
    session.fit_pending()
    session.set_indicator('qmif')
    # the measured curve is the one the CMIF action draws: one rule behind both
    measured = session.measured_singular_values()
    drawn, _x = cmif_curves(session.frf, unit_system=hertzforge.SI, indicator='qmif')
    np.testing.assert_allclose(measured, drawn, rtol=1e-9, atol=1e-12 * drawn.max())
    # the factored synthesis against the materialized quadrature part
    total = sum((session._mode_term(mode) for mode in [*session.modes, session.preview]),
                np.zeros_like(session.matrix))
    reference = np.linalg.svd(total.imag, compute_uv=False).T
    fast = session.synthesis_singular_values()
    np.testing.assert_allclose(fast, reference, atol=1e-9 * reference.max())
    # the residual's QMIF, without the in-phase term the confirmed mode did not explain
    residual = session.residual_singular_values()
    np.testing.assert_allclose(
        residual, np.linalg.svd(session.residual_matrix().imag, compute_uv=False).T,
        atol=1e-9 * residual.max())
    # the cursor's curve meets the residual QMIF at its line
    index = int(np.argmin(np.abs(session.frequencies - session.pending['frequency'])))
    x, y = session.pending_curve()
    assert y.max() == pytest.approx(session._indicator_curve()[index], rel=1e-9)
    # and has the quadrature part's shape: half its peak one damping-width off, not 0.707
    at = session.pending['frequency'] * (1.0 + session.pending['damping'])
    assert np.interp(at, x, y) / y.max() == pytest.approx(0.5, abs=0.05)
    assert session._indicator_curve()[index] == pytest.approx(residual[0, index], rel=1e-9)
    # the half-power reading at half the peak, on the confirmed mode's peak
    first = session.modes[0]['frequency']
    session.modes.clear()
    session.preview = None
    reading = session.half_power(first, warn=False)
    assert reading.fraction == 0.5
    assert reading.damping == pytest.approx(0.01, rel=0.1)


def test_find_mode_searches_the_indicator_drawn(monkeypatch):
    session = ModalFitSession(plant(2))
    asked = []
    original = session._indicator_curve

    def spy(trusted=False):
        asked.append((session.indicator, trusted))
        return original(trusted)

    monkeypatch.setattr(session, '_indicator_curve', spy)
    session.set_indicator('qmif')
    session.suggest()
    assert ('qmif', True) in asked
    with pytest.raises(ValueError, match="not 'nmif'"):
        session.set_indicator('nmif')
    assert session.indicator == 'qmif'


@pytest.mark.parametrize('indicator', ['cmif', 'qmif'])
def test_a_held_damping_meets_the_crown_of_the_curve_drawn(indicator):
    # with the damping held by hand the mode is scaled to meet the peak the cursor's curve
    # showed: on the QMIF that is the residual QMIF, which leaves out the in-phase response
    # of modes outside the band that the CMIF's height counts. On this plant the two heights
    # differ by more than a tenth, so a mode pinned to the other curve misses the one drawn
    session = ModalFitSession(plant(2, residual=1.0))
    session.set_indicator(indicator)
    session.move_to(50.0, damping=False)
    session.override_damping(0.02)
    mode = session.fit_pending()
    index = int(np.argmin(np.abs(session.frequencies - mode['frequency'])))
    drawn = session.synthesis_singular_values()[0, index] / (
        session.measured_singular_values()[0, index])
    assert drawn == pytest.approx(1.0, abs=0.005)
    session.set_indicator('qmif' if indicator == 'cmif' else 'cmif')
    other = session.synthesis_singular_values()[0, index] / (
        session.measured_singular_values()[0, index])
    assert abs(other - 1.0) > 0.1, 'the plant must tell the two pins apart'
