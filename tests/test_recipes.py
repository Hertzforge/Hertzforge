"""Recipes: saved and versioned, judged by code with evidence, the setup checks among them, run
on raw data read-only, and laid out by report templates.

Each setup check passes on a simulator-style run folder (`recipe_runs.table_run`) and fails on
one falsified the way a setup goes wrong: a monitor's polarity flipped, a monitor dead, every
input read at the wrong scale (the low-level read against the scaled prediction), or the
payload's resonance moved (the signature)."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import stat

import pytest
from recipe_runs import table_run

from hertzforge.recipes import recipe as recipes
from hertzforge.recipes import service, templates, verdict
from hertzforge.service.protocol import ProtocolError


@pytest.fixture(scope='module')
def runs(tmp_path_factory):
    folder = tmp_path_factory.mktemp('runs')
    cases = {'good': {}, 'again': {'seed': 2}, 'flipped': {'flip': True},
             'dead': {'dead': True}, 'scaled': {'scale': 2.0},
             'mislabelled': {'logged_db': -6.0}, 'moved': {'resonance_hz': 270.0, 'seed': 3}}
    return {name: table_run(str(folder / name), **kw) for name, kw in cases.items()}


@pytest.fixture(autouse=True)
def data_root(tmp_path, monkeypatch):
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path / 'data'))
    return tmp_path / 'data'


def judge(recipe_id, run, **kw):
    return verdict.run_recipe(recipe_id, 1, run, **kw)


def failed(v):
    return sorted({(c['criterion'], c['channel']) for c in v['checks'] if c['result'] == 'fail'})


# ---- the setup checks: pass on the simulator's run, fail on a falsified one ----------------

@pytest.mark.parametrize('recipe_id', ['setup.in_axis_polarity', 'setup.low_level_read'])
@pytest.mark.parametrize('run', ['good', 'again'])
def test_a_setup_check_passes_on_a_simulator_run(runs, recipe_id, run):
    v = judge(recipe_id, runs[run])
    assert v['verdict'] == 'pass', v
    assert v['counts']['failed'] == v['counts']['not_judged'] == 0 and v['counts']['passed']


@pytest.mark.parametrize('recipe_id, run, fails', [
    ('setup.in_axis_polarity', 'flipped', [('polarity', 2)]),
    ('setup.in_axis_polarity', 'dead', [('in_axis_coherence', 2), ('in_axis_gain', 2),
                                        ('polarity', 2)]),
    ('setup.low_level_read', 'dead', [('live', 2)]),
    ('setup.low_level_read', 'scaled', [('control_level', 1)]),
    ('setup.low_level_read', 'mislabelled', [('control_level', 1)]),
])
def test_a_setup_check_fails_on_a_falsified_run(runs, recipe_id, run, fails):
    v = judge(recipe_id, runs[run])
    assert v['verdict'] == 'fail'
    assert failed(v) == fails


def test_a_sign_is_not_read_where_the_coherence_is_too_low(runs, tmp_path):
    """A dead channel's H is noise: its sign is not read, and the polarity check fails with
    the reason rather than passing on the noise's sign."""
    v = judge('setup.in_axis_polarity', runs['dead'])
    check = next(c for c in v['checks'] if c['criterion'] == 'polarity' and c['channel'] == 2)
    assert check['result'] == 'fail' and 'measured' not in check
    assert 'cannot be read' in check['why'] and 'below 0.9' in check['why']
    after = table_run(str(tmp_path / 'dead_after'), seed=4, dead=True)
    s = judge('setup.signature', after, inputs={'reference_run': runs['good']})
    check = next(c for c in s['checks'] if c['criterion'] == 'polarity' and c['channel'] == 2)
    assert check['result'] == 'fail' and 'cannot be read' in check['why']


def test_the_low_level_read_says_how_far_off_the_scaled_prediction_is(runs):
    good = judge('setup.low_level_read', runs['good'])
    scaled = judge('setup.low_level_read', runs['scaled'])
    error = {c['channel']: c['measured'] for c in good['checks']
             if c['criterion'] == 'control_level'}[1]
    off = {c['channel']: c['measured'] for c in scaled['checks']
           if c['criterion'] == 'control_level'}[1]
    assert abs(error) < 0.5
    # every input read twice as large: 6 dB above the prediction
    assert off - error == pytest.approx(20 * 0.30103, abs=0.05)
    # a level given in place of the log's
    assert judge('setup.low_level_read', runs['mislabelled'],
                 parameters={'level_db': -12.0})['verdict'] == 'pass'


