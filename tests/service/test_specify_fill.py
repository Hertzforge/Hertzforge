"""What a repair at Screen leaves to look at: straight lines across gaps, a skew taken out where no
drift could be told, a gap on a shock's peak, and losses that took the loud part of a record."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import screen_record as kept
from hertzforge.core import screening
from hertzforge.core.derivation import open_findings
from hertzforge.core.shocks import Shock
from hertzforge.service.protocol import ProtocolError

from .test_environment_ops import run
from .test_specify_screen import (
    APPLY,
    RATE,
    REDUCE,
    SCREEN,
    act,
    damped_gauges,
    history,
    life,
    noise,
    pulses,
)

NAME = 'Flight Screened'


def found_by(p, step=-1):
    return [each for entry in p['Record'].steps[step].get('quality', ())
            for each in entry.get('findings', ())]


def listed(p, kind):
    return [each for each in open_findings(p, p['Record'], p['Life'], p['Life'].event('Cruise'))
            if each.kind == kind]


def spiked(seconds=80, quiet=True):
    """Two spikes on a channel that is quiet under 60 Hz, and three missing values."""
    x = noise(1, seconds)[0]
    if quiet:
        f = np.fft.rfftfreq(x.size, 1.0 / RATE)
        x = np.fft.irfft(np.fft.rfft(x) * np.where(f < 60.0, 1e-3, 1.0), x.size)
    x = x / x.std()
    x[[8000, 20000]] = 60.0
    x[30000:30003] = np.nan
    p = life({'Flight': history(x[None])})
    run(p, SCREEN, derivation='Record')
    return p


def test_a_line_across_a_few_samples_is_no_finding():
    p = spiked()
    act(p, 'missing', 'interpolate')
    assert not found_by(p)


def test_a_wide_line_is_a_finding_on_the_step_and_screening_afresh_clears_it():
    p = spiked()
    views = act(p, 'spike', 'interpolate', widen=8)
    (said,) = found_by(p)
    facts = said['details']['facts']
    assert (said['kind'], said['severity'], said['record_name']) == ('gaps_filled', 'look', NAME)
    assert (facts['gaps'], facts['longest_s']) == (2, pytest.approx(17 / RATE))
    assert facts['largest_db'] > 1.0 and facts['compared_hz'][1] < 64.0
    (table,) = [view for view in views if view.get('title') == 'Found while repairing']
    assert table['rows'][0][0].startswith('Gaps filled with a straight line')
    (still,) = listed(p, 'gaps_filled')
    assert still.clearing == ('Leave out every frame the marked samples touch and do step 2 again '
                              'without the line, or accept it as it is')
    # a later line in the same channel is told with those before it, once
    act(p, 'missing', 'interpolate')
    (later,) = found_by(p)
    assert later['details']['facts']['gaps'] == 3
    (still,) = listed(p, 'gaps_filled')
    assert still.step == 2
    run(p, SCREEN, derivation='Record', afresh=True)
    assert not listed(p, 'gaps_filled')


def test_a_finding_of_a_line_is_accepted_by_name():
    p = spiked()
    act(p, 'spike', 'interpolate', widen=8)
    (still,) = listed(p, 'gaps_filled')
    run(p, 'project.accept_derivation_finding', derivation='Record', finding=still.finding,
        by='A. Person', text='The low end is not used')
    assert not listed(p, 'gaps_filled')


def scattered(seconds=40):
    x = noise(1, seconds)
    lost = np.arange(100, x.shape[1] - 10, 90)
    x[0, lost] = np.nan
    return life({'Flight': history(x)}), lost.size


def test_single_samples_lost_everywhere_are_filled_and_the_share_is_a_finding():
    p, count = scattered()
    run(p, SCREEN, derivation='Record')
    (few,) = [each for each in kept.screen_of(p[NAME])['findings']
              if each['kind'] == 'few_averages']
    assert few['details']['facts']['short_gaps'] == count
    assert 'which a straight line drawn at Screen is for' in few['effect']
    with pytest.raises(ProtocolError, match='is whole in 1Z.*a straight line drawn at Screen'):
        run(p, REDUCE, derivation='Record', spectrum='density')
    act(p, 'missing', 'interpolate')
    (said,) = found_by(p)
    assert said['measured'] == pytest.approx(100.0 / 90.0, rel=0.02)
    assert 'too few whole frames remain to measure it' in said['effect']
    run(p, REDUCE, derivation='Record', spectrum='density')


# ---- a skew and its drift -------------------------------------------------------------------


def late_pair(monkeypatch, wrong=True):
    x = noise(1, 60)[0]
    if wrong:
        right = screening._drift_of
        monkeypatch.setattr(screening, '_drift_of', lambda *given: (
            right(*given)[0] + 1e-3, *right(*given)[1:]))
    p = life({'Flight': history(np.vstack([x[10:-10], x[5:-15]]))})
    run(p, SCREEN, derivation='Record', shared='1 2')
    return p, x


def test_a_drift_that_was_rejected_is_not_applied_and_the_step_says_so(monkeypatch):
    p, x = late_pair(monkeypatch)
    kinds = [each['kind'] for each in kept.screen_of(p[NAME])['findings']]
    assert {'skew', 'drift_not_determined'} <= set(kinds)
    act(p, 'skew', 'align')
    (said,) = found_by(p)
    assert said['kind'] == 'drift_not_determined' and said['severity'] == 'look'
    assert 'moved by the skew alone' in p['Record'].steps[-1]['note']
    moved = p[NAME].ordinate[1]
    good = np.isfinite(moved)
    good[:100] = good[-100:] = False
    # every sample by the same five, at both ends alike
    assert np.allclose(moved[good], x[10:-10][good], atol=0.02)
    (still,) = listed(p, 'drift_not_determined')
    assert still.accepts


def test_a_drift_that_was_read_leaves_nothing_to_look_at(monkeypatch):
    p, _x = late_pair(monkeypatch, wrong=False)
    act(p, 'skew', 'align')
    assert not found_by(p)
    assert 'moved by the skew alone' in p['Record'].steps[-1]['note']


def test_a_skew_that_could_not_be_told_is_not_aligned_by():
    p = life({'Flight': damped_gauges()})
    views = run(p, SCREEN, derivation='Record', shared='1 2')
    (row,) = [dict(zip(view['columns'], row, strict=True)) for view in views
              if view.get('title') == f'Found in {NAME}' for row in view['rows']
              if row[1].startswith('Skew between')]
    assert row['Measured'] == 'Not determined' and 'nan' not in ' '.join(row.values()).lower()
    held = kept.screen_of(p[NAME])['findings']
    number = next(k for k, each in enumerate(held, 1) if each['kind'] == 'skew_not_determined')
    before = p[NAME].ordinate.copy()
    with pytest.raises(ProtocolError, match='was not moved: the skew was not determined'):
        run(p, APPLY, derivation='Record', data=NAME, findings=str(number), action='align')
    assert np.array_equal(p[NAME].ordinate, before, equal_nan=True)
    # and the cross terms made with it say so
    run(p, REDUCE, derivation='Record', spectrum='matrix')
    (still,) = listed(p, 'skew_not_determined')
    assert still.accepts and still.severity == 'look'


# ---- a shock --------------------------------------------------------------------------------


def test_a_gap_of_two_periods_on_a_shock_s_peak_is_refused_in_words():
    h = pulses()
    at = int(np.argmax(np.abs(h.ordinate[0, :6000])))
    h.ordinate[0, at - 20:at + 20] = np.nan
    p = life({'Flight': h}, kind='shock')
    run(p, SCREEN, derivation='Record')
    with pytest.raises(ProtocolError, match='they stay masked'):
        act(p, 'missing', 'interpolate')
    with pytest.raises(ProtocolError, match='half a period of the dominant'):
        run(p, 'project.condition_shocks', source='Flight', salvage='Flight event 1, 1Z+',
            derivation='Record')
    run(p, REDUCE, derivation='Record')
    (said,) = [each for each in found_by(p) if each['kind'] == 'gap_in_pulse']
    assert 'It cannot be filled' in said['effect'] and not said['actions']


def slow_pulse():
    """A 20 Hz pulse at 10,240 samples a second with ten samples lost in its tail."""
    t = np.arange(20480) / 10240.0
    x = np.zeros((1, t.size))
    after = t >= 0.5
    x[0, after] = 300.0 * np.exp(-12.0 * (t[after] - 0.5)) * np.sin(
        2.0 * np.pi * 20.0 * (t[after] - 0.5))
    x[0] += 1e-2 * np.random.default_rng(2).standard_normal(t.size)
    x[0, 8000:8010] = np.nan
    h = history(x, rate=10240)
    h.shocks = (Shock(0.4, 1.4),)
    return h


def test_a_line_in_a_shock_says_that_nothing_measures_it():
    p = life({'Flight': slow_pulse()}, kind='shock')
    run(p, 'project.condition_shocks', source='Flight', salvage='Flight event 1, 1Z+',
        derivation='Record')
    (said,) = found_by(p)
    assert (said['kind'], said['record_name'], said['channel_name']) == (
        'gaps_filled', 'Flight', '1Z+')
    assert 'too few whole frames' in said['effect']
    assert said['details']['facts'] == {'gaps': 1, 'longest_s': pytest.approx(10 / 10240)}


# ---- losses ---------------------------------------------------------------------------------


def bursts(follow=True, seconds=80):
    """Two channels that both lose a fifth of the time, in the loud part or anywhere."""
    x = noise(2, seconds)
    loud = np.zeros(x.shape[1], bool)
    for k in range(8):
        loud[k * 5120 + 1000:k * 5120 + 1000 + 1400] = True
    x[:, loud] *= 3.0 if follow else 1.0
    for k in range(8):
        x[:, k * 5120 + 1200:k * 5120 + 2100] = np.nan
    return life({'Flight': history(x)})


def test_losses_that_took_the_loud_part_are_a_finding():
    p = bursts()
    run(p, SCREEN, derivation='Record')
    run(p, REDUCE, derivation='Record')
    (said,) = [each for each in found_by(p) if each['kind'] == 'losses_follow_level']
    facts = said['details']['facts']
    assert said['measured'] > 1.0 and said['limit'] == 1.0 and said['severity'] == 'look'
    assert 'Flight Screened reads 2.5 dB low or more' in said['details']['sheet']
    assert facts['every_channel_at_once'] and facts['channels'] == ['1Z+', '2Z+']
    assert 0.15 < facts['share_left_out'] < 0.5
    assert said['measure'] == 'low over the whole band, or more' and facts['louder_db'] > 3.0
    assert 'so the spectrum reads low' in said['effect']
    assert 'Every channel lost the same samples' in said['effect']


def test_losses_are_said_once_with_what_really_answers_them():
    p = bursts()
    for name, seed in (('Clean', 1), ('Clean 2', 5)):
        p.add(name, history(noise(2, 80, seed)))
    run(p, SCREEN, source='Flight', derivation='Record')

    def lost(**more):
        run(p, REDUCE, source=NAME, derivation='Record', **more)
        return listed(p, 'losses_follow_level')

    (said,) = lost()
    assert said.severity == 'look' and said.accepts and 'Add records' not in said.action
    assert 'do not bring that back' in said.effect
    notes = [note for entry in p['Record'].steps[-1]['quality'] for note in entry.get('notes', ())]
    assert not [note for note in notes if note.startswith(screening.LOUDER_LEFT_OUT)]
    # more records leave it as it is, as it says
    assert lost(more='Clean\nClean 2')
    # leaving the record out is done at Screen, on any finding of it, and answers it
    act(p, 'missing', 'reject_record')
    with pytest.raises(ProtocolError, match='left out'):
        lost()


def test_losses_that_have_nothing_to_do_with_the_level_are_not():
    p = bursts(follow=False)
    run(p, SCREEN, derivation='Record')
    run(p, REDUCE, derivation='Record')
    assert not [each for each in found_by(p) if each['kind'] == 'losses_follow_level']
