"""Fitting modes whose half-power widths overlap, and fits whose
references are not all measured as responses.

The plant is synthetic: seven modes at 1 % damping, three of them close
enough that their half-power widths overlap, over twelve response-only
DOFs and three drive points. The FRFs are its exact accelerance, so the
fit is judged against the modal model that made them.
"""

from __future__ import annotations

import numpy as np
import pytest

import hertzforge
from hertzforge.core.data import Frf, MultipleCoherence
from hertzforge.core.modal_fit import ModalFitSession, adoptable_records
from hertzforge.core.shapes import ShapeSet, cross_mac, shared_columns

#: 150 and 2800 Hz lie outside the fitted band and leave their tails in it
FREQUENCIES = (150.0, 418.1, 1125.4, 1190.7, 1216.0, 1950.5, 2800.0)
CLOSE = (1125.4, 1190.7, 1216.0)
ALONE = (418.1, 1950.5)
RESPONSE_ONLY = [f'{100 + n}Z+' for n in range(1, 13)]
DRIVES = ['201Z+', '202Z+', '203Z+']
BOUNDS = (300.0, 2400.0)


def _plant():
    """(truth, FRF): every DOF against every drive, at 1 Hz."""
    rng = np.random.default_rng(3)
    dofs = RESPONSE_ONLY + DRIVES
    truth = ShapeSet(FREQUENCIES, np.full(len(FREQUENCIES), 0.01), dofs,
                     rng.standard_normal((len(FREQUENCIES), len(dofs))))
    lines = np.arange(200.0, 3001.0, 1.0)
    responses = [dof for dof in dofs for _ in DRIVES]
    references = [ref for _ in dofs for ref in DRIVES]
    rows = truth.synthesize_frf(lines, responses, references, power=2)
    return truth, Frf(lines, rows, response_dof=responses, reference_dof=references)


def _against(fit, truth, frequency):
    """(fitted mode, truth's amplitude over the fit's, MAC) for the
    fitted mode nearest `frequency`, on the DOFs both sets hold."""
    i = int(np.argmin(np.abs(fit.frequency - frequency)))
    j = int(np.argmin(np.abs(truth.frequency - frequency)))
    ours, theirs, signs = shared_columns(fit, truth)
    a, b = fit.shape_matrix[i, ours], truth.shape_matrix[j, theirs] * signs
    return i, abs(float(b @ a)) / float(a @ a), float(a @ b) ** 2 / float((a @ a) * (b @ b))


def _project():
    truth, frf = _plant()
    project = hertzforge.Project('close modes')
    project.add('FRF', frf)
    project.add('Truth', truth)
    return project, truth


def test_refine_finds_the_poles_of_overlapping_modes():
    """Each mode's pole is searched alone on the residual, leashed to
    1.5 lines and kept out of every confirmed mode's half-power width, so
    the poles of modes whose widths overlap come out biased, and their
    amplitudes with them. Refine searches the poles of overlapping modes
    together, and the cluster comes back on the truth, while each mode
    that stands alone comes no further from its own."""
    project, truth = _project()
    sequential = project[project.fit_modes('FRF', bounds=BOUNDS, limit=10, name='Sequential')]
    worst = max(abs(sequential.damping[_against(sequential, truth, f)[0]] - 0.01) for f in CLOSE)
    assert worst > 0.002, 'the one-at-a-time poles are visibly off, or this checks nothing'

    fit = project[project.fit_modes('FRF', bounds=BOUNDS, limit=10, refine=3)]
    for frequency in CLOSE:
        i, amplitude, mac = _against(fit, truth, frequency)
        assert fit.frequency[i] == pytest.approx(frequency, abs=0.1)
        assert fit.damping[i] == pytest.approx(0.01, abs=0.001), f'{frequency} Hz'
        assert amplitude == pytest.approx(1.0, abs=0.05), f'{frequency} Hz'
        assert mac > 0.999
    for frequency in ALONE:
        i, amplitude, _mac = _against(fit, truth, frequency)
        k, before, _ = _against(sequential, truth, frequency)
        assert abs(fit.frequency[i] - frequency) <= abs(sequential.frequency[k] - frequency)
        assert abs(fit.damping[i] - 0.01) <= abs(sequential.damping[k] - 0.01)
        # both sets are published as the reciprocal shapes of their own poles, solved
        # with every mode together, so a lone mode's size moves with its neighbors' poles
        assert abs(amplitude - 1.0) <= abs(before - 1.0) + 1e-3


