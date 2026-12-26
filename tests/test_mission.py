"""Mission profiles, tests that match their damage, margin and duration.

Everything here is synthetic. The truths are closed forms: two events in
series add their damage, a spectrum raised by the compression rule does
the damage of the longer event it stands for, the damage index inverts to
the level it was made from, and a flat spectrum wide against a resonator
is one both published inversions return. The trades of time for level are
pinned as numbers with the convention named. Time histories are random
noise of known density, and the same noise in bursts, whose kurtosis is
known from the share of time it is on.
"""

from __future__ import annotations

import inspect
import math

import numpy as np
import pytest

from hertzforge.core import mission as m
from hertzforge.core.averaging import Averaging
from hertzforge.core.data import SIM, Psd, Specification, TimeHistory
from hertzforge.core.fatigue import CAP, DENSITY, history_spectra, psd_spectra
from hertzforge.core.srs import octave_frequencies

G = 9.80665

#: a flat 0.04 g^2/Hz, in SI
LEVEL = 0.04 * G ** 2

B, Q = 7.5, 10.0
FN = octave_frequencies(40.0, 1000.0, 6)


def _spec(frequency=(10.0, 5000.0), level=(LEVEL, LEVEL), dof='1X+'):
    return Specification(np.array(frequency), np.array([level]),
                         response_dof=[dof], ordinate_dim=[DENSITY],
                         ordinate_unit=['g'])


def _steady(name='cruise', duration=3600.0, occurrences=1.0, data=None):
    return m.Event(name, _spec() if data is None else data, duration,
                   occurrences, steady_gaussian=True)


def _noise(seconds=40.0, rate=8192.0, on=1.0, seed=5):
    """White noise of density LEVEL while it is on, for a share `on` of
    every second. Its kurtosis is 3 / on."""
    n = round(seconds * rate)
    x = np.random.default_rng(seed).normal(
        0.0, math.sqrt(LEVEL * rate / 2.0), n)
    t = np.arange(n) / rate
    return TimeHistory(t, np.where(t % 1.0 < on, x, 0.0)[None],
                       response_dof=['1X+'], ordinate_dim=['acceleration'],
                       ordinate_unit=['g'])


def _mission(profile, **options):
    given = {'b': B, 'q': Q, 'frequencies': FN, **options}
    return m.mission_spectra(profile, **given)


# the profile

def test_series_events_add_damage_and_envelope_response():
    low = _steady('low', 3600.0, 3.0)
    high = _steady('high', 60.0, data=_spec(level=(4 * LEVEL, LEVEL)))
    both = _mission(m.Series('life', (low, high)))
    one, two = _mission(low), _mission(high)
    assert np.allclose(both.fds, one.fds + two.fds, rtol=1e-12)
    assert np.allclose(both.ers, np.maximum(one.ers, two.ers), rtol=1e-12)
    assert both.duration == pytest.approx(3 * 3600.0 + 60.0)


def test_alternatives_envelope_both_and_nest_in_a_series():
    a = _steady('a', 600.0, data=_spec(level=(4 * LEVEL, LEVEL / 4)))
    c = _steady('c', 600.0, data=_spec(level=(LEVEL / 4, 4 * LEVEL)))
    base = _steady('base')
    whole = _mission(m.Series('life', (base, m.Alternatives('road', (a, c)))))
    fds = {e.name: _mission(e).fds for e in (a, c, base)}
    # each alternative governs somewhere, or an envelope is not tested
    assert (fds['a'] > fds['c']).any() and (fds['c'] > fds['a']).any()
    assert np.allclose(whole.fds, fds['base'] + np.maximum(fds['a'], fds['c']),
                       rtol=1e-12)
    assert whole.duration == pytest.approx(3600.0 + 600.0)


def test_occurrences_are_exposure():
    often, once = _steady(duration=60.0, occurrences=10.0), _steady(
        duration=600.0)
    assert np.allclose(_mission(often).fds, _mission(once).fds, rtol=1e-12)
    assert np.allclose(_mission(often).ers, _mission(once).ers, rtol=1e-12)


@pytest.mark.parametrize('call', [
    m.mission_spectra, m.closed_form_gap, m.damage_index, m.index_density,
    m.closed_form_density])
def test_the_exponent_and_q_have_no_default(call):
    for name in ('b', 'q'):
        assert inspect.signature(call).parameters[name].default \
            is inspect.Parameter.empty


def test_calling_without_an_exponent_is_an_error():
    with pytest.raises(TypeError, match="'b'"):
        m.mission_spectra(_steady(), q=Q, frequencies=FN)
    with pytest.raises(ValueError, match='exponent b is not given'):
        _mission(_steady(), b=None)
    with pytest.raises(TypeError, match="'exponent'"):
        m.compress(10.0, convention='rms_exponent', test_duration=5.0)
    with pytest.raises(TypeError, match="'convention'"):
        m.compress(10.0, exponent=7.5, test_duration=5.0)


def test_the_stress_proxy_changes_units_and_not_the_test():
    """At one fn the proxies differ by powers of 2 pi fn, so the test
    written is the same to rounding."""
    event = _steady()
    z = _mission(event, proxy='relative_displacement')
    v = _mission(event, proxy='pseudo_velocity')
    w = 2 * np.pi * FN
    assert np.allclose(v.damage / z.damage, w ** B, rtol=1e-9)
    assert np.allclose(z.extreme * w ** 2, z.ers, rtol=1e-12)
    assert np.allclose(m.synthesize(z, 60.0).asd.ordinate,
                       m.synthesize(v, 60.0).asd.ordinate, rtol=1e-12)
    with pytest.raises(ValueError, match='stress proxy'):
        _mission(event, proxy='stress')


