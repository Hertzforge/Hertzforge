"""A shock specification derived from measured shocks, checked on pulses
whose answers are worked by hand.

The two pulses are a half-sine, whose velocity change, spectrum and
durations are closed forms, and a decaying sinusoid whose velocity comes
back to zero. Each fault is put into a sound pulse, so a check is seen to
stay quiet on the sound one and to speak on the other.
"""

from __future__ import annotations

import json

import numpy as np
import pytest

from hertzforge.core import shock_environment as se
from hertzforge.core.data import HARDWARE, SIM, ShockSpecification, Srs, TimeHistory
from hertzforge.core.field_limit import field_limit, gather
from hertzforge.core.mission import Acceptance, Margin
from hertzforge.core.shocks import Shock
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.units import from_si, to_si

G = 9.80665
RATE = 20480.0
#: the pulse starts here, a quarter second into the record
AT = 0.25
WINDOW = Shock(AT, 0.25)


def _time(duration=0.75):
    return np.arange(round(duration * RATE)) / RATE


def _ring(peak=100 * G, f=200.0, zeta=0.05, noise=0.0, seed=0, at=AT):
    """A decaying sinusoid with no net velocity change: the velocity
    (1 - exp(-w t)) exp(-z w t) sin(wd t), which rises as t² so that the
    acceleration starts from zero, differentiated and scaled to `peak`."""
    t = _time() - at
    w = 2 * np.pi * f
    wd = w * np.sqrt(1 - zeta ** 2)
    on = np.where(t >= 0, 1.0, 0.0)
    s = np.maximum(t, 0.0)
    v = on * (1 - np.exp(-w * s)) * np.exp(-zeta * w * s) * np.sin(wd * s)
    a = np.gradient(v, 1 / RATE)
    a *= peak / np.abs(a).max()
    return a + noise * np.random.default_rng(seed).standard_normal(t.size)


def _half_sine(peak=100 * G, duration=0.010, at=AT):
    t = _time() - at
    inside = (t >= 0) & (t <= duration)
    return np.where(inside, peak * np.sin(np.pi * np.clip(t, 0, duration)
                                          / duration), 0.0)


def _history(*rows, source=None, dofs=None, dim='acceleration'):
    made = TimeHistory(np.arange(rows[0].size) / RATE, np.vstack(rows),
                       response_dof=dofs or [f'{k + 1}Z+' for k in
                                             range(len(rows))],
                       ordinate_dim=[dim] * len(rows))
    made.source = source
    return made


def _reduce(*rows, **kwargs):
    kwargs.setdefault('per_octave', 12)
    kwargs.setdefault('low', 25.0)
    kwargs.setdefault('high', 2000.0)
    return se.reduce_event(_history(*rows), WINDOW, **kwargs)


def _kinds(findings):
    return {f.kind for f in findings}


# ---- validity --------------------------------------------------------------


def test_a_sound_pulse_has_no_findings_and_every_finding_says_where():
    assert _reduce(_ring(noise=0.01 * G)).findings == []
    row = _half_sine()
    found = _reduce(row, full_scale=100 * G).findings
    assert found
    for one in found:
        assert isinstance(one, SpecifyFinding)
        assert (one.channel, one.channel_name) == (0, '1Z+')
        assert one.record_name == 'shock'
        assert one.times or one.bands
        assert SpecifyFinding.from_dict(json.loads(json.dumps(
            one.as_dict(), allow_nan=False))) == one


def test_a_zero_shift_is_found_and_not_on_the_clean_pulse():
    """A step of 2 g at the peak integrates to 2 g × 0.245 s = 4.8 m/s by
    the window's end, against a pulse that swings about 0.8 m/s."""
    clean = _ring()
    step = clean + 2 * G * (_time() >= AT + 0.005)
    assert _reduce(clean).findings == []
    found = [f for f in _reduce(step).findings if f.kind == 'zero_shift']
    assert len(found) == 1
    assert found[0].measured == pytest.approx(2 * G * 0.245, rel=0.01)
    assert found[0].unit == 'm/s'
    assert found[0].default_action == 'reject_channel'
    assert found[0].actions == ()


def test_an_offset_ahead_of_the_pulse_is_the_zero_and_not_a_shift():
    assert _reduce(_ring() + 3 * G).findings == []


def test_a_mean_velocity_over_its_swing_is_a_shift_at_any_tolerance():
    """The pyroshock rule stands on its own: with the return share turned
    off, a ramp whose mean is over the swing is still found."""
    x = _ring()[round(AT * RATE):round((AT + 0.25) * RATE)]
    shifted = x + 2 * G * (np.arange(x.size) >= 100)
    assert se.find_zero_shift(x, RATE, tolerance=1e6)[0] == []
    found, check = se.find_zero_shift(shifted, RATE, tolerance=1e6)
    assert not check.flagged and not check.drifting
    assert _kinds(found) == {'zero_shift'}


def test_a_held_velocity_is_a_persons_to_settle_and_a_known_one_settles_it():
    """A half-sine's velocity change is 2AT/π = 6.243 m/s for 100 g and
    10 ms."""
    change = 2 * 100 * G * 0.010 / np.pi
    held = [f for f in _reduce(_half_sine()).findings
            if f.kind == 'net_velocity']
    assert len(held) == 1 and held[0].person_only
    assert held[0].measured == pytest.approx(change, rel=1e-4)
    settled = _reduce(_half_sine(), known_change={'1Z+': change}).findings
    assert not {'net_velocity', 'zero_shift'} & _kinds(settled)
    for known in (2.1 * change, change / 2.1, -change):
        wrong = _reduce(_half_sine(), known_change=known).findings
        assert 'zero_shift' in _kinds(wrong)


def test_a_one_sided_pulse_has_polarities_apart():
    found = [f for f in _reduce(_half_sine()).findings
             if f.kind == 'polarity']
    assert len(found) == 1 and found[0].person_only
    assert found[0].measured > 6.0
    assert found[0].default_action == 'review'
    # the threshold is the one given
    up, down, f = np.full(3, 2.0), np.ones(3), np.array([10., 20., 40.])
    assert se.find_polarity_gap(up, down, f, apart_db=6.03) == []
    assert len(se.find_polarity_gap(up, down, f, apart_db=6.01)) == 1
    assert se.find_polarity_gap(up, down, f, apart_db=6.01,
                                valid=np.zeros(3, bool)) == []


