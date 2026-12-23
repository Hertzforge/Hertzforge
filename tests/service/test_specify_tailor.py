"""Tailoring a derivation to an article model, by whom and within what, and the test series made
from what is issued."""

from __future__ import annotations

import copy
import json
import time

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core import article_model as am
from hertzforge.core import tailoring as tl
from hertzforge.core.data import HARDWARE, SIM, Psd
from hertzforge.core.derivation import StageCache, open_findings, replay
from hertzforge.core.environment import PREDICTED, content_hash
from hertzforge.core.specify_findings import KINDS
from hertzforge.core.tailoring import TailoringPolicy
from hertzforge.core.test_series import TestSeries
from hertzforge.service import acting, agent_levels
from hertzforge.service import ops_specify_tailor as ops
from hertzforge.service.ops_environment import STAGE_OPERATIONS
from hertzforge.service.protocol import ProtocolError

from .conftest import wire_views
from .test_environment_ops import request, run

G2 = 9.80665 ** 2
TAILOR = 'project.tailor_specification'
RESONANCE, DAMPING = 300.0, 0.02
CONTROL, WATCHED = '101Z+', '102Z+'


def article(df=2.0, last=2000.0, f0=RESONANCE, gain=20.0, drives=1, **more):
    """A controlled gauge that follows the drive and a watched one with a resonance."""
    f = np.arange(round(10 / df), round(last / df) + 1) * df
    peak = 1.0 / (1.0 - (f / f0) ** 2 + 2j * DAMPING * f / f0)
    response = np.zeros((f.size, 1 + drives, drives), dtype=complex)
    response[:, np.arange(drives), np.arange(drives)] = 1.0
    response[:, drives] = (gain * 2 * DAMPING * peak)[:, None]
    gauges = [{'node': str(101 + k * 10), 'direction': 'Z+', 'role': 'control'}
              for k in range(drives)] + [{'node': '102', 'direction': 'Z+', 'role': 'limit'}]
    given = {'resonances': [(f0, DAMPING)], 'name': 'Bracket',
             'station': {'voltage_peak_v': 50.0, 'voltage_rms_v': 10.0}, **more}
    return am.simulated(f, response, gauges,
                        [{'node': str(1 + k), 'direction': 'Z+'} for k in range(drives)], **given)