def test_what_an_event_refuses():
    with pytest.raises(ValueError, match='declare the event steady'):
        m.Event('x', _spec(), 60.0)
    with pytest.raises(ValueError, match='do nothing'):
        m.Event('x', _noise(2.0), steady_gaussian=True)
    with pytest.raises(ValueError, match="'x': the duration is not given"):
        m.Event('x', _spec(), steady_gaussian=True)
    with pytest.raises(ValueError, match='occurrences'):
        _steady(occurrences=0.0)
    dead = TimeHistory(np.arange(100) / 100.0, np.zeros((1, 100)),
                       response_dof=['1X+'], ordinate_dim=['acceleration'])
    with pytest.raises(ValueError, match='does not vary'):
        m.Event('x', dead)
    broken = _noise(2.0)
    broken.ordinate[0, 7] = np.nan
    with pytest.raises(ValueError, match='not finite'):
        m.Event('x', broken)
    with pytest.raises(ValueError, match='more than one event'):
        _mission(m.Series('life', (_steady(), _steady())))
    with pytest.raises(ValueError, match='holds no events'):
        m.Series('life', ())
    with pytest.raises(ValueError, match='natural frequencies'):
        _mission(_steady(), frequencies=[])


# time histories and the Gaussian rule

NATURAL = np.array([80.0, 160.0, 320.0])


def test_a_time_history_is_counted_by_rainflow_over_its_exposure():
    record = _noise(10.0)
    read = _mission(m.Event('road', record, None, 6.0), frequencies=NATURAL)
    counted = history_spectra(record, b=B, q=Q, frequencies=NATURAL)
    assert np.allclose(read.fds, 6.0 * counted.fds, rtol=1e-9)
    assert np.allclose(read.ers, counted.ers, rtol=1e-12)
    assert read.events[0].spectra.method == 'rainflow'


def test_the_gap_is_small_for_gaussian_noise_and_large_for_bursts():
    """On steady noise the closed form reads a few percent over the count
    and one record's damage scatters by tens of percent at b = 4, so 1 dB
    of damage is allowed. The same noise on for a tenth of the time has
    the closed form's mean square a tenth and its damage, as the square
    at b = 4, a hundredth over all the time against a tenth: 10 dB low,
    less what the resonators ring between bursts."""
    average = Averaging(frame_length=4096, overlap=0.5).filled(
        40 * 8192, 8192.0)
    kwargs = {'b': 4.0, 'q': Q, 'frequencies': NATURAL, 'averaging': average}
    steady = m.closed_form_gap(m.Event('steady', _noise()), **kwargs)
    burst = m.closed_form_gap(m.Event('burst', _noise(on=0.1)), **kwargs)
    assert steady.kurtosis == pytest.approx(3.0, abs=0.1)
    assert np.all(np.abs(steady.damage_db) < 1.0)
    assert burst.kurtosis == pytest.approx(30.0, rel=0.1)
    assert np.all(burst.damage_db < -6.0)
    assert burst.worst['damage_db'] == burst.damage_db.min()
    assert np.allclose(burst.level_db, burst.damage_db / 2.0)
    with pytest.raises(ValueError, match='is a spectrum'):
        m.closed_form_gap(_steady(), b=4.0, q=Q, frequencies=NATURAL)


def test_a_non_gaussian_event_is_held_out_and_listed():
    burst = m.Event('potholes', _noise(10.0, on=0.1), 600.0)
    life = m.Series('life', (_steady(), burst))
    held = _mission(life, frequencies=NATURAL)
    alone = _mission(_steady(), frequencies=NATURAL)
    assert np.array_equal(held.fds, alone.fds)
    assert held.duration == alone.duration
    (listed,) = held.issue_separately
    assert listed['event'] == 'potholes' and listed['kurtosis'] > 4.0
    test = m.synthesize(held, 600.0)
    assert any('potholes' in note for note in test.notes)

    folded = _mission(life, frequencies=NATURAL, acceptances={
        'potholes': m.Acceptance('A. Owner', 'short road')})
    counted = history_spectra(burst.data, b=B, q=Q, duration=600.0,
                              frequencies=NATURAL)
    assert np.allclose(folded.fds, alone.fds + counted.fds, rtol=1e-12)
    assert folded.issue_separately == []
    assert any('A. Owner' in note for note in folded.notes)


def test_the_threshold_is_the_callers_and_is_said():
    burst = m.Event('potholes', _noise(10.0, on=0.6))    # a kurtosis of 5
    assert _mission(burst, frequencies=NATURAL).fds is None
    folded = _mission(burst, frequencies=NATURAL, kurtosis_threshold=5.9)
    assert folded.fds is not None
    # nobody accepted it, so the number that let it in is in the notes of
    # the mission and of the test written from it
    for notes in (folded.notes, m.synthesize(folded, 600.0).notes):
        said, = (n for n in notes if 'threshold' in n)
        assert 'potholes' in said and '5.9' in said
        assert f'{folded.events[0].kurtosis:.3g}' in said


def test_no_threshold_switches_the_hold_off():
    """Gaussian noise on for half of a record has a kurtosis of 6, and no
    threshold goes past it, so an event of 30 is folded in by a person or
    not at all."""
    burst = m.Event('potholes', _noise(10.0, on=0.1), 600.0)
    kwargs = {'exponent': B, 'convention': 'rms_exponent', 'q': Q,
              'frequencies': NATURAL, 'test_duration': 600.0}
    for threshold in (1e9, 6.001):
        with pytest.raises(ValueError, match='at most 6'):
            _mission(burst, frequencies=NATURAL, kurtosis_threshold=threshold)
        with pytest.raises(ValueError, match='at most 6'):
            m.held_reason(burst, kurtosis_threshold=threshold)
        with pytest.raises(ValueError, match='at most 6'):
            m.compress_event(_steady(), kurtosis_threshold=threshold, **kwargs)
    assert _mission(burst, frequencies=NATURAL,
                    kurtosis_threshold=6.0).fds is None
    folded = _mission(burst, frequencies=NATURAL, acceptances={
        'potholes': m.Acceptance('A. Owner', 'short road')})
    said, = (n for n in m.synthesize(folded, 600.0).notes if 'accepted' in n)
    assert 'potholes' in said and 'A. Owner (short road)' in said
    assert f'{folded.events[0].kurtosis:.3g}' in said


def test_an_event_less_peaked_than_gaussian_is_said():
    """A sine has a kurtosis of 1.5. A Gaussian test of its damage peaks
    higher than it ever did."""
    t = np.arange(8192 * 10) / 8192.0
    sine = TimeHistory(t, 10.0 * np.sin(2 * np.pi * 100.0 * t)[None],
                       response_dof=['1X+'], ordinate_dim=['acceleration'])
    life = _mission(m.Event('hum', sine), frequencies=NATURAL)
    said, = (n for n in life.notes if 'kurtosis' in n)
    assert 'hum' in said and '1.5' in said and 'under 2' in said
    quiet = _mission(m.Event('road', _noise(10.0)), frequencies=NATURAL)
    assert not any('kurtosis' in n for n in quiet.notes)


