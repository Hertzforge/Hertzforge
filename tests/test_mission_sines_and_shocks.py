"""The damage of a sine and of a shock in a mission, against answers worked out here from the
equation of motion: the closed form of a resonator started from rest, the same equation integrated
step by step, and a count of cycles written apart from the package's own."""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from scipy.integrate import solve_ivp

from hertzforge.core import mission as m
from hertzforge.core.data import TimeHistory
from hertzforge.core.fatigue import history_spectra

RATE = 20000.0


def history(values):
    values = np.asarray(values, dtype=float)
    return TimeHistory(np.arange(values.size) / RATE, values[None], response_dof=['1Z+'],
                       ordinate_dim=['acceleration'])


def counted(response, b):
    """The damage of a response by the three-point rainflow count: a range is closed once the one
    after it is as large, and it is half a cycle where it holds the start of what is left."""
    turns = np.flatnonzero(np.diff(np.sign(np.diff(response)))) + 1
    left, damage = [], 0.0
    for point in (response[0], *response[turns], response[-1]):
        left.append(point)
        while len(left) >= 3 and abs(left[-1] - left[-2]) >= abs(left[-2] - left[-3]):
            spent = (abs(left[-2] - left[-3]) / 2.0) ** b
            if len(left) == 3:
                damage += spent / 2.0
                left.pop(0)
            else:
                damage += spent
                del left[-3:-1]
    return damage + sum((abs(y - x) / 2.0) ** b / 2.0
                        for x, y in itertools.pairwise(left))


def from_rest(t, amplitude, f, fn, q):
    """The response to a sine that starts at t = 0: the steady part, and the decaying one that
    makes the motion and its rate zero there."""
    r = f / fn
    steady = amplitude / (1.0 - r * r + 1j * r / q)     # times exp(j w t), its imaginary part
    decay, turn = math.pi * fn / q, 2.0 * math.pi * fn * math.sqrt(1.0 - 0.25 / q ** 2)
    start, rate = steady.imag, (2j * math.pi * f * steady).imag
    return ((steady * np.exp(2j * np.pi * f * t)).imag
            - np.exp(-decay * t) * (start * np.cos(turn * t)
                                    + (rate + decay * start) / turn * np.sin(turn * t)))


@pytest.mark.parametrize(('b', 'q'), [(4.0, 10.0), (8.0, 10.0), (8.0, 25.0)])
def test_the_damage_and_the_peak_of_a_sine_are_those_of_the_equation_of_motion(b, q):
    rng = np.random.default_rng(31)
    f, amplitude = float(rng.uniform(90.0, 130.0)), float(rng.uniform(5.0, 20.0))
    t = np.arange(int(20.0 * RATE)) / RATE
    natural = np.array([20.0, 60.0, f, 250.0, 700.0])
    event = m.Event('hum', history(amplitude * np.sin(2.0 * np.pi * f * t)), occurrences=30.0)
    read = m.mission_spectra(event, b=b, q=q, frequencies=natural)
    own = [from_rest(t, amplitude, f, each, q) for each in natural]
    assert read.fds == pytest.approx([30.0 * counted(y, b) for y in own], rel=0.03)
    assert read.ers == pytest.approx([np.abs(y).max() for y in own], rel=0.005)
    # where the start has died away it is so many cycles of one amplitude
    steady = amplitude / math.hypot(0.0, 1.0 / q)
    assert read.fds[2] == pytest.approx(600.0 * f * steady ** b, rel=0.02)


def shock(seconds, peak=300.0, width=0.011):
    t = np.arange(int(seconds * RATE)) / RATE
    return history(np.where(t <= width, peak * np.sin(np.pi * t / width), 0.0))


def response_to_a_shock(fn, q, seconds, peak=300.0, width=0.011):
    w = 2.0 * math.pi * fn
    y, out = np.zeros(2), []
    # the pulse and the quiet after it apart: the corner between them is no smooth input
    for start, end in ((0.0, width), (width, seconds)):
        def rate(t, y, end=end):
            push = peak * math.sin(math.pi * t / width) if end == width else 0.0
            return [y[1], w * w * (push - y[0]) - w / q * y[1]]
        t = np.linspace(start, end, max(int((end - start) * fn * 400), 400))
        held = solve_ivp(rate, (start, end), y, method='DOP853', t_eval=t, rtol=1e-9, atol=1e-9)
        y = held.y[:, -1]
        out.append(held.y[0])
    return np.concatenate([out[0], out[1][1:]])


@pytest.mark.parametrize('b', [4.0, 8.0])
def test_the_damage_and_the_peak_of_a_shock_are_those_of_the_equation_of_motion(b):
    natural, who = np.array([45.0, 100.0, 400.0]), m.Acceptance('A reviewer', 'a check')
    event = m.Event('drop', shock(4.0), occurrences=50.0)
    read = m.mission_spectra(event, b=b, q=10.0, frequencies=natural, acceptances={'drop': who})
    own = [response_to_a_shock(each, 10.0, 4.0) for each in natural]
    assert read.ers == pytest.approx([np.abs(y).max() for y in own], rel=0.01)
    assert read.fds == pytest.approx([50.0 * counted(y, b) for y in own], rel=0.05)