def test_the_joint_pole_search_holds_what_it_cannot_move():
    """One channel buried in noise, which its coherence says to distrust:
    the weighted loop confirms the close modes and, around them, modes
    that are only noise, some at the least damping a fit allows and
    within a line of each other, some at half of critical. Those are
    held at their poles while the real modes of their cluster are
    searched, so the noise does not cost the cluster its refinement."""
    from hertzforge.core.data import MultipleCoherence

    truth, frf = _plant()
    rng = np.random.default_rng(11)
    noisy = frf.ordinate.copy()
    bad = [i for i, dof in enumerate(frf.response_dof) if dof == '104Z+']
    level = np.median(np.abs(noisy[bad]))
    noisy[bad] += level * (rng.standard_normal(noisy[bad].shape)
                                 + 1j * rng.standard_normal(noisy[bad].shape))
    frf = Frf(frf.abscissa, noisy, response_dof=frf.response_dof,
              reference_dof=frf.reference_dof)
    dofs = RESPONSE_ONLY + DRIVES
    gamma = np.full((len(dofs), len(frf.abscissa)), 0.98)
    gamma[dofs.index('104Z+')] = 0.05
    coherence = MultipleCoherence(frf.abscissa, gamma, response_dof=dofs)
    project = hertzforge.Project('weighted')
    project.add('FRF', frf)
    fit = project[project.fit_modes('FRF', bounds=BOUNDS, limit=10, refine=3,
                                    coherence=coherence)]
    for frequency in CLOSE:
        i, _amplitude, _mac = _against(fit, truth, frequency)
        assert fit.frequency[i] == pytest.approx(frequency, abs=0.2)
        assert fit.damping[i] == pytest.approx(0.01, abs=0.001), f'{frequency} Hz'


def test_a_refined_pole_keeps_its_place_in_the_replay():
    """Refine moves the poles of overlapping modes, and the replay list
    holds the poles they were confirmed at: taking a refined mode back,
    typing its damping and replaying the fit must still find its pick."""
    from hertzforge.service.fitting import delete, edit

    _truth, frf = _plant()
    session = ModalFitSession(frf)
    session.suggest(BOUNDS)
    for count in range(5):
        session.confirm(description=f'mode {count + 1}')
        session.suggest(BOUNDS, modes_only=True)
    picks = list(session.confirmed)
    session.refine_residues()
    moved = [k for k, mode in enumerate(session.modes)
             if (mode['frequency'], mode['damping']) not in picks]
    assert moved, 'Refine moved a pole, or this checks nothing'
    k = moved[0]
    replay = session.replay()
    assert {pick[2] for pick in replay['at'] if len(pick) == 3} == {
        f'mode {n}' for n in range(1, 6)}, 'every description rides its pick'

    edit(session, {'mode': k, 'damping': 0.02})
    assert session.modes[k]['damping'] == 0.02
    assert len(session.confirmed) == 5
    assert sum(pick[1] == 0.02 for pick in session.confirmed) == 1

    delete(session, [k])
    assert len(session.confirmed) == 4, 'the refined mode left the replay list too'
    assert all(pick[1] != 0.02 for pick in session.confirmed)


def test_reference_only_dofs_stay_out_of_an_unscaled_mac():
    """Fitted without a drive point, a set's reference DOFs hold the
    references' participation, on a scale of its own: the products of
    response and reference values are measured, their split is not. A
    MAC over the response DOFs and those together reads a good fit as a
    poor one, so the MAC leaves them out of an unscaled set."""
    project, truth = _project()
    frf = project['FRF']
    rows = [i for i, dof in enumerate(frf.response_dof) if dof in RESPONSE_ONLY]
    name = project.fit_modes('FRF', bounds=(300.0, 1000.0), limit=1, records=rows)
    fit = project[name]
    assert fit.unscaled
    assert fit.reference_only == DRIVES
    assert set(fit.coordinate) == set(RESPONSE_ONLY + DRIVES), (
        'the participation is kept, for synthesis and Edit Fit')

    mac = project.comparison_mac(name, 'Truth')
    assert mac[0, FREQUENCIES.index(418.1)] > 0.999
    together = ShapeSet(fit.frequency, fit.damping, fit.coordinate, fit.shape_matrix)
    assert cross_mac(together, truth)[0, 1] < 0.95, (
        'with the participation in, the MAC is visibly wrong, or this checks nothing')