def test_a_mission_with_every_event_held_out_writes_no_test():
    marked = m.Event('launch', _spec(), 60.0, steady_gaussian=True,
                     route='replication')
    held = _mission(marked)
    assert held.fds is None and held.damage is None and held.duration == 0.0
    with pytest.raises(ValueError, match='every event is held out'):
        m.synthesize(held, 60.0)


def test_an_acceptance_that_says_nothing_is_refused():
    marked = m.Event('launch', _spec(), 60.0, steady_gaussian=True,
                     route='replication')
    who = m.Acceptance('A. Owner')
    with pytest.raises(ValueError, match='names the person'):
        m.Acceptance('  ')
    with pytest.raises(ValueError, match='naming who accepted'):
        _mission(_steady(), acceptances={'cruise': True})
    with pytest.raises(ValueError, match='does not hold: other'):
        _mission(_steady(), acceptances={'other': who})
    with pytest.raises(ValueError, match='nothing to accept'):
        _mission(_steady(), acceptances={'cruise': who})
    with pytest.raises(ValueError, match='take the mark off'):
        _mission(marked, acceptances={'launch': who})


# synthesis

def test_each_inversion_undoes_its_forward_form():
    """The index exactly; the closed form against the damage
    `core.fatigue` integrates for a flat spectrum, within 2 % of level
    (Miles' equation takes the band as endless; this one is not)."""
    index = m.damage_index(LEVEL, FN, 600.0, b=B, q=Q)
    # Eq. C.1 by hand at one point: fn T (G / (fn zeta))^(b/2)
    assert index[0] == pytest.approx(
        40.0 * 600.0 * (LEVEL / (40.0 * 0.05)) ** 3.75, rel=1e-12)
    assert np.allclose(m.index_density(index, FN, 600.0, b=B, q=Q), LEVEL,
                       rtol=1e-12)
    natural = np.array([100.0, 300.0])
    read = psd_spectra(_spec((1.0, 20000.0)), b=B, q=Q, duration=600.0,
                       frequencies=natural)
    damage = read.fds / (2 * np.pi * natural) ** (2 * B)
    assert np.allclose(m.closed_form_density(damage, natural, 600.0, b=B, q=Q),
                       LEVEL, rtol=0.02)


def test_the_compression_rule_equals_the_synthesis_for_one_steady_event():
    """Raised by the rule, one event does its own service damage exactly,
    whatever its shape, since damage goes as T G^(b/2) at every fn. The
    index gives that spectrum back exactly at each fn. The closed form
    does where the spectrum is flat across the resonator's band, here to
    0.1 dB over the middle of a flat one."""
    shaped = _steady(data=_spec((10.0, 100.0, 5000.0),
                                (LEVEL / 10, LEVEL, LEVEL / 20)))
    for event, flat in ((shaped, False), (_steady(), True)):
        life = _mission(event)
        rule = m.compress_event(event, exponent=B, convention='rms_exponent',
                                q=Q, frequencies=FN, test_duration=360.0)
        assert np.allclose(rule.test.fds, life.fds, rtol=1e-9)
        wanted = m.record_at(rule.asd, 0, FN)
        index = m.synthesize(life, 360.0, form='damage_index')
        assert np.allclose(index.asd.ordinate[0], wanted, rtol=1e-9)
        closed = m.synthesize(life, 360.0).asd.ordinate[0]
        off = np.abs(10 * np.log10(closed / wanted))
        assert (off.max() < 0.1) == flat


def test_the_forms_agree_on_a_smooth_mission_and_part_at_a_narrow_peak():
    smooth = m.Series('life', (
        _steady('a'), _steady('b', 60.0, data=_spec(level=(3 * LEVEL,) * 2))))
    one = m.synthesize(_mission(smooth), 600.0).asd.ordinate[0]
    two = m.synthesize(_mission(smooth), 600.0,
                       form='damage_index').asd.ordinate[0]
    assert np.allclose(10 * np.log10(one / two), 0.0, atol=0.1)

    f = np.arange(0.0, 2000.0)
    line = np.where((f >= 20) & (f <= 1500), LEVEL, 0.0)
    line[200] *= 100.0             # 1 Hz wide, against a resonator's 20
    peak = _steady(data=Psd(f, line[None], response_dof=['1X+'],
                            ordinate_dim=[DENSITY]))
    natural = np.array([100.0, 190.0, 200.0, 400.0])
    life = _mission(peak, frequencies=natural)
    closed = m.synthesize(life, 600.0).asd.ordinate[0]
    # the index repeats the line, and a spectrum drawn from there to the
    # points beside it is far louder than service overall
    with pytest.raises(ValueError, match='over the caps'):
        m.synthesize(life, 600.0, form='damage_index')
    index = m.synthesize(life, 600.0, form='damage_index',
                         acceptance=m.Acceptance('A. Owner')).asd.ordinate[0]
    assert index[2] / index[0] == pytest.approx(100.0, rel=1e-9)
    assert index[1] / index[0] == pytest.approx(1.0, rel=1e-9)
    assert closed[2] / closed[0] < 10.0
    assert closed[1] / closed[0] > 1.5


def test_a_time_history_gives_both_forms_one_damage_and_one_level():
    """It has no density at fn, so its index is its counted damage times
    the constant the two forms differ by, and both write one spectrum."""
    life = _mission(m.Event('road', _noise(10.0), 600.0), frequencies=NATURAL)
    one, two = (m.synthesize(life, 60.0, form=form).asd.ordinate
                for form in m.FORMS)
    assert np.allclose(one, two, rtol=1e-9)


def test_outside_the_band_only_the_closed_form_writes_a_level():
    life = _mission(_steady(data=_spec((20.0, 200.0))),
                    frequencies=[50.0, 100.0, 400.0])
    index = m.synthesize(life, 600.0, form='damage_index')
    assert list(index.asd.abscissa) == [50.0, 100.0]
    assert any('left out' in note for note in index.notes)
    closed = m.synthesize(life, 600.0, acceptance=m.Acceptance('A. Owner'))
    assert list(closed.asd.abscissa) == [50.0, 100.0, 400.0]