def flight(level, label=HARDWARE, step=5.0):
    f = np.arange(20.0, 1901.0, step)
    psd = Psd(f, [level * G2 * np.ones(f.size)], response_dof=[CONTROL],
              ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')
    psd.source = label
    return psd


@pytest.fixture(autouse=True)
def cache(monkeypatch):
    held = StageCache()
    monkeypatch.setattr(ops, 'CACHE', held)
    return held


def issued(model=None):
    p = Project('Tailoring')
    p.add('Flight 1', flight(0.010))
    p.add('Flight 2', flight(0.012))
    run(p, 'project.new_environment', name='Life')
    run(p, 'project.add_environment_event', environment='Life', event='Cruise', kind='random',
        duration_s=60.0, occurrences=10)
    for source in ('Flight 1', 'Flight 2'):
        run(p, 'project.add_environment_source', environment='Life', event='Cruise',
            source=source, source_class='field')
    run(p, 'project.start_derivation', environment='Life', event='Cruise', name='Record')
    before = set(p)
    run(p, 'project.derive_specification', source='Flight 1', more='Flight 2',
        derivation='Record')
    (made,) = set(p) - before
    p.rename(made, 'Spec')
    run(p, 'project.issue_derivation', derivation='Record', by='A. Person')
    p.add('Bracket', article() if model is None else model)
    p.add('Policy', TailoringPolicy('A. Person', 30.0, 1.0, 2, [(20.0, 100.0)]))
    return p


@pytest.fixture
def project():
    return issued()


LIMITS = f'{WATCHED}: 1.0'


def tailored(project, agent=None, derivation='Record', limits=LIMITS, **given):
    before = set(project)
    views = run(project, TAILOR, agent, derivation=derivation, article_model='Bracket',
                limits=limits, **given)
    return [name for name in project if name not in before], views


# ---- the pass ------------------------------------------------------------------------------


def test_a_tailoring_is_a_new_revision_and_leaves_what_was_issued(project, validate):
    spec, record = content_hash(project['Spec']), project['Record'].sha256
    (name, made, predicted), views = tailored(project)
    wire_views(views, validate)
    assert content_hash(project['Spec']) == spec and project['Record'].sha256 == record
    revision = project[name]
    assert revision.supersedes['specification'] == 'Spec' and not revision.frozen
    kept = len(project['Record'].steps)
    assert revision.steps[:kept] == project['Record'].steps
    assert [step['operation'] for step in revision.steps[kept:]] == list(ops.STEPS)
    assert {step['stage'] for step in revision.steps[kept:]} == {'check_issue'}
    assert all(step['note'] for step in revision.steps[kept:]), 'each says its reason'
    model = project['Bracket']
    attach = revision.steps[kept]
    assert model.model_hash in attach['note']
    assert {'name': 'Bracket', 'sha256': content_hash(model)}.items() <= next(
        e for e in attach['reads'] if e['name'] == 'Bracket').items()
    assert attach['quality'][0]['check'] == 1 and attach['quality'][0]['level'] == 1
    # the notch is the core's own, and holds the watched gauge at its limit
    direct = tl.predict(model, project['Spec'])
    limits = tl.response_limits(model, direct, {WATCHED: 1.0})
    notches, _ = tl.propose(direct, limits, model.resonances(), project['Spec'])
    expected = tl.notched(project['Spec'], notches)
    np.testing.assert_array_equal(project[made].ordinate, expected.ordinate)
    after = tl.predict(model, project[made])
    row = after.rows.index(WATCHED)
    assert np.nanmax(direct.asd[:, row] / G2) > 1.5
    assert np.nanmax(after.asd[:, row] / G2) <= 1.0 + 1e-9
    assert project[predicted].comment[0].startswith(PREDICTED)
    assert revision.steps[kept + 1]['chosen']['limits']['by'] == 'person'
    assert revision.steps[kept + 1]['chosen']['name']['by'] == 'default'
    run(project, 'project.issue_derivation', derivation=name, by='A. Person', specification=made)
    assert [r['revision'] for r in project['Life'].specifications[0]['revisions']][-1] \
        == project[name].revision and len(project['Life'].specifications[0]['revisions']) == 2


def test_the_steps_kept_are_not_run_and_only_what_changed_is_worked_out_again(
        project, monkeypatch):
    ran, worked = [], []
    from hertzforge.service.server import OPERATIONS

    derive = next(op for op in OPERATIONS if op.id == 'project.derive_specification')
    plain, predict = derive.run, tl.predict
    monkeypatch.setitem(derive.__dict__, 'run', lambda *a: ran.append(1) or plain(*a))
    monkeypatch.setattr(tl, 'predict', lambda *a, **k: worked.append(1) or predict(*a, **k))
    tailored(project)
    assert ran == [] and len(worked) == 2, 'the issued specification and the tailored one'
    tailored(project)
    assert len(worked) == 2, 'the same model: everything held is used'
    project.add('Refreshed', article(f0=320.0, parent=project['Bracket'].model_hash))
    before = set(project)
    run(project, TAILOR, derivation='Record', article_model='Refreshed', limits=LIMITS)
    assert ran == [] and len(worked) == 4, 'another model: both predictions are made again'
    (name,) = [n for n in set(project) - before if hasattr(project[n], 'steps')]
    assert '320' in project[name].steps[-3]['note']
    # the foundation's own cache says the same of the record
    cache = StageCache()
    replay(project, project[name], cache=cache)
    project['Refreshed'] = article(f0=340.0)
    said = replay(project, project[name], cache=cache)
    kept = len(project['Record'].steps)
    assert all(step['cached'] for step in said['steps'][:kept])
    assert not any(step['cached'] for step in said['steps'][kept:])


def test_a_replay_gives_the_tailored_specification_and_not_from_the_cache(project, cache):
    (name, _made, _), _ = tailored(project)
    hits = cache.hits
    said = replay(project, project[name])
    assert said['matches'] and said['identical'] and cache.hits == hits
    project['Bracket'] = article(gain=25.0)
    said = replay(project, project[name])
    assert not said['matches']
    assert [s['status'] for s in said['steps'][-3:]] == ['differs', 'not_compared', 'differs']


def test_an_agent_can_replay_what_a_person_tailored_outside_the_policy(project):
    project['Policy'] = TailoringPolicy('A. Person', 1.0, 1.0, 1)
    (name, _made, _), _ = tailored(project, policy='Policy')
    assert acting.running_as('Helper', replay, project, project[name])['matches']


def test_retailoring_starts_from_what_was_derived_and_not_from_the_last_notch(project):
    (first, made, _), _ = tailored(project)
    run(project, 'project.issue_derivation', derivation=first, by='A. Person', specification=made)
    (_second, again, _), _ = tailored(project, derivation=first)
    np.testing.assert_array_equal(project[made].ordinate, project[again].ordinate)
    with pytest.raises(ProtocolError, match='never in one already notched'):
        run(project, 'project.tailor_notches', derivation=_second, specification=again,
            article_model='Bracket', limits=f'{WATCHED}: 0.5')


def test_through_the_served_interface_it_is_the_same(project, monkeypatch, validate):
    other = issued()
    (_n, made, _p), _ = tailored(other)
    before = set(project)
    out = request(project, monkeypatch)({'op': TAILOR, 'params': {
        'derivation': 'Record', 'article_model': 'Bracket', 'limits': LIMITS}})
    wire_views(out['views'], validate)
    assert made in set(project) - before
    np.testing.assert_array_equal(project[made].ordinate, other[made].ordinate)


# ---- what it may not do --------------------------------------------------------------------


def test_no_level_is_raised_and_nothing_else_has_a_setting(project, monkeypatch):
    asked = {param.name for op in ops.OPERATIONS if op.id in (*ops.STEPS, TAILOR)
             for param in op.params}
    assert asked == {'derivation', 'article_model', 'level', 'limits', 'policy', 'duration_s',
                     'name', 'by', 'specification'}

    def raised(spec, _notches):
        out = copy.deepcopy(spec)
        out.ordinate = np.asarray(out.ordinate) * 1.01
        return out

    monkeypatch.setattr(tl, 'notched', raised)
    with pytest.raises(ProtocolError, match='may not raise a level'):
        tailored(project)


def test_only_what_the_derivation_made_is_tailored(project):
    project.add('Louder', flight(1.0))
    (name, _made, _), _ = tailored(project)
    for op in ops.STEPS:
        with pytest.raises(ProtocolError, match='is not what|and never'):
            run(project, op, derivation=name, specification='Louder', article_model='Bracket')


def test_an_issued_derivation_takes_no_step(project):
    for op in ops.STEPS:
        with pytest.raises(ProtocolError, match='takes no more steps'):
            run(project, op, derivation='Record', specification='Spec', article_model='Bracket')
    assert len(project['Life'].specifications[0]['revisions']) == 1


def test_a_step_reads_the_model_attached(project):
    (name, made, _), _ = tailored(project)
    project.add('Other', article(f0=500.0))
    with pytest.raises(ProtocolError, match='not the model attached'):
        run(project, 'project.tailor_response', derivation=name, specification=made,
            article_model='Other')
    with pytest.raises(ProtocolError, match='attached to level 1'):
        run(project, 'project.tailor_response', derivation=name, specification=made,
            article_model='Bracket', level=0)


# ---- what waits for a person ---------------------------------------------------------------


@pytest.mark.parametrize('case', ['never', 'drifted', 'band'])
def test_a_model_that_does_not_fit_stops_it_until_a_person_accepts(case):
    model = {'never': lambda: article(checked=False), 'drifted': article,
             'band': lambda: article(valid=(10.0, 1500.0))}[case]()
    if case == 'drifted':
        model.set_ledger(am.checked_now(model, 'drifted'))
    project = issued(model)
    kind = 'model_band' if case == 'band' else 'model_not_current'
    (name,), views = tailored(project)
    step = project[name].steps[-1]
    assert step['operation'] == ops.ATTACH
    (finding,) = step['quality'][0]['findings']
    assert finding['kind'] == kind
    with pytest.raises(ProtocolError, match='waits for a person'):
        run(project, 'project.tailor_notches', derivation=name, specification='Spec',
            article_model='Bracket')
    assert not tailored(project, derivation=name)[0], 'asked again, it still waits'
    said = next(row['value'] for row in views[0]['rows'] if row['label'] == 'Waits for a person')
    with pytest.raises(ProtocolError, match="person's alone"):
        run(project, 'project.accept_derivation_finding', 'Helper', derivation=name, finding=said,
            by='A. Person')
    run(project, 'project.accept_derivation_finding', derivation=name, finding=said,
        by='A. Person', text='Seen')
    added, _ = tailored(project, derivation=name)
    assert len(added) == 2
    assert [s['operation'] for s in project[name].steps].count(ops.ATTACH) == 1


def test_a_later_check_that_finds_the_model_changed_stops_it_again(project):
    (name, made, _), _ = tailored(project)
    held = content_hash(project['Bracket'])
    project['Bracket'].set_ledger(am.checked_now(project['Bracket'], 'changed'))
    assert content_hash(project['Bracket']) == held, 'a check changes nothing measured'
    with pytest.raises(ProtocolError, match='changed at check 2'):
        run(project, 'project.tailor_response', derivation=name, specification=made,
            article_model='Bracket')


def _issue(project, name, made):
    run(project, 'project.issue_derivation', derivation=name, by='A. Person', specification=made)


@pytest.mark.parametrize('kind', ['model_not_current', 'outside_policy'])
def test_what_a_tailoring_leaves_open_holds_an_issue_until_a_person_accepts_it(kind):
    if kind == 'model_not_current':
        model = article()
        model.set_ledger(am.checked_now(model, 'drifted'))
        project, given = issued(model), {}
        (name,), _ = tailored(project)
        made = 'Spec'
    else:
        project, given = issued(), {'policy': 'Policy'}
        project['Policy'] = TailoringPolicy('A. Person', 1.0, 1.0, 1)
        (name, made, _), _ = tailored(project, **given)
    (said,) = [each for each in open_findings(
        project, project[name], project['Life'], project['Life'].event('Cruise'), made)
        if each.severity == 'blocks']
    assert said.finding.startswith(KINDS[kind][0])
    with pytest.raises(ProtocolError) as refused:
        _issue(project, name, made)
    assert said.finding in str(refused.value)
    run(project, 'project.accept_derivation_finding', derivation=name, finding=said.finding,
        by='A. Person', text='Seen')
    _issue(project, name, made)
    assert project[name].frozen


# ---- a person's policy ---------------------------------------------------------------------


def test_an_agent_inside_the_policy_is_recorded_with_who_signed_it(project):
    (name, _made, _), _ = tailored(project, 'Helper', policy='Policy')
    record = project[name]
    kept = len(project['Record'].steps)
    for step in record.steps[kept:]:
        by = step['chosen']['article_model']
        assert by['by'] == 'agent' and by['name'] == 'Helper'
        assert by['approved_by'].startswith('A. Person, by the policy Policy')
        assert content_hash(project['Policy']) in [e['sha256'] for e in step['reads']]
    assert record.unapproved() == []
    with pytest.raises(ProtocolError, match="person's alone"):
        run(project, 'project.issue_derivation', 'Helper', derivation=name, by='A. Person')
    assert agent_levels.OPERATIONS['project.issue_derivation'] is None


@pytest.mark.parametrize(('policy', 'why'), [
    ((1.0, 1.0, 2, []), 'dB deep'), ((30.0, 0.001, 2, []), 'octaves wide'),
    ((30.0, 1.0, 0, []), 'allows 0'), ((30.0, 1.0, 2, [(250.0, 350.0)]), 'reaches into')])
def test_outside_the_policy_an_agent_is_refused_and_a_person_leaves_a_finding(
        project, policy, why):
    deep, wide, most, never = policy
    project['Policy'] = TailoringPolicy('A. Person', deep, wide, most, never)
    before = set(project)
    with pytest.raises(ProtocolError, match=why) as refused:
        tailored(project, 'Helper', policy='Policy')
    assert refused.value.reason == 'person_only' and set(project) == before
    (name, _made, _), _ = tailored(project, policy='Policy')
    step = project[name].steps[-3]
    assert step['operation'] == ops.NOTCHES
    (finding,) = [f for entry in step['quality'] for f in entry.get('findings', ())]
    assert finding['kind'] == 'outside_policy' and why in finding['effect']


def test_an_agent_without_a_policy_is_refused_and_leaves_nothing(project):
    before = set(project)
    with pytest.raises(ProtocolError, match='only inside a tailoring policy') as refused:
        tailored(project, 'Helper')
    assert refused.value.reason == 'person_only' and set(project) == before
    with pytest.raises(ProtocolError, match='only inside a tailoring policy'):
        run(project, 'project.tailor_notches', 'Helper', specification='Spec',
            article_model='Bracket', limits=LIMITS)


def test_an_agent_signs_no_policy_and_brings_no_checks(project, tmp_path):
    given = {'by': 'A. Person', 'deepest_db': 6.0, 'widest_octaves': 0.5, 'most': 3}
    for op, params in (('project.new_tailoring_policy', given),
                       ('project.set_model_ledger', {'article_model': 'Bracket', 'path': 'x'}),
                       ('project.import_article_model', {'path': 'x', 'ledger_path': 'y'})):
        with pytest.raises(ProtocolError) as refused:
            run(project, op, 'Helper', **params)
        assert refused.value.reason == 'person_only'
    assert agent_levels.OPERATIONS['project.new_tailoring_policy'] is None
    assert agent_levels.OPERATIONS['project.set_model_ledger'] is None
    run(project, 'project.new_tailoring_policy', name='Mine', never='20-50, 300-320', **given)
    assert project['Mine'].never == [(20.0, 50.0), (300.0, 320.0)]
    assert project['Mine'].by == 'A. Person'


# ---- the station, the gauges, the model ----------------------------------------------------


def test_what_the_station_and_a_gauge_cannot_take_is_said(validate):
    model = article(station={'voltage_peak_v': 0.5, 'voltage_rms_v': 0.1},
                    limits=[{'channel': 2, 'statistic': 'band_rms', 'value': 0.1},
                            {'channel': 2, 'statistic': 'psd', 'value': 1e-4}])
    project = issued(model)
    (name, _made, _), views = tailored(project, limits='')
    wire_views(views, validate)
    found = {f['kind']: f for step in project[name].steps
             for entry in step.get('quality', ()) for f in entry.get('findings', ())}
    assert found['peak_drive']['limit'] == 0.5, 'as the check before an issue reads it'
    assert found['over_station']['limit'] == 0.1 and found['over_response']


def test_the_check_before_issue_reads_the_station_by_the_model_s_limits(monkeypatch):
    model, read = article(station={'voltage_peak_v': 0.5, 'voltage_rms_v': 0.1}), []
    project = issued(model)
    monkeypatch.setattr(ops, 'from_drives', lambda rated: read.append(rated) or [])
    (name, *_), _ = tailored(project)
    (rated,) = read
    (drive,) = [each for each in rated.demands if each.kind == 'drive']
    assert drive.rating == 0.5, 'by the limits the model holds'
    (step,) = [s for s in project[name].steps if s['operation'] == ops.FEASIBILITY]
    (finding,) = step['quality'][0]['findings']
    assert (finding['kind'], finding['limit']) == ('over_station', 0.1), 'the rms is held here'


def test_what_is_simulated_stays_marked(project):
    assert project['Spec'].source == HARDWARE and project['Bracket'].source == SIM
    (_name, made, predicted), _ = tailored(project)
    assert project[made].source == SIM and project[predicted].source == SIM


def test_several_drives_say_that_their_controls_were_not_mapped():
    assert ops.mapping_gap(article()) == ''
    assert 'not mapped again' in ops.mapping_gap(article(drives=2))


def test_a_model_comes_in_with_its_checks_and_a_longer_ledger_is_followed(
        project, tmp_path, validate):
    model = article(checked=False)
    folder = am.write(model, tmp_path / 'model')
    paths = []
    model.set_ledger(am.checked_now(model, 'current'))
    for verdict in ('current', 'drifted'):
        if verdict == 'drifted':
            model.set_ledger(am.checked_now(model, verdict))
        paths.append(tmp_path / f'{verdict}.json')
        paths[-1].write_text(json.dumps(model.ledger))
    del project['Bracket']
    views = run(project, 'project.import_article_model', path=str(folder),
                ledger_path=str(paths[0]))
    wire_views(views, validate)
    assert project['Bracket'].last_check.current
    (name, *_), _ = tailored(project)
    _reading, resting = run(project, 'project.set_model_ledger', article_model='Bracket',
                            path=str(paths[1]))
    assert [row[0] for row in resting['rows']] == [name]
    with pytest.raises(ProtocolError, match='only added to'):
        run(project, 'project.set_model_ledger', article_model='Bracket', path=str(paths[0]))
    with pytest.raises(ProtocolError, match='not an article model'):
        run(project, 'project.import_article_model', path=str(tmp_path))


def test_it_opens_again_as_it_was_saved(project, tmp_path):
    tailored(project, policy='Policy')
    run(project, 'project.new_test_series', environment='Life', name='Series')
    path = project.save(tmp_path / 'tailored.hforge')
    again = Project.open(path or tmp_path / 'tailored.hforge')
    for name in ('Bracket', 'Policy', 'Series'):
        assert again[name] == project[name]
        assert content_hash(again[name]) == content_hash(project[name])


# ---- the test series -----------------------------------------------------------------------


def test_a_series_is_made_edited_and_listed(project, validate):
    (view,) = run(project, 'project.new_test_series', environment='Life', name='Series')
    wire_views([view], validate)
    series = project['Series']
    assert isinstance(series, TestSeries)
    (test,) = series.tests
    assert test['levels'] == [] and 'the levels and how long at each' in series.missing('Spec')
    run(project, 'project.edit_series_test', series='Series', test='Spec', axis='Vertical',
        levels='-12: 60, -6: 60, 0: 600', pass_conditions='No crack\nNo loose part')
    assert series.tests[0]['levels'][0] == {'db': -12.0, 'duration_s': 60.0}
    assert series.missing('Spec') == []
    run(project, 'project.add_series_test', series='Series', specification='Spec', name='Lateral',
        article_model='Bracket')
    run(project, 'project.edit_series_test', series='Series', test='Lateral', before='Spec')
    assert [t['name'] for t in series.tests] == ['Lateral', 'Spec']
    assert series.tests[0]['article_model']['model_hash'] == project['Bracket'].model_hash
    (listed,) = run(project, 'project.test_series', series='Series')
    assert [row[1] for row in listed['rows']] == ['Lateral', 'Spec']
    run(project, 'project.remove_series_test', series='Series', test='Lateral')
    assert len(series.tests) == 1
    for op, given, why in (
            ('project.edit_series_test', {'test': 'Spec'}, 'nothing was given'),
            ('project.edit_series_test', {'test': 'Spec', 'levels': '3: 60'}, 'under the spec'),
            ('project.edit_series_test', {'test': 'Spec', 'levels': 'loud'}, 'pairs'),
            ('project.add_series_test', {'specification': 'Flight 1'}, 'is not issued')):
        with pytest.raises(ProtocolError, match=why):
            run(project, op, series='Series', **given)


def test_the_operations_are_offered_where_a_revision_is_checked():
    offered = {each.op for each in STAGE_OPERATIONS['check_issue']}
    assert {op.id for op in ops.OPERATIONS} <= offered


# ---- how long it takes ---------------------------------------------------------------------


@pytest.mark.timing
def test_a_tailoring_is_quicker_than_deriving_again():
    """Twelve hours of field data is not needed to show it: 60 captures of 20 records on 3,961
    lines, and a model of 3,981 lines. The bound is loose, a share of the same machine's time."""
    project = issued()
    project['Bracket'] = article(df=0.5)
    rng = np.random.default_rng(3)
    f = np.arange(20.0, 2000.5, 0.5)
    names = []
    for k in range(60):
        psd = Psd(f, 0.01 * G2 * rng.lognormal(0.0, 0.3, (20, f.size)), response_dof=[CONTROL] * 20,
                  ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')
        psd.source = SIM
        names.append(project.add(f'Capture {k + 1}', psd))
        run(project, 'project.add_environment_source', environment='Life', event='Cruise',
            source=names[-1], source_class='field')
    run(project, 'project.start_derivation', environment='Life', event='Cruise', name='Large')
    run(project, 'project.derive_specification', source=names[0], more='\n'.join(names[1:]),
        derivation='Large')
    run(project, 'project.issue_derivation', derivation='Large', by='A. Person')
    took = {}

    def timed(what, call):
        start = time.perf_counter()
        out = call()
        took[what] = time.perf_counter() - start
        return out

    limits = f'{WATCHED}: 0.05'
    (name, *_), _ = timed('first', lambda: tailored(project, derivation='Large', limits=limits))
    timed('same model', lambda: tailored(project, derivation='Large', limits=limits))
    project.add('Refreshed', article(df=0.5, f0=320.0))
    timed('changed model', lambda: run(project, TAILOR, derivation='Large',
                                       article_model='Refreshed', limits=limits))
    said = timed('everything again', lambda: replay(project, project[name]))
    assert said['matches']
    print({what: round(seconds, 3) for what, seconds in took.items()})
    assert max(took['first'], took['changed model']) < 0.5 * took['everything again']