def test_a_sound_pulse_can_pass_six_db_a_decade_below_itself():
    """Why the polarity finding is for review and not a rejection."""
    found = _reduce(_ring(f=200.0), low=10.0).findings
    assert _kinds(found) == {'polarity'}
    assert found[0].bands[0][1] < 20.0
    assert found[0].default_action == 'review'


def test_clipping_against_a_range():
    row = _ring()
    top = float(np.abs(row).max())
    assert _reduce(row, full_scale=top / 0.94).findings == []
    near = _reduce(row, full_scale=top / 0.96).findings
    assert _kinds(near) == {'near_range'} and near[0].person_only
    clipped = np.clip(row, -0.7 * top, 0.7 * top)
    found = _reduce(clipped, full_scale=0.7 * top)
    assert 'clipped' in _kinds(found.findings)
    assert found.rejected == ['1Z+']


def test_a_flat_top_is_found_with_no_range_and_a_rounded_peak_is_not():
    """A converter whose step is a hundredth of the peak holds the top of
    a 10 ms half-sine level for a dozen samples, which is not clipping."""
    ring = _ring()
    top = float(np.abs(ring).max())
    assert 'flat_top' in _kinds(_reduce(np.clip(ring, -0.7 * top,
                                                0.7 * top)).findings)
    for steps in (30, 100, 1000, 30000):
        lsb = 100 * G / steps
        coarse = np.round(_half_sine() / lsb) * lsb
        assert 'flat_top' not in _kinds(_reduce(coarse).findings), steps
        coarse = np.round(ring / lsb) * lsb
        assert 'flat_top' not in _kinds(_reduce(coarse).findings), steps
    lsb = 100 * G / 1000
    cut = np.minimum(np.round(_half_sine() / lsb) * lsb, 80 * G)
    assert 'flat_top' in _kinds(_reduce(cut).findings)


def test_a_stated_range_does_not_hide_a_flat_top():
    """Clipped at 90 of its 100 g by something ahead of a recorder whose
    range is 500 g: the pulse never comes near the range, and its top is
    flat all the same."""
    cut = np.clip(_ring(), -90 * G, 90 * G)
    for scale in (None, 500 * G, 90 * G / 0.96):
        event = _reduce(cut, full_scale=scale)
        assert 'flat_top' in _kinds(event.findings), scale
        assert event.rejected == ['1Z+']
    stated = next(f for f in _reduce(cut, full_scale=500 * G).findings
                  if f.kind == 'flat_top')
    assert 'under the stated range' in stated.effect
    assert 'not known' not in stated.effect
    with pytest.raises(ValueError, match='every record was left out'):
        se.limit_across([_reduce(cut, full_scale=500 * G)])
    # on the range itself it is one finding, and a whole pulse none
    on = _kinds(_reduce(cut, full_scale=90 * G).findings)
    assert 'clipped' in on and 'flat_top' not in on
    assert _reduce(_ring(), full_scale=500 * G).findings == []


def test_lines_under_six_db_over_the_noise_are_not_valid():
    """The noise spectrum is the one of the stretch ahead of the pulse,
    and the mask is the 6 dB rule on it line by line."""
    event = _reduce(_ring(peak=10 * G, noise=0.5 * G, seed=3))
    margin = 20 * np.log10(event.spectra['maximax'].ordinate[0]
                           / event.noise[0])
    np.testing.assert_array_equal(event.valid[0], margin >= 6.0)
    assert event.valid[0].any() and not event.valid[0].all()
    found = [f for f in event.findings if f.kind == 'noise_floor']
    assert found[0].default_action == 'limit_band'
    assert found[0].measured == pytest.approx(margin.min())
    buried = _reduce(_ring(peak=0.01 * G, noise=0.5 * G, seed=3))
    assert buried.rejected == ['1Z+']


def test_no_quiet_stretch_is_said_and_not_passed():
    event = se.reduce_event(_history(_ring(at=0.0)), Shock(0.0, 0.25),
                            per_octave=12, high=2000.0)
    assert event.noise is None
    assert 'no_noise_reference' in _kinds(event.findings)
    assert any('signal to noise' in said for said in event.not_judged)


def test_a_dead_channel_is_rejected_whether_zero_or_constant():
    n = _time().size
    event = _reduce(np.zeros(n), np.full(n, 3.0), _ring())
    assert event.rejected == ['1Z+', '2Z+']
    assert [f.kind for f in event.findings] == ['dead'] * 2
    assert event.durations['1Z+'] is None


def _with_gap(first, count):
    valid = np.ones((1, _time().size), bool)
    at = round(AT * RATE) + first
    valid[0, at:at + count] = False
    return valid


def test_a_gap_rejects_the_channel_and_is_filled_only_by_the_rule():
    """Half a period of 200 Hz is 51.2 samples and the peak is in the
    first cycle: a gap of 20 samples five cycles on may be filled, one of
    60 may not, nor one of 20 at the peak, nor any in a pyroshock."""
    row = _ring()
    history = _history(row)
    far = _with_gap(512, 20)
    event = _reduce(row, valid=far)
    assert event.rejected == ['1Z+']
    gap = event.findings[0]
    assert gap.kind == 'gap_in_pulse'
    assert gap.actions == ('interpolate',)
    assert gap.measured == pytest.approx(20 / RATE)
    assert np.isnan(event.spectra['maximax'].ordinate).all()
    assert event.not_judged

    filled, held = se.salvage(history, WINDOW, '1Z+', far)
    assert held.all()
    assert 'salvaged' in filled.comment[0]
    again = se.reduce_event(filled, WINDOW, per_octave=12, high=2000.0,
                            valid=held)
    assert again.rejected == []
    assert 'salvaged' in again.spectra['maximax'].comment[0]
    # outside the gap nothing moved, and the original is untouched
    np.testing.assert_array_equal(filled.ordinate[0][far[0]], row[far[0]])
    np.testing.assert_array_equal(history.ordinate[0], row)

    for bad, why in ((_with_gap(512, 60), 'half a period'),
                     (_with_gap(10, 20), 'from the peak')):
        assert _reduce(row, valid=bad).findings[0].actions == ()
        with pytest.raises(ValueError, match=why):
            se.salvage(history, WINDOW, '1Z+', bad)
    assert _reduce(row, valid=far, pyroshock=True
                   ).findings[0].actions == ()
    with pytest.raises(ValueError, match='no gap in a pyroshock'):
        se.salvage(history, WINDOW, '1Z+', far, pyroshock=True)