def test_the_round_trip_is_close_for_a_smooth_target():
    """A 3 dB per octave rise to a plateau: away from the ends, where the
    synthesized spectrum stops and half a resonance is lost, the level
    comes back within 0.3 dB, the most at the knee, which a resonator
    sees rounded. At the ends the error is there to see."""
    event = _steady(data=_spec((10.0, 100.0, 5000.0),
                               (LEVEL / 10, LEVEL, LEVEL)))
    test = m.synthesize(_mission(event), 600.0)
    error = test.level_error_db
    assert np.all(np.abs(error[4:-4]) < 0.3)
    assert error[-1] < -1.0
    assert np.allclose(test.damage_error_db, error * B / 2)


@pytest.mark.parametrize('b', [4.0, 7.5, 12.0])
@pytest.mark.parametrize('form', m.FORMS)
def test_a_test_that_stops_at_its_band_says_what_its_ends_lack(form, b):
    """A flat event from 5 to 8000 Hz, tested from 20 to 2000 Hz. The
    resonator at each end is driven over half its band, so it has 5 to 28
    percent of its damage, 2.6 to 3.5 dB of level. Carried on past both
    ends the same levels do the damage, within 0.1 dB of what one octave
    more changes."""
    life = _mission(_steady(data=_spec((5.0, 8000.0))), b=b,
                    frequencies=octave_frequencies(20.0, 2000.0, 6))
    # 60 to 1 is over the caps at b = 4, which is not what is read here
    test = m.synthesize(life, 60.0, form=form,
                        acceptance=m.Acceptance('A. Owner'))
    assert -3.6 < test.level_error_db[0] < -3.0
    assert -3.0 < test.level_error_db[-1] < -2.5
    said, = (n for n in test.notes if 'stops at' in n)
    assert f'{-test.level_error_db.min():.2f} dB low' in said
    assert f'{test.frequency[0]:.4g} Hz' in said

    assert np.array_equal(test.asd.abscissa, life.frequency)
    beyond = test.extended.abscissa
    assert beyond[0] == pytest.approx(5.0) and beyond[-1] > 4 * 1990.0
    read = psd_spectra(test.extended, b=b, q=Q, duration=60.0,
                       frequencies=life.frequency)
    error = 10 * np.log10(read.fds / life.fds) * 2 / b
    assert np.allclose(error, test.extended_error_db)
    assert np.all(np.abs(error) < 0.1)
    assert 0.0 < test.edge_error_db < 0.1
    shown = (f'up to {test.edge_error_db:.2f} dB' if test.edge_error_db >= 0.005
             else 'less than 0.01 dB')
    assert any('two octaves' in n and shown in n for n in test.notes)


def test_an_event_that_ends_with_the_band_is_not_silent():
    """The event's own damage at its end is a partial resonance, which the
    closed form writes 3 dB low."""
    life = _mission(_steady(data=_spec((20.0, 2000.0))),
                    frequencies=np.geomspace(20.0, 2000.0, 41))
    test = m.synthesize(life, 60.0)
    assert test.level_error_db[0] < -1.5
    assert any('stops at' in n for n in test.notes)
    # carried on it is within a decibel, still out of tolerance, and says so
    worst = test.extended_error_db.min()
    assert -1.0 < worst < -m.LEVEL_TOLERANCE_DB
    assert any('Carried on' in n and f'{-worst:.2f} dB' in n
               for n in test.notes)


def test_a_history_is_not_read_past_a_twentieth_of_its_rate():
    """8192 a second reads to 409.6 Hz, so the grid cannot go an octave
    past 320 Hz, and the notes say so."""
    life = _mission(m.Event('road', _noise(10.0), 600.0), frequencies=NATURAL)
    test = m.synthesize(life, 600.0)
    assert test.extended.abscissa[-1] <= 409.6 * (1 + 1e-9)
    assert any('409.6 Hz' in n for n in test.notes)


@pytest.mark.parametrize('form', m.FORMS)
def test_a_peak_between_natural_frequencies_is_found(form):
    """30 times the floor, 3 percent wide, midway between two natural
    frequencies a sixth of an octave apart. Neither the index nor the
    damage at the grid sees it."""
    fn = octave_frequencies(20.0, 2000.0, 6)
    centre = math.sqrt(fn[14] * fn[15])
    low, high = centre * (1 - 0.015), centre * (1 + 0.015)
    peak = _spec((5.0, low * 0.9999, low, high, high * 1.0001, 8000.0),
                 (LEVEL, LEVEL, 30 * LEVEL, 30 * LEVEL, LEVEL, LEVEL))
    test = m.synthesize(_mission(_steady(data=peak), frequencies=fn), 3600.0,
                        form=form)
    k = int(np.argmin(test.between_error_db))
    assert test.between_frequency[k] == pytest.approx(centre, rel=0.02)
    assert test.between_error_db[k] < (-4.0 if form == 'damage_index'
                                       else -0.8)
    said, = (n for n in test.notes if 'between the natural' in n)
    assert f'{test.between_frequency[k]:.4g} Hz' in said
    assert f'{-test.between_error_db[k]:.2f} dB' in said


def test_a_line_between_octaves_is_found_and_a_smooth_mission_is_quiet():
    """A 1 Hz line of a measured spectrum, far from any of the natural
    frequencies and from the middle of any two."""
    f = np.arange(0.0, 8000.0)
    line = np.where(f >= 5, LEVEL, 0.0)
    smooth = _steady(data=Psd(f, line[None], response_dof=['1X+'],
                              ordinate_dim=[DENSITY]))
    line = line.copy()
    line[103] *= 2000.0
    peak = _steady(data=Psd(f, line[None], response_dof=['1X+'],
                            ordinate_dim=[DENSITY]))
    octaves = 63.0 * 2.0 ** np.arange(5)
    # the closed form writes the line's damage at 126 Hz, over the caps
    test = m.synthesize(_mission(peak, frequencies=octaves), 3600.0,
                        acceptance=m.Acceptance('A. Owner'))
    at = test.between_frequency[int(np.argmin(test.between_error_db))]
    assert at == pytest.approx(103.0, rel=0.01)
    assert any('between the natural' in n for n in test.notes)
    test = m.synthesize(_mission(smooth, frequencies=octaves), 3600.0)
    assert not any('between the natural' in n for n in test.notes)


