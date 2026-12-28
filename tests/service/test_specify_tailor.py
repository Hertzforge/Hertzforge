"""Tailoring a derivation to an article model, by whom and within what, and the test series made
from what is issued."""

from __future__ import annotations

import copy
import json
import re
import time

import numpy as np
import pytest
from issue_checks import accept_no_check
from model_refresh import refresh_of

from hertzforge import Project
from hertzforge.core import article_model as am
from hertzforge.core import tailoring as tl
from hertzforge.core.brought_in import waits
from hertzforge.core.data import HARDWARE, SIM, Psd
from hertzforge.core.derivation import StageCache, open_findings, replay
from hertzforge.core.environment import PREDICTED, content_hash
from hertzforge.core.specify_findings import KINDS
from hertzforge.core.tailoring import TailoringPolicy
from hertzforge.core.tailoring_policy import TWO_PEOPLE
from hertzforge.core.test_series import PHASES, TERMS, TestSeries
from hertzforge.service import acting, agent_levels, projects
from hertzforge.service import ops_specify_tailor as ops
from hertzforge.service.descriptors import REQUIRED
from hertzforge.service.ops_environment import STAGE_OPERATIONS
from hertzforge.service.protocol import ProtocolError

from .conftest import wire_views
from .specify_requests import made_since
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


def derived():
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
    before = dict(p)
    run(p, 'project.derive_specification', source='Flight 1', more='Flight 2',
        derivation='Record')
    (made,) = made_since(p, before)
    p.rename(made, 'Spec')
    accept_no_check(p)
    return p


def issued(model=None):
    p = derived()
    run(p, 'project.issue_derivation', with_open=True, derivation='Record', by='A. Person')
    p.add('Bracket', article() if model is None else model)
    p.add('Policy', TailoringPolicy('A. Person', 30.0, 1.0, 2, [(20.0, 100.0)],
                                    classes={'feasibility': {'state': 'without_person'}}))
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


def agreed(p):
    """The specification issued, tested by a series, and that signed by a person: what an agent
    tailors."""
    if not p['Life'].specifications:
        accept_no_check(p)
        run(p, 'project.issue_derivation', with_open=True, derivation='Record', by='A. Person',
            specification='Spec')
    series_of(p)
    if len(p['Series'].tests[0]['controls']) > 1:
        run(p, 'project.edit_series_test', series='Series', test='Spec', control_law='average')
    sign(p, 'before_measuring', policy='Policy')
    return p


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
    assert 'sha256' not in attach['note'] and 'level 1, current at check 1' in attach['note']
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
    run(project, 'project.issue_derivation', with_open=True, derivation=name, by='A. Person', specification=made)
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
    run(project, 'project.issue_derivation', with_open=True, derivation=first, by='A. Person', specification=made)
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
                     'name', 'by', 'specification', 'controls'}, 'none of which is a level'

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
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, derivation=name, by='A. Person', specification=made)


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
        if each.severity == 'blocks' and each.kind != 'no_check']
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
    agreed(project)
    (name, _made, _), _ = tailored(project, 'Helper', policy='Policy')
    record = project[name]
    kept = len(project['Record'].steps)
    for step in record.steps[kept:]:
        by = step['chosen']['article_model']
        assert by['by'] == 'agent' and by['name'] == 'Helper'
        assert by['policy'].startswith('Policy, ') and 'signed by A. Person' in by['policy']
        assert 'approved_by' not in by, 'signing a policy approves no value'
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
    agreed(project)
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
    agreed(project)
    before = set(project)
    with pytest.raises(ProtocolError, match='only inside a tailoring policy') as refused:
        tailored(project, 'Helper')
    assert refused.value.reason == 'person_only' and set(project) == before
    with pytest.raises(ProtocolError, match='only inside a tailoring policy'):
        run(project, 'project.tailor_notches', 'Helper', specification='Spec',
            article_model='Bracket', limits=LIMITS)


def test_an_agent_signs_no_policy_and_brings_no_checks(project, tmp_path):
    given = {'by': 'A. Person', 'deepest_db': 6.0, 'widest_octaves': 0.5, 'most': 3,
             'notches': 'with_person', 'basis': 'As agreed', 'two_people': 'required'}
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


def test_a_series_keeps_who_chose_each_value(project, tmp_path):
    helper = {'by': 'agent', 'name': 'helper'}
    run(project, 'project.new_test_series', environment='Life', name='Series')
    run(project, 'project.edit_series_test', 'helper', series='Series', test='Spec', axis='Z',
        new_name='Lateral')
    run(project, 'project.edit_series_test', series='Series', test='Lateral', note='Seen')
    # an agent takes none out of a series nobody signed (`test_specify_series_hold`)
    views = run(project, 'project.remove_series_test', series='Series', test='Lateral')
    made, first, second, last = project['Series'].chosen
    assert made['chosen']['environment'] == {'by': 'person'} and made['test'] == ''
    assert first['test'] == 'Lateral' and first['chosen'] == dict.fromkeys(
        ('test', 'axis', 'new_name'), helper)
    assert second['chosen']['note'] == {'by': 'person'}
    assert last['operation'] == 'project.remove_series_test' and last['chosen']['test'] == {
        'by': 'person'}
    table = next(view for view in views if view.get('title') == 'Who Chose')
    assert table['rows'][1][1:] == ['Edit Test of Series', 'Lateral', ', '.join(
        f'{label} (agent helper)' for label in ('Test', 'Axis or configuration', 'New name'))]
    # one refused changes nothing
    with pytest.raises(ProtocolError):
        run(project, 'project.remove_series_test', 'helper', series='Series', test='Lateral')
    assert len(project['Series'].chosen) == 4
    project.save(tmp_path / 'series.hforge')
    assert Project.open(tmp_path / 'series.hforge')['Series'] == project['Series']


def test_a_model_says_who_imported_it(project, tmp_path):
    am.write(project['Bracket'], tmp_path / 'model')
    before = content_hash(project['Bracket'])
    for agent, said in ((None, {'by': 'person'}), ('helper', {'by': 'agent', 'name': 'helper'})):
        name = f'By {agent}'
        views = run(project, 'project.import_article_model', agent, path=str(tmp_path / 'model'),
                    name=name)
        assert project[name].imported_by == said and content_hash(project[name]) == before
        assert 'Imported by' in [row['label'] for row in views[0]['rows']]
    project.save(tmp_path / 'models.hforge')
    assert Project.open(tmp_path / 'models.hforge')['By helper'].imported_by == {
        'by': 'agent', 'name': 'helper'}


def test_a_series_is_made_edited_and_listed(project, validate):
    views = run(project, 'project.new_test_series', environment='Life', name='Series')
    wire_views(views, validate)
    series = project['Series']
    assert isinstance(series, TestSeries)
    (test,) = series.tests
    assert test['levels'] == [] and 'the levels and how long at each' in series.missing('Spec')
    run(project, 'project.edit_series_test', series='Series', test='Spec', axis='Vertical',
        levels='-12: 60, -6: 60, 0: 600', pass_conditions='No crack\nNo loose part',
        module='random')
    assert series.tests[0]['levels'][0] == {'db': -12.0, 'duration_s': 60.0}
    assert series.missing('Spec') == []
    run(project, 'project.add_series_test', series='Series', specification='Spec', name='Lateral',
        article_model='Bracket')
    run(project, 'project.edit_series_test', series='Series', test='Lateral', before='Spec')
    assert [t['name'] for t in series.tests] == ['Lateral', 'Spec']
    assert series.tests[0]['article_model']['model_hash'] == project['Bracket'].model_hash
    listed, *_rest = run(project, 'project.test_series', series='Series')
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
    before = dict(project)
    run(project, 'project.derive_specification', source=names[0], more='\n'.join(names[1:]),
        derivation='Large')
    (made,) = made_since(project, before)
    project.rename(made, 'Large Spec')    # beside the one in force, not its next revision
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, derivation='Large', by='A. Person',
        name='Large Spec')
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