@pytest.mark.parametrize('after', ['good', 'again', 'scaled'])
def test_the_signature_passes_on_the_same_setup(runs, after):
    v = judge('setup.signature', runs[after], inputs={'reference_run': runs['good']})
    assert v['verdict'] == 'pass', failed(v)


@pytest.mark.parametrize('after, fails', [
    ('moved', [('change', 2), ('peak_shift', 2)]),
    ('flipped', [('polarity', 2)]),
    ('dead', [('change', 2), ('peak_shift', 2), ('polarity', 2)]),
])
def test_the_signature_fails_on_a_changed_setup(runs, after, fails):
    v = judge('setup.signature', runs[after], inputs={'reference_run': runs['good']})
    assert v['verdict'] == 'fail' and failed(v) == fails


def test_the_mimo_geometry_check_is_listed_and_waits(runs):
    entry = next(r for r in service.request('recipe.list', {})['recipes']
                 if r['id'] == 'setup.mimo_geometry')
    assert entry['status'] == 'waits' and 'geometry seed' in entry['waits_on']
    v = judge('setup.mimo_geometry', runs['good'])
    assert v['verdict'] == 'not_judged' and 'waits on' in v['reasons'][0]


# ---- evidence and compact results ----------------------------------------------------------

def test_a_verdict_carries_its_evidence(runs):
    v = judge('setup.in_axis_polarity', runs['flipped'])
    stream = os.path.join(runs['flipped'], 'streams', 'inputs', 'telemetry.f32')
    with open(stream, 'rb') as f:
        assert v['data']['stream_sha256'] == hashlib.sha256(f.read()).hexdigest()
    assert v['data']['run_uid'] == 'uid-table-flipped' and v['data']['source'] == 'SIM'
    assert v['recipe']['digest'] == recipes.find('setup.in_axis_polarity', 1).digest
    assert v['judged_by'] == verdict.JUDGED_BY
    bad = v['checks'][0]
    assert bad == {**bad, 'criterion': 'polarity', 'channel': 2, 'measure': 'polarity_as_table',
                   'test': 'equals', 'limit': 1.0, 'measured': 0.0, 'result': 'fail'}
    assert bad['context']['expected_sign'] == '+' and bad['context']['measured_sign'] == '-'
    assert {c['id'] for c in v['criteria']} >= {'polarity', 'cross_axis'}
    assert v['facts'][0]['reference_channel'] == 1


def test_a_verdict_is_compact(runs):
    v = judge('setup.signature', runs['moved'], inputs={'reference_run': runs['good']})
    text = json.dumps(v)
    assert len(text) < 8000, len(text)
    short = judge('setup.signature', runs['moved'], inputs={'reference_run': runs['good']},
                  max_checks=2)
    assert len(short['checks']) == 2 and short['more_checks'] == len(v['checks']) - 2
    # failures come first, so a short verdict still shows them
    assert all(c['result'] == 'fail' for c in short['checks'])


def test_raw_data_is_read_only(runs, tmp_path):
    folder = runs['good']

    def snapshot():
        out = {}
        for root, _dirs, files in os.walk(folder):
            for name in files:
                path = os.path.join(root, name)
                with open(path, 'rb') as f:
                    out[path] = (os.stat(path).st_mtime_ns, f.read())
        return out

    before = snapshot()
    modes = {}
    for root, dirs, files in os.walk(folder):
        for name in dirs + files:
            path = os.path.join(root, name)
            modes[path] = os.stat(path).st_mode
            os.chmod(path, stat.S_IMODE(modes[path]) & ~0o222)
    os.chmod(folder, 0o555)
    try:
        for recipe_id in ('setup.in_axis_polarity', 'setup.low_level_read'):
            assert judge(recipe_id, folder)['verdict'] == 'pass'
    finally:
        os.chmod(folder, 0o755)
        for path, mode in sorted(modes.items(), key=lambda kv: -len(kv[0])):
            os.chmod(path, stat.S_IMODE(mode))
    assert snapshot() == before


# ---- saved, versioned recipes --------------------------------------------------------------

def _lab_recipe(version=1, gain=(0.9, 1.1)):
    body = copy.deepcopy(recipes.find('setup.in_axis_polarity', 1).body)
    body.update({'id': 'lab.in_axis', 'version': version})
    body['parameters']['gain_range'] = list(gain)
    return body