def _with_gaps(first, count, every, times):
    valid = np.ones((1, _time().size), bool)
    at = round(AT * RATE) + first
    for k in range(times):
        valid[0, at + k * every:at + k * every + count] = False
    return valid


def test_many_short_gaps_are_judged_together():
    """Six of every seven samples over 1200, from 150 ms after the pulse
    begins: each gap is six samples long and far from the peak, and 1032
    of the window's 5120 samples are missing."""
    row = _ring()
    history = _history(row)
    most = _with_gaps(3072, 6, 7, 172)
    with pytest.raises(ValueError, match='20.2 % of the window'):
        se.salvage(history, WINDOW, '1Z+', most)
    assert all(f.actions == () for f in _reduce(row, valid=most).findings)

    # a share of the pulse itself, which a long window does not dilute:
    # over a tenth of its peak it lasts some 700 samples, and 60 are gone
    inside = _with_gaps(512, 6, 20, 10)
    with pytest.raises(ValueError, match='% of the pulse'):
        se.salvage(history, WINDOW, '1Z+', inside)
    filled, held = se.salvage(history, WINDOW, '1Z+', inside, most_missing=0.1)
    assert held.all()
    # three of them are inside the default, and the share is reported
    few = _with_gaps(512, 6, 20, 3)
    filled, held = se.salvage(history, WINDOW, '1Z+', few)
    assert held.all()
    assert '18 missing samples (0.352 % of the window, ' in filled.comment[0]
    assert '% of the pulse) filled' in filled.comment[0]
    # one gap at the peak refuses them all
    few[0, round(AT * RATE) + 10:round(AT * RATE) + 14] = False
    with pytest.raises(ValueError, match='from the peak'):
        se.salvage(history, WINDOW, '1Z+', few)
    for wrong in (0.0, 1.0, np.nan):
        with pytest.raises(ValueError, match='share'):
            se.salvage(history, WINDOW, '1Z+', few, most_missing=wrong)


def test_a_nan_sample_is_a_gap_and_one_outside_the_event_is_not():
    row = _ring()
    row[round((AT + 0.1) * RATE)] = np.nan
    assert _kinds(_reduce(row).findings) == {'gap_in_pulse'}
    row = _ring()
    row[-5] = np.nan
    assert _reduce(row).findings == []


def test_the_dominant_frequency_of_a_tone_and_of_a_half_sine():
    """A half-sine of 10 ms has a spectrum that peaks at 0 Hz, and half a
    cycle in 10 ms is 50 Hz."""
    t = np.arange(4096) / RATE
    assert se.dominant_frequency(np.sin(2 * np.pi * 200 * t), RATE
                                 ) == pytest.approx(200, rel=0.02)
    pulse = _half_sine()
    assert se.dominant_frequency(pulse, RATE) == pytest.approx(50, rel=0.01)
    assert se.dominant_frequency(np.zeros(10), RATE) == 0.0


def test_the_high_pass_ceiling():
    assert se.highest_high_pass(2000.0) == pytest.approx(2.0)
    assert se.highest_high_pass(100000.0) == 20.0


# ---- reduction -------------------------------------------------------------


def test_a_half_sines_spectrum_against_its_closed_forms():
    """Far below the pulse an oscillator sees an impulse, the velocity
    change V. Its absolute acceleration is then that of a free decay from
    a velocity V, largest at the phase p = atan((1 - 4z²) sqrt(1 - z²) /
    (z (3 - 4z²))) of its damped cycle, where it is w V exp(-z p /
    sqrt(1 - z²)), 0.9313 w V for z = 0.05. Far above the pulse it
    moves with its base and reads the peak A. Between them the spectrum
    peaks at 1.65 A, near f D = 0.8 (1.77 A with no damping)."""
    event = _reduce(_half_sine(), low=4.0, high=2000.0)
    f = event.spectra['maximax'].abscissa
    s = event.spectra['maximax'].ordinate[0]
    assert s[-1] == pytest.approx(100 * G, rel=0.01)
    at = f[int(np.argmax(s))]
    assert 0.7 < at * 0.010 < 0.95
    assert s.max() == pytest.approx(1.65 * 100 * G, rel=0.02)
    z = 0.05
    p = np.arctan((1 - 4 * z ** 2) * np.sqrt(1 - z ** 2)
                  / (z * (3 - 4 * z ** 2)))
    change = 2 * 100 * G * 0.010 / np.pi
    assert s[0] == pytest.approx(
        2 * np.pi * f[0] * change * np.exp(-z * p / np.sqrt(1 - z ** 2)),
        rel=0.01)


def test_a_decaying_sinusoid_peaks_at_its_own_frequency():
    event = _reduce(_ring(f=200.0, zeta=0.02))
    s = event.spectra['maximax']
    assert s.abscissa[int(np.argmax(s.ordinate[0]))] == pytest.approx(
        200, rel=2 ** (1 / 12) - 1)
    # 6 dB per octave or more well below it
    low = np.interp([20.0, 40.0], s.abscissa, s.ordinate[0])
    assert 20 * np.log10(low[1] / low[0]) > 5.5


def test_the_parameters_are_stated_and_the_spacing_is_chosen():
    event = _reduce(_ring(), per_octave=6, q=25.0)
    for kind, s in event.spectra.items():
        assert (s.kind, s.q) == (kind, 25.0)
        assert s.abscissa[6] == pytest.approx(2 * s.abscissa[0])
    assert '1/6 octave' in event.describe() and 'Q = 25' in event.describe()
    with pytest.raises(TypeError):
        se.reduce_event(_history(_ring()), WINDOW)
    with pytest.raises(ValueError, match='1/6 or 1/12'):
        _reduce(_ring(), per_octave=3)
    with pytest.raises(ValueError, match='fifth of the sample rate'):
        _reduce(_ring(), high=RATE / 4)


