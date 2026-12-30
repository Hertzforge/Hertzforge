"""What Find Mode takes for a mode: noise, the tail of a mode outside the band and what a
fitted mode left behind are not offered as modes, and a loop with no person watching stops
when the modes are fitted.

The FRFs are simulated: the accelerance of modes with random shapes at 13 responses against
three drive points, with noise added.
"""

from __future__ import annotations

import numpy as np
import pytest

import hertzforge
from hertzforge.core.data import Frf, MultipleCoherence
from hertzforge.core.modal_fit import ModalFitSession
from hertzforge.core.shapes import ShapeSet

RESPONSES = [f'{100 + n}Z+' for n in range(1, 11)] + ['201Z+', '202Z+', '203Z+']
DRIVES = RESPONSES[-3:]
LINES = np.arange(50.0, 500.0, 0.25)
#: 1 % damping; 35 and 560 Hz are outside the lines and leave their tails in them
APART = (35.0, 90.0, 160.0, 245.0, 330.0, 420.0, 560.0)


def _frf(frequencies, seed, noise):
    """The modes' accelerance, with complex noise of `noise` times its mean size."""
    rng = np.random.default_rng(seed)
    count = len(frequencies)
    truth = ShapeSet(np.array(frequencies), np.full(count, 0.01), RESPONSES,
                     rng.standard_normal((count, len(RESPONSES))))
    rows = [dof for dof in RESPONSES for _ in DRIVES]
    columns = [dof for _ in RESPONSES for dof in DRIVES]
    h = truth.synthesize_frf(LINES, rows, columns, power=2)
    h = h + noise * np.abs(h).mean() / np.sqrt(2.0) * (rng.standard_normal(h.shape)
                                                       + 1j * rng.standard_normal(h.shape))
    return Frf(LINES, h, response_dof=rows, reference_dof=columns,
               ordinate_dim='acceleration/force')


def _loop(session, within=None, most=20):
    """The frequencies a loop with no person watching confirms, in its order."""
    found = []
    while len(found) < most and session.suggest(within, modes_only=True) is not None:
        found.append(session.confirm()['frequency'])
    return found


@pytest.mark.parametrize('noise', [0.01, 0.2, 0.5])
@pytest.mark.parametrize('indicator', ['cmif', 'qmif'])
def test_the_loop_stops_when_the_modes_are_fitted(noise, indicator):
    """Five modes in the band, and past them only noise and two tails."""
    session = ModalFitSession(_frf(APART, 1, noise))
    session.set_indicator(indicator)
    assert sorted(_loop(session)) == pytest.approx(APART[1:-1], rel=1e-3)


@pytest.mark.parametrize('seed', [7, 10, 20])
def test_the_loop_stops_with_one_reference(seed):
    """Noise has more nearly one shape in fewer records: held to a little less, it passed."""
    frf = _frf(APART, seed, 0.2)
    records = [i for i, dof in enumerate(frf.reference_dof) if dof == DRIVES[0]]
    session = ModalFitSession(frf, records=records)
    assert sorted(_loop(session)) == pytest.approx(APART[1:-1], rel=2e-3)


def test_fit_modes_keeps_only_the_modes():
    project = hertzforge.Project('find')
    project.add('FRF', _frf(APART, 2, 0.2))
    fit = project[project.fit_modes('FRF')]
    assert list(fit.frequency) == pytest.approx(APART[1:-1], rel=1e-3)


def test_the_loop_stops_with_a_channel_the_coherence_distrusts():
    """One channel is noise larger than the FRFs, and its coherence says so: judged with every
    channel alike, its noise hides the modes and none is taken."""
    frf = _frf(APART, 3, 0.05)
    rng = np.random.default_rng(3)
    rows = np.array(frf.ordinate)
    bad = np.array([dof == RESPONSES[2] for dof in frf.response_dof])
    level = 300.0 * np.abs(rows).mean()
    rows[bad] += level * (rng.standard_normal(rows[bad].shape)
                          + 1j * rng.standard_normal(rows[bad].shape))
    noisy = Frf(LINES, rows, response_dof=list(frf.response_dof),
                reference_dof=list(frf.reference_dof), ordinate_dim='acceleration/force')
    gamma = np.full((len(RESPONSES), len(LINES)), 0.99)
    gamma[2] = 1e-6
    trusted = MultipleCoherence(LINES, gamma, response_dof=RESPONSES)
    session = ModalFitSession(noisy, coherence=trusted)
    assert sorted(_loop(session)) == pytest.approx(APART[1:-1], rel=1e-3)