# ---- what an agent may not undo, and what is issued ----------------------------------------


def test_a_tailored_derivation_is_issued_without_naming_the_specification(project):
    (name, made, _predicted), _ = tailored(project)
    run(project, 'project.issue_derivation', with_open=True, derivation=name, by='A. Person')
    (entry,) = project[project[name].environment].specifications
    called = entry['revisions'][-1]['specification']
    assert (entry['name'], called) == ('Spec', 'Spec Revision B') and made not in project
    assert called in project and project[name].specification['name'] == called


def chosen_in(project, name, op):
    return next(s for s in project[name].steps if s['operation'] == op)['chosen']


def test_an_agent_does_not_undo_a_notch_a_person_made(project):
    """A person's limit of 0.05 notches about 20.7 dB; an agent's of 1000, inside every bound of
    the policy, would notch nothing."""
    agreed(project)
    (_first, notched, _), _ = tailored(project, limits=f'{WATCHED}: 0.05')
    deepest = 10 * np.log10(np.nanmax(tl.depth_ratio(project['Spec'], project[notched])))
    assert 20.0 < deepest < 21.5
    before = set(project)
    for limits in (f'{WATCHED}: 1000', f'{WATCHED}: 0.06', ''):
        with pytest.raises(ProtocolError, match='a person') as refused:
            tailored(project, 'Helper', policy='Policy', limits=limits)
        assert refused.value.reason == 'person_only' and set(project) == before
    # the same, or deeper, it may; and a person may loosen it
    tailored(project, 'Helper', policy='Policy', limits=f'{WATCHED}: 0.04')
    (_name, looser, _), _ = tailored(project, limits=f'{WATCHED}: 0.5')
    (again, _made, _), _ = tailored(project, 'Helper', policy='Policy', limits=f'{WATCHED}: 0.5')
    assert again != _name and looser


def test_an_agent_s_values_are_its_own_with_the_policy_as_their_basis(project):
    agreed(project)
    (name, _made, _), _ = tailored(project, 'Helper', policy='Policy')
    for op in ops.STEPS:
        for key, who in chosen_in(project, name, op).items():
            assert 'approved_by' not in who, f'{key}: no person approved it'
            if who['by'] == 'agent':
                assert who['name'] == 'Helper' and who['policy'].startswith('Policy')
                assert project['Policy'].sha256[:8] not in who['policy']
    assert project[name].unapproved() == []


# ---- the classes of the policy -------------------------------------------------------------

AGREED = {'low': 250.0, 'high': 360.0, 'owner': 'B. Person', 'limit_channel': WATCHED,
          'deepest_db': 12.0, 'widest_octaves': 0.5, 'basis': 'The strength of the joint'}


#: every class allowed, as each test says otherwise: a policy allows nothing it does not state
ALLOWED = {'feasibility': 'without_person', 'notches': 'without_person',
           'reference': 'without_person', 'reshape': 'with_person'}


def policy_of(**classes):
    return TailoringPolicy('A. Person', classes={
        name: {'state': state, **classes.get(name, {})} for name, state in ALLOWED.items()})


def test_a_policy_is_signed_class_by_class_through_the_panel(project, validate):
    views = run(project, 'project.new_tailoring_policy', by='A. Person', name='Classes',
                two_people='not_required',
                feasibility='without_person', notches='without_person', reshape='with_person',
                basis='As agreed',
                controls='101Z+, 111Z+', response_share=0.9, reference='with_person',
                notch_bands='250-360; 12; 0.5; 102Z+; B. Person; Joint; as tested\n500-; 3; 0.2; ; '
                            'B. Person', cross_bands='20-2000; 0, 0.9; -90, 90',
                match_gauges=WATCHED, change_bands='100-500; 3; 6', most=2, never='20-50')
    wire_views(views, validate)
    held = project['Classes'].classes
    assert held['feasibility']['gauges'] == ['101Z+', '111Z+']
    assert held['feasibility']['response_share'] == 0.9
    first, second = held['notches']['bands']
    assert first == {**AGREED, 'basis': 'Joint; as tested'}
    assert second['high'] is None and second['limit_channel'] is None and second['basis'] == ''
    assert held['reference']['state'] == 'with_person'
    assert held['reference']['bands'][0]['phase_deg'] == [-90.0, 90.0]
    assert held['reshape']['bands'][0]['down_db'] == 6.0
    for wrong in ({'notch_bands': '250; 12'}, {'change_bands': '100-500; up; 6'},
                  {'reshape': 'without_person'}, {'deepest_db': 6.0}):
        with pytest.raises(ProtocolError):
            run(project, 'project.new_tailoring_policy', **{
                'by': 'A. Person', 'basis': 'As agreed', 'notches': 'with_person',
                'two_people': 'required',
                'reshape': 'with_person', **wrong})


def test_a_class_not_allowed_is_refused_to_a_person_too(project):
    project['Policy'] = policy_of(notches={'state': 'not_allowed', 'bands': [AGREED]})
    agreed(project)
    before = set(project)
    for agent in (None, 'Helper'):
        with pytest.raises(ProtocolError, match='does not allow notches'):
            tailored(project, agent, policy='Policy')
        assert set(project) == before


def test_a_class_with_a_person_lets_an_agent_prepare_what_a_person_approves(project):
    project['Policy'] = policy_of(notches={'state': 'with_person', 'bands': [AGREED]})
    agreed(project)
    (name, made, _), _ = tailored(project, 'Helper', policy='Policy')
    waiting = {project[name].steps[k]['operation'] for k, _key in project[name].unapproved()}
    assert waiting == {ops.NOTCHES}
    with pytest.raises(ProtocolError, match='approve'):
        run(project, 'project.issue_derivation', with_open=True, derivation=name, by='A. Person')
    run(project, 'project.issue_derivation', with_open=True, derivation=name, by='A. Person', approve_agent=True)
    # it is listed as the next revision of the specification it revises, and named for it
    assert made not in project
    assert project[name].specification['name'] == 'Spec Revision B'
    assert project[project[name].environment].specifications[0]['name'] == 'Spec'


def test_a_notch_outside_every_agreed_band_needs_a_person(project):
    project['Policy'] = policy_of(notches={'bands': [{**AGREED, 'low': 400.0, 'high': 900.0}]})
    agreed(project)
    with pytest.raises(ProtocolError, match='not inside a band') as refused:
        tailored(project, 'Helper', policy='Policy')
    assert refused.value.reason == 'person_only'
    (name, _made, _), _ = tailored(project, policy='Policy')
    assert any('not inside a band' in each.finding for each in open_findings(project, project[name]))


# ---- the control set, the limit channel, the cross terms and the levels ----------------------


def step_of(project, name, op):
    return [step for step in project[name].steps if step['operation'] == op][-1]


def on_two_drives(**classes):
    """An issued specification of two controls that gives only levels, and an article with two
    drives; the revision is attached and open."""
    p = Project('Two Drives')
    f = np.arange(20.0, 1901.0, 5.0)
    levels = Psd(f, [0.01 * G2 * np.ones(f.size), 0.02 * G2 * np.ones(f.size)],
                 response_dof=[CONTROL, '111Z+'], ordinate_dim='acceleration**2/frequency')
    levels.source = HARDWARE
    p.add('Field', levels)
    run(p, 'project.new_environment', name='Life')
    run(p, 'project.add_environment_event', environment='Life', event='Cruise', kind='random',
        duration_s=60.0, occurrences=1)
    run(p, 'project.add_environment_source', environment='Life', event='Cruise', source='Field',
        source_class='field')
    run(p, 'project.start_derivation', environment='Life', event='Cruise', name='Record')
    run(p, 'project.reference_from_levels', source='Field', cross='none', derivation='Record')
    p.rename(p['Record'].steps[-1]['produced'][-1]['name'], 'Spec')
    f = np.arange(10.0, 2001.0, 2.0)
    mix = np.array([[1.0, 0.6j], [0.4, 1.0], [0.5, 0.5]])
    p.add('Bracket', am.simulated(
        f, np.broadcast_to(mix, (f.size, 3, 2)),
        [{'node': n, 'direction': 'Z+', 'role': r} for n, r in (
            ('101', 'control'), ('111', 'control'), ('102', 'limit'))],
        [{'node': str(k), 'direction': 'Z+'} for k in (1, 2)]))
    p.add('Policy', policy_of(**classes))
    run(p, ops.ATTACH, derivation='Record', article_model='Bracket', specification='Spec')
    return p