def test_a_scaled_fit_keeps_its_reference_dofs_in_the_mac():
    """With a drive point the scale is measured, and the value at a
    reference-only DOF is the mode shape there."""
    project, truth = _project()
    frf = project['FRF']
    rows = [i for i, dof in enumerate(frf.response_dof) if dof in RESPONSE_ONLY + ['201Z+']]
    fit = project[project.fit_modes('FRF', bounds=(300.0, 1000.0), limit=1, records=rows)]
    assert not fit.unscaled
    assert fit.reference_only == ['202Z+', '203Z+']
    j = FREQUENCIES.index(418.1)
    sign = np.sign(fit.shape_matrix[0, 0] * truth.shape_matrix[j, 0])
    for dof in fit.reference_only:
        assert sign * fit.shape_matrix[0, fit.coordinate.index(dof)] == pytest.approx(
            truth.shape_matrix[j, truth.coordinate.index(dof)], rel=0.01)
    assert cross_mac(fit, truth)[0, j] > 0.9999


def test_a_mac_on_nothing_but_participation_is_refused():
    fit = ShapeSet([10.0], [0.01], ['1Z+', '2Z+'], [[1.0, 2.0]],
                   unscaled=True, reference_only=['2Z+'])
    other = ShapeSet([10.0], [0.01], ['2Z+', '3Z+'], [[1.0, 1.0]])
    with pytest.raises(ValueError, match='reference'):
        cross_mac(fit, other)


def test_reference_only_rides_the_project_file(tmp_path):
    project = hertzforge.Project('file')
    project.add('Fit', ShapeSet([10.0], [0.01], ['1Z+', '2Z-'], [[1.0, 2.0]],
                                unscaled=True, reference_only=['2Z-']))
    project.add('Plain', ShapeSet([10.0], [0.01], ['1Z+'], [[1.0]]))
    project.save(tmp_path / 'fit.hforge')
    back = hertzforge.Project.open(tmp_path / 'fit.hforge')
    assert back['Fit'].reference_only == ['2Z-']
    assert back['Plain'].reference_only == []


# ---- Edit Fit: each mode's participation fitted to the measurement -----------

#: each shaker's force read this far off: measured FRFs are not reciprocal
CALIBRATION = {'201Z+': 1.0, '202Z+': 1.35, '203Z+': 0.8}


def _miscalibrated(noise=0.0):
    """(truth, FRF) of the plant with each drive's column scaled by its
    shaker's calibration, so a residue is phi_i phi_j c_j, not phi_i phi_j,
    plus complex noise at `noise` of the mean magnitude."""
    truth, frf = _plant()
    rows = np.asarray(frf.ordinate) * np.array(
        [CALIBRATION[ref] for ref in frf.reference_dof])[:, None]
    if noise:
        rng = np.random.default_rng(7)
        rows = rows + noise * np.abs(rows).mean() * (
            rng.standard_normal(rows.shape) + 1j * rng.standard_normal(rows.shape))
    return truth, Frf(frf.abscissa, rows, response_dof=list(frf.response_dof),
                      reference_dof=list(frf.reference_dof))