def test_te_and_te_of_a_half_sine_by_hand():
    """Over a floor of zero a half-sine of length D lasts D, and it is
    over a third of its peak from D asin(1/3)/π to D less that: 0.7837 D.
    Its rms over D is A/√2, a crest factor of √2, and it is over A/√2
    for the middle half of D."""
    row = _half_sine()
    read = se.effective_duration(row, RATE)
    assert read.effective == pytest.approx(0.010, abs=1 / RATE)
    share = 1 - 2 * np.arcsin(1 / 3) / np.pi
    assert share == pytest.approx(0.7837, abs=1e-4)
    assert read.concentrated == pytest.approx(share * 0.010, rel=1e-3)
    assert read.concentrated_span[0] == pytest.approx(
        AT + 0.010 * np.arcsin(1 / 3) / np.pi, abs=1e-5)
    measured = se.effective_duration(row, RATE, crest='measured')
    assert measured.crest == pytest.approx(np.sqrt(2), rel=0.01)
    assert measured.concentrated == pytest.approx(0.005, rel=0.01)
    assert read.widest(10.0) == pytest.approx(read.concentrated + 0.05)
    assert se.default_effective_duration(10.0) == pytest.approx(0.25)


def test_te_of_a_decaying_tone_ends_at_a_zero_crossing_past_the_noise():
    """exp(-t/τ) sin wt is over A/3 last near τ ln 3 and over a floor of
    A/100 last near τ ln 100, each within the half cycle it falls in."""
    t = np.arange(round(0.5 * RATE)) / RATE
    tau, f = 0.02, 500.0
    row = np.exp(-t / tau) * np.sin(2 * np.pi * f * t)
    peak = np.abs(row).max()
    read = se.effective_duration(row, RATE, noise=0.01)
    assert read.effective_span[0] == 0.0
    assert read.effective == pytest.approx(tau * np.log(100), abs=0.5 / f)
    # a zero crossing: a whole number of half cycles
    assert read.effective * 2 * f == pytest.approx(
        round(read.effective * 2 * f), abs=0.01)
    assert read.concentrated == pytest.approx(tau * np.log(3 / peak),
                                              abs=0.5 / f)
    assert not read.cut
    assert se.effective_duration(row[:200], RATE, noise=0.01).cut
    with pytest.raises(ValueError, match='never rises'):
        se.effective_duration(row, RATE, noise=2.0)


def test_the_whole_duration_moves_with_the_noise_and_the_core_does_not():
    """What the text says of Te: its floor is one stretch's largest
    sample, and a later peak of the same noise is often over it."""
    whole, core = [], []
    for seed in range(20):
        event = _reduce(_ring(noise=0.5 * G, seed=seed))
        whole.append(event.durations['1Z+'].effective)
        core.append(event.durations['1Z+'].concentrated)
    assert max(whole) > 1.5 * min(whole)
    assert max(core) < 1.1 * min(core)
    for text in (se.EffectiveDuration.__doc__, se.effective_duration.__doc__):
        assert 'changes with the noise' in ' '.join(text.split())


# ---- limit and shape -------------------------------------------------------


def _events(count=4, source=None):
    rng = np.random.default_rng(7)
    out = []
    for k in range(count):
        rows = [_ring(peak=100 * G * 10 ** (rng.normal(0, 2) / 20),
                      f=200 * rng.uniform(0.9, 1.1)) for _ in range(2)]
        out.append(se.reduce_event(
            _history(*rows, source=source), WINDOW, per_octave=12, low=10.0,
            high=2000.0, name=f'event {k + 1}'))
    return out


def test_the_limit_is_field_limits_own_with_the_envelope_beside_it():
    events = _events()
    got = se.limit_across(events, coverage=0.95, confidence=0.5)
    whole = field_limit(gather([e.spectra['maximax'] for e in events]),
                        'tolerance', coverage=0.95, confidence=0.5)
    np.testing.assert_allclose(got.limit.levels, whole.levels)
    top = np.max([e.spectra['maximax'].ordinate for e in events], axis=(0, 1))
    np.testing.assert_allclose(got.envelope.levels, top)
    assert len(got.used) == 8 and got.left_out == []


def test_rejected_and_invalid_records_do_not_reach_the_limit():
    events = _events()
    bad = _reduce(_ring(peak=1000 * G) + 50 * G * (_time() >= AT + 0.005),
                  name='shifted')
    got = se.limit_across([*events, bad], 'envelope')
    assert got.left_out[0][:2] == ('shifted', '1Z+')
    np.testing.assert_allclose(
        got.limit.levels, se.limit_across(events, 'envelope').limit.levels)
    with pytest.raises(ValueError, match='every record was left out'):
        se.limit_across([bad])
    with pytest.raises(ValueError, match='one name'):
        se.limit_across([bad, bad])

    events[0].valid[0, :12] = False
    f = events[0].spectra['maximax'].abscissa
    got = se.limit_across(events, 'envelope')
    assert got.band[0] == pytest.approx(f[12])
    assert any('is valid from' in n for n in got.notes)
    with pytest.raises(ValueError, match='not valid at 10 Hz'):
        se.limit_across(events, 'envelope', band=(10.0, 2000.0))


