"""A step done again takes the place of the first: one product, one step, and what it replaced
kept in the record's history."""

from __future__ import annotations

import pytest

from hertzforge.core.derivation import DerivationRecord, open_findings

from .specify_requests import done, flat, lived, made, request


def shaped():
    """A derivation of two spectra taken to a limit, a profile and a margin."""
    project = lived(flat(1.0), flat(2.0))
    done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
         keep=True, derivation='R')
    done(project, 'shape_profile', max_breakpoints=12, limit=made(project), keep=True, derivation='R')
    done(project, 'add_margin', specification=made(project), margin_db=3.0, reason='ours', derivation='R')
    return project


def ran(project):
    return [step['operation'].removeprefix('project.') for step in project['R'].steps]


def stale(project):
    return {each.step for each in open_findings(project, project['R']) if each.kind == 'step_stale'}


def test_a_step_done_again_has_its_name_and_its_place():
    project = shaped()
    names, order = set(project), ran(project)
    limit = project['R'].steps[0]['produced'][0]
    for sigma in (3.0, 4.0, 5.0):
        done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
             keep=True, sigma_db=sigma, derivation='R')
    assert set(project) == names, 'no numbered copies'
    assert ran(project) == order
    now = project['R'].steps[0]['produced'][0]
    assert now['name'] == limit['name'] and now['sha256'] != limit['sha256']
    history = project['R'].history
    assert [(each['what'], each['number']) for each in history] == [('done_again', 1)] * 3
    assert history[0]['step']['produced'][0]['sha256'] == limit['sha256']
    assert stale(project) >= {1}


def test_what_rested_on_it_is_cleared_by_doing_each_again():
    project = shaped()
    names = set(project)
    done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
         keep=True, sigma_db=5.0, derivation='R')
    done(project, 'shape_profile', max_breakpoints=12, limit=project['R'].steps[0]['produced'][0]['name'],
         keep=True, derivation='R')
    done(project, 'add_margin', specification=project['R'].steps[1]['produced'][0]['name'],
         margin_db=3.0, reason='ours', derivation='R')
    assert not stale(project)
    assert set(project) == names and len(project['R'].steps) == 3


def test_a_name_a_person_gave_the_product_is_kept():
    project = shaped()
    limit = project['R'].steps[0]['produced'][0]['name']
    project.rename(limit, 'My Limit')
    names = set(project)
    done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
         keep=True, sigma_db=5.0, derivation='R')
    assert set(project) == names and len(project['R'].steps) == 3
    assert project['R'].steps[0]['produced'][0]['name'] == 'My Limit' and stale(project) >= {1}


def test_other_work_stands_beside_it():
    project = lived(flat(1.0), flat(2.0))
    for name in ('S1', 'S2'):
        done(project, 'shape_profile', max_breakpoints=12, limit=name, keep=True, derivation='R')
    assert len(project['R'].steps) == 2 and not project['R'].history


def test_a_refused_try_leaves_the_first():
    project = shaped()
    before, names = project['R'].as_dict(), list(project)
    answer = request(project, 'combine_sources', source='S1', more='S2', records='1',
                     more_records='1', keep=True, weights='nonsense', derivation='R')
    assert answer.kind == 'refused'
    assert project['R'].as_dict() == before and list(project) == names


def test_an_agent_leaves_a_persons_step():
    project = shaped()
    request(project, 'combine_sources', agent='helper', source='S1', more='S2', records='1',
            more_records='1', keep=True, sigma_db=5.0, derivation='R')
    assert not project['R'].history


def test_the_history_is_kept_in_the_file():
    project = shaped()
    done(project, 'shape_profile', max_breakpoints=12, limit=project['R'].steps[0]['produced'][0]['name'], high=900.0,
         keep=True, derivation='R')
    record = project['R']
    again = DerivationRecord.from_json(record.to_json())
    assert again.history == record.history and again.sha256 == record.sha256
    assert 'history' not in shaped()['R'].as_dict(), 'an older record hashes as it did'


@pytest.mark.parametrize('who', ['', 'someone'])
def test_a_withdrawal_names_a_person(who):
    record = shaped()['R']
    finding = open_findings({}, record)[0].finding if open_findings({}, record) else 'x'
    record.accept(finding, 'A Person')
    if not who:
        with pytest.raises(ValueError, match='names the person'):
            record.withdraw(finding, who)
        return
    record.withdraw(finding, who, 'a slip')
    assert not record.acceptances and record.history[-1]['acceptance']['by'] == 'A Person'


def test_a_product_named_after_its_values_is_named_after_the_new_ones(tmp_path):
    from .specify_projects import asked
    from .specify_states import ask

    project, params = asked('margin_sine', tmp_path / 'spec.hforge')
    name = params['derivation']
    assert ask(project, 'margin_sine', **{**params, 'margin_db': 3.0}).kind == 'ok'
    (first,) = [each['name'] for each in project[name].steps[-1]['produced']]
    assert '+3 dB' in first
    count = len(project[name].steps)
    assert ask(project, 'margin_sine', **{**params, 'margin_db': 4.0}).kind == 'ok'
    (now,) = [each['name'] for each in project[name].steps[-1]['produced']]
    assert now == first.replace('+3 dB', '+4 dB') and first not in project
    assert len(project[name].steps) == count
    project.rename(now, 'My Sweep')
    assert ask(project, 'margin_sine', **{**params, 'margin_db': 5.0}).kind == 'ok'
    assert [each['name'] for each in project[name].steps[-1]['produced']] == ['My Sweep']


def test_a_step_done_again_is_no_longer_waited_on_though_the_specification_rests_on_it():
    # the event of a screened record was changed, and Screen done again: pressed twice, the finding
    # went on asking for it, since what is to be issued was made from its first run
    from .test_replication_records import peaky
    from .test_specify_screen import life, run

    p = life({'Flight': peaky()})
    run(p, 'project.screen_data', derivation='Record', source='Flight')
    held = set(p)
    run(p, 'project.reduce_data', derivation='Record', source='Flight Screened')
    (made,) = set(p) - held
    run(p, 'project.edit_environment_event', event='Cruise', duration_s=1200.0, occurrences=3)

    def waited():
        return [each.steps for each in open_findings(
            p, p['Record'], p['Life'], p['Life'].event('Cruise'), made)
            if each.kind == 'life_changed']

    assert waited() == [(0, 1)]
    run(p, 'project.screen_data', derivation='Record', source='Flight')
    assert waited() == [(1,)]
    run(p, 'project.reduce_data', derivation='Record', source='Flight Screened')
    assert waited() == []