@pytest.mark.parametrize('complex_modes', [False, True])
def test_refine_moves_a_lone_mode_on_frfs_that_are_not_reciprocal(complex_modes):
    """A mode alone, placed most of a line off its peak on FRFs whose shakers read
    differently, is fitted there with a damping and residues that belong to the wrong
    frequency. Refine brings its pole back, and its participation at each reference with
    its shape, so its residues are the plant's with each shaker's calibration in them."""
    truth, frf = _miscalibrated()
    session = ModalFitSession(frf)
    session.set_complex(complex_modes)
    spacing = frf.abscissa[1] - frf.abscissa[0]
    for frequency in ALONE:
        session.move_to(frequency - 0.8 * spacing)
        session.confirm()
    for frequency in CLOSE:
        session.move_to(frequency)
        session.confirm()
    responses = len(session.responses)
    at_drives = [session.coordinate.index(dof) for dof in session.references]
    scale = np.array([CALIBRATION[dof] for dof in session.references])

    def missed(frequency):
        """(pole error in Hz, damping error, how far the mode's term is from the plant's
        over the mode's half-power band, relative to the plant's)."""
        mode = min(session.modes, key=lambda entry: abs(entry['frequency'] - frequency))
        shape = _shape_of(session, truth, frequency)
        near = np.flatnonzero(np.abs(session.frequencies - frequency) < 0.01 * frequency)
        omega, pole = session.omega[near], 2 * np.pi * frequency
        plant = (-omega ** 2 / (pole ** 2 - omega ** 2 + 0.02j * pole * omega))[:, None, None] \
            * np.outer(shape[:responses], shape[at_drives] * scale)
        fitted = session._mode_term(mode)[near]
        return (abs(mode['frequency'] - frequency), abs(mode['damping'] - 0.01),
                np.linalg.norm(fitted - plant) / np.linalg.norm(plant))

    placed = [missed(frequency) for frequency in ALONE]
    session.refine_residues()
    for before, frequency in zip(placed, ALONE):
        pole, damping, residue = missed(frequency)
        assert before[0] > 0.7 * spacing, 'placed visibly off, or this checks nothing'
        assert pole < 0.01 * spacing and damping < 2e-5
        # what is left is the tails of the modes outside the band, which a complex
        # shape takes up more of: placed on its pole, a complex mode is 0.03 off
        assert residue < (0.035 if complex_modes else 0.003)
        assert residue < 0.7 * before[2]


def _shape_of(session, truth, frequency):
    """The plant's mass-normalized shape nearest `frequency`, on the session's DOFs."""
    k = int(np.argmin(np.abs(np.asarray(truth.frequency) - frequency)))
    lookup = {str(dof): value for dof, value in zip(truth.coordinate,
                                                    np.asarray(truth.shape_matrix)[k])}
    return np.array([lookup[str(dof)] for dof in session.coordinate], dtype=float)


def _refined(frf, complex_modes=False):
    session = ModalFitSession(frf)
    session.set_complex(complex_modes)
    for _ in range(5):
        session.suggest()
        session.confirm()
    session.refine_residues()
    return session


def _in_band(session):
    band = (session.frequencies >= BOUNDS[0]) & (session.frequencies <= BOUNDS[1])
    return session.residual_singular_values()[0][band]


def test_a_refined_fit_saved_and_edited_again_draws_the_residual_it_had(tmp_path):
    """A refined fit is published, the project saved and opened, and the set
    edited again: the residual is no larger than the fit had, and its curve
    stays within a fiftieth of its peak. The set holds only frequency, damping,
    shape and modal mass, and read as phi phi^T alone on FRFs that are not
    reciprocal, the residual came back larger than before Refine (2124
    against 1811 refined) and its CMIF peaked nearly ten times higher than
    the refined one. The set's shapes are the reciprocal ones, a compromise
    at the drive points, so Edit Fit fits each mode's shape again with its
    participation; held, they left 1866 and a curve 3.7 peaks higher."""
    _truth, frf = _miscalibrated(noise=0.02)
    fit = _refined(frf)
    project = hertzforge.Project('edit fit')
    project.add('FRF', frf)
    project.add('Modes', fit.shape_set())
    project.save(tmp_path / 'fit.hforge')
    back = hertzforge.Project.open(tmp_path / 'fit.hforge')
    edited = ModalFitSession(back['FRF'])
    edited.adopt(back['Modes'])
    refined, reopened = (float(np.linalg.norm(s.residual_matrix())) for s in (fit, edited))
    assert 0.99 * refined <= reopened <= refined * 1.001
    before, after = _in_band(fit), _in_band(edited)
    assert np.max(np.abs(after - before)) < 0.02 * np.max(before)
    again = edited.shape_set()
    np.testing.assert_allclose(again.shape_matrix, back['Modes'].shape_matrix, rtol=0,
                               atol=1e-6 * np.abs(back['Modes'].shape_matrix).max(),
                               err_msg='published again unchanged, the set is the same')


def test_a_complex_fit_edited_again_has_no_larger_a_residual():
    """A complex mode's participation is fitted in its real and imaginary
    parts and its shape with it, as Refine fits them, so the residual is no
    larger and its curve hardly moves."""
    _truth, frf = _miscalibrated(noise=0.02)
    fit = _refined(frf, complex_modes=True)
    edited = ModalFitSession(frf)
    edited.adopt(fit.shape_set())
    assert edited.complex_modes
    refined, reopened = (float(np.linalg.norm(s.residual_matrix())) for s in (fit, edited))
    assert reopened <= refined * 1.001
    before, after = _in_band(fit), _in_band(edited)
    assert np.max(np.abs(after - before)) < 0.02 * np.max(before)