def test_a_rejection_is_undone_by_name_and_by_a_person():
    events = _events()
    bad = _reduce(np.clip(_ring(peak=1000 * G), -700 * G, 700 * G),
                  _ring(), low=10.0, name='clipped')
    every = [*events, bad]
    pair, who = ('clipped', '1Z+'), Acceptance('A. Owner', 'only severe one')
    plain = se.limit_across(every, 'envelope')
    # an empty list changes nothing, and nor does rejecting another record
    for reject in ((), [('event 1', '1Z+')]):
        got = se.limit_across(every, 'envelope', reject=reject)
        assert pair not in got.used and got.restored == []
        assert [e[:2] for e in got.left_out] == [*reject, pair]
    np.testing.assert_array_equal(
        se.limit_across(every, 'envelope', reject=()).limit.levels,
        plain.limit.levels)

    with pytest.raises(ValueError, match='takes an acceptance'):
        se.limit_across(every, 'envelope', restore=[pair])
    kept = se.limit_across(every, 'envelope', restore=[pair], acceptance=who)
    assert pair in kept.used and kept.restored == [pair]
    assert kept.limit.levels.max() > 1.5 * plain.limit.levels.max()
    said, = (n for n in kept.notes if 'A. Owner' in n)
    assert 'clipped 1Z+' in said and 'flat_top' in said
    assert 'only severe one' in said

    gone = np.ones(_time().size, bool)
    gone[round(AT * RATE) + 9] = False
    holed = _reduce(_ring(), valid=gone, low=10.0, name='holed')
    for restore, why in (([('event 1', '1Z+')], 'is not rejected'),
                         ([('event 9', '1Z+')], 'there is no 1Z'),
                         ([('holed', '1Z+')], 'has no spectrum')):
        with pytest.raises(ValueError, match=why):
            se.limit_across([*every, holed], 'envelope', restore=restore,
                            acceptance=who)
    with pytest.raises(ValueError, match='both'):
        se.limit_across(every, 'envelope', reject=[pair], restore=[pair],
                        acceptance=who)
    with pytest.raises(ValueError, match='nothing to accept'):
        se.limit_across(every, 'envelope', acceptance=who)


def test_the_least_shock_level_is_offered_and_said_when_it_governs():
    """Three events of 100, 101 and 102 g have next to no scatter, so
    P95/50 is 0.17 dB over their log mean, where one family of standards
    asks for no less than 4.9."""
    alike = [_reduce(_ring(peak=p * G), low=10.0, name=f'event {p}')
             for p in (100, 101, 102)]
    kwargs = {'coverage': 0.95, 'confidence': 0.5}
    bare = se.limit_across(alike, **kwargs)
    over = bare.limit.levels_db - bare.limit.mean_db
    np.testing.assert_allclose(over, 0.17, atol=0.01)
    assert bare.floor is None
    assert any('no floor was asked for' in n and '3.28' in n
               for n in bare.notes)

    held = se.limit_across(alike, floor='SMC-S-016', **kwargs)
    np.testing.assert_allclose(held.limit.levels_db - held.limit.mean_db, 4.9)
    assert held.floor.reference == 'SMC-S-016 (2014), 3.28'
    f = held.limit.frequencies
    assert held.floor_governs == [(f[0], f[-1])]
    assert any('governs' in n and '4.9 dB' in n for n in held.notes)
    spec = se.shape_srs(held).specification('MIL-STD-810H')
    assert 'SMC-S-016 (2014), 3.28' in spec.comment[0]
    np.testing.assert_allclose(held.envelope.levels, bare.envelope.levels)

    # a set that scatters is over it, and nothing moves
    events = [_reduce(_ring(peak=p * G), low=10.0, name=f'event {p}')
              for p in (30, 100, 300)]
    a, b = (se.limit_across(events, floor=floor, **kwargs)
            for floor in (None, 'SMC-S-016'))
    np.testing.assert_array_equal(a.limit.levels, b.limit.levels)
    assert b.floor_governs == []
    assert any('nowhere' in n for n in b.notes)
    assert not any('no floor' in n for n in a.notes)
    # just under the floor and just over it
    for spread, governs in ((4.8, True), (5.0, False)):
        near = se.limit_across(events, 'mean_k', k=1.0, sigma_db=spread,
                               floor='SMC-S-016')
        assert bool(near.floor_governs) == governs
        np.testing.assert_allclose(near.limit.levels_db - near.limit.mean_db,
                                   max(spread, 4.9))
    with pytest.raises(ValueError, match='SMC-S-016'):
        se.limit_across(events, floor='least')


def _limit(levels, f=None):
    f = 10 * 2 ** (np.arange(len(levels)) / 12) if f is None else f
    return field_limit(gather(Srs(f, np.atleast_2d(levels), ['1Z+'],
                                  ordinate_dim=['acceleration'])), 'envelope')


def test_a_limit_that_is_a_slope_and_a_plateau_is_fitted_exactly():
    f = 10 * 2 ** (np.arange(85) / 12)
    levels = 1000 * np.minimum(1.0, 2 ** (9.0 / 20 / np.log10(2)
                                          * np.log2(f / 160.0)))
    shape = se.shape_srs(_limit(levels))
    assert shape.slope_free
    assert shape.slope == pytest.approx(9.0, abs=1e-3)
    assert shape.knee == pytest.approx(160.0, rel=1e-3)
    assert shape.overshoot_db.max() < 0.01
    chosen = se.shape_srs(_limit(levels), slope=9.0)
    assert chosen.knee == pytest.approx(160.0) and not chosen.slope_free


@pytest.mark.parametrize('seed', range(12))
@pytest.mark.parametrize('slope', [None, 6.0, 12.0])
def test_the_line_is_never_under_the_limit_and_no_other_is_lower(seed, slope):
    rng = np.random.default_rng(seed)
    n = 85
    x = np.arange(n) / 12
    db = (np.minimum(rng.uniform(3, 14) * x, 40)
          + np.cumsum(rng.normal(0, 1.0, n)))
    limit = _limit(10 ** (db / 20))
    shape = se.shape_srs(limit, slope)
    spec = shape.specification('MIL-STD-810H')
    over = 20 * np.log10(spec.ordinate[0] / limit.levels)
    assert over.min() > -1e-9
    # the overshoot is the line's own, exact at the lines away from the
    # knee, where the specification cuts the corner between two lines
    np.testing.assert_allclose(over, shape.overshoot_db, atol=1e-6)
    assert shape.overshoot_db.min() < 1e-9

    # no slope on a fine grid, with its plateau and ramp both as low as
    # they can be, leaves less area
    def area(s):
        line = np.minimum(db.max(), np.max(db - s * x) + s * x)
        return np.trapezoid(line - db, x) / (x[-1] - x[0])

    if slope is None:
        best = min(area(s) for s in np.linspace(0, 40, 4001))
        assert shape.mean_overshoot_db <= best + 1e-6
    else:
        assert shape.slope == slope
        assert shape.mean_overshoot_db == pytest.approx(area(slope))


