"""The confirmation runs as recipes: each passes on a simulator-style run folder
(`confirm_runs.low_level_run`) and fails on one falsified the way a setup goes wrong (a flipped
polarity, a dead channel, a floating channel that picks up mains hum, a dropout, a noisy
channel, a recorded IEPE bias out of its window, a wrong TEDS sensitivity, a truth gauge that
disagrees, a projection over the drive ceiling). A parameter given other than the recipe's
default in the direction that weakens the check counts as loosened. TEDS is
not judged, with the reason, where the run folder holds no TEDS data. A table that names its
analysis columns at the top of a row, as the control service writes them, is read.

Every run here is SIMULATED; nothing in this file is evidence about hardware."""

from __future__ import annotations

import json
import os

import pytest
from confirm_runs import CONTROL, DRIVE, GAUGE, LATERAL, PAYLOAD, low_level_run

from hertzforge.recipes import recipe as recipes
from hertzforge.recipes import service, verdict

CONFIRMATIONS = ('setup.low_level_probe', 'setup.in_axis_polarity', 'setup.teds',
                 'setup.truth_gauge', 'setup.amplifier_projection')
#: what a sequence step gives each: the gauge is the lab's choice
GIVEN = {'setup.truth_gauge': {'gauge': GAUGE}}


@pytest.fixture(scope='module')
def runs(tmp_path_factory):
    folder = tmp_path_factory.mktemp('confirm')
    cases = {'good': {}, 'again': {'seed': 2}, 'flipped': {'flip_gauge': True},
             'dead': {'dead': PAYLOAD}, 'dropout': {'dropout': LATERAL},
             'noisy': {'noisy': LATERAL}, 'bias': {'bias_v': 23.0},
             'wrong_teds': {'teds_scale': {GAUGE: 1.1}}, 'no_teds': {'with_teds': False},
             'gauge_off': {'gauge_gain': 1.3}, 'over': {'drive_gain': 8.0},
             'sysid': {'seconds': 10.0, 'sysid_s': 6.0}, 'hum': {'hum': PAYLOAD},
             'out_of_band': {'out_of_band': 1.0}}
    return {name: low_level_run(str(folder / name), **kw) for name, kw in cases.items()}


@pytest.fixture(autouse=True)
def data_root(tmp_path, monkeypatch):
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path / 'data'))


def judge(recipe_id, run, **params):
    return verdict.run_recipe(recipe_id, 1, run, {**GIVEN.get(recipe_id, {}), **params})


def failed(v):
    return sorted({(c['criterion'], c['channel']) for c in v['checks'] if c['result'] == 'fail'})


@pytest.mark.parametrize('recipe_id', CONFIRMATIONS)
@pytest.mark.parametrize('run', ['good', 'again'])
def test_each_confirmation_passes_on_a_simulator_run(runs, recipe_id, run):
    v = judge(recipe_id, runs[run])
    assert v['verdict'] == 'pass', v
    assert v['counts']['failed'] == v['counts']['not_judged'] == 0 and v['counts']['passed']
    assert verdict.sealed(v) and v['limits'] == 'as_recipe'


@pytest.mark.parametrize('recipe_id, run, fails', [
    ('setup.in_axis_polarity', 'flipped', [('polarity', GAUGE)]),
    ('setup.low_level_probe', 'dead', [('coherent_response', PAYLOAD), ('response', PAYLOAD)]),
    ('setup.low_level_probe', 'hum', [('coherent_response', PAYLOAD)]),
    ('setup.in_axis_polarity', 'dead', [('in_axis_coherence', PAYLOAD), ('in_axis_gain', PAYLOAD),
                                        ('polarity', PAYLOAD)]),
    ('setup.low_level_probe', 'dropout', [('dropouts', LATERAL)]),
    ('setup.low_level_probe', 'noisy', [('coherent_response', LATERAL), ('noise_floor', LATERAL),
                                        ('response', LATERAL)]),
    ('setup.low_level_probe', 'bias', [('recorded_iepe_bias', CONTROL)]),
    ('setup.teds', 'wrong_teds', [('sensitivity', GAUGE)]),
    ('setup.truth_gauge', 'gauge_off', [('level', GAUGE)]),
    ('setup.truth_gauge', 'flipped', [('polarity', GAUGE)]),
    ('setup.amplifier_projection', 'over', [('headroom', DRIVE)]),
])
def test_each_confirmation_fails_on_a_falsified_run(runs, recipe_id, run, fails):
    v = judge(recipe_id, runs[run])
    assert v['verdict'] == 'fail', v
    assert failed(v) == fails


