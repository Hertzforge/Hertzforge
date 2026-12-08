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
from hertzforge.core.data import Frf
from hertzforge.core.modal_fit import ModalFitSession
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
    together, and the cluster comes back on the truth while the modes
    that stand alone are left as they were."""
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
        assert fit.frequency[i] == sequential.frequency[k], 'a mode alone keeps its pole'
        assert fit.damping[i] == sequential.damping[k]
        assert abs(amplitude - 1.0) <= abs(before - 1.0) + 1e-9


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


# ---- Edit Fit: a set reopens as it resynthesizes --------------------------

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


def _resynthesis(session, shapes):
    """`shapes` resynthesized on the session's records by `ShapeSet.synthesize_frf`, in the
    layout of `session.matrix`: the textbook form the fit is held to."""
    frf = session.frf
    rows = shapes.synthesize_frf(session.frequencies, [frf.response_dof[i] for i in session.rows],
                                 [frf.reference_dof[i] for i in session.rows],
                                 power=session.power)
    out = np.zeros_like(session.matrix)
    for row, (j, k, sign) in zip(rows, session._places):
        out[:, j, k] = sign * row
    return out


@pytest.mark.parametrize('complex_modes', [False, True])
def test_a_refined_fit_draws_what_its_published_set_resynthesizes(complex_modes):
    """On FRFs that are not reciprocal, with noise, a refined fit's synthesis is its
    published set's own resynthesis: what the fit draws is what the set says."""
    _truth, frf = _miscalibrated(noise=0.02)
    fit = _refined(frf, complex_modes)
    np.testing.assert_allclose(fit.synthesis_matrix(), _resynthesis(fit, fit.shape_set()),
                               rtol=1e-9, atol=1e-12 * np.abs(fit.matrix).max())


@pytest.mark.parametrize('complex_modes', [False, True])
def test_a_refined_fit_saved_and_edited_again_draws_what_it_had(tmp_path, complex_modes):
    """A refined fit is published, the project saved and opened, and the set edited again:
    the residual and its CMIF are the ones the fit had, to round-off. When each mode's
    reference side was fitted free and refitted on reopening, the CMIF came back moved by up
    to 0.05 decades on noisy FRFs that are not reciprocal."""
    _truth, frf = _miscalibrated(noise=0.02)
    fit = _refined(frf, complex_modes)
    project = hertzforge.Project('edit fit')
    project.add('FRF', frf)
    project.add('Modes', fit.shape_set())
    project.save(tmp_path / 'fit.hforge')
    back = hertzforge.Project.open(tmp_path / 'fit.hforge')
    edited = ModalFitSession(back['FRF'])
    edited.adopt(back['Modes'])
    assert edited.complex_modes is complex_modes
    np.testing.assert_allclose(edited.residual_matrix(), fit.residual_matrix(),
                               rtol=1e-9, atol=1e-12 * np.abs(fit.matrix).max())
    np.testing.assert_allclose(_in_band(edited), _in_band(fit), rtol=1e-9)


def test_an_imported_set_is_read_as_its_shapes_say():
    """The plant's own modes, edited on FRFs with two shakers miscalibrated, answer as
    phi phi^T: the synthesis is the set's resynthesis, so the residual holds nothing at the
    calibrated drive and each other drive's calibration error everywhere else."""
    truth, frf = _miscalibrated()
    session = ModalFitSession(frf)
    session.adopt(truth)
    residual, measured = session.residual_matrix(), session.matrix
    for k, dof in enumerate(session.references):
        error = np.linalg.norm(residual[:, :, k]) / np.linalg.norm(measured[:, :, k])
        expected = abs(1.0 - 1.0 / CALIBRATION[dof])
        assert error == pytest.approx(expected, abs=1e-9), dof


@pytest.mark.parametrize('complex_modes', [False, True])
def test_refine_chooses_by_the_curve_it_then_draws(complex_modes):
    """Refine keeps the candidate whose synthesized CMIF lies nearest the measured one over
    the cluster, so the score it chose by is the score of the curve drawn afterward. Judged
    on residues fitted free at each reference while drawing the set's resynthesis, it chose
    by a curve it never drew."""
    _truth, frf = _miscalibrated(noise=0.02)
    session = ModalFitSession(frf)
    session.set_complex(complex_modes)
    for _ in range(5):
        session.suggest()
        session.confirm()
    chosen = []
    ladder = session._ladder

    def spy(lines, *args):
        score, shapes = ladder(lines, *args)
        chosen.append((lines, score))
        return score, shapes

    session._ladder = spy
    session.refine_residues()
    (lines, _), _moved = chosen       # one cluster of three, at its own poles and searched ones
    measured = np.linalg.svd(session.matrix[lines], compute_uv=False)[:, 0]
    drawn = np.linalg.svd(session.synthesis_matrix()[lines], compute_uv=False)[:, 0]
    score = np.linalg.norm(drawn - measured) / np.linalg.norm(measured)
    assert score == pytest.approx(min(s for _lines, s in chosen), rel=1e-9)