def test_the_users_factor_multiplies_the_damage():
    life = _mission(_steady())
    one, two = (m.synthesize(life, 600.0, user_damage_factor=factor)
                for factor in (1.0, 2.0))
    assert np.allclose(two.asd.ordinate / one.asd.ordinate, 2 ** (2 / B))
    assert np.allclose(two.damage_error_db, one.damage_error_db)
    assert inspect.signature(m.synthesize).parameters[
        'user_damage_factor'].default == 1.0
    with pytest.raises(ValueError, match='damage factor'):
        m.synthesize(life, 600.0, user_damage_factor=0.0)


def test_a_simulated_event_marks_the_test_simulated():
    data = _spec()
    data.source = SIM
    life = _mission(m.Series('life', (
        _steady(), _steady('model', 60.0, data=data))))
    assert m.synthesize(life, 600.0).asd.source == SIM
    assert m.synthesize(_mission(_steady()), 600.0).asd.source is None
    assert m.with_margin(data, 3.0).source == SIM
    assert m.with_floor(data, 'nasa_component').asd.source == SIM


# the price

def test_the_price_is_the_level_and_the_shorter_run():
    """The rms goes up by the level and the expected largest peak down by
    sqrt(ln(nu T)), both known at each resonator."""
    event = _steady(duration=36000.0)
    rule = m.compress_event(event, exponent=B, convention='rms_exponent', q=Q,
                            frequencies=FN, test_duration=3600.0)
    rate = rule.test.crossings
    expected = (10 * math.log10(10.0) * 2 / B + 10 * np.log10(
        np.log(rate * 3600.0) / np.log(rate * 36000.0)))
    assert np.allclose(rule.price.excess_db, expected, atol=1e-9)
    assert rule.price.largest_db == pytest.approx(expected.max())
    assert rule.price.largest_frequency == FN[int(np.argmax(expected))]


def test_a_finding_is_made_only_over_the_allowed_excess():
    life = _mission(_steady(duration=36000.0))
    price = m.synthesize(life, 3600.0).price
    worst = price.largest_db
    assert m.response_finding(price, worst + 0.01) is None
    found = m.response_finding(price, worst - 0.01)
    assert found.measured == worst and found.unit == 'dB'
    assert found.limit == worst - 0.01
    low, high = found.bands[0]
    assert low <= found.details['frequency'] <= high
    assert found.details['frequency'] == price.largest_frequency
    assert found.details['event'] == 'cruise'
    assert found.default_action == 'lengthen_test'
    assert found.actions == ('accept_excess',)
    assert found.person_only is True


def test_a_finding_says_a_records_peak_is_its_own():
    """A 20 s record that stands for 36000 s has the peak of 20 s, so a
    test of 36000 s goes over it with nothing compressed."""
    life = _mission(m.Event('road', _noise(20.0), 36000.0),
                    frequencies=NATURAL)
    found = m.response_finding(m.synthesize(life, 36000.0).price, 1.0)
    assert found.measured > 1.0
    assert '20 s' in found.effect and 'not scaled' in found.effect
    steady = m.synthesize(_mission(_steady(duration=36000.0)), 3600.0).price
    assert 'not scaled' not in m.response_finding(steady, 0.0).effect


def test_a_held_out_event_is_in_service_but_does_not_hide_the_excess():
    loud = m.Event('launch', _spec(level=(100 * LEVEL,) * 2), 60.0,
                   steady_gaussian=True, route='replication')
    life = _mission(m.Series('life', (_steady(), loud)))
    price = m.synthesize(life, 60.0).price
    assert price.largest_db < 0.0 and set(price.event) == {'launch'}
    assert np.nanmax(price.folded_excess_db) > 0.0


def test_a_price_with_nothing_to_read_is_refused():
    """A run of one crossing has no expected largest peak."""
    life = _mission(_steady(duration=0.001))
    with pytest.raises(ValueError, match='too short'):
        m.synthesize(life, 0.001)


# the simple rule

def test_46_to_1_in_the_rms_exponent_convention():
    """The ASD ratio is the time ratio to the power 2 / b: 4.43 dB at 7.5
    and 8.31 dB at 4. The second is over the cap of 6.02 dB."""
    accepted = m.Acceptance('A. Owner')
    one = m.compress(46.0, exponent=7.5, convention='rms_exponent',
                     test_duration=1.0)
    two = m.compress(46.0, exponent=4.0, convention='rms_exponent',
                     test_duration=1.0, acceptance=accepted)
    assert one.level_db == pytest.approx(4.43, abs=0.005)
    assert two.level_db == pytest.approx(8.31, abs=0.005)
    assert one.acceptance is None and two.acceptance is accepted


def test_the_two_conventions_are_one_trade_at_half_the_number():
    rms = m.compress(46.0, exponent=7.5, convention='rms_exponent',
                     test_duration=1.0)
    asd = m.compress(46.0, exponent=3.75, convention='asd_exponent',
                     test_duration=1.0)
    assert asd.level_db == pytest.approx(rms.level_db, rel=1e-12)
    assert asd.exponent == 3.75 and asd.trade.b == 7.5
    with pytest.raises(ValueError, match='convention'):
        m.compress(46.0, exponent=7.5, convention='b', test_duration=1.0)


def test_the_time_follows_from_a_level():
    done = m.compress(1000.0, exponent=6.0, convention='rms_exponent',
                      level_db=20 * math.log10(1.5))
    assert done.test_duration == pytest.approx(1000.0 / 1.5 ** 6)
    for wrong in ({}, {'test_duration': 1.0, 'level_db': 1.0}):
        with pytest.raises(ValueError, match='one of the two'):
            m.compress(1000.0, exponent=6.0, convention='rms_exponent',
                       **wrong)


@pytest.mark.parametrize(('exponent', 'convention'), [
    (7.5, 'rms_exponent'), (6.0, 'rms_exponent'), (3.0, 'asd_exponent')])