def test_a_mode_in_a_cluster_is_offered_though_its_shape_is_partly_fitted():
    """Four modes half a bandwidth apart. The first fitted are blends of their neighbors, so
    the last one's shape lies partly in theirs, but it holds half of the measurement."""
    cluster = [200.0 * 1.01 ** k for k in range(4)]
    session = ModalFitSession(_frf((35.0, *cluster, 560.0), 13, 0.01))
    assert len(_loop(session, (194.0, 212.0))) == 4
    for _ in range(3):
        session.refine_residues()
    assert [mode['frequency'] for mode in session.modes] == pytest.approx(cluster, rel=1e-3)


def test_a_peak_that_is_no_mode_does_not_hide_the_ones_after_it():
    """Nine modes a bandwidth apart on the QMIF, zoomed to them: partway through, the most
    prominent peak is no mode, and the modes left are among the next."""
    cluster = [200.0 * 1.02 ** k for k in range(9)]
    session = ModalFitSession(_frf((35.0, *cluster, 560.0), 5, 0.01))
    session.set_indicator('qmif')
    assert len(_loop(session, (194.0, 241.0))) == 9


@pytest.mark.parametrize('seed', [3, 13, 15])
def test_a_peak_is_judged_on_the_indicator_it_was_found_on(seed):
    """A complex mode fitted to a tail draws the in-phase response the QMIF leaves out, so
    judged on the complex FRFs the tails of the modes outside the band passed for modes."""
    session = ModalFitSession(_frf(APART, seed, 0.1), complex_modes=True)
    session.set_indicator('qmif')
    assert sorted(_loop(session)) == pytest.approx(APART[1:-1], rel=1e-3)


@pytest.mark.parametrize('seed', [3, 5, 7])
def test_what_an_exact_fit_leaves_is_not_a_mode(seed):
    """No noise and no mode outside the lines: what the three fits leave has the shape and the
    width of a mode, and is a small share of the measurement."""
    session = ModalFitSession(_frf((120.0, 260.0, 410.0), seed, 0.0))
    session.set_indicator('qmif')
    assert _loop(session) and len(session.modes) == 3


def _with_a_weak_mode(seed, size, noise=0.01, outside=0.0, reach=3.0, pair=0.0):
    """Modes at 200, 300 and 400 Hz and one of `size` times its neighbor's residues a bandwidth
    above 300 Hz, with modes at 35 and 560 Hz outside the lines, `outside` radians complex, and
    the two near 300 Hz `pair` radians complex."""
    rng = np.random.default_rng(seed)
    frequencies = np.array([35.0, 200.0, 300.0, 306.0, 400.0, 560.0])
    shapes = rng.standard_normal((6, len(RESPONSES))).astype(complex)
    shapes[3] *= np.sqrt(size) * np.linalg.norm(shapes[2]) / np.linalg.norm(shapes[3])
    shapes[[0, 5]] *= reach * np.exp(1j * outside * rng.standard_normal((2, len(RESPONSES))))
    if pair:
        shapes[2:4] *= np.exp(1j * pair * rng.standard_normal((2, len(RESPONSES))))
    omega = 2.0 * np.pi * LINES[:, None, None]
    h = np.zeros((len(LINES), len(RESPONSES), len(DRIVES)), dtype=complex)
    for f, shape in zip(frequencies, shapes, strict=True):
        pole = 2.0 * np.pi * f * (-0.01 + 1j * np.sqrt(1.0 - 0.01 ** 2))
        residue = np.outer(shape, shape[-3:]) / (2j * pole.imag)
        h += (1j * omega) ** 2 * (residue / (1j * omega - pole)
                                  + residue.conj() / (1j * omega - pole.conjugate()))
    h += noise * np.abs(h).mean() / np.sqrt(2.0) * (rng.standard_normal(h.shape)
                                                    + 1j * rng.standard_normal(h.shape))
    return Frf(LINES, h.reshape(len(LINES), -1).T,
               response_dof=[dof for dof in RESPONSES for _ in DRIVES],
               reference_dof=[dof for _ in RESPONSES for dof in DRIVES],
               ordinate_dim='acceleration/force')