def test_the_flipped_gauge_reads_its_sign_against_the_table(runs):
    v = judge('setup.in_axis_polarity', runs['flipped'])
    bad = next(c for c in v['checks'] if c['result'] == 'fail')
    assert bad['context']['expected_sign'] == '+' and bad['context']['measured_sign'] == '-'
    # the direction came from the row itself, as the control service writes it
    assert bad['context']['direction'] == 'Z+'


def test_teds_is_not_judged_without_teds_data_and_says_why(runs):
    v = judge('setup.teds', runs['no_teds'])
    assert v['verdict'] == 'not_judged' and not v['checks']
    assert 'no TEDS data (teds.json)' in v['reasons'][0]


def test_a_channel_without_a_teds_record_is_not_judged(runs, tmp_path):
    folder = low_level_run(str(tmp_path / 'part'), seed=4)
    path = os.path.join(folder, 'teds.json')
    with open(path, encoding='utf-8') as f:
        body = json.load(f)
    body['channels'] = [c for c in body['channels'] if c['index'] != LATERAL]
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(body, f)
    v = judge('setup.teds', folder)
    assert v['verdict'] == 'not_judged'
    assert any(c['channel'] == LATERAL and c['result'] == 'not_judged'
               and 'no TEDS record' in c['why'] for c in v['checks'])


def test_the_truth_gauge_must_be_named(runs):
    v = verdict.run_recipe('setup.truth_gauge', 1, runs['good'])
    assert v['verdict'] == 'not_judged' and 'level-check channel' in v['reasons'][0]


def test_the_projection_says_what_it_stood_on(runs):
    v = judge('setup.amplifier_projection', runs['good'])
    facts = v['facts'][0]
    assert facts['ceiling_vrms'] == 2.0 and facts['blocks'] >= 4
    low, high = facts['levels_db_measured']
    assert -13.0 < low <= high < -11.0
    # projected 12 dB over full level, the headroom is 12 dB less
    over = judge('setup.amplifier_projection', runs['good'], full_level_db=12.0)
    # projecting further up is the stricter way
    assert over['departures'][0]['kind'] == 'tightened' and over['limits'] == 'tightened'
    headroom = [c['measured'] for c in (v['checks'][0], over['checks'][0])]
    assert headroom[0] - headroom[1] == pytest.approx(12.0, abs=1e-3)


def test_the_projection_stands_only_on_blocks_after_the_loop_engaged(runs):
    # six seconds of identification driven ten times harder come first; counted, they would
    # put the projection over the ceiling
    v = judge('setup.amplifier_projection', runs['sysid'])
    assert v['verdict'] == 'pass', v
    assert v['facts'][0]['blocks'] == 4
    good = judge('setup.amplifier_projection', runs['good'])
    assert v['checks'][0]['measured'] == pytest.approx(good['checks'][0]['measured'], abs=0.5)


def test_a_floating_channel_picking_up_hum_responds_but_not_to_the_drive(runs):
    v = judge('setup.low_level_probe', runs['hum'])
    payload = {c['criterion']: c for c in v['checks'] if c['channel'] == PAYLOAD}
    # the hum stands well clear of the noise, so the response alone would pass it
    assert payload['response']['result'] == 'pass'
    assert payload['coherent_response']['result'] == 'fail'
    assert payload['coherent_response']['measured'] < 0.1
    assert v['facts'][0]['coherence_against'] == 'drive'


def test_the_recorded_bias_is_the_tables_and_a_missing_one_is_listed_not_checked(tmp_path):
    folder = low_level_run(str(tmp_path / 'unrecorded'), bias_v=None)
    v = judge('setup.low_level_probe', folder)
    assert v['verdict'] == 'pass' and v['counts']['not_checked'] == 1
    bias = [c for c in v['checks'] if c['criterion'] == 'recorded_iepe_bias']
    assert [(c['channel'], c['result']) for c in bias] == [(CONTROL, 'not_checked')]
    assert 'records no IEPE bias' in bias[0]['why']
    text = recipes.find('setup.low_level_probe', 1).body['criteria'][0]['text']
    assert 'not a measurement' in text