def test_a_flat_and_a_falling_limit_are_a_plateau():
    for levels in (np.full(40, 5.0), np.linspace(9.0, 2.0, 40)):
        shape = se.shape_srs(_limit(levels))
        assert shape.knee is None
        np.testing.assert_allclose(shape.levels, levels.max())


def test_margins_add_exactly_and_as_their_own_step():
    shape = se.shape_srs(_limit(np.geomspace(1, 100, 60)), 6.0)
    more = shape.with_margin(3.0, 'qualification').with_margin(1.5)
    assert more.margin_db == 4.5 and shape.margin_db == 0.0
    np.testing.assert_allclose(20 * np.log10(more.levels / shape.levels), 4.5,
                               rtol=1e-12)
    np.testing.assert_array_equal(more.overshoot_db, shape.overshoot_db)
    a, b = (s.specification('MIL-STD-810H') for s in (shape, more))
    np.testing.assert_allclose(20 * np.log10(b.ordinate / a.ordinate), 4.5,
                               rtol=1e-10)
    assert 'qualification' in b.comment[0]


def test_a_shock_margin_below_zero_or_a_second_preset_is_refused():
    shape = se.shape_srs(_limit(np.geomspace(1, 100, 60)), 6.0)
    who = Acceptance('A. Owner')
    with pytest.raises(ValueError, match='not zero or more'):
        shape.with_margin(-6.0)
    less = shape.with_margin(-6.0, 'a softer mount', acceptance=who)
    assert less.margin_db == -6.0
    assert 'a softer mount' in less.describe()
    assert 'accepted by A. Owner' in less.describe()
    one, two = (Margin(name, 'qualification', db, f'{name}, a table')
                for name, db in (('one', 3.0), ('two', 6.0)))
    held = shape.with_margin(one).with_margin(1.0, 'own')
    assert held.margin_db == 4.0 and held.presets == (one,)
    assert 'one, a table' in held.describe()
    with pytest.raises(ValueError, match='already carries one'):
        held.with_margin(two)
    with pytest.raises(ValueError, match='margin'):
        shape.with_margin(float('nan'))
    with pytest.raises(TypeError, match='random vibration'):
        shape.with_margin('smc_qualification')


def test_a_tolerance_is_named_and_never_assumed():
    shape = se.shape_srs(_limit(np.geomspace(1, 100, 110)), 6.0)
    with pytest.raises(TypeError):
        shape.specification()
    with pytest.raises(ValueError, match='choose a tolerance'):
        shape.specification('usual')
    spec = shape.specification('MIL-STD-810H')
    for name, db in (('warning_lower', -1.5), ('warning_upper', 3.0),
                     ('abort_lower', -3.0), ('abort_upper', 6.0)):
        np.testing.assert_allclose(
            20 * np.log10(spec.limits[name] / spec.ordinate), db)
    split = shape.specification('NASA-STD-7003A')
    upper = 20 * np.log10(split.limits['warning_upper'] / split.ordinate)[0]
    over = split.abscissa > 3000.0
    assert over.any() and not over.all()
    np.testing.assert_allclose(upper[over], 9.0)
    np.testing.assert_allclose(upper[~over], 6.0)
    assert 'abort_upper' not in split.limits


def test_a_simulated_source_marks_what_is_made_from_it():
    def made(events):
        return se.shape_srs(se.limit_across(events)).specification(
            'MIL-STD-810H', dof='1Z+')

    assert made(_events(source=SIM)).source == SIM
    assert made(_events(source=HARDWARE)).source == HARDWARE
    mixed = _events(3, source=HARDWARE)
    other = _events(4, source=SIM)[3]
    assert made([*mixed, other]).source == SIM
    assert made(_events()).source is None


# ---- checks on the specification -------------------------------------------


def test_pseudo_velocity_against_the_line_in_its_own_units():
    """50 in/s is 0.8 g per Hz times the frequency, 0.8137 exactly."""
    f = np.array([10.0, 100.0, 1000.0])
    line = to_si(50.0, 'in/s', 'velocity') * 2 * np.pi * f
    np.testing.assert_allclose(line / G / f, 0.8137, atol=1e-4)
    s = Srs(f, [line * [0.5, 1.2, 1.0]], ['1Z+'],
            ordinate_dim=['acceleration'])
    read = se.pseudo_velocity(s)
    assert read['over'].tolist() == [False, True, False]
    assert from_si(read['peak'], 'in/s', 'velocity') == pytest.approx(60.0)
    assert read['peak_frequency'] == 100.0
    assert read['findings'][0].default_action == 'keep'
    assert se.pseudo_velocity(s, line=61.0)['findings'] == []
    metric = se.pseudo_velocity(s, line=1.27, unit='m/s')
    np.testing.assert_array_equal(metric['over'], read['over'])
    with pytest.raises(ValueError, match='acceleration'):
        se.pseudo_velocity(Srs(f, [line], ['1Z+'], ordinate_dim=['velocity']))


def test_the_specification_against_every_source():
    events = _events()
    shape = se.shape_srs(se.limit_across(events, 'envelope'))
    rows = se.against_sources(shape.specification('MIL-STD-810H', '1Z+'),
                              events)
    assert len(rows) == 8
    assert all(r['covered'] and r['points'] > 80 for r in rows)
    assert min(r['closest_db'] for r in rows) == pytest.approx(
        0.0, abs=1e-6)
    lower = shape.with_margin(-2.0, acceptance=Acceptance('A. Owner')
                              ).specification('MIL-STD-810H', '1Z+')
    rows = se.against_sources(lower, events)
    assert min(r['closest_db'] for r in rows) == pytest.approx(
        -2.0, abs=1e-6)
    assert any(r['covered'] is False and r['over_count'] for r in rows)
    lower.q = 50.0
    refused = se.against_sources(lower, events)[0]
    assert refused['covered'] is None and 'Q' in refused['refused']