@pytest.mark.parametrize('indicator', ['cmif', 'qmif'])
@pytest.mark.parametrize('seed', [1, 2, 3, 4])
def test_a_weak_mode_beside_a_strong_one_is_offered(seed, indicator):
    """A mode 4 % of its neighbor's size, a bandwidth away: smaller at its own frequency than the
    tails of the modes outside the lines, so its peak is on the second singular value."""
    session = ModalFitSession(_with_a_weak_mode(seed, 0.04))
    session.set_indicator(indicator)
    _loop(session)
    for _ in range(3):
        session.refine_residues()
    assert sorted(mode['frequency'] for mode in session.modes) == pytest.approx(
        [200.0, 300.0, 306.0, 400.0], rel=2e-3)


@pytest.mark.parametrize('seed', [1, 7, 8, 9])
def test_the_tails_of_complex_modes_are_not_modes(seed):
    """Fitted as real modes, those tails explain enough of the residual to pass the first look."""
    session = ModalFitSession(_with_a_weak_mode(seed, 0.5, outside=0.5, reach=1.0))
    assert sorted(_loop(session)) == pytest.approx([200.0, 300.0, 306.0, 400.0], rel=2e-3)


@pytest.mark.parametrize(('seed', 'noise'), [(4, 0.01), (1, 0.1)])
def test_what_the_first_fit_of_a_close_pair_leaves_is_not_a_third_mode(seed, noise):
    """Two complex modes a bandwidth apart. Each fit is a little off for the other, and what
    they leave has a shape of its own; the measurement shows two modes there, not three."""
    session = ModalFitSession(_with_a_weak_mode(seed, 1.0, noise, pair=0.6), complex_modes=True)
    _loop(session)
    beside = [mode['frequency'] for mode in session.modes if 280.0 < mode['frequency'] < 325.0]
    assert beside == pytest.approx([300.0, 306.0], rel=3e-3)


def test_close_modes_are_offered_with_two_references():
    """Three modes half a bandwidth apart. Two references show no more than two modes at a
    peak, so once two are fitted the count says nothing of the third, and it is offered: only
    one reference holds a peak to one mode."""
    frf = _frf((35.0, 200.0, 202.0, 204.0, 330.0, 560.0), 6, 0.01)
    records = [i for i, dof in enumerate(frf.reference_dof) if dof in DRIVES[:2]]
    session = ModalFitSession(frf, records=records)
    _loop(session)
    for _ in range(3):
        session.refine_residues()
    assert [mode['frequency'] for mode in session.modes] == pytest.approx(
        [200.0, 202.0, 204.0, 330.0], rel=1e-3)


def _one_reference(frequencies, seed, noise=0.01):
    """A session on the FRFs against the first drive point alone, with 1 % noise."""
    frf = _frf(frequencies, seed, noise)
    records = [i for i, dof in enumerate(frf.reference_dof) if dof == DRIVES[0]]
    return ModalFitSession(frf, records=records)


@pytest.mark.parametrize('seed', [1, 5])
def test_one_reference_offers_each_mode_once(seed):
    """Against one reference every residue has rank one, so what the first fit of a close pair
    left passed for a third mode, 0.2 Hz from the first."""
    session = _one_reference((35.0, 200.0, 202.0, 330.0, 560.0), seed)
    assert len(_loop(session)) == 3
    before = dict(session.pending)
    assert session.suggest(modes_only=True) is None, 'the loop ended by itself'
    assert session.pending == before and session.find_note == ''
    for _ in range(3):
        session.refine_residues()
    assert [mode['frequency'] for mode in session.modes] == pytest.approx(
        [200.0, 202.0, 330.0], rel=1e-3)


def test_with_one_reference_a_second_mode_is_confirmed_by_hand():
    """A pair a quarter of a bandwidth apart is offered as one mode against one reference. The
    cursor put on the other still fits it."""
    session = _one_reference((35.0, 200.0, 201.0, 330.0, 560.0), 1)
    assert sorted(_loop(session)) == pytest.approx([200.0, 330.0], rel=1e-3)
    session.suggest()
    assert 'With one reference a close pair shows as one peak' in session.find_note
    session.move_to(201.0)
    session.confirm()
    for _ in range(3):
        session.refine_residues()
    assert [mode['frequency'] for mode in session.modes] == pytest.approx(
        [200.0, 201.0, 330.0], rel=1e-3)