def test_a_parameter_that_weakens_the_check_counts_as_loosened(runs):
    # stuck runs of 256 frames are a dropout; asking only for runs of 4096 hides it
    v = judge('setup.low_level_probe', runs['dropout'], stuck_frames=4096)
    assert v['verdict'] == 'pass' and v['limits'] == 'loosened'
    assert [(d['name'], d['kind']) for d in v['departures']] == [('stuck_frames', 'loosened')]
    assert 'stuck_frames' in v['reasons'][0]
    stricter = judge('setup.low_level_probe', runs['good'], stuck_frames=32)
    assert stricter['limits'] == 'tightened'
    # a parameter without a direction weakens either way; a neutral one is only changed
    band = judge('setup.in_axis_polarity', runs['good'], low_hz=30.0)
    assert band['departures'][0]['kind'] == 'loosened'
    named = judge('setup.truth_gauge', runs['good'])
    assert named['departures'] == [{'name': 'gauge', 'default': 0, 'given': GAUGE,
                                    'kind': 'changed'}] and named['limits'] == 'as_recipe'


@pytest.mark.parametrize('change, words', [
    ({'weakens': {'nope': 'up'}}, 'not a parameter'),
    ({'weakens': {'max_seconds': 'sideways'}}, 'weakens is an object'),
    ({'weakens': {'sensitivity_tol_pct': 'up'}}, "criterion's limit"),
    ({'weakens': {'max_seconds': 'down'}, 'neutral': ['max_seconds']}, 'not both'),
])
def test_how_a_parameter_weakens_is_checked(change, words):
    body = {**recipes.find('setup.teds', 1).body, **change}
    with pytest.raises(recipes.RecipeError, match=words):
        recipes.check(body)


def test_the_projection_takes_the_control_in_the_profiles_band(runs):
    # content under the band, on the control alone, inflates its broadband rms by some 2.5 dB
    good, inflated = (judge('setup.amplifier_projection', runs[r]) for r in ('good',
                                                                            'out_of_band'))
    assert inflated['checks'][0]['measured'] == pytest.approx(good['checks'][0]['measured'],
                                                              abs=0.3)


def test_the_projection_keeps_a_margin_for_nonlinearity(runs):
    v = judge('setup.amplifier_projection', runs['good'])
    bare = judge('setup.amplifier_projection', runs['good'], nonlinearity_margin_db=0.0)
    assert v['facts'][0]['nonlinearity_margin_db'] == 1.0
    assert bare['checks'][0]['measured'] - v['checks'][0]['measured'] == pytest.approx(1.0,
                                                                                       abs=1e-3)
    assert bare['limits'] == 'loosened'


def test_the_projection_has_no_ceiling_but_the_setups(runs):
    body = recipes.find('setup.amplifier_projection', 1).body
    assert 'ceiling_vrms' not in body['parameters']
    with pytest.raises(recipes.RecipeError):
        judge('setup.amplifier_projection', runs['over'], ceiling_vrms=100.0)
    # nor can a run project to a level under full level
    with pytest.raises(recipes.RecipeError):
        judge('setup.amplifier_projection', runs['over'], full_level_db=-20.0)


def test_a_loosened_limit_is_in_the_sealed_verdict(runs):
    v = judge('setup.truth_gauge', runs['gauge_off'], level_tol_db=[-3.0, 3.0])
    assert v['verdict'] == 'pass' and v['limits'] == 'loosened'
    assert [d['name'] for d in v['departures'] if d['kind'] == 'loosened'] == ['level_tol_db']
    assert verdict.sealed(v)


def test_the_confirmations_are_listed_and_mimo_geometry_waits():
    listed = {r['id']: r for r in service.request('recipe.list', {})['recipes']}
    for recipe_id in CONFIRMATIONS:
        assert listed[recipe_id]['status'] == 'ready'
    assert listed['setup.mimo_geometry']['status'] == 'waits'


def test_the_service_says_whether_a_verdict_is_one_it_judged(runs):
    v = judge('setup.truth_gauge', runs['good'])
    assert service.request('recipe.verify', {'verdict': v}) == {'genuine': True}
    for forged in ({**v, 'verdict': 'fail'}, {**v, 'seal': '0' * 64}, {**v, 'seal': None},
                   {k: x for k, x in v.items() if k != 'seal'}, 'pass', None):
        assert service.request('recipe.verify', {'verdict': forged}) == {'genuine': False}