def test_the_caps_refuse_just_over_and_pass_at_the_cap(exponent, convention):
    """2 on the rms and 4 on the PSD are one level, reached at 2^m to 1
    for an exponent m on the rms and 4^n to 1 for n on the PSD."""
    assert CAP['rms'] ** 2 == CAP['asd']
    limit = (2.0 if convention == 'rms_exponent' else 4.0) ** exponent
    kwargs = {'exponent': exponent, 'convention': convention}
    m.compress(limit, test_duration=1.0, **kwargs)
    with pytest.raises(ValueError, match='over the caps of 2 and 4'):
        m.compress(limit * 1.01, test_duration=1.0, **kwargs)
    m.compress(limit * 1.01, test_duration=1.0,
               acceptance=m.Acceptance('A. Owner'), **kwargs)


def _shortened(event, **options):
    given = {'exponent': B, 'convention': 'rms_exponent', 'q': Q,
             'frequencies': FN, **options}
    return m.compress_event(event, **given)


@pytest.mark.parametrize('form', m.FORMS)
def test_a_synthesis_is_held_to_the_caps_of_the_simple_rule(form):
    """46 to 1 at b = 4 is 6.78 on the PSD, 2.6 on the rms, whichever way
    the test is written."""
    life = _mission(_steady(duration=4600.0), b=4.0)
    with pytest.raises(ValueError, match='over the caps of 2 and 4'):
        m.synthesize(life, 100.0, form=form)
    who = m.Acceptance('A. Owner', 'one article left')
    test = m.synthesize(life, 100.0, form=form, acceptance=who)
    assert test.asd_ratio == pytest.approx(46 ** 0.5, rel=0.01)
    assert test.rms_ratio == pytest.approx(46 ** 0.25, rel=0.02)
    said, = (n for n in test.notes if 'A. Owner' in n)
    assert f'{test.asd_ratio:.3g} on the PSD' in said
    assert 'one article left' in said
    # 46 to 1 at 7.5 is 2.78 on the PSD: nobody is asked
    plain = m.synthesize(_mission(_steady(duration=4600.0)), 100.0, form=form,
                         acceptance=who)
    assert plain.asd_ratio == pytest.approx(46 ** (2 / 7.5), rel=0.01)
    assert not any('A. Owner' in n for n in plain.notes)


def test_the_users_factor_counts_toward_the_caps():
    life = _mission(_steady())
    with pytest.raises(ValueError, match='over the caps'):
        m.synthesize(life, 3600.0, user_damage_factor=4.1 ** (B / 2))


def test_a_level_where_service_has_none_takes_an_acceptance():
    """The closed form writes one from resonators driven off resonance."""
    life = _mission(_steady(data=_spec((20.0, 200.0))),
                    frequencies=[50.0, 100.0, 400.0])
    with pytest.raises(ValueError, match='no service level at 400 Hz'):
        m.synthesize(life, 3600.0)


def test_a_history_is_held_to_the_caps_by_the_level_that_does_its_damage():
    life = _mission(m.Event('road', _noise(10.0), 3600.0),
                    frequencies=NATURAL)
    level = m.synthesize(life, 3600.0).asd.ordinate[0]
    test = m.synthesize(life, 360.0)
    assert np.allclose(test.asd.ordinate[0] / level, 10 ** (2 / B))
    assert test.asd_ratio == pytest.approx(10 ** (2 / B))
    with pytest.raises(ValueError, match='over the caps'):
        m.synthesize(life, 3600.0 / 200.0)


def test_a_second_compression_is_judged_against_the_first_ones_event():
    """6 dB and 6 dB are each inside the cap and 15.8 on the PSD together.
    The comment used to call that within the cap."""
    once = _shortened(_steady(), level_db=6.0)
    again = m.Event('again', once.asd, once.compression.test_duration,
                    steady_gaussian=True)
    (first,) = again.service
    assert first.name == 'cruise' and first.duration == 3600.0
    assert np.array_equal(first.asd.ordinate, _spec().ordinate)
    with pytest.raises(ValueError, match='15.8 on the PSD.*over the caps'):
        _shortened(again, level_db=6.0)
    with pytest.raises(ValueError, match='over the caps'):
        m.synthesize(_mission(again), again.exposure / 4.0 ** (B / 2))
    who = m.Acceptance('A. Owner')
    twice = _shortened(again, level_db=6.0, acceptance=who)
    said, = (n for n in twice.notes if 'A. Owner' in n)
    assert '15.8 on the PSD' in said
    assert 'within the cap' not in twice.asd.comment[0]
    assert twice.asd.stands_for == once.asd.stands_for
    # inside the caps together, nobody is asked, and the notes say what
    # it stands for
    small = _shortened(_steady(), level_db=2.0)
    small = m.Event('small', small.asd, small.compression.test_duration,
                    steady_gaussian=True)
    done = _shortened(small, level_db=2.0)
    assert any('1 h' in n and '+4.00 dB' in n for n in done.notes)


def test_a_margin_or_a_floor_does_not_hide_a_compression():
    once = _shortened(_steady(), level_db=5.0)
    for made in (m.with_margin(once.asd, 1.5), m.raised(once.asd, 1.5),
                 m.with_floor(m.raised(once.asd, 1.5), 'nasa_component').asd):
        again = m.Event('again', made, 60.0, steady_gaussian=True)
        assert again.service[0].name == 'cruise'
        with pytest.raises(ValueError, match='over the caps'):
            _shortened(again, level_db=0.0)


def test_a_synthesized_test_carries_what_it_stands_for():
    life = _mission(m.Series('life', (
        _steady('low'), m.Event('road', _noise(10.0), 600.0))),
        frequencies=NATURAL)
    test = m.synthesize(life, 1000.0)
    again = m.Event('again', test.asd, 1000.0, steady_gaussian=True)
    assert [each.name for each in again.service] == ['low', 'road']
    with pytest.raises(ValueError, match='over the caps'):
        _shortened(again, frequencies=NATURAL, level_db=6.0)


def test_compressing_a_compression_adds_the_two():
    kwargs = {'exponent': B, 'convention': 'rms_exponent'}
    once = m.compress(3600.0, level_db=4.0, **kwargs)
    with pytest.raises(ValueError, match='over the caps'):
        m.compress(once, level_db=4.0, **kwargs)
    twice = m.compress(once, level_db=1.0, **kwargs)
    assert twice.total_db == pytest.approx(5.0)
    assert twice.service_duration == once.test_duration
    assert twice.original_duration == 3600.0
    who = m.Acceptance('A. Owner')
    over = m.compress(once, level_db=4.0, acceptance=who, **kwargs)
    assert any('A. Owner' in n and '6.31 on the PSD' in n for n in over.notes)