def test_a_peak_refused_for_one_reference_is_not_one_of_the_tries(monkeypatch):
    """What strong modes leave can be the most prominent of all, and a real mode behind it is
    still reached: here with a single try, each of the four pairs is offered."""
    monkeypatch.setattr(ModalFitSession, 'FIND_TRIES', 1)
    pairs = (100.0, 102.0, 200.0, 202.0, 300.0, 302.0, 400.0, 402.0)
    found = _loop(_one_reference((35.0, *pairs, 560.0), 10))
    near = [min(abs(f - g) for g in found) for f in pairs]
    assert len(found) == 5 and max(near) < 2.5


def _shifted(seed, shift):
    """The five modes with each reference's `shift` further up than the last's."""
    columns = [_frf([f * (1.0 + shift * k) for f in APART], seed, 0.0) for k in range(3)]
    rows = np.array(columns[0].ordinate)
    for k in (1, 2):
        rows[k::3] = np.asarray(columns[k].ordinate)[k::3]
    rng = np.random.default_rng(seed)
    rows = rows + 0.01 * np.abs(rows).mean() * (rng.standard_normal(rows.shape)
                                                + 1j * rng.standard_normal(rows.shape))
    return Frf(LINES, rows, response_dof=list(columns[0].response_dof),
               reference_dof=list(columns[0].reference_dof), ordinate_dim='acceleration/force')


@pytest.mark.parametrize('seed', [2, 3, 5, 9])
def test_what_a_shift_between_references_leaves_is_not_a_weak_mode(seed):
    """Moving a shaker moves the modes, so no one pole takes a mode out of every reference's
    FRFs. What is left has the fitted mode's own shape."""
    session = ModalFitSession(_shifted(seed, 0.004))
    assert sorted(_loop(session)) == pytest.approx([1.004 * f for f in APART[1:-1]],
                                                   rel=5e-3)


def test_find_mode_says_when_nothing_left_looks_like_a_mode():
    """The person at the screen is still taken to the most prominent peak, and told. What was
    said goes when the cursor, the indicator or the confirmed modes change."""
    session = ModalFitSession(_frf(APART, 1, 0.05))
    assert session.find_note == ''
    _loop(session)
    assert len(session.modes) == 5
    before = dict(session.pending)
    assert session.suggest((100.0, 300.0), modes_only=True) is None
    assert session.pending == before and session.find_note == '', 'no suggestion was made'

    def told():
        frequency, _damping = session.suggest((100.0, 300.0))
        assert 100.0 <= frequency <= 300.0
        return session.find_note

    assert told().startswith('No peak left from 100 to 300 Hz looks like a mode')
    assert 'one reference' not in session.find_note, 'there are three'
    session.fit_pending()
    assert session.find_note, 'fitting where the cursor is does not move it'
    session.move_to(200.0)
    assert session.find_note == ''
    assert told()
    session.set_indicator('qmif')
    assert session.find_note == ''
    assert told()
    del session.modes[2]
    assert session.find_note == ''
    session.suggest((200.0, 300.0))
    assert session.pending['frequency'] == pytest.approx(APART[3], rel=1e-3)
    assert session.find_note == '', 'the mode taken back is a mode'


def test_a_suggestion_tries_a_few_peaks_not_every_one(monkeypatch):
    """Noise leaves hundreds of peaks, and each one tried is a search."""
    session = ModalFitSession(_frf(APART, 1, 0.2))
    _loop(session)
    searched = []
    search = session.search
    monkeypatch.setattr(session, 'search', lambda index: searched.append(index) or search(index))
    session.suggest()
    assert 1 < len(searched) <= session.FIND_TRIES + 1


@pytest.mark.parametrize('seed', [6, 17, 21])
def test_a_peak_that_is_not_a_mode_is_shown_inside_the_range_searched(seed):
    """The tail of a mode below the lines peaks at the first line, and the best fit to it can lie
    lower still. The screen moves a cursor outside its plot back in, which clears the note."""
    session = ModalFitSession(_frf(APART, seed, 0.05))
    _loop(session)
    frequency, _damping = session.suggest()
    assert session.find_note
    assert session.frequencies[0] <= frequency <= session.frequencies[-1]