def test_a_sine_and_a_shock_in_series_add_and_the_larger_peak_stands():
    natural = np.array([45.0, 100.0, 400.0])
    t = np.arange(int(4.0 * RATE)) / RATE
    hum = m.Event('hum', history(40.0 * np.sin(2.0 * np.pi * 100.0 * t)), duration=60.0)
    drop = m.Event('drop', shock(4.0), occurrences=50.0)
    who = {'drop': m.Acceptance('A reviewer', 'a check')}
    settings = {'b': 6.0, 'q': 10.0, 'frequencies': natural}
    one = m.mission_spectra(hum, **settings)
    other = m.mission_spectra(drop, **settings, acceptances=who)
    both = m.mission_spectra(m.Series('life', (hum, drop)), **settings, acceptances=who)
    assert both.fds == pytest.approx(one.fds + other.fds, rel=1e-12)
    assert both.ers == pytest.approx(np.maximum(one.ers, other.ers), rel=1e-12)
    # and the shock is out of it, damage and peak, until someone accepts it
    held = m.mission_spectra(m.Series('life', (hum, drop)), **settings)
    assert [each.event.name for each in held.held_out] == ['drop']
    assert held.fds == pytest.approx(one.fds, rel=1e-12)


@pytest.mark.parametrize('offset', [0.0, 60.0, -500.0])
@pytest.mark.parametrize('seconds', [0.03, 0.05, 0.1, 0.5, 2.0])
def test_the_peak_of_a_pulse_does_not_hang_on_how_long_its_record_is(seconds, offset):
    """A pulse's own mean is 14 percent of its peak in a twentieth of a second. What is taken off
    is the level the record rests at, so an offset of the sensor goes and the pulse stays."""
    natural, record = np.array([45.0, 100.0, 400.0]), shock(seconds)
    event = m.Event('drop', history(record.ordinate[0] + offset))
    who = {} if m.held_reason(event) is None else {'drop': m.Acceptance('A reviewer', 'a check')}
    read = m.mission_spectra(event, b=8.0, q=10.0, frequencies=natural, acceptances=who)
    own = [np.abs(response_to_a_shock(each, 10.0, 4.0)).max() for each in natural]
    assert read.ers == pytest.approx(own, rel=0.01)
    assert any('rests at' in note for note in read.notes)


def test_a_pulse_over_a_noisy_floor_keeps_its_mean():
    """The floor is a tenth of the peak, too rough for the record to be at rest. The samples of
    the pulse move the median by a seventh of the floor, 1.4 percent of the peak."""
    clean = shock(0.1).ordinate[0]
    floor = np.random.default_rng(4).normal(0.0, 30.0, clean.size)
    who = {'drop': m.Acceptance('A reviewer', 'a check')}
    read = m.mission_spectra(m.Event('drop', history(clean + floor + 60.0)), b=8.0, q=10.0,
                             frequencies=[45.0], acceptances=who)
    want = history_spectra(history(clean + floor), b=8.0, q=10.0, frequencies=[45.0], rest=0.0)
    assert read.ers == pytest.approx(want.ers, rel=0.02)


def filled(fill, offset=60.0, at=0.5, width=0.011, peak=300.0):
    """A half sine over a share `fill` of its record, `at` of the quiet before it, on an offset."""
    seconds = width / fill
    start = at * (seconds - width)
    t = np.arange(round(seconds * RATE)) / RATE - start
    return history(offset + np.where((t >= 0.0) & (t <= width),
                                     peak * np.sin(np.pi * t / width), 0.0))


def peak_of(record, rest):
    """The peak response at 400 Hz, rung out inside the pulse, with this level taken off."""
    return history_spectra(record, b=6.0, q=5.0, frequencies=[400.0], rest=rest).ers


@pytest.mark.parametrize('stated', [None, 60.0])
@pytest.mark.parametrize('at', [0.0, 0.5, 1.0])
@pytest.mark.parametrize('fill', [0.6, 0.9])
def test_a_pulse_that_fills_most_of_its_record_is_read_from_its_quiet_end(fill, at, stated):
    record = filled(fill, at=at)
    read = m.mission_spectra(m.Event('drop', record, rest=stated), b=6.0, q=5.0,
                             frequencies=[400.0])
    assert read.ers == pytest.approx(peak_of(record, 60.0), rel=0.01)
    assert not any(each.kind == 'rest_level_not_found' for each in read.findings)