def test_a_saved_recipe_is_versioned_and_never_written_twice(runs, data_root):
    kept = service.request('recipe.save', {'recipe': _lab_recipe()})
    assert kept['digest'] == recipes.digest(_lab_recipe())
    with pytest.raises(ProtocolError, match='kept already'):
        service.request('recipe.save', {'recipe': _lab_recipe(gain=(0.5, 2.0))})
    second = service.request('recipe.save', {'recipe': _lab_recipe(2, (0.5, 2.0))})
    assert second['digest'] != kept['digest']
    listed = [(r['id'], r['version']) for r in service.request('recipe.list', {})['recipes']]
    assert ('lab.in_axis', 1) in listed and ('lab.in_axis', 2) in listed
    assert service.request('recipe.get', {'id': 'lab.in_axis'})['recipe']['version'] == 2
    v1 = verdict.run_recipe('lab.in_axis', 1, runs['good'])
    assert v1['recipe']['digest'] == kept['digest'] and v1['parameters']['gain_range'] == [0.9,
                                                                                            1.1]
    on_disk = json.loads((data_root / 'recipes' / 'lab.in_axis' / 'v1.json').read_text())
    assert recipes.digest(on_disk) == kept['digest']


def test_a_run_pinned_to_another_digest_is_refused(runs):
    with pytest.raises(ProtocolError, match='has the digest'):
        service.request('recipe.run', {'id': 'setup.in_axis_polarity', 'version': 1,
                                       'run': runs['good'], 'digest': '0' * 64})
    with pytest.raises(ProtocolError, match='names the recipe'):
        service.request('recipe.run', {'id': 'setup.in_axis_polarity', 'run': runs['good']})


@pytest.mark.parametrize('change, said', [
    ({'format': 'other'}, 'format'),
    ({'version': 0}, 'version'),
    ({'operations': [{'op': 'rm_rf'}]}, 'no operation'),
    ({'criteria': []}, 'pass criteria'),
    ({'extra': 1}, 'no member'),
    ({'id': 'NoDots'}, 'dotted'),
])
def test_a_recipe_that_is_not_the_format_is_refused(change, said):
    with pytest.raises(recipes.RecipeError, match=said):
        recipes.check({**_lab_recipe(), **change})


def test_a_run_may_give_only_the_recipes_parameters(runs):
    with pytest.raises(ProtocolError, match='has no parameter'):
        service.request('recipe.run', {'id': 'setup.in_axis_polarity', 'version': 1,
                                       'run': runs['good'], 'parameters': {'verdict': 'pass'}})
    with pytest.raises(ProtocolError, match='is a list of 2 numbers'):
        service.request('recipe.run', {'id': 'setup.in_axis_polarity', 'version': 1,
                                       'run': runs['good'],
                                       'parameters': {'gain_range': 'wide'}})
    with pytest.raises(ProtocolError, match='needs the run folder'):
        service.request('recipe.run', {'id': 'setup.signature', 'version': 1,
                                       'run': runs['good']})


def test_a_limit_may_be_tightened_and_the_verdict_says_so(runs):
    v = judge('setup.in_axis_polarity', runs['good'], parameters={'gain_range': [0.9, 1.1]})
    assert v['verdict'] == 'pass' and v['limits'] == 'tightened'
    assert v['departures'] == [{'name': 'gain_range', 'default': [0.8, 1.25],
                                'given': [0.9, 1.1], 'kind': 'tightened'}]
    plain = judge('setup.in_axis_polarity', runs['good'])
    assert plain['limits'] == 'as_recipe' and plain['departures'] == []


@pytest.mark.parametrize('parameters', [
    {'gain_range': [0.5, 1.25]},       # the low end lowered
    {'gain_range': [0.8, 2.0]},        # the high end raised
    {'coherence_min': 0.5},            # an at-least limit lowered
    {'cross_axis_max': 0.9},           # an at-most limit raised
])
def test_a_limit_is_not_loosened_where_the_recipe_gives_it_no_range(runs, parameters):
    with pytest.raises(ProtocolError, match='loosens a pass criterion') as error:
        service.request('recipe.run', {'id': 'setup.in_axis_polarity', 'version': 1,
                                       'run': runs['good'], 'parameters': parameters})
    assert error.value.code == 'refused'