def test_peaks_beside_fitted_modes_are_refused_without_a_fit_at_each(monkeypatch):
    """Against one reference the noise leaves many peaks inside the fitted modes' widths, and a
    fit at each made Find Mode slow: 19 here, of 22 modes with a tenth of noise. The width read
    off a peak refuses it first."""
    session = _one_reference((35.0, *np.arange(70.0, 500.0, 20.0), 560.0), 3, noise=0.1)
    assert len(_loop(session, most=40)) == 22
    fits, search = [], ModalFitSession.search
    monkeypatch.setattr(ModalFitSession, 'search',
                        lambda self, index: fits.append(index) or search(self, index))
    assert session.suggest(modes_only=True) is None
    assert len(fits) <= ModalFitSession.FIND_TRIES + 3


def _hidden_pair(seed, gap=0.07, excited=0.05, noise=0.01, apart=None):
    """Five modes, the third with a second one `gap` of a half-power bandwidth above it that
    moves the drive points `excited` as much as the others do: the FRFs and the true shapes.
    With `apart` it moves them as the third does, but for a random part of this size."""
    rng = np.random.default_rng(seed)
    frequencies = np.array([90.0, 160.0, 245.0, 245.0 + gap * 4.9, 330.0, 420.0])
    values = rng.standard_normal((6, len(RESPONSES)))
    values[3, -len(DRIVES):] *= excited
    if apart is not None:
        driven = values[2, -len(DRIVES):]
        values[3, -len(DRIVES):] = driven + (apart * np.sqrt(np.mean(driven ** 2))
                                             * rng.standard_normal(len(DRIVES)))
    truth = ShapeSet(frequencies, np.full(6, 0.01), RESPONSES, values)
    rows = [dof for dof in RESPONSES for _ in DRIVES]
    columns = [dof for _ in RESPONSES for dof in DRIVES]
    h = truth.synthesize_frf(LINES, rows, columns, power=2)
    h = h + noise * np.abs(h).mean() / np.sqrt(2.0) * (rng.standard_normal(h.shape)
                                                       + 1j * rng.standard_normal(h.shape))
    return Frf(LINES, h, response_dof=rows, reference_dof=columns,
               ordinate_dim='acceleration/force'), values


def _mac(a, b):
    return abs(np.vdot(a, b)) ** 2 / (np.vdot(a, a).real * np.vdot(b, b).real)


@pytest.mark.parametrize('seed', [1, 2, 3, 4])
def test_a_mode_hidden_under_a_fitted_one_is_offered_after_refine(seed):
    """0.07 bandwidths apart and barely excited, the second mode of the pair has no peak."""
    frf, values = _hidden_pair(seed)
    session = ModalFitSession(frf)
    assert len(_loop(session)) == 5
    for _ in range(2):
        session.refine_residues()
    offered = session.suggest(modes_only=True)
    assert offered is not None
    assert offered[0] == pytest.approx(245.34, abs=1.5)
    session.confirm()
    for _ in range(3):
        session.refine_residues()
    pair = [mode['shape'] for mode in session.modes if 240.0 < mode['frequency'] < 250.0]
    assert len(pair) == 2
    for true in values[2:4]:
        assert max(_mac(shape, true) for shape in pair) > 0.95
    assert session.suggest(modes_only=True) is None


def test_a_hidden_mode_is_not_looked_for_before_refine(monkeypatch):
    """What an unrefined fit leaves can have a shape of its own, and passed for a mode."""
    frf, _values = _hidden_pair(1)
    session = ModalFitSession(frf)
    _loop(session)
    tried = []
    needed = ModalFitSession._needed
    monkeypatch.setattr(ModalFitSession, '_needed',
                        lambda self, *a: tried.append(a) or needed(self, *a))
    assert session.suggest(modes_only=True) is None
    assert not tried
    session.refine_residues()
    assert session.suggest(modes_only=True) is not None
    assert tried


@pytest.mark.parametrize('seed', [1, 2, 3])
def test_a_hidden_mode_is_offered_in_noise(seed):
    """At 10 % noise the second mode takes out a small part of what is left there, and nearly all
    of what is left above the noise."""
    frf, _values = _hidden_pair(seed, gap=0.1, excited=0.15, noise=0.1)
    session = ModalFitSession(frf)
    _loop(session)
    for _ in range(6):
        session.refine_residues()
        if session.suggest(modes_only=True) is None:
            break
        session.confirm()
    pair = [mode['shape'] for mode in session.modes if 240.0 < mode['frequency'] < 250.0]
    assert len(session.modes) == 6
    assert len(pair) == 2