def agreed_two_drives(**classes):
    """`on_two_drives`, issued and `agreed`, and its next revision open with the model attached."""
    p = agreed(on_two_drives(**classes))
    run(p, 'project.start_derivation', environment='Life', event='Cruise', name='Next',
        revises='Record', steps_kept='all')
    return p


def test_the_control_set_is_chosen_from_the_gauges_the_policy_names():
    p = agreed_two_drives(feasibility={'gauges': [CONTROL]})
    given = {'derivation': 'Next', 'article_model': 'Bracket', 'policy': 'Policy',
             'specification': 'Spec'}
    with pytest.raises(ProtocolError, match='not a gauge the policy names') as refused:
        run(p, ops.CONTROLS, 'Helper', controls=f'{CONTROL}, 111Z+', **given)
    assert refused.value.reason == 'person_only'
    spec = content_hash(p['Spec'])
    run(p, ops.CONTROLS, 'Helper', **given)
    held = step_of(p, 'Next', ops.CONTROLS)
    assert held['quality'][0]['controls'] == [CONTROL] and 'law' not in str(held['params'])
    assert content_hash(p['Spec']) == spec and held['produced'] == []
    # what follows is worked out at that set, and says so for a replay
    run(p, ops.FEASIBILITY, 'Helper', **given)
    assert step_of(p, 'Next', ops.FEASIBILITY)['params']['controls'] == CONTROL
    with pytest.raises(ProtocolError, match='choose it first'):
        run(p, ops.FEASIBILITY, controls='111Z+', **given)
    assert replay(p, p['Next'])['matches']


@pytest.mark.parametrize('cross', ('measured', 'buzz_test', 'minimum_drive', 'none'))
def test_cross_terms_left_open_are_filled_inside_the_bounds_and_no_level_changes(cross):
    p = agreed_two_drives(reference={'bands': [{'low': 10.0, 'high': 2000.0, 'coherence': [0.0, 1.0],
                                            'phase_deg': [-180.0, 180.0]}]})
    given = {'derivation': 'Next', 'article_model': 'Bracket', 'policy': 'Policy',
             'specification': 'Spec', 'cross': cross}
    views = run(p, ops.REFERENCE, 'Helper', name='Filled', **given)
    drawn = {each['title']: each['series'] for each in views if each['view'] == 'spectrum'}
    assert [each['y'][5] for each in drawn['Filled: levels']] == pytest.approx([0.01, 0.02])
    assert ('Filled: coherence' in drawn) == ('Filled: phase' in drawn) == (cross != 'none')
    made = p['Filled']
    assert made.num_records == 4 and made.interpolation == 'bin'
    np.testing.assert_allclose(made.ordinate[0].real, 0.01 * G2, rtol=1e-9)
    np.testing.assert_allclose(made.ordinate[3].real, 0.02 * G2, rtol=1e-9)
    assert all(not who.get('approved_by') for who in chosen_in(p, 'Next', ops.REFERENCE).values())
    run(p, TAILOR, derivation='Next', article_model='Bracket')
    assert step_of(p, 'Next', ops.NOTCHES)['reads'][1]['name'] == 'Filled', 'notched after it'
    if cross == 'buzz_test':
        said = str(step_of(p, 'Next', ops.REFERENCE)['quality'])
        assert 'identification at level' in said and 'uncorrelated drives' in said
        assert 'shrinks as the mounting departs' in said
    assert replay(p, p['Next'])['matches']


@pytest.mark.parametrize(('cross', 'level', 'words'), [
    ('buzz_test', None, 'read at level 0 of the model, its lowest'),
    ('buzz_test', 1, 'read at level 1 of the model'),
    ('measured', None, 'read at level 1 of the model, its highest'),
    ('minimum_drive', None, 'read at level 1 of the model, its highest')])
def test_a_fill_names_the_level_it_read(cross, level, words):
    """The model is attached at its highest; a buzz test reads its lowest beside that."""
    p = on_two_drives(reference={'bands': [{'low': 10.0, 'high': 2000.0, 'coherence': [0.0, 1.0],
                                            'phase_deg': [-180.0, 180.0]}]})
    run(p, ops.REFERENCE, derivation='Record', article_model='Bracket', specification='Spec',
        cross=cross, **({} if level is None else {'level': level}))
    note = step_of(p, 'Record', ops.REFERENCE)['note']
    assert words in note and ('its' in note.split('of the model')[1][:6]) == (level is None)
    assert replay(p, p['Record'])['matches']


def test_the_buzz_test_says_where_its_low_level_data_comes_from():
    from hertzforge.core import tailoring_classes as tc

    (said,) = [each for each in ops.OPERATIONS if each.id == ops.REFERENCE]
    assert 'the station identified on the mounted article' in said.summary
    (cross,) = [each for each in said.params if each.name == 'cross']
    assert {each.value for each in cross.options} == {*tc.CROSS}


def test_cross_terms_outside_the_bounds_need_a_person():
    p = agreed_two_drives(reference={'bands': [{'low': 10.0, 'high': 2000.0, 'coherence': [0.0, 0.5],
                                            'phase_deg': [-180.0, 180.0]}]})
    given = {'derivation': 'Next', 'article_model': 'Bracket', 'policy': 'Policy',
             'specification': 'Spec', 'cross': 'minimum_drive'}
    with pytest.raises(ProtocolError, match='outside its bounds') as refused:
        run(p, ops.REFERENCE, 'Helper', **given)
    assert refused.value.reason == 'person_only'
    run(p, ops.REFERENCE, **given)
    assert any('outside its bounds' in f.finding for f in open_findings(p, p['Next']))


@pytest.mark.parametrize('gauge', [WATCHED, None])
def test_a_limit_channel_goes_with_the_revision_for_the_test_module(project, gauge):
    from hertzforge.core.tailoring_classes import carried

    project['Policy'] = policy_of(notches={'bands': [{**AGREED, 'limit_channel': gauge}]})
    agreed(project)
    (name, _made, _), _ = tailored(project, 'Helper', policy='Policy')
    said, held = step_of(project, name, ops.NOTCHES)['note'], carried(project[name],
                                                                      'limit_channels')
    if gauge is None:
        assert held is None and 'is all there is: no limit channel' in said
        return
    (channel,) = held
    assert channel['dof'] == WATCHED and channel['owner'] == 'B. Person'
    assert channel['limit'] == [[250.0, pytest.approx(1.0)], [360.0, pytest.approx(1.0)]]
    assert channel['unit'] == '(g)^2/Hz' and channel['predicted'][0]['depth_db'] > 1.0
    assert f'prediction of what the limit channel {WATCHED}' in said


def test_a_share_of_a_limit_over_the_policy_waits_for_a_person(project):
    project['Policy'] = policy_of(notches={'bands': [AGREED]}, feasibility={'drive_share': 0.01})
    agreed(project)
    (name, _made, _), _ = tailored(project, 'Helper', policy='Policy')
    assert any('the policy allows 1%' in each.finding for each in open_findings(project, project[name]))


