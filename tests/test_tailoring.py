"""What tailoring works out: the notch, that nothing is raised, the policy and the station."""

from __future__ import annotations

import copy

import numpy as np
import pytest

from hertzforge.core import article_model as am
from hertzforge.core import tailoring as tl
from hertzforge.core.data import Psd, Specification
from hertzforge.core.specify_findings import KINDS, SpecifyFinding
from hertzforge.core.tailoring import Notch, TailoringPolicy

G2 = 9.80665 ** 2
F = np.arange(10.0, 1001.0)


def bracket(modes=((300.0, 0.02),), gain=20.0, stray=None, **more):
    response = np.ones((F.size, 2, 1), dtype=complex)
    response[:, 1, 0] = sum(gain * 2 * z / (1 - (F / f) ** 2 + 2j * z * F / f) for f, z in modes)
    if stray is not None:
        response[(F > stray[0]) & (F < stray[1]), 1, 0] = 10.0
    return am.simulated(F, response, [{'node': '101', 'direction': 'Z+', 'role': 'control'},
                                      {'node': '102', 'direction': 'Z+', 'role': 'limit'}],
                        [{'node': '1', 'direction': 'Z+'}], resonances=modes, **more)


def flat(**more):
    return Specification([20.0, 1000.0], [[0.01 * G2] * 2], ['101Z+'],
                         ordinate_dim='acceleration**2/frequency', **more)


def notches_of(model, spec, limit=1.0):
    predicted = tl.predict(model, spec)
    limits = tl.response_limits(model, predicted, {'102Z+': limit})
    return predicted, limits, *tl.propose(predicted, limits, model.resonances(), spec)


def test_the_notch_is_as_deep_as_the_worst_line_is_over():
    model, spec = bracket(), flat()
    _p, limits, (notch,), elsewhere = notches_of(model, spec)
    # at the resonance the gauge has 20 times the drive: 0.01 * 400 = 4 g^2/Hz against 1
    assert notch.depth_db == pytest.approx(10 * np.log10(4.0), abs=0.01)
    assert notch.modes == (1,) and notch.low < 300.0 < notch.high and elsewhere == []
    out = tl.notched(spec, [notch])
    after = tl.predict(model, out)
    ratio = after.asd[:, 1] / limits[1][0]
    assert np.nanmax(ratio) == pytest.approx(1.0, abs=1e-6)
    tl.check_not_raised(spec, out)
    outside = (F > 20) & (F < 1000) & ((F < notch.start) | (F > notch.stop))
    np.testing.assert_allclose(after.target[outside], 0.01 * G2, rtol=1e-9)


def test_two_that_meet_are_one_and_two_apart_are_two():
    _p, _l, apart, _e = notches_of(bracket(((200.0, 0.02), (600.0, 0.02))), flat())
    assert [n.modes for n in apart] == [(1,), (2,)]
    one = Notch(90.0, 91.0, 100.0, 101.0, 3.0, (1,), (95.0,), 'a')
    two = Notch(100.5, 101.5, 110.0, 111.0, 6.0, (2,), (105.0,), 'b')
    (both,) = tl._apart([one, two])
    assert (both.start, both.stop, both.depth_db, both.modes, both.gauge) == (
        90.0, 111.0, 6.0, (1, 2), 'b')


def test_what_is_over_away_from_a_resonance_is_said_and_not_notched():
    model = bracket(stray=(700, 720))
    _p, _l, notches, (stray,) = notches_of(model, flat(), limit=0.5)
    assert [n.modes for n in notches] == [(1,)]
    assert stray.low == 701.0 and stray.over_db == pytest.approx(10 * np.log10(2.0))
    (finding,) = tl.elsewhere_findings([stray], 'Bracket')
    assert finding.kind == 'over_response'
    # a gauge over its limit in several bands is one finding, by the most it is over
    more = [stray, tl.Excess(800.0, 810.0, 5.0, stray.gauge), tl.Excess(1.0, 2.0, 1.0, 'Other')]
    one, other = tl.elsewhere_findings(more, 'Bracket')
    assert (one.measured, one.bands) == (5.0, ((stray.low, stray.high), (800.0, 810.0)))
    assert (other.channel_name, other.measured) == ('Other', 1.0)


def test_a_written_on_lines_specification_keeps_its_lines_and_its_cross_terms():
    f = np.arange(20.0, 1000.0, 2.0)
    auto, cross = np.full(f.size, 0.01 * G2), np.full(f.size, (0.002 + 0.003j) * G2)
    spec = Psd(f, [auto, cross, cross.conj(), auto], ['1X+', '1X+', '2X+', '2X+'],
               ['1X+', '2X+', '1X+', '2X+'], ordinate_dim='acceleration**2/frequency')
    notch = tl._on_bins(Notch(289.0, 290.0, 310.0, 311.0, 6.0, (1,), (300.0,), 'a'), spec)
    out = tl.notched(spec, [notch])
    np.testing.assert_array_equal(out.abscissa, f)
    ratio = np.asarray(out.ordinate) / np.asarray(spec.ordinate)
    down = 10 ** -0.6
    np.testing.assert_allclose(ratio, np.broadcast_to(
        np.where((f > notch.low) & (f < notch.high), down, 1.0), ratio.shape))
    assert (ratio.real < 0.99).any()


def test_the_tolerance_curves_go_down_with_the_level():
    spec = flat()
    spec.limits['abort_upper'] = np.asarray(spec.ordinate) * 4.0
    notch = Notch(289.0, 290.0, 310.0, 311.0, 6.0, (1,), (300.0,), 'a')
    out = tl.notched(spec, [notch])
    np.testing.assert_allclose(out.limits['abort_upper'] / np.asarray(out.ordinate), 4.0)