def test_a_test_longer_than_service_says_it_is_quieter():
    """100 times longer at 7.5 on the rms is 5.33 dB down."""
    down = m.compress(60.0, exponent=B, convention='rms_exponent',
                      test_duration=6000.0)
    event = _shortened(_steady(duration=60.0), test_duration=6000.0)
    whole = m.synthesize(_mission(_steady(duration=60.0)), 6000.0)
    for made in (down, event, whole):
        said, = (n for n in made.notes if 'below service' in n)
        assert 'longer' in said and '5.3' in said
    asked = m.compress(60.0, exponent=B, convention='rms_exponent',
                       level_db=-3.0)
    assert any('3.00 dB below service' in n for n in asked.notes)
    for made in (m.compress(60.0, exponent=B, convention='rms_exponent',
                            test_duration=60.0),
                 _shortened(_steady(), test_duration=60.0),
                 m.synthesize(_mission(_steady()), 60.0)):
        assert not any('below service' in n for n in made.notes)


def test_an_event_for_replication_is_never_compressed():
    """Whatever is accepted; and a record is not a level to raise."""
    kwargs = {'exponent': B, 'convention': 'rms_exponent', 'q': Q,
              'frequencies': NATURAL, 'test_duration': 5.0,
              'acceptance': m.Acceptance('A. Owner')}
    for route in m.ROUTES:
        marked = m.Event('launch', _spec(), 60.0, steady_gaussian=True,
                         route=route)
        with pytest.raises(ValueError, match='cannot be compressed'):
            m.compress_event(marked, **kwargs)
    with pytest.raises(ValueError, match='kurtosis of .* is over 4'):
        m.compress_event(m.Event('potholes', _noise(10.0, on=0.1)), **kwargs)
    with pytest.raises(ValueError, match='is a time history'):
        m.compress_event(m.Event('road', _noise(10.0)), **kwargs)


# margin, floor and ladder

def test_the_families_of_margin_stay_apart():
    assert {name: each.decibels for name, each in m.MARGINS.items()} == {
        'nasa_acceptance': 0.0, 'nasa_protoflight': 3.0,
        'nasa_qualification': 3.0, 'smc_acceptance': 0.0,
        'smc_protoqualification': 3.0, 'smc_qualification': 6.0,
        'gsfc_acceptance': 0.0, 'gsfc_protoflight': 3.0,
        'gsfc_qualification': 3.0}
    for each in m.MARGINS.values():
        assert each.family in each.reference


def test_a_margin_moves_the_level_and_keeps_the_reading():
    spec = _spec((20.0, 100.0, 2000.0), (LEVEL / 5, LEVEL, LEVEL / 10))
    up = m.with_margin(spec, 'smc_qualification')
    assert np.allclose(up.ordinate, spec.ordinate * 10 ** 0.6)
    assert up.interpolation == 'log_log' and 'SMC-S-016' in up.comment[0]
    lines = Psd(np.arange(100.0), np.ones((1, 100)), response_dof=['1X+'],
                ordinate_dim=[DENSITY])
    raised = m.with_margin(lines, 2.5)
    assert raised.interpolation == 'bin'
    assert raised.area(0) == pytest.approx(lines.area(0) * 10 ** 0.25)
    for wrong in ('qualification', -1.0, float('nan')):
        with pytest.raises(ValueError, match='margin'):
            m.margin(wrong)


def test_a_margin_below_zero_takes_an_acceptance():
    """However it is given: the value of a Margin used to go unread."""
    down = m.Margin('nasa_acceptance', 'acceptance', -6.0, 'x')
    who = m.Acceptance('A. Owner', 'agreed')
    for wrong in (down, -6.0):
        with pytest.raises(ValueError, match='not zero or more'):
            m.margin(wrong)
        with pytest.raises(ValueError, match='not zero or more'):
            m.with_margin(_spec(), wrong)
        lower = m.with_margin(_spec(), wrong, acceptance=who)
        assert np.allclose(lower.ordinate, LEVEL * 10 ** -0.6)
        assert 'accepted by A. Owner (agreed)' in lower.comment[0]
    # a value that is no number is no margin, whoever accepts it
    for broken in (float('nan'), m.Margin('own', 'x', math.inf, 'x')):
        with pytest.raises(ValueError, match='margin'):
            m.margin(broken, who)


def test_two_presets_are_not_stacked():
    once = m.with_margin(_spec(), 'nasa_qualification')
    shortened = _shortened(_steady(data=once), test_duration=600.0).asd
    floored = m.with_floor(once, 'nasa_component').asd
    written = m.synthesize(_mission(_steady(data=once)), 3600.0).asd
    for made in (once, shortened, floored, written):
        for second in ('smc_qualification', 'nasa_protoflight'):
            with pytest.raises(ValueError,
                               match='already carries nasa_qualification'):
                m.with_margin(made, second)
    more = m.with_margin(once, 1.0)
    assert [each.decibels for each in more.margins] == [3.0, 1.0]
    assert 'nasa_qualification' in more.comment[0] and '+1 dB' in more.comment[0]
    assert np.allclose(more.ordinate, LEVEL * 10 ** 0.4)
    with pytest.raises(ValueError, match='already carries'):
        m.with_margin(more, 'smc_qualification')
    # a preset over the user's own value is one preset
    m.with_margin(m.with_margin(_spec(), 1.0), 'smc_qualification')


def test_the_floors_have_their_printed_overall_levels():
    """6.8 and 4.4 g rms as printed, to the digit printed; the third's was
    not recorded."""
    assert m.FLOORS['nasa_component'].grms == pytest.approx(6.8, abs=0.05)
    assert m.FLOORS['gsfc_heavy_component'].grms == pytest.approx(4.4, abs=0.06)