# ---- the levels, from the response -----------------------------------------------------------


def with_field_response(up=20.0, down=20.0, state='with_person'):
    """A specification derived from flights that also had the watched gauge, whose response in
    flight was flat where the article's is not."""
    p = Project('Matching')
    f = np.arange(20.0, 1901.0, 5.0)
    for k, level in enumerate((0.010, 0.012), 1):
        psd = Psd(f, [level * G2 * np.ones(f.size), 4 * level * G2 * np.ones(f.size)],
                  response_dof=[CONTROL, WATCHED], ordinate_dim='acceleration**2/frequency')
        psd.source = HARDWARE
        p.add(f'Flight {k}', psd)
    run(p, 'project.new_environment', name='Life')
    run(p, 'project.add_environment_event', environment='Life', event='Cruise', kind='random',
        duration_s=60.0, occurrences=10)
    for k in (1, 2):
        run(p, 'project.add_environment_source', environment='Life', event='Cruise',
            source=f'Flight {k}', source_class='field')
    run(p, 'project.start_derivation', environment='Life', event='Cruise', name='Record')
    run(p, 'project.derive_specification', source='Flight 1', more='Flight 2', margin_db=3.0,
        dof=CONTROL, derivation='Record')
    p.rename(p['Record'].steps[-1]['produced'][-1]['name'], 'Spec')
    accept_no_check(p)
    run(p, 'project.issue_derivation', with_open=True, derivation='Record', by='A. Person')
    p.add('Bracket', article())
    p.add('Policy', policy_of(notches={'bands': [AGREED]}, reshape={
        'state': state, 'gauges': [WATCHED], 'bands': [
            {'low': 10.0, 'high': 2000.0, 'up_db': up, 'down_db': down}]}))
    p.start_derivation('Life', 'Cruise', revises='Record', keep=1, name='Next', by='A. Person')
    run(p, ops.ATTACH, derivation='Next', article_model='Bracket', specification='Spec')
    return p


RESHAPE = {'derivation': 'Next', 'article_model': 'Bracket', 'specification': 'Spec',
           'policy': 'Policy', 'name': 'Matched'}


def test_the_levels_are_the_derivation_run_again_through_the_model():
    p = with_field_response(up=60.0, down=60.0)
    kept = p['Next'].steps[:1]
    sources = [content_hash(p[f'Flight {k}']) for k in (1, 2)]
    run(p, ops.LEVELS, **RESHAPE)
    after = tl.predict(p['Bracket'], p['Matched'])
    row = after.rows.index(WATCHED)
    # the same statistic and the same margin on the watched gauge's own flights
    again = Project()
    for k in (1, 2):
        again.add(f'Flight {k}', p[f'Flight {k}'].kept([1]))
    run(again, 'project.derive_specification', source='Flight 1', more='Flight 2', margin_db=3.0)
    want = float(np.max(np.real(again[list(again)[-1]].ordinate)))
    there = (after.frequency > 100) & (after.frequency < 1500) & after.judged
    got = 10 * np.log10(after.asd[there, row] / want)
    assert got.min() > -1.5 and np.median(got) < 3.0, 'an envelope of straight lines over it'
    held = step_of(p, 'Next', ops.LEVELS)
    assert p['Next'].steps[:1] == kept, 'the steps it ran again are as they were'
    assert [content_hash(p[f'Flight {k}']) for k in (1, 2)] == sources
    assert held['quality'][0]['matched'] == [WATCHED] and held['quality'][0]['down_db'] > 1.0
    assert replay(p, p['Next'])['matches']


def test_an_agent_prepares_the_levels_and_only_a_person_makes_them_count():
    p = agreed(with_field_response(up=60.0, down=60.0))
    run(p, ops.LEVELS, 'Helper', **RESHAPE)
    assert {p['Next'].steps[k]['operation'] for k, _key in p['Next'].unapproved()} == {ops.LEVELS}
    run(p, TAILOR, 'Helper', derivation='Next', article_model='Bracket', policy='Policy')
    assert step_of(p, 'Next', ops.NOTCHES)['reads'][1]['name'] == 'Matched'
    with pytest.raises(ProtocolError, match='approve'):
        run(p, 'project.issue_derivation', with_open=True, derivation='Next', by='A. Person')
    with pytest.raises(ProtocolError):
        run(p, 'project.issue_derivation', 'Helper', derivation='Next', by='Helper',
            approve_agent=True)
    assert not p['Next'].frozen


@pytest.mark.parametrize('bound', [{'up': 0.1, 'down': 60.0}, {'up': 60.0, 'down': 0.1}])
def test_a_level_over_its_bound_up_or_down_is_not_an_agent_s(bound):
    p = agreed(with_field_response(**bound))
    before = set(p)
    with pytest.raises(ProtocolError, match='over its bound') as refused:
        run(p, ops.LEVELS, 'Helper', **RESHAPE)
    assert refused.value.reason == 'person_only' and set(p) == before
    assert len(p['Next'].steps) == 2
    run(p, ops.LEVELS, **RESHAPE)
    assert any('over its bound' in each.finding for each in open_findings(p, p['Next']))


def test_the_levels_are_not_taken_again_without_a_policy_that_allows_it():
    p = with_field_response(state='not_allowed')
    with pytest.raises(ProtocolError, match='does not allow'):
        run(p, ops.LEVELS, **RESHAPE)
    with pytest.raises(ProtocolError, match='only by a policy'):
        run(p, ops.LEVELS, **{**RESHAPE, 'policy': ''})


def test_no_class_changes_the_margin_the_duration_or_the_statistic():
    held = {'margin', 'margin_db', 'coverage', 'confidence', 'statistic', 'occurrences',
            'exponent', 'sigma_db', 'weights', 'adders', 'control_law'}
    for op in ops.OPERATIONS:
        if op.id in (*ops.STEPS, *ops.BESIDE, TAILOR):
            assert not held & {param.name for param in op.params}, op.id


# ---- signing a series, its file, and what measuring needs --------------------------------------


def series_of(project):
    run(project, 'project.new_test_series', environment='Life', name='Series')
    run(project, 'project.edit_series_test', series='Series', test='Spec', axis='Vertical',
        levels='0: 60', pass_conditions='No crack', module='random')
    return project['Series']


#: who gives each signature here: two people, as a policy that does not say asks for
SIGNERS = {'before_measuring': 'A. Person', 'tailored_setups': 'B. Person'}


def sign(project, phase, agent=None, **given):
    return run(project, 'project.sign_test_series', agent, series='Series', phase=phase,
               **{'by': SIGNERS[phase], **given})


def test_only_a_person_signs_a_series(project, validate):
    series = series_of(project)
    assert agent_levels.OPERATIONS['project.sign_test_series'] is agent_levels.PERSON_ONLY
    with pytest.raises(ProtocolError) as refused:
        sign(project, 'before_measuring', 'Helper', policy='Policy')
    assert refused.value.reason == 'person_only' and series.signatures == []
    # the act refuses an agent itself, whatever level it was given
    with pytest.raises(ProtocolError) as refused:
        acting.running_as('Helper', ops.sign_test_series, project, {
            'series': 'Series', 'phase': 'before_measuring', 'by': 'A. Person',
            'policy': 'Policy', 'said': ''})
    assert refused.value.reason == 'person_only' and series.signatures == []
    with pytest.raises(ProtocolError, match='no tailoring policy'):
        sign(project, 'before_measuring')
    wire_views(sign(project, 'before_measuring', policy='Policy'), validate)
    assert [each['by'] for each in series.signatures] == ['A. Person']