def test_an_imported_set_takes_each_shakers_calibration_into_its_participation():
    """A set made somewhere else, here the plant's own modes, is edited on
    FRFs with two shakers miscalibrated. Each mode's participation at a drive
    is its shape there times that shaker's calibration, which only the
    measurement can say; 150 Hz lies below the first line and keeps the
    participation its shape gives. Its tail, on that reciprocal
    participation, is off by each shaker's error in the next mode's band, so
    the modes above come back within 1e-3 of their largest participation
    rather than to round-off."""
    truth, frf = _miscalibrated()
    session = ModalFitSession(frf)
    session.adopt(truth)
    for mode in session.modes:
        at_drives = np.array([mode['shape'][session.coordinate.index(dof)]
                              for dof in session.references])
        if mode['frequency'] < session.frequencies[0]:
            assert np.array_equal(mode['participation'], at_drives)
            continue
        expected = at_drives * np.array([CALIBRATION[dof] for dof in session.references])
        np.testing.assert_allclose(mode['participation'], expected, rtol=0,
                                   atol=1e-3 * np.max(np.abs(expected)),
                                   err_msg=f'{mode["frequency"]} Hz')


def test_a_mode_with_no_motion_at_the_responses_keeps_its_shapes_participation():
    """The drives measured only as references: a mode that moves no response
    is not solved for, since the measurement says nothing of it, and keeps
    the participation its shape gives at the drives. Solved, it came out
    zero."""
    truth, frf = _miscalibrated()
    rows = [k for k, dof in enumerate(frf.response_dof) if dof in RESPONSE_ONLY]
    frf = Frf(frf.abscissa, np.asarray(frf.ordinate)[rows],
              response_dof=[frf.response_dof[k] for k in rows],
              reference_dof=[frf.reference_dof[k] for k in rows])
    still = ShapeSet(truth.frequency, truth.damping, truth.coordinate,
                     truth.shape_matrix.copy())
    quiet = int(np.argmin(np.abs(still.frequency - 1950.5)))
    still.shape_matrix[quiet, [still.coordinate.index(dof) for dof in RESPONSE_ONLY]] = 0.0
    session = ModalFitSession(frf, adoptable_records(frf, still))
    session.adopt(still)
    mode = next(m for m in session.modes if m['frequency'] == pytest.approx(1950.5))
    at_drives = np.array([still.shape_matrix[quiet, still.coordinate.index(dof)]
                          for dof in session.references])
    assert np.any(at_drives)
    np.testing.assert_allclose(mode['participation'], at_drives)
    assert all(np.all(np.isfinite(m['participation'])) for m in session.modes)


def _weak_neighbor(seed):
    """A mode a third of its neighbor's size, 0.3 of a half-power bandwidth above it, with
    modes outside the band and 1 % noise: on the CMIF it peaks on the second curve alone."""
    rng = np.random.default_rng(seed)
    responses = [f'{100 + n}Z+' for n in range(1, 13)] + ['201Z+', '202Z+', '203Z+']
    references = responses[-3:]
    shapes = rng.standard_normal((6, len(responses)))
    shapes[3] *= 0.35
    truth = ShapeSet(np.array([500.0, 900.0, 1100.0, 1106.6, 1350.0, 2000.0]),
                     np.full(6, 0.01), responses, shapes)
    lines = np.arange(800.0, 1500.0, 1.0)
    rows = [dof for dof in responses for _ in references]
    columns = [dof for _ in responses for dof in references]
    h = truth.synthesize_frf(lines, rows, columns, power=2)
    h = h + 0.01 * np.abs(h).max() / np.sqrt(2.0) * (rng.standard_normal(h.shape)
                                                    + 1j * rng.standard_normal(h.shape))
    return truth, Frf(lines, h, response_dof=rows, reference_dof=columns,
                      ordinate_dim='acceleration/force')


