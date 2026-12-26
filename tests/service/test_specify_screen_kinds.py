"""What Screen asks of a record by what it is of: which checks are made of each kind of event, how
the steady-level test allows for how many records are tested, and a pair of channels told apart by
name."""

from __future__ import annotations

import re
from statistics import NormalDist

import numpy as np
import pytest

from hertzforge.core import screen_record as kept
from hertzforge.core import screening
from hertzforge.core.derivation import open_findings
from hertzforge.service.protocol import ProtocolError

from .test_environment_ops import run
from .test_specify_screen import RATE, REDUCE, SCREEN, act, history, life, noise

NAME = 'Flight Screened'
#: what a record of each kind of event is screened as, and whether it is averaged over its whole
#: length, which is all that a steady level and a number of averages are asked for
KINDS = {'random': ('random', True), 'random_and_tones': ('random', True),
         'sine': ('sweep', False), 'shock': ('shock', False), 'replication': ('waveform', False)}


def growing(seconds=8):
    """Two channels far too short for a spectrum, whose level grows fourfold, with a spike and a
    gap in the first."""
    x = noise(2, seconds)
    x *= np.linspace(1.0, 4.0, x.shape[1])
    x[0, 900] = 90.0
    x[0, 1500:1540] = np.nan
    return x


def found(p, name=NAME):
    return kept.screen_of(p[name])['findings']


@pytest.mark.parametrize('kind', KINDS)
def test_each_kind_of_event_is_asked_only_what_its_record_is_for(kind):
    signal, averaged = KINDS[kind]
    p = life({'Flight': history(growing())}, kind=kind)
    run(p, SCREEN, derivation='Record')
    assert kept.screen_of(p[NAME])['signal'] == signal
    kinds = {each['kind'] for each in found(p)}
    assert kinds >= {'missing'}, 'what is missing matters to every kind'
    assert ('unsteady' in kinds, 'few_averages' in kinds) == (averaged, averaged)
    if kind in ('random', 'random_and_tones', 'replication'):
        assert 'spike' in kinds


def test_a_waveform_to_replicate_is_not_held_for_its_averages():
    p = life({'Flight': history(noise(2, 8))}, kind='replication')
    run(p, SCREEN, derivation='Record')
    blocks = [each.kind for each in open_findings(
        p, p['Record'], p['Life'], p['Life'].event('Cruise')) if each.severity == 'blocks']
    assert not {'few_averages', 'unsteady'} & set(blocks)
    # and a person can say that a record is one
    run(p, SCREEN, derivation='Record', signal='random')
    assert 'few_averages' in {each['kind'] for each in found(p)}


# ---- the steady level of many records -------------------------------------------------------


def test_steady_data_raises_the_finding_in_one_derivation_of_twenty():
    """Many derivations of 24 steady channel records each, by the test the screen makes."""
    r = np.random.default_rng(20)
    pieces, channels, times = 30, 24, 3000
    levels = r.standard_normal((times, channels, pieces))
    mean, variance = screening.reverse_arrangements_moments(pieces)
    count = np.zeros((times, channels))
    for k in range(pieces - 1):
        count += (levels[:, :, k:k + 1] > levels[:, :, k + 1:]).sum(axis=2)
    z = np.abs(count - mean) / np.sqrt(variance)

    def share(alpha):
        return float((z > NormalDist().inv_cdf(1.0 - alpha / 2.0)).any(axis=1).mean())

    assert share(screening.steady_significance(pieces)) > 0.6, 'each at its own level'
    assert share(screening.steady_together(pieces, channels)) == pytest.approx(0.05, abs=0.02)


def test_steady_records_are_screened_with_no_finding_in_nineteen_of_twenty():
    """The same through the check itself, on samples."""
    raised = 0
    for seed in range(60):
        x = np.random.default_rng(seed).standard_normal((12, 40 * 256))
        said = screening.check_steady(history(x, rate=256), tests=12)
        raised += any(each.kind == 'unsteady' for each in said.findings)
    assert raised <= 8            # 3 expected; over 8 comes once in 300 such draws