def test_the_tailored_setup_is_what_the_second_signature_covers(project):
    series = series_of(project)
    sign(project, 'before_measuring', policy='Policy')
    (name, made, _), _ = tailored(project, policy='Policy')
    _issue(project, name, made)
    run(project, 'project.edit_series_test', series='Series', test='Spec', latest=True)
    assert series.tests[0]['article_model']['model_hash'] == project['Bracket'].model_hash
    sign(project, 'tailored_setups')
    assert series.covered(project, 'Spec')
    (later, made, _), _ = tailored(project, derivation=name, limits=f'{WATCHED}: 0.8')
    _issue(project, later, made)
    run(project, 'project.edit_series_test', series='Series', test='Spec', latest=True)
    assert not series.covered(project, 'Spec')


def test_a_refused_edit_leaves_the_revision_as_it_was(project):
    series = series_of(project)
    (name, made, _), _ = tailored(project)
    _issue(project, name, made)
    before = series.as_dict()
    with pytest.raises(ProtocolError):
        run(project, 'project.edit_series_test', series='Series', test='Spec', latest=True,
            levels='3: 60')
    assert series.as_dict() == before


def test_the_envelope_is_built_and_a_revision_checked_against_it(project, validate):
    series = series_of(project)
    with pytest.raises(ProtocolError, match='no envelope'):
        run(project, 'project.check_series_envelope', series='Series', specification='Spec')
    wire_views(run(project, 'project.build_series_envelope', series='Series', policy='Policy'),
               validate)
    assert series.envelope['gauges'][0]['dof'] == CONTROL
    louder = copy.deepcopy(project['Spec'])
    louder.ordinate = np.asarray(louder.ordinate) * 1.5
    project.add('Louder', louder)
    for name, result in (('Spec', 'Inside'), ('Louder', 'Outside')):
        (view,) = run(project, 'project.check_series_envelope', series='Series',
                      specification=name)
        assert view['rows'][0]['value'] == result


def test_what_measuring_needs_is_served(project, validate):
    series_of(project)
    project['Policy'] = policy_of(notches={'bands': [AGREED]})
    project['Series'].set_policy(project, 'Policy')
    views = run(project, 'project.series_needs', series='Series')
    wire_views(views, validate)
    gauges = next(each for each in views if each.get('title') == 'Gauges')
    assert [row[0::3] for row in gauges['rows']] == [[CONTROL, 'Control'], [WATCHED, 'Limit']]


def test_the_pretest_is_counted_by_the_exponent_and_shortens_nothing(project, validate):
    from hertzforge.core.mission import damage_index

    series = series_of(project)
    given = {'series': 'Series', 'test': 'Spec', 'article_model': 'Bracket'}
    with pytest.raises(ProtocolError, match='has no exponent'):
        run(project, 'project.pretest_exposure', **given)
    before, record = series.as_dict(), project['Record'].sha256
    views = run(project, 'project.pretest_exposure', b=8.0, q=10.0, **given)
    wire_views(views, validate)
    assert series.as_dict() == before and project['Record'].sha256 == record
    model, spec = project['Bracket'], project['Spec']
    rows, _notes = ops.se.pretest_share(model, spec, series.tests[0]['levels'], 8.0, 10.0)
    (held,) = rows
    k = int(np.argmin(np.abs(model.frequency - held['frequency'])))
    level = ops.se._level(spec, CONTROL, model.frequency[k:k + 1])[0]
    at = model.frequency[k:k + 1]
    want = sum(damage_index([model.autospectra(n)[k, 0] * G2], at, s, b=8.0, q=10.0)[0]
               for n, s, _db in model.exposure() if n in model.random_levels)
    want /= damage_index([level], at, 60.0, b=8.0, q=10.0)[0]
    assert held['share'] == pytest.approx(want)


def test_the_pretest_of_a_test_with_no_level_is_against_the_time_its_specification_states():
    # the event is 10 times 60 s and the specification was derived for a test of 60 s. The article
    # had s seconds at the density A, the test has 0 dB of its own density T, so with an
    # exponent b on the rms the share is (A/T)^(b/2) s/60, ten times that of the 600 s
    p = derived()
    run(p, 'project.set_test_duration', specification='Spec', test_duration=60.0,
        reason='By hand', derivation='Record')
    run(p, 'project.issue_derivation', with_open=True, derivation='Record', by='A. Person')
    p.add('Bracket', article())
    run(p, 'project.new_test_series', environment='Life', name='Series')
    made = p['Series'].tests[0]['name']
    given = {'series': 'Series', 'test': made, 'article_model': 'Bracket', 'b': 8.0, 'q': 10.0}
    assert p['Series'].tests[0]['levels'] == [] and p['Series'].tests[0]['required_s'] == 600.0

    def share():
        view, said = run(p, 'project.pretest_exposure', **given)
        return (float(view['rows'][-1][3].split(' at ')[0].removeprefix('at least ')),
                ' '.join(each['value'] for each in said['rows']))
    got, said = share()
    assert 'at 0 dB for 60 s, the time on test its specification was derived for' in said
    run(p, 'project.edit_series_test', series='Series', test=made, levels='0: 60')
    assert got == share()[0]
    run(p, 'project.edit_series_test', series='Series', test=made, levels='0: 600')
    assert got == pytest.approx(10.0 * share()[0], rel=1e-3)
    model, spec = p['Bracket'], p[made]
    f = model.frequency[model.valid]
    test = np.interp(f, spec.abscissa, np.real(spec.ordinate[0]))
    level = model.random_levels[-1]             # 10 dB over the one below, which adds 1e-4
    ran = {n: s for n, s, _db in model.exposure()}[level]
    want = np.max((model.autospectra(level)[model.valid, 0] * G2 / test) ** 4.0) * ran / 60.0
    assert got == pytest.approx(want, rel=0.02)


def rows_of(views, title):
    held = next(each for each in views if each.get('title') == title)
    return {row['label']: row for row in held['rows']} if held['view'] == 'reading' \
        else held['rows']


def test_the_terms_are_shown_as_defaults_and_recorded_as_defaults(project, validate):
    (made,) = [op for op in ops.OPERATIONS if op.id == 'project.new_test_series']
    assert {p.name: p.default for p in made.params if p.name in TERMS} == {
        'on_drifted': 'person', 'on_compared': 'person', 'run_by': 'person'}
    series = series_of(project)
    assert series.terms == {'on_drifted': 'person', 'on_compared': 'person', 'run_by': 'person'}
    assert {term: series.chosen[0]['chosen'][term]['by'] for term in TERMS} == dict.fromkeys(
        TERMS, 'default')
    sign(project, 'before_measuring', policy='Policy')
    views = run(project, 'project.set_series_terms', series='Series', on_drifted='step')
    wire_views(views, validate)
    assert series.terms['on_drifted'] == 'step' and series.terms['on_compared'] == 'person'
    assert series.chosen[-1]['chosen'] == {'on_drifted': {'by': 'person'}}
    assert {label: row['value'] for label, row in rows_of(views, 'Terms').items()} == {
        'On Drifted': 'Go on in steps (a person)',
        'On Compared Only': 'Stop for a person (a default)', 'Run by': 'A person (a default)'}
    row = rows_of(views, 'Policy and Signatures')[f'Signed: {PHASES["before_measuring"]}']
    assert 'Not as it was signed: its terms' in row['value'] and row['status'] == 'warn'
    with pytest.raises(ProtocolError, match='nothing was given'):
        run(project, 'project.set_series_terms', series='Series')


def hashes_in(held):
    """Every hash anywhere in what an object writes of itself."""
    return set(re.findall(r'\b[0-9a-f]{64}\b', json.dumps(held)))