@pytest.mark.parametrize('change', ['up', 'limit', 'wider', 'records'])
def test_anything_raised_is_refused(change):
    spec = flat()
    spec.limits['abort_upper'] = np.asarray(spec.ordinate) * 4.0
    out = copy.deepcopy(spec)
    if change == 'up':
        out.ordinate = np.asarray(out.ordinate) * [1.0, 1.001]
    elif change == 'limit':
        out.limits['abort_upper'] = out.limits['abort_upper'] * 1.001
    elif change == 'wider':
        out.abscissa = np.array([10.0, 1000.0])
    else:
        out = Specification([20.0, 1000.0], [[0.01 * G2] * 2], ['103Z+'],
                            ordinate_dim='acceleration**2/frequency')
    with pytest.raises(ValueError, match='may not raise|does not change'):
        tl.check_not_raised(spec, out)


def test_the_lower_of_two_limits_holds_and_a_stated_one_names_a_gauge():
    model = bracket(limits=[{'channel': 2, 'statistic': 'psd', 'value': 0.5},
                            {'channel': 2, 'statistic': 'peak', 'value': 1.0}])
    predicted = tl.predict(model, flat())
    values, whose = tl.response_limits(model, predicted, {'102Z+': 1.0})[1]
    np.testing.assert_allclose(values, 0.5 * G2)
    assert 'in force' in whose and 'stated' in whose
    for limits, why in (({'9Z+': 1.0}, 'not a gauge'), ({'102Z+': 0.0}, 'above zero')):
        with pytest.raises(ValueError, match=why):
            tl.response_limits(model, predicted, limits)


def test_a_policy_says_what_is_outside_it():
    policy = TailoringPolicy(' A. Person ', 6.0, 0.1, 1, [(500, 600), (20, 50)], 'Judgment')
    assert policy.by == 'A. Person' and policy.never[0] == (20.0, 50.0)
    inside = Notch(299.0, 299.5, 300.5, 301.0, 6.0, (1,), (300.0,), 'a')
    assert policy.refuses([inside]) == []
    deep = Notch(499.0, 499.5, 560.0, 600.0, 7.0, (1,), (510.0,), 'a')
    assert len(policy.refuses([inside, deep])) == 4
    assert TailoringPolicy.from_dict(policy.as_dict()) == policy
    assert TailoringPolicy.from_dict(policy.as_dict()).sha256 == policy.sha256
    for given, why in ((('', 1, 1, 1), 'names the person'), (('A', -1, 1, 1), 'deepest'),
                       (('A', 1, float('nan'), 1), 'widest'), (('A', 1, 1, 1.5), 'whole number'),
                       (('A', 1, 1, 1, [(5, 5)]), 'not a band')):
        with pytest.raises(ValueError, match=why):
            TailoringPolicy(*given)


def test_the_station_is_held_to_its_random_figures():
    model = bracket(station={'voltage_peak_v': 1.0, 'voltage_rms_v': 0.1,
                             'force_random_rms_n': 5.0, 'moving_mass_kg': 0.5,
                             'velocity_peak_m_per_s': 1.0, 'stroke_peak_to_peak_m': 0.01})
    asked, notes, rated = tl.station_asks(model, tl.predict(model, flat()))
    held = {each.what: each for each in asked}
    # flat 0.01 g^2/Hz over 980 Hz through a response of 1 g per volt
    rms = np.sqrt(0.01 * 980)
    assert held['Drive, rms'].asked == pytest.approx(rms, rel=0.01)
    assert held['Force, rms'].asked == pytest.approx(rms * 9.80665 * 0.5, rel=0.01)
    assert held['Force, rms'].share > 1 and {'Velocity, peak', 'Travel each way'} <= set(held)
    assert notes == [] and {f.kind for f in tl.over_findings(asked, 'Bracket')} == {'over_station'}
    assert next(d for d in rated.demands if d.kind == 'drive').rating == 1.0
    asked, notes, _rated = tl.station_asks(bracket(), tl.predict(bracket(), flat()))
    assert all(each.limit is None for each in asked) and 'No station limit' in notes[0]


def test_lines_the_model_does_not_hold_are_named():
    model = bracket(valid=(50.0, 900.0))
    (finding,) = tl.model_findings(model, 'Bracket', flat())
    assert finding.kind == 'model_band' and len(finding.bands) == 2
    assert finding.bands[0][0] == 20.0 and finding.bands[1][1] == 1000.0
    assert tl.model_findings(bracket(), 'Bracket', flat()) == []
    assert 'under 0.9' in tl.low_coherence(bracket(noise=1.0), 1, flat())
    assert tl.low_coherence(bracket(), 1, flat()) == ''


def test_what_cannot_be_tailored_is_refused():
    spec = flat()
    spec.narrowbands = (object(),)
    with pytest.raises(ValueError, match='narrowbands'):
        tl.predict(bracket(), spec)
    with pytest.raises(ValueError, match='as a spectral density'):
        tl.predict(bracket(), bracket().frf())


def test_a_finding_is_kept_as_plain_data_and_named_on_one_line():
    finding = tl.policy_finding(['the notch is deep'], 'Policy')
    (entry,) = tl.as_quality('Policy', [finding], ['a note'])
    assert SpecifyFinding.from_dict(entry['findings'][0]) == finding
    assert entry['notes'] == ['a note'] and tl.as_quality('Policy', []) == []
    assert '\n' not in finding.name and not finding.name.endswith('.')
    assert {'model_not_current', 'model_band', 'outside_policy', 'over_station',
            'over_response'} <= set(KINDS)
