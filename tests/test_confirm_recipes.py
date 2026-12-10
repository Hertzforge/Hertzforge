"""The confirmation runs as recipes: each passes on a simulator-style run folder
(`confirm_runs.low_level_run`) and fails on one falsified the way a setup goes wrong (a flipped
polarity, a dead channel, a dropout, a noisy channel, an IEPE bias out of its window, a wrong
TEDS sensitivity, a truth gauge that disagrees, a projection over the drive ceiling). TEDS is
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
             'sysid': {'seconds': 10.0, 'sysid_s': 6.0}}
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
    ('setup.low_level_probe', 'dead', [('response', PAYLOAD)]),
    ('setup.in_axis_polarity', 'dead', [('in_axis_coherence', PAYLOAD), ('in_axis_gain', PAYLOAD),
                                        ('polarity', PAYLOAD)]),
    ('setup.low_level_probe', 'dropout', [('dropouts', LATERAL)]),
    ('setup.low_level_probe', 'noisy', [('noise_floor', LATERAL), ('response', LATERAL)]),
    ('setup.low_level_probe', 'bias', [('iepe_bias', CONTROL)]),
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
    assert over['departures'][0]['kind'] == 'changed'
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