def test_a_limit_loosened_within_its_range_is_said_in_the_verdict_and_the_report(
        runs, data_root):
    body = _lab_recipe()
    body['parameters']['gain_range'] = [0.8, 1.25]
    body['ranges'] = {'gain_range': [0.5, 2.0]}
    recipes.save(body)
    v = verdict.run_recipe('lab.in_axis', 1, runs['good'], {'gain_range': [0.6, 1.6]})
    assert v['verdict'] == 'pass' and v['limits'] == 'loosened'
    assert v['departures'][0]['kind'] == 'loosened'
    assert v['reasons'][0].startswith('judged against pass criteria loosened')
    assert verdict.sealed(v)
    # the seal covers what was loosened: the verdict cannot be passed off as the recipe's
    with pytest.raises(ProtocolError, match='not, or was changed'):
        service.request('recipe.report', {'verdict': {**v, 'limits': 'as_recipe',
                                                      'departures': [], 'reasons': []}})
    text = service.request('recipe.report', {'verdict': v})['text']
    assert 'loosened from the recipe\'s' in text
    assert '| gain_range | [0.8, 1.25] | [0.6, 1.6] | loosened |' in text
    with pytest.raises(recipes.RecipeError, match='outside that'):
        verdict.run_recipe('lab.in_axis', 1, runs['good'], {'gain_range': [0.4, 1.6]})


def test_a_shipped_recipe_id_is_the_packages(runs, data_root):
    body = copy.deepcopy(recipes.find('setup.in_axis_polarity', 1).body)
    body.update({'version': 2, 'criteria': body['criteria'][:1]})
    with pytest.raises(ProtocolError, match='Hertzforge ships') as error:
        service.request('recipe.save', {'recipe': body})
    assert error.value.code == 'refused'
    # and a file put there by hand is left out, not taken as the latest
    folder = data_root / 'recipes' / 'setup.in_axis_polarity'
    folder.mkdir(parents=True)
    (folder / 'v2.json').write_text(json.dumps(body))
    assert recipes.find('setup.in_axis_polarity').version == 1
    assert any('Hertzforge ships' in p for p in service.request('recipe.list', {})['problems'])


def test_a_folder_that_is_not_a_run_is_refused(tmp_path):
    with pytest.raises(ProtocolError) as error:
        service.request('recipe.run', {'id': 'setup.in_axis_polarity', 'version': 1,
                                       'run': str(tmp_path)})
    assert error.value.code == 'refused'


# ---- report templates ----------------------------------------------------------------------

def test_the_default_template_names_no_institution():
    default = templates.find()
    assert default['institution'] == {'name': '', 'lines': [], 'logo': None}
    listed = service.request('recipe.templates', {})['templates']
    assert listed[0]['id'] == 'default' and listed[0]['institution'] == ''


def test_a_report_is_made_from_a_verdict_as_the_service_gave_it(runs):
    v = judge('setup.in_axis_polarity', runs['flipped'])
    report = service.request('recipe.report', {'verdict': v, 'narrative': 'Looks fine to me.'})
    text = report['text']
    assert '# In-axis and polarity: FAIL' in text
    assert '| polarity | 2 Payload | 0.0 | equals | 1.0 | FAIL |' in text
    assert v['data']['stream_sha256'] in text
    assert 'not part of the verdict' in text and 'Looks fine to me.' in text
    forged = {**v, 'verdict': 'pass'}
    with pytest.raises(ProtocolError, match='not, or was changed'):
        service.request('recipe.report', {'verdict': forged})
    with pytest.raises(ProtocolError, match='not, or was changed'):
        service.request('recipe.report', {'verdict': {**v, 'seal': verdict.seal(forged)[:-1]}})


def test_an_institutions_template_is_kept_beside_the_default(runs, data_root):
    own = copy.deepcopy(templates.find())
    own.update({'id': 'lab', 'institution': {'name': 'Test Lab', 'lines': ['Bay 2'],
                                             'logo': None}})
    folder = data_root / 'report_templates'
    folder.mkdir(parents=True)
    (folder / 'lab.json').write_text(json.dumps(own))
    (folder / 'broken.json').write_text('{"format": "nope"}')
    assert [t['id'] for t in service.request('recipe.templates', {})['templates']] == [
        'default', 'lab']
    v = judge('setup.low_level_read', runs['good'])
    text = service.request('recipe.report', {'verdict': v, 'template': 'lab'})['text']
    assert text.startswith('**Test Lab**\nBay 2\n')
    with pytest.raises(templates.TemplateError, match='checks section'):
        templates.check({**own, 'sections': [{'kind': 'checks', 'show': 'some'}]})