def test_a_signature_shows_every_hash_it_covers_in_full(project, validate):
    from .test_specify_agents import ask

    series = series_of(project)
    run(project, 'project.edit_series_test', series='Series', test='Spec',
        recipes='specify.tailored_in_policy')
    for phase, by in SIGNERS.items():
        given = {'series': 'Series', 'by': by, 'policy': 'Policy'}
        views = ask(project, None, 'project.sign_test_series', preview=True, phase=phase,
                    **given)['views']
        wire_views(views, validate)
        ask(project, None, 'project.sign_test_series', phase=phase, **given)
        test = series.tests[0]
        covered = hashes_in(series.signatures[-1])
        covered |= {test['setup']['sha256'], *(each['digest'] for each in test['recipes'])}
        assert len(covered) >= 6
        assert covered <= {row[2] for row in rows_of(views, 'Hashes Covered')}
        assert not re.search(r'\b(?=[0-9a-f]*\d)[0-9a-f]{8,63}\b', json.dumps(views))
    # the other views of a series name the setup, and give no hash to read (ruling R3)
    views = run(project, 'project.test_series', series='Series')
    (row,) = rows_of(views, 'How Each Test Is Run')
    assert row[2] == 'From Spec'
    assert hashes_in(views) == set()


def test_how_each_test_is_run_is_said_and_a_recipe_named_wrong_is_a_finding(project, validate):
    series = series_of(project)
    given = {'series': 'Series', 'test': 'Spec'}
    views = run(project, 'project.edit_series_test', start_mode='By hand',
                recipes='specify.tailored_in_policy; nobody.wrote 3', **given)
    wire_views(views, validate)
    first, second = series.tests[0]['recipes']
    assert first['version'] >= 1 and len(first['digest']) == 64
    assert second == {'name': 'nobody.wrote', 'version': 3, 'digest': ''}
    (row,) = rows_of(views, 'How Each Test Is Run')
    assert row[1] == 'Random' and row[3] == 'By hand'
    assert row[2] == 'From Spec' and row[5] == 'there is no recipe nobody.wrote version 3'
    with pytest.raises(ProtocolError, match='there is no recipe'):
        sign(project, 'before_measuring', policy='Policy')
    for typed, why in (('nobody.wrote', 'nobody.wrote'), ('one two', 'apart by semicolons')):
        with pytest.raises(ProtocolError, match=why):
            run(project, 'project.edit_series_test', recipes=typed, **given)
    # a module no seed fills on this build is named, and its setup says why there is none
    (row,) = rows_of(run(project, 'project.edit_series_test', module='mixed', **given),
                     'How Each Test Is Run')
    assert row[1] == 'Mixed Mode'


def test_a_series_signed_in_an_earlier_form_says_sign_again(project, tmp_path, validate):
    series = series_of(project)
    sign(project, 'before_measuring', policy='Policy')
    held = series.as_dict()
    for term in TERMS:
        held.pop(term)
    for test in held['tests']:
        for name in ('module', 'start_mode', 'setup', 'recipes'):
            test.pop(name)
    for each in held['signatures']:
        each.pop('terms')
    held['format'] = 'hertzforge-test-series/1'
    policy = project['Policy'].as_dict()
    project['Policy'] = TailoringPolicy.from_dict(
        {**policy, 'format': 'hertzforge-tailoring-policy/2'})
    held['policy']['sha256'] = project['Policy'].sha256
    path = tmp_path / 'earlier.json'
    path.write_text(json.dumps(held))
    run(project, 'project.read_test_series', 'Helper', path=str(path), name='Brought')
    assert project['Brought'].signed('before_measuring') is None
    views = run(project, 'project.read_test_series', path=str(path), name='Earlier')
    wire_views(views, validate)
    said = rows_of(views, 'Policy and Signatures')
    for row in (said[f'Signed: {PHASES["before_measuring"]}'], said['Policy']):
        assert row['value'].endswith('signed under an earlier format; sign again')
        assert row['status'] == 'warn'


@pytest.mark.parametrize('said', ['required', 'not_required', None])
def test_who_the_policy_says_signs_is_shown_kept_and_held_to(project, tmp_path, validate, said):
    if said is not None:
        project['Policy'] = TailoringPolicy.from_dict(
            {**project['Policy'].as_dict(), 'two_people': said})
    project.save(tmp_path / 'kept.hforge')
    project = Project.open(tmp_path / 'kept.hforge')
    assert project['Policy'].two_people == said
    series_of(project)
    first = sign(project, 'before_measuring', policy='Policy')
    if said != 'not_required':
        with pytest.raises(ProtocolError, match='asks for two people') as refused:
            sign(project, 'tailored_setups', by='A. Person')
        assert refused.value.reason != 'person_only' and len(project['Series'].signatures) == 1
        views = first
    else:
        views = sign(project, 'tailored_setups', by='A. Person')
    wire_views(views, validate)
    shown = [rows_of(each, title).get('Who signs a series', {}).get('value')
             for each, title in ((views, 'Policy and Signatures'), (run(
                 project, 'project.series_needs', series='Series'), 'Tailoring Policy'))]
    plain = TWO_PEOPLE[said or 'required'] + (
        ' The policy does not say, and is read so.' if said is None else '')
    assert shown == [plain + (' Both signatures here are by the same person.'
                              if said == 'not_required' else ''), plain]


def test_who_signs_a_policy_chooses_who_signs_a_series_from_the_words_themselves(
        project, validate):
    (op,) = [each for each in ops.OPERATIONS if each.id == 'project.new_tailoring_policy']
    (param,) = [each for each in op.to_json()['params'] if each['name'] == 'two_people']
    assert 'default' not in param and param['type'] == 'enum'
    assert {each['value']: each['help'] for each in param['options']} == TWO_PEOPLE
    given = {'by': 'A. Person', 'basis': 'As agreed', 'name': 'Chosen'}
    with pytest.raises(ProtocolError, match='Who gives the two signatures of a series'):
        run(project, op.id, **given)
    assert 'Chosen' not in project
    for value, words in TWO_PEOPLE.items():
        views = run(project, op.id, two_people=value, **{**given, 'name': value})
        wire_views(views, validate)
        assert project[value].two_people == value
        assert words in json.dumps(views)


def test_a_series_goes_to_a_file_and_back(project, tmp_path):
    series = series_of(project)
    path = str(tmp_path / 'series')
    views = run(project, 'project.write_test_series', series='Series', path=path)
    # said where it is written, and not first by the board that refuses it
    assert 'Test Series board does not load this file yet' in json.dumps(views)
    run(project, 'project.read_test_series', path=f'{path}.json', name='Again')
    assert project['Again'] == series
    # an agent's says who brought it, and nothing else is another
    run(project, 'project.read_test_series', 'Helper', path=f'{path}.json', name='Brought')
    held = project['Brought'].as_dict()
    assert held['chosen'].pop()['chosen'] == {'path': {'by': 'agent', 'name': 'Helper'}}
    assert held == series.as_dict()
    sign(project, 'before_measuring', policy='Policy')
    run(project, 'project.write_test_series', series='Series', path=path)
    # the signature an agent brings holds nothing until a person confirms it
    run(project, 'project.read_test_series', 'Helper', path=f'{path}.json', name='Waiting')
    assert waits(project['Waiting']) and project['Waiting'].signed('before_measuring') is None
    run(project, 'project.read_test_series', path=f'{path}.json', name='Signed')
    assert project['Signed'].signatures == series.signatures


# ---- a model that did not stay as it was ----------------------------------------------------


def test_a_superseded_model_holds_an_issue_until_it_is_derived_again(project):
    (name, made, _), _ = tailored(project)
    project.add('Refreshed', article(f0=320.0, parent=project['Bracket'].model_hash))
    project.add('Third', article(f0=330.0, parent=project['Refreshed'].model_hash))
    (said,) = [each for each in open_findings(project, project[name])
               if 'superseded' in each.finding]
    assert said.severity == 'blocks' and not said.accepts and 'Third' in said.finding
    with pytest.raises(ProtocolError, match='superseded'):
        _issue(project, name, made)
    with pytest.raises(ProtocolError, match='nobody can accept this'):
        run(project, 'project.accept_derivation_finding', derivation=name, finding=said.finding,
            by='A. Person', text='Seen')
    with pytest.raises(ProtocolError, match='superseded'):
        _issue(project, name, made)
    before = set(project)
    run(project, TAILOR, derivation='Record', article_model='Third', limits=LIMITS)
    (again,) = [n for n in set(project) - before if hasattr(project[n], 'steps')]
    run(project, 'project.issue_derivation', with_open=True, derivation=again, by='A. Person')