def test_the_finding_says_how_many_records_were_tested():
    """All of the event together, those screened by another step among them."""
    p = life({'Flight': history(growing(40)), 'Flight 2': history(noise(3, 40, 7))})
    run(p, SCREEN, source='Flight', derivation='Record')
    said = next(each for each in found(p) if each['kind'] == 'unsteady')
    assert said['details']['facts']['tests'] == 5
    assert '5 channel records were tested' in said['effect']
    assert said['details']['facts']['significance'] == pytest.approx(1 - 0.95 ** 0.2, rel=1e-3)
    assert p['Record'].steps[-1]['quality'][0]['steady_tests'] == 5
    run(p, 'project.replay_derivation', derivation='Record')


# ---- a pair, by name ------------------------------------------------------------------------


def paired():
    x = noise(1, 60)[0]
    return np.vstack([x[10:-10], x[5:-15], noise(1, 60, 9)[0][10:-10]])


@pytest.mark.parametrize('typed', ['1Z+, 2Z+', '1Z+ 2Z+', '1Z+,2Z+', '1 2', '1, 2', '1-2'])
def test_the_pair_is_named_as_the_record_names_it(typed):
    p = life({'Flight': history(paired())})
    run(p, SCREEN, derivation='Record', shared=typed)
    (skew,) = [each for each in found(p) if each['kind'] == 'skew']
    assert skew['channel_name'] == '2Z+'


@pytest.mark.parametrize('typed', ['1Z+, 9Z+', '1Z+', '1Z+, 1Z+', 'Deck, Bay'])
def test_a_pair_that_is_not_there_is_refused_with_the_names_there_are(typed):
    p = life({'Flight': history(paired())})
    with pytest.raises(ProtocolError, match=re.escape('1Z+, 2Z+, 3Z+')):
        run(p, SCREEN, derivation='Record', shared=typed)


def test_a_pair_with_no_shared_signal_is_one_finding_that_asks_for_another():
    p = life({'Flight': history(paired())})
    run(p, SCREEN, derivation='Record', shared='1Z+, 3Z+')
    (said,) = [each for each in open_findings(
        p, p['Record'], p['Life'], p['Life'].event('Cruise')) if each.kind == 'not_checked']
    assert said.action.startswith('Name another pair') and 'Apply Action' not in said.action
    assert 'Leave the channel out' not in said.action
    with pytest.raises(ProtocolError):
        act(p, 'not_checked', 'reject_channel')


# ---- a skew that drifts ---------------------------------------------------------------------


def drifting():
    """One signal of many tones, and the same on a clock that loses a millisecond a second."""
    r = np.random.default_rng(4)
    f, phase = r.uniform(5.0, 120.0, 300), r.uniform(0.0, 6.28, 300)
    t = np.arange(60 * RATE) / RATE
    x = np.zeros((2, t.size))
    for each, start in zip(f, phase, strict=True):
        for row, clock in enumerate((1.0, 0.99999)):
            x[row] += np.sin(2.0 * np.pi * each * clock * (t + 0.003 * row) + start)
    return x


def waits(p, kind):
    return [each for each in open_findings(p, p['Record'], p['Life'], p['Life'].event('Cruise'))
            if each.kind == kind]


def test_aligning_a_skew_that_drifts_leaves_the_drift_to_settle():
    p = life({'Flight': history(drifting())})
    run(p, SCREEN, derivation='Record', shared='1Z+, 2Z+')
    assert {'skew', 'drift'} <= {each['kind'] for each in found(p)}
    act(p, 'skew', 'align')
    assert 'by the mean skew' in p['Record'].steps[-1]['note']
    assert not waits(p, 'skew')
    (still,) = waits(p, 'drift')
    assert still.accepts and 'drop the cross terms' in still.action
    with pytest.raises(ProtocolError):
        act(p, 'drift', 'align')
    run(p, REDUCE, source=NAME, derivation='Record', spectrum='matrix')
    said = str([entry.get('notes') for entry in p['Record'].steps[-1]['quality']])
    assert 'though the time between the two changes along the record' in said


def test_two_recorders_read_as_independent_have_no_cross_terms():
    p = life({'Flight': history(drifting())})
    run(p, SCREEN, derivation='Record', shared='1Z+, 2Z+')
    act(p, 'skew', 'align')
    act(p, 'drift', 'drop_cross_terms')
    with pytest.raises(ProtocolError, match='cross terms of Flight Screened were dropped'):
        run(p, REDUCE, source=NAME, derivation='Record', spectrum='matrix')
    run(p, REDUCE, source=NAME, derivation='Record', spectrum='density')
    assert not waits(p, 'drift')
