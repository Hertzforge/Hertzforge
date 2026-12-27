"""The control set, the limit channels, the cross terms and the levels a tailoring works out."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import article_model as am
from hertzforge.core import tailoring as tl
from hertzforge.core import tailoring_classes as tc
from hertzforge.core.compliance import record_on_lines
from hertzforge.core.data import Psd, Specification
from hertzforge.core.matrix_checks import matrix_entries

G2 = 9.80665 ** 2
F = np.arange(10.0, 501.0, 2.0)
NAMES = ('101Z+', '111Z+', '121Z+')


def coupled(n=3, valid=None, seed=3):
    """Controls each drive moves, by different amounts and phases, and a watched gauge."""
    rng = np.random.default_rng(seed)
    base = rng.normal(size=(n + 1, n)) + 1j * rng.normal(size=(n + 1, n)) + 2 * np.eye(n + 1, n)
    response = base[None] * (1 + F[:, None, None] / 900.0 * np.exp(1j * F[:, None, None] / 300.0))
    gauges = [{'node': str(101 + 10 * k), 'direction': 'Z+', 'role': 'control'} for k in range(n)]
    return am.simulated(F, response, [*gauges, {'node': '102', 'direction': 'Z+', 'role': 'limit'}],
                        [{'node': str(k + 1), 'direction': 'Z+'} for k in range(n)], valid=valid)


def levels_only(n=3, last=450.0):
    f = np.array([20.0, 100.0, last])
    rows = [G2 * np.array([0.01, 0.04, 0.02]) * (k + 1) for k in range(n)]
    return Specification(f, rows, response_dof=list(NAMES[:n]),
                         ordinate_dim='acceleration**2/frequency')


def matrix_of(spec, n=3):
    out = np.zeros((spec.ordinate.shape[1], n, n), dtype=complex)
    for k, (row, _q), (column, _r) in matrix_entries(spec):
        out[:, NAMES.index(row), NAMES.index(column)] = spec.ordinate[k]
    return out


@pytest.mark.parametrize('cross', tc.CROSS)
def test_filling_the_cross_terms_changes_no_level_and_can_be_driven(cross):
    model, spec = coupled(), levels_only()
    out, lines, coherence, phase, _notes = tc.fill_cross_terms(model, spec, cross)
    s = matrix_of(out)
    for k in range(3):
        np.testing.assert_array_equal(s[:, k, k], np.real(record_on_lines(spec, k, out.abscissa)))
    assert np.linalg.eigvalsh(s).min() > -1e-9 * np.abs(s).max(), 'some drives give it'
    assert coherence.shape == phase.shape == (len(lines), 3)
    assert (coherence == 0).all() == (cross == 'none')
    after = tl.predict(model, out)
    np.testing.assert_allclose(np.einsum('lii->li', after.control[after.judged]).real,
                               np.einsum('lii->li', s).real, rtol=1e-9)


def test_measured_cross_terms_are_the_article_s_own_in_the_specification_s_convention():
    """The coherency of H H^H, the drives independent, is of X_a conj(X_b); a specification
    writes conj(X_a) X_b."""
    model = coupled()
    out, lines, _c, _p, _n = tc.fill_cross_terms(model, levels_only(), 'measured')
    at = np.searchsorted(model.frequency, lines)
    h = model.response()[at][:, :3]
    g = h @ h.conj().transpose(0, 2, 1)
    root = np.sqrt(np.einsum('lii->li', g).real)
    s = matrix_of(out)
    size = np.sqrt(np.einsum('lii->li', s).real)
    np.testing.assert_allclose(s / size[:, :, None] / size[:, None, :],
                               np.conj(g) / root[:, :, None] / root[:, None, :], atol=1e-6)


def test_the_buzz_test_takes_the_article_s_response_to_uncorrelated_equal_drives():
    """As `reference_matrix.from_levels` gives it, of the frequency responses, at every line."""
    from hertzforge.core import reference_matrix as rm

    model, spec = coupled(), levels_only()
    out, lines, _c, _p, notes = tc.fill_cross_terms(model, spec, 'buzz_test')
    h = model.response()[np.searchsorted(model.frequency, lines)][:, :3]
    levels = np.array([record_on_lines(spec, k, lines) for k in range(3)]).real.T
    want = rm.from_levels(lines, levels, NAMES, cross='buzz_test', frf=h).matrix
    s = matrix_of(out)[np.searchsorted(out.abscissa, lines)]
    np.testing.assert_allclose(s, want, rtol=1e-6)
    # conj(X_a) X_b, so channel b's lead is the phase of [a, b]
    run_of = np.einsum('ld,ld->l', h[:, 0].conj(), h[:, 1])
    np.testing.assert_allclose(np.angle(s[:, 0, 1] / run_of), 0.0, atol=1e-6)
    assert any('identification at level 0' in note for note in notes), 'the lowest, unasked'
    high = tc.fill_cross_terms(model, spec, 'buzz_test', level=1)[-1]
    assert any('identification at level 1' in note for note in high), 'the level asked for'
    assert any('all equal, which is assumed' in note for note in notes)


def test_a_blank_level_is_the_lowest_for_the_buzz_test_and_the_highest_for_the_others():
    """Whatever order the model holds them in: the low-level run is a low level."""
    levels = am.simulated(F, coupled().response(), coupled().gauges, coupled().drives,
                          levels=(1.0, 0.01, 0.1))
    assert (levels.lowest_level, levels.highest_level) == (1, 0)
    read = {cross: tc.level_read(levels, cross) for cross in tc.CROSS}
    assert read == {'measured': 0, 'buzz_test': 1, 'minimum_drive': 0, 'none': 0}
    assert {tc.level_read(levels, cross, 2) for cross in tc.CROSS} == {2}


def test_a_buzz_test_at_lines_a_control_is_still_at_has_no_cross_terms_there_and_is_found():
    held = coupled()
    response = held.response().copy()
    dead = (held.frequency > 100.0) & (held.frequency < 200.0)
    response[dead, 0] = 0.0
    model = am.simulated(F, response, [*[{'node': name[:3], 'direction': 'Z+', 'role': 'control'}
                                         for name in NAMES],
                                       {'node': '102', 'direction': 'Z+', 'role': 'limit'}],
                         [{'node': str(k + 1), 'direction': 'Z+'} for k in range(3)])
    found = []
    out, *_rest, notes = tc.fill_cross_terms(model, levels_only(), 'buzz_test', found=found)
    s = matrix_of(out)
    still = (out.abscissa > 101.0) & (out.abscissa < 199.0)
    assert (s[still][:, 0, 1:] == 0).all() and (s[still][:, 1, 2] != 0).all()
    assert [each['kind'] for each in found] == ['low_level_unusable']
    assert any(f'{NAMES[0]} does not respond' in note for note in notes)


#: how far over the least drive an answer may be, as a share
GAP = 1e-3


def test_minimum_drive_takes_no_more_than_any_other_cross_terms():
    from scipy.optimize import minimize

    model, spec = coupled(), levels_only()
    drive = {}
    for cross in tc.CROSS:
        after = tl.predict(model, tc.fill_cross_terms(model, spec, cross)[0])
        drive[cross] = np.einsum('lii->l', after.drive_csd[after.judged]).real
    assert (drive['minimum_drive'] <= drive['none'] * (1 + GAP)).all()
    assert (drive['minimum_drive'] <= drive['measured'] * (1 + GAP)).all()
    assert drive['minimum_drive'].sum() < 0.9 * drive['none'].sum(), 'and here much less'
    # another solver, over unit rows, finds none lower
    out, lines, *_ = tc.fill_cross_terms(model, spec, 'minimum_drive')
    h = model.response()[np.searchsorted(model.frequency, lines)][0, :3] * 9.80665
    z, root = np.linalg.inv(h), np.sqrt(np.einsum('lii->li', matrix_of(out)).real[0])

    def total(x):
        v = x[:9].reshape(3, 3) + 1j * x[9:].reshape(3, 3)
        v = v / np.linalg.norm(v, axis=1)[:, None]
        s = (v.conj() @ v.T) * root[:, None] * root[None]
        return np.trace(z.conj() @ s @ z.T).real

    rng = np.random.default_rng(1)
    found = min(minimize(total, rng.normal(size=18)).fun for _ in range(5))
    assert drive['minimum_drive'][0] == pytest.approx(found, rel=2 * GAP)


def nearly_alike(share):
    """`coupled` with its third control moving as its second but for this share of what sets
    them apart."""
    held = coupled()
    response = held.response().copy()
    response[:, 2] = response[:, 1] + share * (response[:, 2] - response[:, 1])
    return am.simulated(F, response, [*[{'node': name[:3], 'direction': 'Z+', 'role': 'control'}
                                        for name in NAMES],
                                      {'node': '102', 'direction': 'Z+', 'role': 'limit'}],
                        [{'node': str(k + 1), 'direction': 'Z+'} for k in range(3)])


def test_the_least_drive_is_the_least_where_two_controls_move_almost_alike():
    """The response's least singular value is under a hundredth of its largest here: the part
    an inverse that drops small ones leaves out is the part that sets the drive."""
    model = nearly_alike(5e-3)
    drive = {}
    for cross in ('none', 'minimum_drive'):
        out, lines, *_rest, notes = tc.fill_cross_terms(model, levels_only(), cross)
        h = model.response()[np.searchsorted(model.frequency, lines)][:, :3]
        s = matrix_of(out)[np.searchsorted(out.abscissa, lines)]
        z = np.linalg.inv(h)
        drive[cross] = np.einsum('ldi,lij,ldj->l', z.conj(), s, z).real
        assert not notes
    assert (drive['minimum_drive'] < 0.6 * drive['none']).all()


def test_levels_no_drives_give_have_no_cross_terms_and_say_so():
    """Two controls that move as one, asked for levels 1.8 dB apart."""
    out, lines, coherence, _p, notes = tc.fill_cross_terms(nearly_alike(0.0), levels_only(),
                                                           'minimum_drive')
    assert (coherence == 0).all() and len(notes) == 1
    assert f'at {len(lines)} of {len(lines)} lines no drives of the article give the levels' \
        in notes[0]
    s = matrix_of(out)
    np.testing.assert_array_equal(s[:, 0, 0],
                                  np.real(record_on_lines(levels_only(), 0, out.abscissa)))


def test_where_the_model_holds_nothing_the_levels_stay_and_the_cross_terms_are_zero():
    out, lines, _c, _p, notes = tc.fill_cross_terms(coupled(valid=(100.0, 300.0)), levels_only(),
                                                    'measured')
    s, f = matrix_of(out), out.abscissa
    assert (f[0], f[-1], lines[0], lines[-1]) == (20.0, 450.0, 100.0, 300.0)
    away = (f < 100.0) | (f > 300.0)
    assert (s[away][:, 0, 1] == 0).all() and (s[~away][:, 0, 1] != 0).all()
    assert (np.einsum('lii->li', s).real > 0).all() and 'does not hold' in notes[0]


def test_only_what_was_left_open_is_filled():
    model, spec = coupled(), levels_only()
    filled = tc.fill_cross_terms(model, spec, 'none')[0]
    # it has cross terms, and which one is filled
    for given, why in ((filled, r'specification\b.*\bcross terms\b.*\bopen\b.*\bfilled'),
                       (levels_only(1), 'one control')):
        with pytest.raises(ValueError, match=why):
            tc.fill_cross_terms(model, given, 'measured')
    with pytest.raises(ValueError, match='cross terms are'):
        tc.fill_cross_terms(model, spec, 'envelope')


def test_a_control_set_keeps_its_levels_and_the_cross_terms_between_them():
    model = coupled()
    whole = tc.fill_cross_terms(model, levels_only(), 'measured')[0]
    part = tc.controlled(whole, NAMES[:2])
    assert tc.controls_of(part) == list(NAMES[:2]) and part.num_records == 4
    assert tc.controlled(whole, ()) is whole
    with pytest.raises(ValueError, match='no level at 9Z'):
        tc.controlled(whole, ['9Z+'])
    assert 1.0 <= tc.condition_of(model, NAMES[:2], (20.0, 400.0)) < 1e6


def single(f0=300.0, gain=20.0):
    f = np.arange(10.0, 1001.0, 2.0)
    peak = gain * 0.04 / (1 - (f / f0) ** 2 + 0.04j * f / f0)
    return am.simulated(f, np.stack([np.ones(f.size) + 0j, peak], axis=1)[:, :, None],
                        [{'node': '101', 'direction': 'Z+', 'role': 'control'},
                         {'node': '102', 'direction': 'Z+', 'role': 'limit'}],
                        [{'node': '1', 'direction': 'Z+'}])


def test_the_control_level_that_matches_a_gauge_gives_the_gauge_its_field_response():
    model = single()
    f = np.arange(20.0, 901.0, 2.0)
    want = G2 * 0.01 * (1 + f / 300.0)
    field = Psd(f, [want, 2 * want], response_dof=['102Z+', '102Z+'],
                ordinate_dim='acceleration**2/frequency')
    out = tc.matched(model, field, ['102Z+'], '101Z+', 'acceleration**2/frequency')
    assert [str(d) for d in out.response_dof] == ['101Z+', '101Z+']
    h = model.response()[np.searchsorted(model.frequency, f), 1, 0]
    np.testing.assert_allclose(np.real(out.ordinate[1]) * np.abs(h) ** 2, 2 * want, rtol=1e-6)
    assert tc.matched(model, Psd(f, [want], response_dof=['9Z+'],
                                 ordinate_dim='acceleration**2/frequency'),
                      ['102Z+'], '101Z+', 'acceleration**2/frequency') is None
    with pytest.raises(ValueError, match='only for one'):
        tc.matched(coupled(), field, ['102Z+'], '101Z+', 'acceleration**2/frequency')


def test_the_levels_change_only_inside_the_band():
    f = np.array([20.0, 100.0, 900.0])
    base = Specification(f, [np.full(3, 0.01 * G2)], response_dof=['101Z+'],
                         ordinate_dim='acceleration**2/frequency')
    again = Specification(f, [np.full(3, 0.02 * G2)], response_dof=['101Z+'],
                          ordinate_dim='acceleration**2/frequency')
    out = tc.reshaped(base, again, (50.0, 500.0))
    lines, moved = tc.change_db(base, out)
    inside = (lines >= 50.0) & (lines <= 500.0)
    np.testing.assert_allclose(moved[inside], 10 * np.log10(2))
    np.testing.assert_allclose(moved[~inside], 0.0, atol=1e-9)


def test_a_limit_channel_carries_its_limit_in_the_gauge_s_unit():
    model = single()
    f = model.frequency
    notch = tl.Notch(280.0, 280.0, 320.0, 320.0, 6.0, (1,), (300.0,), '102Z+')
    other = tl.Notch(700.0, 700.0, 720.0, 720.0, 3.0, (2,), (710.0,), '102Z+')
    band = {'low': 250.0, 'high': 400.0, 'owner': 'B', 'limit_channel': '102Z+', 'basis': 'Joint'}
    limits = {'102Z+': (np.full(f.size, 0.5 * G2), 'stated')}
    (held,), said = tc.limit_channels([band], model, f, limits, [notch, other])
    assert held['limit'] == [[250.0, pytest.approx(0.5)], [400.0, pytest.approx(0.5)]]
    assert held['predicted'] == [{'low': 280.0, 'high': 320.0, 'depth_db': 6.0}]
    assert 'prediction of what the limit channel 102Z+' in said[0] and 'all there is' in said[1]
    (held,), said = tc.limit_channels([band], model, f, {}, [notch])
    assert held['limit'] is None and 'enforces nothing' in said[0] and 'all there is' in said[1]
    with pytest.raises(ValueError, match='not a gauge'):
        tc.limit_channels([{**band, 'limit_channel': '9Z+'}], model, f, {}, [])