def _worst_mac(session, shapes, coordinate, left_out=()):
    """The worst MAC of the session's modes, by frequency, against `shapes`."""
    keep = [k for k, dof in enumerate(session.responses) if dof not in left_out]
    at = [list(coordinate).index(session.responses[k]) for k in keep]
    out = []
    for mode, row in zip(sorted(session.modes, key=lambda mode: mode['frequency']), shapes):
        a, b = np.asarray(mode['shape'])[keep], np.asarray(row)[at]
        out.append(abs(np.vdot(a, b)) ** 2 / (np.vdot(a, a).real * (b @ b)))
    return min(out)


@pytest.mark.parametrize('seed, complex_modes, least', [
    (2, False, 0.98), (13, False, 0.95), (27, False, 0.985),
    (14, True, 0.97), (19, True, 0.95), (52, True, 0.98)])
def test_refine_picks_on_the_shapes_of_the_curves(seed, complex_modes, least):
    """Two fits can draw the same CMIF with different shapes, and the better one can leave a
    gap that modes outside the band explain. The worst mode's MAC is above 0.97 in each of
    these. Picked on the curves' heights it was 0.88, 0.84 and 0.81 on real seeds 2 and 13
    and complex seed 19; on the first curve alone, 0.97 on real seed 27; and with what the
    outside modes leave held against a fit, 0.58 and 0.70 on complex seeds 14 and 52. Refine
    picks among candidates, so on some other draws another score's pick is the nearer one;
    these are draws where the score is what tells them apart."""
    truth, frf = _weak_neighbor(seed)
    session = ModalFitSession(frf, complex_modes=complex_modes)
    for _ in range(4):
        session.suggest((850.0, 1450.0))
        session.confirm()
    for _ in range(3):
        session.refine_residues()
    assert _worst_mac(session, truth.shape_matrix[1:5], truth.coordinate) > least


@pytest.mark.parametrize('complex_modes', [False, True])
def test_refine_fits_the_shapes_beside_modes_outside_the_band(complex_modes):
    """The plant's modes at 150 and 2800 Hz are never fitted, and their tails bent the
    shapes of the ones that were, a complex mode's most: refined, its worst MAC stayed at
    0.994. Fitted to every record at once with the tails allowed for, the modes come out
    on the plant's, sizes too."""
    truth, frf = _plant()
    session = ModalFitSession(frf, complex_modes=complex_modes)
    for frequency in CLOSE + ALONE:
        session.move_to(frequency)
        session.confirm()
    shapes = truth.shape_matrix[1:6]
    assert _worst_mac(session, shapes, truth.coordinate) < 0.999, \
        'bent before Refine, or this checks nothing'
    for _ in range(2):
        session.refine_residues()
    assert _worst_mac(session, shapes, truth.coordinate) > 0.99999
    at = [list(truth.coordinate).index(dof) for dof in session.coordinate]
    for mode, row in zip(session.modes, shapes):
        assert np.linalg.norm(mode['shape']) == pytest.approx(np.linalg.norm(row[at]), rel=0.002)


def test_refine_fits_the_shapes_with_the_channels_the_coherence_trusts():
    """One channel is noise far larger than the FRFs and its coherence says so. Weighted by the
    coherence, the shapes at the other channels are nearer the plant's than with every
    channel counted alike."""
    truth, frf = _plant()
    rng = np.random.default_rng(11)
    bad = np.array([dof == RESPONSE_ONLY[2] for dof in frf.response_dof])
    rows = np.array(frf.ordinate)
    level = 40.0 * np.abs(rows).mean()
    rows[bad] += level * (rng.standard_normal(rows[bad].shape)
                          + 1j * rng.standard_normal(rows[bad].shape))
    noisy = Frf(frf.abscissa, rows, response_dof=list(frf.response_dof),
                reference_dof=list(frf.reference_dof))
    dofs = RESPONSE_ONLY + DRIVES
    gamma = np.full((len(dofs), len(frf.abscissa)), 0.99)
    gamma[2] = 0.02
    miss = {}
    for name, coherence in (('weighted', MultipleCoherence(frf.abscissa, gamma,
                                                           response_dof=dofs)), ('alike', None)):
        session = ModalFitSession(noisy, coherence=coherence)
        for frequency in CLOSE + ALONE:
            session.move_to(frequency)
            session.confirm()
        for _ in range(2):
            session.refine_residues()
        miss[name] = 1.0 - _worst_mac(session, truth.shape_matrix[1:6], truth.coordinate,
                                      left_out=(RESPONSE_ONLY[2],))
    assert miss['weighted'] < 1e-5
    assert miss['weighted'] < 0.1 * miss['alike']
