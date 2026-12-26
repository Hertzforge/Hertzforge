"""A record of which Screen Data left the lesser part, such as one gated to nothing between its
bursts, is not taken for a steady one: every step that reads a statistic from what is left says how
much of it was masked, and says nothing of a record with a short gap."""

from __future__ import annotations

import pytest

from hertzforge.core.specify_findings import SpecifyFinding

from .test_specify_masked_samples import ASKED, BEHIND, GAP, project_of, run
from .test_specify_random import words

#: seconds masked of 40 on the first channel: 28 of them, and 2
MOST, LITTLE = (6.0, 34.0), (22.0, 24.0)
#: the operations that read a statistic of a screened random record
READ = ('reduce_data', 'find_tones', 'lift_tones', 'life_damage', 'suggest_test_track')
#: what the finding says and no other does
SAID = 'make each burst an event of its own'


def said(op_id, gap):
    p = project_of('random', 0.0, gap)
    if op_id == 'find_tones':
        given = {'source': 'Run Screened', 'derivation': 'Record'}
    else:
        given = {**ASKED, **BEHIND}[op_id][0][1]
    if op_id == 'life_damage':              # which reads the PSD made of it, and its kurtosis
        before = set(p)
        run(p, 'reduce_data', **ASKED['reduce_data'][0][1])
        spectrum = next(name for name in p if name not in before and type(p[name]).__name__ == 'Psd')
        given = {**given, 'spectra': spectrum, 'keep': True}
    views = run(p, op_id, **given)
    step = p['Record'].steps[-1]
    held = [each for entry in step['quality'] for each in entry.get('findings', ())
            if each['kind'] == 'mostly_masked'] if step['operation'] == f'project.{op_id}' else []
    return words(views), held


@pytest.mark.parametrize('op_id', READ)
def test_a_statistic_of_the_lesser_part_of_a_record_says_so(op_id):
    text, held = said(op_id, MOST)
    assert SAID in text or held
    if op_id != 'suggest_test_track':       # which records no step
        assert held and held[0]['measured'] == pytest.approx(70.0, abs=0.5)
        assert SpecifyFinding.from_dict(held[0]).record_name == 'Run Screened'


@pytest.mark.parametrize('op_id', READ)
def test_a_record_with_a_short_gap_does_not(op_id):
    text, held = said(op_id, LITTLE)
    assert SAID not in text and not held


#: the window of the second shock is 23.4 to 23.9 s, and the sweep runs from 4 to 33.4 s
WINDOW = {'source': 'Run Screened', 'low': 5.0, 'high': 200.0, 'per_octave': '6'}
SWEEP = {'source': 'Run Screened', 'derivation': 'Record', 'channel': '1Z+', 'low_hz': 10.0,
         'high_hz': 300.0, 'rate': '10 oct/min'}


def held_of(kind, op_id, given, gap):
    p = project_of(kind, 0.0, gap)
    text = words(run(p, op_id, **given))
    step = p['Record'].steps[-1]
    held = [SpecifyFinding.from_dict(each) for entry in step['quality']
            for each in entry.get('findings', ()) if each['kind'] == 'mostly_masked'
            ] if step['operation'] == f'project.{op_id}' else []
    return text, held


@pytest.mark.parametrize('op_id', ['screen_shocks', 'reduce_shocks', 'limit_shocks'])
def test_a_shock_window_that_is_mostly_masked_says_so(op_id):
    given = {**WINDOW, 'derivation': 'Record'}
    if op_id == 'limit_shocks':
        given['reject'] = 'Run Screened event 2, 1Z+'
    _text, held = held_of('shock', op_id, given, (23.5, 23.8))
    (found,) = held
    assert (found.record_name, found.channel_name) == ('Run Screened event 2', '1Z+')
    assert found.measured == pytest.approx(60.0, abs=0.5)
    assert 'the window' in found.effect
    _text, held = held_of('shock', op_id, given, (23.5, 23.6))
    assert not held


def test_a_shock_window_with_nothing_left_says_so():
    _text, (found,) = held_of('shock', 'screen_shocks', {**WINDOW, 'derivation': 'Record'}, GAP)
    assert found.measured == 100.0
    assert 'Nothing' in found.effect and '0 %' not in found.effect


def test_a_sweep_that_is_mostly_masked_says_so():
    text, (found,) = held_of('sine', 'track_sweep', SWEEP, (6.0, 28.0))
    assert found.measured == pytest.approx(75.0, abs=1.0)       # of the sweep, not of the record
    assert (found.record_name, found.channel_name) == ('Run Screened', '1Z+')
    assert 'the sweep' in found.effect and found.effect in text
    text, held = held_of('sine', 'track_sweep', SWEEP, LITTLE)
    assert not held and 'is masked' not in text


def test_a_sweep_is_not_held_to_what_is_masked_outside_it():
    _text, held = held_of('sine', 'track_sweep', SWEEP, (33.8, 40.0))
    assert not held