def test_a_specification_in_g_round_trips():
    shape = se.shape_srs(se.limit_across(_events(), 'envelope'))
    spec = shape.specification('MIL-STD-810H', '1Z+')
    in_g = from_si(spec.ordinate[0], 'g', 'acceleration')
    again = ShockSpecification.from_breakpoints(
        spec.abscissa, in_g, '1Z+', ordinate_unit='g', per_octave=12)
    np.testing.assert_allclose(again.ordinate, spec.ordinate, rtol=1e-9)
    assert in_g.max() == pytest.approx(spec.ordinate.max() / G)


# ---- hand-off --------------------------------------------------------------


def _spec(tolerance='MIL-STD-810H'):
    f = 50 * 2 ** (np.arange(31) / 6)
    levels = 100 * G * np.minimum(1.0, f / 400.0)
    limit = field_limit(gather(Srs(f, [levels], ['1Z+'],
                                   ordinate_dim=['acceleration'])), 'envelope')
    return se.shape_srs(limit).specification(tolerance)


def test_a_synthesized_pulse_is_checked_in_spectrum_and_duration():
    spec = _spec()
    spec.source = SIM
    first = se.synthesize_pulse(spec, sample_rate=RATE,
                                tolerance='MIL-STD-810H', duration=1.0)
    assert first.synthesis.history.source == SIM
    assert first.spectrum['1Z+']['met']
    read = first.duration['1Z+']
    assert not read['met'] and not first.met
    assert read['allowed'] == pytest.approx((0.8, 1.2))
    own = read['concentrated']
    assert own == pytest.approx(se.effective_duration(
        first.synthesis.history.ordinate[0], RATE).concentrated)
    for share, met in ((1.0, True), (1 / 1.19, True), (1 / 1.21, False),
                       (1 / 0.81, True), (1 / 0.79, False)):
        again = se.synthesize_pulse(
            spec, sample_rate=RATE, tolerance='MIL-STD-810H',
            duration={'1Z+': own * share})
        assert again.met is met, share


def test_a_synthesized_pulse_is_shorter_than_a_ringing_record():
    """Half cycles do not lengthen TE, and a slope past what a pulse can
    have is refused by name: both are said in the docstrings."""
    events = _events()
    limit = se.limit_across(events)
    te = se.data_duration(events)['median']
    spec = se.shape_srs(limit, 9.0).specification('MIL-STD-810H', '1Z+')
    for half_cycles in (3, 15):
        made = se.synthesize_pulse(
            spec, sample_rate=RATE, tolerance='MIL-STD-810H', duration=te,
            half_cycles=half_cycles)
        assert made.spectrum['1Z+']['met']
        assert made.duration['1Z+']['concentrated'] < 0.1 * te
        assert not made.duration['1Z+']['met'] and not made.met
    free = se.shape_srs(limit)
    assert free.slope > 12.0
    with pytest.raises(ValueError, match='from it at 10 Hz'):
        se.synthesize_pulse(free.specification('MIL-STD-810H', '1Z+'),
                            sample_rate=RATE, tolerance='MIL-STD-810H',
                            duration=te, half_cycles=15)


def test_a_pulse_told_to_hold_the_duration_is_as_long_as_the_data():
    """The same ringing records and specification as the test above,
    whose pulse is a tenth of the data's TE: the wavelets spread in time
    meet the spectrum and the duration."""
    events = _events()
    te = se.data_duration(events)['median']
    assert te == pytest.approx(0.020, abs=0.001)
    limit = se.limit_across(events)
    spec = se.shape_srs(limit, 9.0).specification('MIL-STD-810H', '1Z+')
    made = se.synthesize_pulse(
        spec, sample_rate=RATE, tolerance='MIL-STD-810H', duration=te,
        hold_duration=True)
    assert made.met and made.synthesis.met
    assert made.spectrum['1Z+']['inside_count'] == spec.abscissa.size
    read = made.duration['1Z+']
    assert 0.8 * te <= read['concentrated'] <= 1.2 * te
    held = made.synthesis.channels[0].duration
    assert held.concentrated == pytest.approx(read['concentrated'])
    assert held.allowed == pytest.approx(read['allowed'])


def test_the_range_and_the_crest_reach_the_synthesis():
    spec = _spec()
    made = se.synthesize_pulse(
        spec, sample_rate=RATE, tolerance='MIL-STD-810H',
        duration={'1Z+': 0.010}, duration_range=(0.7, 1.1), crest=4.0,
        hold_duration=True)
    held = made.synthesis.channels[0].duration
    assert held.allowed == pytest.approx((0.007, 0.011))
    assert held.crest == 4.0 and made.met


def test_a_pulse_needs_a_banded_specification_and_a_duration():
    spec = _spec()
    with pytest.raises(ValueError, match='no duration'):
        se.synthesize_pulse(spec, sample_rate=RATE, duration={},
                            tolerance='MIL-STD-810H')
    spec.limits.clear()
    with pytest.raises(ValueError, match='no tolerance band'):
        se.synthesize_pulse(spec, sample_rate=RATE, duration=0.1,
                            tolerance='MIL-STD-810H')


def test_the_share_over_nominal_is_held():
    spec = _spec()
    strict = se.ShockTolerance('own', (-1.5, 3.0), nominal_percent=100.0)
    made = se.synthesize_pulse(spec, sample_rate=RATE, tolerance=strict,
                               duration=0.05)
    read = made.spectrum['1Z+']
    assert read['passed'] and read['nominal_percent'] < 100.0
    assert not read['met']


def test_the_median_duration_of_the_events_left():
    events = _events()
    read = [e.durations[d].concentrated for e in events for d in e.dofs]
    got = se.data_duration(events)
    assert got['count'] == 8
    assert got['median'] == pytest.approx(np.median(read))
    one = se.data_duration(events, used=[('event 2', '1Z+')])
    assert one['median'] == events[1].durations['1Z+'].concentrated


def test_a_replicated_pulse_keeps_its_timing_and_ends_at_rest():
    """The second channel is the first, 40 samples later: it still is."""
    row = _ring(at=AT + 0.05)
    history = _history(row + 2 * G, np.roll(row, 40), source=HARDWARE)
    made = se.replicate(history, Shock(AT, 0.3))
    a, b = made.specification.ordinate
    assert a[0] == b[0] == 0.0 and a[-1] == b[-1] == 0.0
    assert made.specification.abscissa[0] == 0.0
    assert np.argmax(np.abs(b)) - np.argmax(np.abs(a)) == 40
    assert np.abs(a).max() == pytest.approx(np.abs(row).max(), rel=1e-9)
    assert made.specification.source == HARDWARE
    assert max(made.change_db.values()) < 0.1
    assert not any(c.flagged for c in made.velocity.values())