@pytest.mark.parametrize('seed', [1, 2, 3, 4, 5, 6])
@pytest.mark.parametrize('noise', [0.01, 0.2])
def test_with_no_close_pair_nothing_changes(seed, noise, monkeypatch):
    """Where every mode stands alone the search under them offers nothing, and the fit is the
    one made without it, to the last digit."""
    def fitted():
        session = ModalFitSession(_frf(APART, seed, noise))
        _loop(session)
        for _ in range(3):
            session.refine_residues()
            while session.suggest(modes_only=True) is not None:
                session.confirm()
        return [(mode['frequency'], mode['damping']) for mode in session.modes]

    new = fitted()
    monkeypatch.setattr(ModalFitSession, '_second_mode', lambda self, low, high: None)
    assert new == fitted()
    assert len(new) == 5


def test_where_nothing_is_hidden_no_fit_is_made_for_it(monkeypatch):
    """A press looks under every fitted mode. Fitting the group again under each, or searching a
    pole there, would make it slow, so only a place where more than noise is left is fitted."""
    session = ModalFitSession(_frf(APART, 1, 0.1))
    _loop(session)
    session.refine_residues()
    tried = []
    tails = ModalFitSession._beside_tails

    def beside(self, index, half=None, least=0.0):
        answer = tails(self, index, half, least)
        if least > 0.0:
            tried.append(answer[0])
        return answer

    monkeypatch.setattr(ModalFitSession, '_beside_tails', beside)
    monkeypatch.setattr(ModalFitSession, '_needed',
                        lambda self, *a: pytest.fail('the group was fitted again'))
    assert session.suggest(modes_only=True) is None
    assert len(tried) == 2 * len(session.modes)
    assert not any(tried)


def test_a_hidden_mode_is_judged_by_its_participation_once_the_poles_are_free():
    """The references excite the two modes of this pair in ratios with a MAC of 0.94. While the
    poles are held where the first mode was fitted alone it reads 0.97, which is over the limit."""
    frf, values = _hidden_pair(17, gap=0.3, apart=0.3)
    driven = values[2:4, -len(DRIVES):]
    assert _mac(*driven) < ModalFitSession.SECOND_OWN
    session = ModalFitSession(frf)
    _loop(session)
    for _ in range(3):
        session.refine_residues()
    assert len(session.modes) == 5
    assert session.suggest_hidden() is not None
    session.confirm()
    session.refine_residues()
    pair = [mode['shape'][:len(RESPONSES)] for mode in session.modes[2:4]]
    assert min(_mac(shape, true) for shape, true in zip(pair, values[2:4])) > 0.95


def _moving(seed, by_response, by_reference):
    """The FRFs of `APART` with 1 % noise, every response, and every reference, measured with
    all the frequencies moved by a random part of themselves of this size."""
    rng = np.random.default_rng(seed)
    values = rng.standard_normal((len(APART), len(RESPONSES)))
    rows = [dof for dof in RESPONSES for _ in DRIVES]
    columns = [dof for _ in RESPONSES for dof in DRIVES]
    moved = {dof: size for dof, size in zip(RESPONSES, rng.standard_normal(len(RESPONSES)))}
    turned = {dof: size for dof, size in zip(DRIVES, rng.standard_normal(len(DRIVES)))}
    h = np.array([
        ShapeSet(np.array(APART) * (1.0 + by_response * moved[row] + by_reference * turned[column]),
                 np.full(len(APART), 0.01), RESPONSES, values
                 ).synthesize_frf(LINES, [row], [column], power=2)[0]
        for row, column in zip(rows, columns)])
    h = h + 0.01 * np.abs(h).mean() / np.sqrt(2.0) * (rng.standard_normal(h.shape)
                                                      + 1j * rng.standard_normal(h.shape))
    return Frf(LINES, h, response_dof=rows, reference_dof=columns,
               ordinate_dim='acceleration/force')


@pytest.mark.parametrize('moved, limit', [
    ((0.001, 0.0), 'SECOND_OWN'), ((0.0, 0.001), 'FITTED_SPAN'), ((0.001, 0.001), 'SECOND_OWN')])