def test_a_refresh_does_not_supersede_the_model_it_was_made_of(project):
    (name, made, _), _ = tailored(project)
    project.add('After Run 3', refresh_of(project['Bracket'], article(f0=302.0)))
    assert not [each for each in open_findings(project, project[name])
                if each.kind == 'model_changed']
    _issue(project, name, made)
    # a model that replaces it does, one that names the refresh as its parent too
    project.add('Third', article(f0=330.0, parent=project['After Run 3'].model_hash))
    assert am.refreshed_as(project, project['Bracket'].model_hash) == ['Third']


@pytest.mark.parametrize('agent', [None, 'Helper'])
def test_nothing_is_tailored_to_a_refresh(project, agent):
    agreed(project)
    project.add('After Run 3', refresh_of(project['Bracket'], article(f0=302.0)))
    tailored(project)
    before = set(project)
    given = {'specification': 'Spec', 'article_model': 'After Run 3', 'policy': 'Policy'}
    for op_id, more in {
            **{each: given for each in ops.ACTS if each != TAILOR},
            ops.REFERENCE: {**given, 'cross': 'none'},
            TAILOR: {'derivation': 'Record', 'article_model': 'After Run 3', 'limits': LIMITS,
                     'policy': 'Policy'},
            'project.add_series_test': {'series': 'Series', 'specification': 'Spec',
                                        'name': 'Again', 'article_model': 'After Run 3'}}.items():
        with pytest.raises(ProtocolError, match='After Run 3 is a refresh of Bracket') as refusal:
            run(project, op_id, agent, **more)
        assert refusal.value.reason == 'model_is_refresh', op_id
        assert refusal.value.detail == {'param': 'article_model'}, op_id
        assert set(project) == before, op_id
    # with the measured model not in the project, by its hash
    parent = project['Bracket'].model_hash
    del project['Bracket']
    with pytest.raises(ProtocolError, match=f'is a refresh of the model {parent}'):
        run(project, ops.ATTACH, agent, **{**given, 'policy': ''})


def test_the_project_says_which_model_is_a_refresh(project):
    project.add('After Run 3', refresh_of(project['Bracket'], article(f0=302.0)))
    said = {each['name']: each.get('refresh_of')
            for each in projects.summary(projects.OpenProject(project))['objects']}
    assert said['After Run 3'] == project['Bracket'].model_hash and said['Bracket'] is None


@pytest.mark.parametrize('verdict', ['drifted', 'changed'])
def test_a_check_that_turns_after_the_tailoring_holds_an_issue(project, verdict):
    (name, made, _), _ = tailored(project)
    model = project['Bracket']
    model.set_ledger(am.checked_now(model, verdict))
    (said,) = [each for each in open_findings(project, project[name]) if verdict in each.finding]
    assert said.accepts and said.severity == 'blocks'
    with pytest.raises(ProtocolError, match=f'{verdict} at check 2'):
        _issue(project, name, made)
    run(project, 'project.accept_derivation_finding', derivation=name, finding=said.finding,
        by='A. Person', text='Seen')
    assert not [each for each in open_findings(project, project[name]) if verdict in each.finding]
    model.set_ledger(am.checked_now(model, verdict))
    assert [each for each in open_findings(project, project[name])
            if 'check 3' in each.finding], 'an acceptance is of one check, not of the next'
    model.set_ledger(am.checked_now(model, 'current'))
    _issue(project, name, made)


# ---- one station check ------------------------------------------------------------------------

#: a shaker rated for random in rms, on an article whose control follows the drive
RATED = {'voltage_peak_v': 50.0, 'voltage_rms_v': 10.0, 'force_random_rms_n': 600.0,
         'moving_mass_kg': 12.0, 'velocity_peak_m_per_s': 2.0, 'stroke_peak_to_peak_m': 0.05}


def told(views, title):
    (shown,) = [each for each in views if each['view'] == 'table' and title in each['title']]
    return [dict(zip(shown['columns'], row, strict=True)) for row in shown['rows']]


def stated(text):
    """A quantity as it is written in the display units, in SI."""
    number, unit = text.replace(',', '').split()[:2]
    return float(number) * {'lbf': 4.4482216, 'N': 1.0}[unit]


def test_both_station_checks_hold_a_force_to_its_own_kind_and_agree():
    p = issued(article(station=RATED))
    run(p, 'project.start_derivation', environment='Life', event='Cruise', name='Again')
    on_article = run(p, ops.FEASIBILITY, article_model='Bracket', specification='Spec',
                     duration_s=60.0)
    (theirs,) = [row for row in told(on_article, 'Asked of the station')
                 if row['Quantity'].startswith('Force')]
    given = {'specification': 'Spec', 'moving_mass': 12.0, 'force': 600.0, 'duration': 60.0}
    alone = {}
    for kind in ('rms', 'peak'):
        views = run(p, 'project.check_feasibility', force_is=kind, **given)
        (alone[kind],) = [row for row in told(views, 'asks of the station')
                          if 'orce' in row['Quantity']]
        assert 'compared with its own kind' in str(views[0]) and 'in 60 s' in str(views[0])
    # the same limit, stated the same way, gives the same share, and both numbers are shown
    # (read on the model's lines and on a fine grid, they round apart by a hundredth)
    assert float(theirs['Share'][:-1]) == pytest.approx(
        float(alone['rms']['Of the limit'][:-2]), rel=0.015)
    assert float(alone['rms']['Of the limit'][:-2]) == pytest.approx(
        100 * float(theirs['Rms']) / 600.0, rel=0.02)
    assert (alone['rms']['Compared as'], alone['peak']['Compared as']) == ('Random rms', 'Peak')
    for row in alone.values():
        assert stated(row['Rms']) == pytest.approx(float(theirs['Rms']), rel=0.01)
        assert stated(row['Peak']) == pytest.approx(float(theirs['Peak']), rel=0.01)
        assert float(row['Peak over rms']) == pytest.approx(float(theirs['Peak over rms']),
                                                            rel=0.01)
    assert float(alone['peak']['Of the limit'][:-2]) == pytest.approx(
        100 * float(theirs['Peak']) / 600.0, rel=0.02)
    assert 'compared with its own kind' in str(on_article[0])


def test_an_rms_force_rating_is_for_random_alone():
    from .test_specify_issue import KINDS

    p = Project()
    p.add('Shock', KINDS['shock']())
    views = run(p, 'project.check_feasibility', specification='Shock', moving_mass=12.0,
                force=600.0, force_is='rms')
    assert 'is an rms for random' in str(views[0]) or 'rms for random' in str(views[0])
    assert all(row['Verdict'] == 'Cannot check'
               for row in told(views, 'asks of the station') if 'orce' in row['Quantity'])


def test_a_force_read_at_the_control_is_not_reported_again_at_the_drive():
    from .test_specify_issue import article_frf, floor

    p = Project()
    p.add('Spec', floor(20.0, 2000.0))
    p.add('Article', article_frf())
    views = run(p, 'project.check_feasibility', specification='Spec', frf='Article',
                moving_mass=12.0, force=1e-3, drive_limit=1e-3)
    rows = told(views, 'asks of the station')
    assert [row['Quantity'] for row in rows if 'orce' in row['Quantity']] == ['Peak force']
    (drive,) = [row for row in rows if row['Quantity'] == 'Drive']
    assert drive['Verdict'] == 'Over' and drive['Rms'] and drive['Peak']