def test_a_floor_governs_where_it_is_higher():
    """A profile of slope one from 0.001 g^2/Hz at 20 Hz against a flat
    0.01: they cross at 200 Hz, and the answer is exact between points."""
    flat = m.Floor('flat', (20.0, 2000.0), (0.01, 0.01), 'a test', 'none')
    rise = _spec((20.0, 2000.0), (0.001 * G ** 2, 0.1 * G ** 2))
    done = m.with_floor(rise, flat)
    ((low, high),) = done.governs
    assert low == pytest.approx(20.0) and high == pytest.approx(200.0)
    read = m.record_at(done.asd, 0, [50.0, 199.0, 400.0]) / G ** 2
    assert np.allclose(read, [0.01, 0.01, 0.02], rtol=1e-9)
    high_up = m.with_floor(_spec((20.0, 2000.0), (G ** 2, G ** 2)), flat)
    assert high_up.governs == ()


def test_a_floor_goes_on_past_a_profile_and_a_profile_past_a_floor():
    flat = m.Floor('flat', (20.0, 2000.0), (0.01, 0.01), 'a test', 'none')
    short = m.with_floor(_spec((50.0, 500.0), (G ** 2, G ** 2)), flat)
    assert np.allclose(m.record_at(short.asd, 0, [30.0, 100.0, 1000.0]),
                       np.array([0.01, 1.0, 0.01]) * G ** 2, rtol=1e-9)
    assert len(short.governs) == 2
    long = m.with_floor(_spec((10.0, 4000.0), (1e-4 * G ** 2,) * 2), flat)
    assert np.allclose(m.record_at(long.asd, 0, [15.0, 100.0, 3000.0]),
                       np.array([1e-4, 0.01, 1e-4]) * G ** 2, rtol=1e-9)
    # the steps' own area is a millionth of nothing
    assert long.asd.area(0) == pytest.approx(
        (1980 * 0.01 + 2010 * 1e-4) * G ** 2, rel=1e-4)


def test_a_floor_on_lines():
    f = np.arange(0.0, 2100.0)
    lines = Psd(f, np.where(f < 500, G ** 2, 0.0)[None], response_dof=['1X+'],
                ordinate_dim=[DENSITY])
    done = m.with_floor(lines, 'gsfc_heavy_component')
    assert done.governs == ((499.5, 2000.5),)
    assert np.allclose(done.asd.ordinate[0, 500:2001], 0.01 * G ** 2)
    few = Psd(f[:1000], lines.ordinate[:, :1000], response_dof=['1X+'],
              ordinate_dim=[DENSITY])
    with pytest.raises(ValueError, match='span the floor'):
        m.with_floor(few, 'gsfc_heavy_component')


def test_the_ladder_lists_each_step_and_its_decibels():
    environment = _spec()
    profile = m.raised(environment, 0.5)
    margined = m.with_margin(profile, 'nasa_qualification')
    event = _steady(data=margined, duration=10 ** 0.75 * 60.0)
    short = m.compress_event(event, exponent=7.5, convention='rms_exponent',
                             q=Q, frequencies=FN, test_duration=60.0).asd
    rows = m.ladder(environment, profile, margined, short)
    assert [row['step'] for row in rows] == [
        'environment limit', 'shaped profile', 'after margin',
        'after duration']
    assert rows[0]['step_db'] is None
    assert [row['step_db'] for row in rows[1:]] == pytest.approx(
        [0.5, 3.0, 2.0])
    assert rows[-1]['total_db'] == pytest.approx(5.5)
    assert rows[0]['grms'] == pytest.approx(math.sqrt(0.04 * 4990.0))
    assert [row['step'] for row in m.ladder(environment, shortened=short)] \
        == ['environment limit', 'after duration']
    with pytest.raises(ValueError, match='starts at'):
        m.ladder(None, profile)


def test_a_spectrum_written_here_says_how_far_it_is_over_the_service_it_stands_for():
    assert m.over_service(_spec()) is None, 'service itself stands for nothing'
    ratio, _where, _level, rms = m.over_service(_shortened(_steady(), level_db=3.0).asd)
    assert ratio == pytest.approx(10.0 ** 0.3) and rms == pytest.approx(10.0 ** 0.15)


@pytest.mark.parametrize('spacing', [12, 24, 48])
def test_a_shortfall_closer_frequencies_do_not_mend_is_not_laid_to_a_narrow_peak(spacing):
    """A flat mission has no peak. What the test lacks is by the end of its band, where the
    level steps within one resonator's band, and it lacks as much at every spacing."""
    f = np.arange(20.0, 2001.0, 5.0)
    flat = Psd(f, np.full((1, f.size), LEVEL), response_dof=['1X+'], ordinate_dim=[DENSITY])
    test = m.synthesize(_mission(_steady(data=flat), frequencies=octave_frequencies(
        20.0, 2000.0, spacing)), 3600.0, acceptance=m.Acceptance('A. Owner'))
    said, = (n for n in test.notes if 'between the natural' in n)
    assert 'narrower' not in said and 'Read the mission' not in said
    assert 'ends at 20 Hz' in said
    # the numbers it gives instead: the shortfall, and the raise that covers it
    k = int(np.argmin(test.between_error_db))
    low = -test.between_error_db[k]
    assert low == pytest.approx(0.6, abs=0.05)
    assert f'A test {low:.2f} dB higher' in said
    higher = m.psd_spectra(m.raised(test.extended, low), b=B, q=Q, duration=3600.0,
                           frequencies=test.between_frequency)
    there = m.mission_spectra(test.mission.profile, b=B, q=Q,
                              frequencies=test.between_frequency)
    assert (higher.fds >= there.fds * (1 - 1e-6)).all()


def test_a_shortfall_closer_frequencies_do_mend_says_so_and_they_do():
    """At a third of an octave the upper edge of a flat mission falls between two of them."""
    f = np.arange(20.0, 2001.0, 5.0)
    flat = Psd(f, np.full((1, f.size), LEVEL), response_dof=['1X+'], ordinate_dim=[DENSITY])
    missed = []
    for spacing in (3, 12):
        test = m.synthesize(_mission(_steady(data=flat), frequencies=octave_frequencies(
            20.0, 2000.0, spacing)), 3600.0, acceptance=m.Acceptance('A. Owner'))
        missed.append(-test.between_error_db.min())
        said, = (n for n in test.notes if 'between the natural' in n)
        assert ('closer natural frequencies' in said) == (spacing == 3)
    assert missed[1] < 0.6 * missed[0]