def test_a_mode_that_moves_during_the_test_is_not_split_in_two(moved, limit, monkeypatch):
    """A mode at slightly different frequencies in different records leaves something under it
    that would be offered as a second mode. The limit on the likeness of the participation refuses
    it where the frequency moves from response to response, or both ways at once, and the limit on
    the likeness of the shape where it moves from reference to reference."""
    session = ModalFitSession(_moving(1, *moved))
    _loop(session)
    for _ in range(3):
        session.refine_residues()
    count = len(session.modes)
    assert session.suggest_hidden() is None
    assert count == len([f for f in APART if LINES[0] < f < LINES[-1]])
    monkeypatch.setattr(ModalFitSession, limit, 2.0)
    assert session.suggest_hidden() is not None


@pytest.mark.parametrize('seed', [1, 2, 3])
def test_what_noise_gives_a_second_mode_is_not_enough(seed, monkeypatch):
    """A mode can take out all that is left above the noise when that is next to nothing. What
    it takes out must also be more than one mode takes out of noise by chance."""
    session = ModalFitSession(_frf(APART, seed, 0.2))
    _loop(session)
    for _ in range(3):
        session.refine_residues()
    for limit in ('SECOND_TRIED', 'SECOND_NEED', 'SECOND_HELD'):
        monkeypatch.setattr(ModalFitSession, limit, 0.0)
    assert session.suggest_hidden() is None
    monkeypatch.setattr(ModalFitSession, 'SECOND_SIZE', 0.0)
    assert session.suggest_hidden() is not None


def test_a_mode_tried_under_another_is_fitted_only_where_it_may_be_one(monkeypatch):
    """A search of the poles takes most of a press. One is made for the modes at a peak, once
    for all tried there, and one for each tried mode that takes something out with its pole held."""
    session = ModalFitSession(_with_a_weak_mode(1, 0.5, outside=0.5, reach=1.0))
    _loop(session)
    for _ in range(3):
        session.refine_residues()
    counts = {'_needed': 0, '_joint_poles': 0}

    def counted(name, made):
        def call(self, *a):
            counts[name] += 1
            return made(self, *a)
        return call

    for name in counts:
        monkeypatch.setattr(ModalFitSession, name, counted(name, getattr(ModalFitSession, name)))
    assert session.suggest_hidden() is None
    assert counts['_needed'] >= 5
    free = counts['_joint_poles']
    assert free < 2 * counts['_needed']
    counts.update(_needed=0, _joint_poles=0)
    monkeypatch.setattr(ModalFitSession, 'SECOND_HELD', 2.0)
    assert session.suggest_hidden() is None
    assert counts['_joint_poles'] < free
    # only the fits without the tried mode are left, one for all tried beside the same modes
    assert counts['_joint_poles'] < counts['_needed']


@pytest.mark.parametrize('seed', [1, 7, 8])
def test_what_complex_tails_leave_is_not_a_hidden_mode(seed, monkeypatch):
    """The tails of complex modes outside the band bend the fitted shapes. What that leaves under
    a mode has a shape of its own, and only the best fit of the group says it is no mode."""
    session = ModalFitSession(_with_a_weak_mode(seed, 0.5, outside=0.5, reach=1.0))
    assert len(_loop(session)) == 4
    for _ in range(3):
        session.refine_residues()
    assert session.suggest(modes_only=True) is None
    monkeypatch.setattr(ModalFitSession, 'SECOND_NEED', 0.0)
    assert session.suggest(modes_only=True) is not None


def test_fit_modes_looks_again_after_refine():
    frf, _values = _hidden_pair(2)
    project = hertzforge.Project('hidden')
    project.add('FRF', frf)
    assert len(project[project.fit_modes('FRF')].frequency) == 5
    assert len(project[project.fit_modes('FRF', refine=2)].frequency) == 6
    assert len(project[project.fit_modes('FRF', refine=2, limit=5)].frequency) == 5


@pytest.mark.parametrize('seed', [2, 9])
def test_fit_modes_takes_no_tail_for_a_mode_after_refine(seed):
    """Modes outside the band leave tails, and the peaks of a refined fit are mostly those. The
    second look is under the fitted modes alone, so none of them is confirmed."""
    frf = _with_a_weak_mode(seed, 0.5, outside=0.5, reach=1.0)
    session = ModalFitSession(frf)
    _loop(session)
    for _ in range(3):
        session.refine_residues()
    assert session.suggest(modes_only=True) is not None
    assert session.suggest_hidden() is None
    project = hertzforge.Project('tails')
    project.add('FRF', frf)
    assert len(project[project.fit_modes('FRF', refine=3)].frequency) == 4