def test_a_check_over_another_time_than_the_event_says_so(project):
    views = run(project, 'project.check_feasibility', specification='Spec', duration=600.0)
    assert 'lasts 60 s and the peaks are read over 10 min' in str(views[0])
    views = run(project, 'project.check_feasibility', specification='Spec', duration=60.0)
    assert 'the peaks are read over' not in str(views[0])




# ---- who chose what a person signs --------------------------------------------------------------


def chosen_of(views):
    return {(row[0], row[1]): (row[2], row[3]) for row in rows_of(views, 'Who Chose Each Field')}


def test_who_chose_each_term_and_field_is_said_in_words(project, validate):
    run(project, 'project.new_test_series', environment='Life', name='Series', run_by='person')
    run(project, 'project.set_series_terms', 'helper', series='Series', on_compared='person')
    views = run(project, 'project.edit_series_test', 'helper', series='Series', test='Spec',
                axis='Vertical', module='random', levels='0: 60')
    wire_views(views, validate)
    assert {label: row['value'] for label, row in rows_of(views, 'Terms').items()} == {
        'On Drifted': 'Stop for a person (a default)',
        'On Compared Only': 'Stop for a person (agent helper)', 'Run by': 'A person (a person)'}
    said = chosen_of(views)
    assert said['Spec', 'Module'] == ('Random', 'Agent helper')
    assert said['Spec', 'Axis or configuration'] == ('Vertical', 'Agent helper')
    assert said['Spec', 'Levels, in order'] == ('0 dB 60 s', 'Agent helper')
    assert said['Spec', 'Name'] == ('Spec', 'A default')
    assert said['Spec', 'Pass conditions'] == ('Not said', 'Nobody yet')
    # a field sent blank stays as it is, so whoever sent it chose nothing
    views = run(project, 'project.edit_series_test', series='Series', test='Spec', axis='',
                module='', levels='0: 30', new_name='Up')
    said = chosen_of(views)
    assert said['Up', 'Axis or configuration'] == ('Vertical', 'Agent helper')
    assert said['Up', 'Module'] == ('Random', 'Agent helper')
    assert said['Up', 'Levels, in order'] == ('0 dB 30 s', 'A person')
    assert said['Up', 'Name'] == ('Up', 'A person')
    assert {test for test, _field in said} == {'Up'}


def test_a_test_of_a_name_used_before_takes_none_of_its_choices(project):
    series_of(project)
    run(project, 'project.edit_series_test', 'helper', series='Series', test='Spec', axis='Z')
    run(project, 'project.remove_series_test', series='Series', test='Spec')
    views = run(project, 'project.add_series_test', series='Series', specification='Spec',
                module='mixed')
    said = chosen_of(views)
    assert said['Spec', 'Axis or configuration'] == ('Not said', 'Nobody yet')
    assert said['Spec', 'Module'] == ('Mixed Mode', 'A person')
    assert said['Spec', 'Levels, in order'] == ('Not said', 'Nobody yet')


def test_a_later_revision_brings_its_own_model_and_nobody_chose_it(project):
    series_of(project)
    (name, made, _), _ = tailored(project, policy='Policy')
    _issue(project, name, made)
    said = chosen_of(run(project, 'project.edit_series_test', series='Series', test='Spec',
                         latest=True))
    assert said['Spec', 'Article model'] == ('Bracket, level 1', 'A default')
    assert said['Spec', 'Module'] == ('Random', 'A person')


def test_what_no_operation_set_is_not_said_to_be_a_default(project):
    from hertzforge.core.test_series import TestSeries

    series = TestSeries('Life', on_drifted='step')
    series.add(project, 'Spec', axis='Z')
    project['Scripted'] = series
    views = run(project, 'project.test_series', series='Scripted')
    assert rows_of(views, 'Terms')['On Drifted']['value'] == 'Go on in steps (not recorded)'
    assert chosen_of(views)['Spec', 'Axis or configuration'] == ('Z', 'Not recorded')


def test_a_file_an_agent_brings_says_so_beside_each_choice(project, tmp_path):
    series_of(project)
    path = str(tmp_path / 'series.json')
    run(project, 'project.write_test_series', series='Series', path=path)
    views = run(project, 'project.read_test_series', 'helper', path=path, name='Brought')
    assert chosen_of(views)['Spec', 'Module'] == (
        'Random', 'A person, as the file agent helper brought says')
    assert rows_of(views, 'Terms')['On Drifted']['value'] == (
        'Stop for a person (a default, as the file agent helper brought says)')
    views = run(project, 'project.edit_series_test', series='Brought', test='Spec', module='mixed')
    assert chosen_of(views)['Spec', 'Module'] == ('Mixed Mode', 'A person')


def test_the_signature_is_previewed_with_who_chose(project):
    from .test_specify_agents import ask

    series = series_of(project)
    run(project, 'project.set_series_terms', 'helper', series='Series', on_drifted='step')
    given = {'series': 'Series', 'phase': 'before_measuring', 'by': 'A. Person', 'policy': 'Policy'}
    views = ask(project, None, 'project.sign_test_series', preview=True, **given)['views']
    assert rows_of(views, 'Terms')['On Drifted']['value'] == 'Go on in steps (agent helper)'
    assert chosen_of(views)['Spec', 'Module'] == ('Random', 'A person')
    assert series.signatures == [] and series.policy is None
    # what is in the way of a signature is in the way of its preview
    with pytest.raises(ProtocolError, match='not signed before measuring'):
        ask(project, None, 'project.sign_test_series', preview=True,
            **{**given, 'phase': 'tailored_setups'})
    ask(project, None, 'project.sign_test_series', **given)
    assert set(series.signatures[0]) == {'phase', 'by', 'at', 'text', 'policy', 'envelope',
                                         'terms', 'tests'}
    with pytest.raises(ProtocolError) as refused:
        ask(project, 'Helper', 'project.sign_test_series', preview=True, **given)
    assert refused.value.reason == 'person_only'


def test_fill_cross_terms_says_beside_the_field_that_one_must_be_chosen():
    (op,) = [each for each in ops.OPERATIONS if each.id == ops.REFERENCE]
    (cross,) = [each for each in op.params if each.name == 'cross']
    assert cross.default is REQUIRED and 'choose one: none is filled in' in cross.label


def test_an_agents_steps_say_what_was_understood_as_a_persons_do():
    """The same request by either: the steps differ in who did them and in nothing else."""
    from .specify_clients import Client

    notes = {}
    for who in (None, 'Helper'):
        project = agreed(issued())
        added = Client(project, who).do('tailor_specification', derivation='Record',
                                        article_model='Bracket', limits=LIMITS,
                                        policy='Policy').added
        (record,) = [name for name in added if hasattr(project[name], 'unapproved')]
        notes[who] = [step['note'] for step in project[record].steps]
    assert notes[None] == notes['Helper']
    assert any('Values as understood: Response limits' in each for each in notes['Helper'])


def test_an_agent_that_does_a_tailoring_step_again_leaves_one_step():
    project = agreed(issued())
    (name, _made, _), _ = tailored(project, 'Helper', policy='Policy')
    steps = [step['operation'] for step in project[name].steps]
    step = next(step for step in project[name].steps
                if step['operation'] == 'project.tailor_feasibility')
    before = set(project)
    run(project, 'project.tailor_feasibility', 'Helper', derivation=name, **step['params'])
    assert [each['operation'] for each in project[name].steps] == steps
    assert set(project) == before and project[name].unapproved() == []


def test_a_large_number_is_said_without_an_exponent():
    (row,) = ops._asked_table('Asked', [
        tl.Asked('Force', 'Shaker', 25600.4, 44482.2, 'N', rms=12345.6, peak=37000.0)])['rows']
    assert [row[2], row[3], row[6], row[7]] == ['25600', '44482', '12346', '37000']