def test_a_clipped_pulse_is_replicated_only_by_a_person():
    row = _ring(at=AT + 0.05)
    window = Shock(AT, 0.3)
    whole = se.replicate(_history(row), window, full_scale=500 * G)
    assert whole.findings == [] and whole.acceptance is None
    cut = _history(_ring(at=AT + 0.05), np.clip(row, -40 * G, 40 * G))
    for scale, kind in ((None, 'flat_top'), (500 * G, 'flat_top'),
                        ({'2Z+': 40 * G}, 'clipped')):
        with pytest.raises(ValueError, match=r'2Z\+ is clipped'):
            se.replicate(cut, window, full_scale=scale)
        made = se.replicate(cut, window, full_scale=scale,
                            acceptance=Acceptance('A. Owner', 'only record'))
        # cutting the peaks leaves a velocity behind as well
        assert kind in _kinds(made.findings) <= {kind, 'net_velocity'}
        assert {(f.channel, f.channel_name) for f in made.findings} == {
            (1, '2Z+')}
        assert 'accepted by A. Owner (only record)' in (
            made.specification.comment[1])
        assert 'clipped' not in made.specification.comment[0]
    # the channel left out is not judged, and a name nobody has is an error
    assert se.replicate(cut, window, dofs=['1Z+']).findings == []
    with pytest.raises(ValueError, match='not a channel read here'):
        se.replicate(cut, window, full_scale={'9Z+': G})
    with pytest.raises(ValueError, match='naming who accepted'):
        se.replicate(cut, window, acceptance='A. Owner')


def test_a_zero_shift_is_returned_with_the_pulse_that_has_it():
    shifted = _ring(at=AT + 0.05) + 2 * G * (_time() > AT + 0.055)
    made = se.replicate(_history(shifted), Shock(AT, 0.3))
    assert _kinds(made.findings) == {'zero_shift'}
    assert 'zero shift' in made.specification.comment[0]
    # a velocity the event really had is not one
    drop = _history(_half_sine(at=AT + 0.05))
    held = se.replicate(drop, Shock(AT, 0.3))
    assert _kinds(held.findings) == {'net_velocity'}
    change = 2 * 100 * G * 0.010 / np.pi
    told = se.replicate(drop, Shock(AT, 0.3), known_change=change)
    assert told.findings == []


def test_replication_refuses_a_gap_a_taper_on_the_pulse_and_a_high_corner():
    history = _history(_ring(at=AT + 0.05))
    window = Shock(AT, 0.3)
    valid = np.ones(_time().size, bool)
    valid[round((AT + 0.2) * RATE)] = False
    with pytest.raises(ValueError, match='gap is not replicated'):
        se.replicate(history, window, valid=valid)
    with pytest.raises(ValueError, match='taper reaches'):
        se.replicate(history, window, taper=0.25)
    with pytest.raises(ValueError, match='2 Hz or lower'):
        se.replicate(history, window, high_pass=5.0, highest=2000.0)
    shifted = _history(_ring(at=AT + 0.05) + 5 * G * (_time() > AT + 0.06))
    with pytest.raises(ValueError, match='zero shift'):
        se.replicate(shifted, window, high_pass=2.0, highest=2000.0)
    passed = se.replicate(history, window, high_pass=2.0, highest=2000.0)
    assert passed.high_pass == 2.0
    assert 'high-pass at 2 Hz' in passed.specification.comment[0]


def test_a_pyroshock_may_be_high_passed_to_the_ceiling_and_not_filled():
    """0.1 percent of 5 kHz is 5 Hz, and of anything past 20 kHz more than
    the 20 Hz it stops at. The 200 Hz ring is not moved by a 5 Hz corner,
    and a fill the rule allows on another shock is refused on this one."""
    row, window = _ring(at=AT + 0.05), Shock(AT, 0.3)
    history = _history(row)
    event = se.reduce_event(history, window, per_octave=12, low=50.0,
                            high=2000.0, pyroshock=True)
    assert event.rejected == []
    made = se.replicate(history, window, high_pass=5.0, highest=5000.0)
    assert made.high_pass == 5.0
    assert np.abs(made.specification.ordinate[0]).max() == pytest.approx(
        np.abs(row).max(), rel=0.05)
    with pytest.raises(ValueError, match='5 Hz or lower'):
        se.replicate(history, window, high_pass=5.1, highest=5000.0)
    with pytest.raises(ValueError, match='20 Hz or lower'):
        se.replicate(history, window, high_pass=20.1, highest=1e5)
    gap = np.ones((1, row.size), bool)
    first = round((AT + 0.05) * RATE) + 512
    gap[0, first:first + 20] = False
    assert se.salvage(history, window, '1Z+', gap)[1].all()
    with pytest.raises(ValueError, match='no gap in a pyroshock'):
        se.salvage(history, window, '1Z+', gap, pyroshock=True)


# ---- several controls ------------------------------------------------------


def test_a_set_says_it_carries_no_timing_and_no_coherence():
    shape = se.shape_srs(_limit(np.geomspace(1, 100, 60)))
    a, b = (shape.specification('MIL-STD-810H', d) for d in ('1Z+', '2Z+'))
    held = se.for_controls([a, b])
    assert held.dofs == ['1Z+', '2Z+']
    assert held.carries_timing is False and held.carries_coherence is False
    assert 'timing' in held.statement and 'not carried' in held.statement
    with pytest.raises(ValueError, match='two specifications'):
        se.for_controls([a, a])
    b.q = 50.0
    with pytest.raises(ValueError, match='different Q'):
        se.for_controls([a, b])


def test_undeclared_and_other_quantities_are_refused():
    with pytest.raises(ValueError, match='acceleration'):
        se.reduce_event(_history(_ring(), dim='velocity'), WINDOW,
                        per_octave=12)
    with pytest.raises(ValueError, match='at least one DOF'):
        _reduce(_ring(), dofs=[])