def test_a_pulse_with_no_quiet_about_it_says_what_was_assumed_until_the_level_is_stated():
    record = filled(1.0)
    read = m.mission_spectra(m.Event('drop', record), b=6.0, q=5.0, frequencies=[400.0])
    said, = (each for each in read.findings if each.kind == 'rest_level_not_found')
    assert said.title == 'Rest level not found in the record' and said.record_name == 'drop'
    assert said.severity == 'look' and 'start or end is quiet' in said.effect
    assert 'Its mean was taken' in said.effect and 'State the level it rests at' in said.effect
    # the mean of a half sine is 2/pi of its peak
    assert said.details['low_by'] == pytest.approx(2.0 / np.pi, rel=0.01)
    assert '64 percent low' in said.effect
    # the peak that was read is low by no more than was said
    true = peak_of(record, 60.0)
    assert 1.0 - said.details['low_by'] < (read.ers / true)[0] < 0.9
    stated = m.mission_spectra(m.Event('drop', record, rest=60.0), b=6.0, q=5.0,
                               frequencies=[400.0])
    assert stated.ers == pytest.approx(true, rel=1e-12)
    assert not any(each.kind == 'rest_level_not_found' for each in stated.findings)


def test_vibration_is_not_taken_for_a_pulse():
    t = np.arange(int(0.2 * RATE)) / RATE
    rng = np.random.default_rng(12)
    for values in (np.sin(2.0 * np.pi * 50.0 * t), rng.normal(0.0, 1.0, t.size) + 3.0):
        event = m.Event('road', history(values))
        assert m.rest_of(event) == m.Rest()
        assert m.mission_spectra(event, b=4.0, q=10.0, frequencies=[100.0]).findings == ()


def test_a_level_of_rest_is_a_number_and_of_a_time_history():
    with pytest.raises(ValueError, match='finite number'):
        m.Event('drop', filled(0.6), rest=float('nan'))
    from hertzforge.core.data import Psd

    spectrum = Psd(np.array([10.0, 1000.0]), np.ones((1, 2)), response_dof=['1Z+'],
                   ordinate_dim=['acceleration**2/frequency'])
    with pytest.raises(ValueError, match='no level it rests at'):
        m.Event('drop', spectrum, 10.0, steady_gaussian=True, rest=0.0)


@pytest.mark.parametrize(('seconds', 'cut'), [(0.1, True), (2.0, False)])
def test_ringing_cut_off_by_the_end_of_the_record_is_said(seconds, cut):
    """At 45 Hz and a Q of 25 the ringing falls to a quarter in 11 cycles, 0.25 s."""
    who = {'drop': m.Acceptance('A reviewer', 'a check')}
    settings = {'b': 4.0, 'q': 25.0, 'frequencies': [45.0, 1000.0], 'acceptances': who}
    read = m.mission_spectra(m.Event('drop', shock(seconds)), **settings)
    found = [each for each in read.findings if each.kind == 'ends_while_ringing']
    assert len(found) == cut
    whole = m.mission_spectra(m.Event('drop', shock(4.0)), **settings)
    if cut:
        assert found[0].title == 'Record ends while the response is still ringing'
        assert found[0].severity == 'note' and 'lower bound' in found[0].effect
        assert found[0].bands == ((45.0, 45.0),) and found[0].measured > found[0].limit == 25.0
        assert read.fds[0] < 0.9 * whole.fds[0]
    else:
        assert read.fds == pytest.approx(whole.fds, rel=0.05)


def test_the_closed_form_of_a_pulse_reads_it_leveled_as_the_count_does():
    natural = np.array([100.0, 400.0])
    plain, moved = (m.closed_form_gap(m.Event('drop', history(shock(1.0).ordinate[0] + offset)),
                                      b=4.0, q=10.0, frequencies=natural)
                    for offset in (0.0, 60.0))
    assert moved.counted.fds == pytest.approx(plain.counted.fds, rel=1e-9)
    assert moved.closed.fds == pytest.approx(plain.closed.fds, rel=1e-9)


def test_steady_vibration_is_leveled_to_its_mean_as_before():
    """The numbers of a caller that names no level of rest, and of a mission's steady event, are
    those of the record with its mean taken off by hand."""
    values = np.random.default_rng(8).normal(0.0, 10.0, int(4.0 * RATE)) + 3.0
    natural = [50.0, 200.0]
    want = history_spectra(history(values - values.mean()), b=6.0, q=10.0, frequencies=natural,
                           rest=0.0)
    alone = history_spectra(history(values), b=6.0, q=10.0, frequencies=natural)
    flown = m.mission_spectra(m.Event('road', history(values)), b=6.0, q=10.0,
                              frequencies=natural)
    for read in (alone, flown):
        assert read.fds == pytest.approx(want.fds, rel=1e-12)
        assert read.ers == pytest.approx(want.ers, rel=1e-12)
    assert any('leveled to its mean' in note for note in alone.notes)
