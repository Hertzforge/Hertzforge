"""A source read again with another content is answered in one press, and the record says by whom:
the changed one is used, or the recorded one kept."""

from __future__ import annotations

import pytest
from issue_checks import accept_no_check

from hertzforge.core.derivation import open_findings
from hertzforge.core.environment import content_hash
from hertzforge.service import specify_status
from hertzforge.service.stale_together import BRING

from .specify_states import RECORD, ask, done, state


def found(project):
    return specify_status.status(project, 'Record', suggestions=False)['findings']


def to_do_again(finding):
    """Whether a finding is of steps to do again, one of them or several as one."""
    return finding['clears'] in ('Do the step again', BRING)


def offered(project):
    (said,) = [each for each in found(project) if each['offers']]
    assert 'Flight 1 changed since it was added' in said['finding'] + said['effect']
    return {each['label']: each for each in said['offers']}


def press(project, offer, by='A. Person'):
    return ask(project, offer['operation'].removeprefix('project.'), **offer['params'], by=by)


def source_of(project, name='Flight 1'):
    return next(each for each in project['Life'].event('Cruise')['sources']
                if each['object'] == name)


def test_the_changed_file_is_used_in_one_press():
    project, _names = state('changed')
    before = {key: value for key, value in source_of(project).items()
              if key not in ('sha256', 'chosen')}
    offers = offered(project)
    assert list(offers) == ['Use the changed file', 'Keep the recorded one']
    assert press(project, offers['Use the changed file']).kind == 'ok'
    held = source_of(project)
    assert held['sha256'] == content_hash(project['Flight 1'])
    assert {key: held[key] for key in before} == before
    assert {'by': 'person', 'name': 'A. Person'}.items() <= held['chosen']['content'].items()
    left = found(project)
    assert not [each for each in left if each['offers']]
    # the steps that used the other wait to be done again, and are
    assert any(to_do_again(each) for each in left)
    done(project, 'combine_sources', source='Flight 1', more='Flight 2', keep=True, **RECORD)
    limit = next(step for step in project['Record'].steps
                 if step['stage'] == 'combine')['produced'][0]['name']
    done(project, 'shape_profile', max_breakpoints=12, limit=limit, keep=True, **RECORD)
    assert not [each['finding'] for each in found(project) if to_do_again(each)]
    # and the journal holds the call
    assert any('take_changed_source' in line for line in project.journal)


def test_the_recorded_one_is_kept_in_one_press():
    project, _names = state('changed')
    before = dict(source_of(project))
    assert press(project, offered(project)['Keep the recorded one']).kind == 'ok'
    assert source_of(project) == before
    assert not [each for each in found(project)
                if 'Flight 1' in each['finding'] and 'changed' in each['finding']]
    assert not [each['finding'] for each in found(project) if 'rests on what has changed' in each[
        'finding']]
    assert {(each['by'], each['text']) for each in project['Record'].acceptances} \
        == {('A. Person', 'Keep the recorded one.')}
    # of this content: another change asks again
    project['Flight 1'].ordinate = project['Flight 1'].ordinate * 2.0
    assert offered(project)


def test_keeping_one_source_says_nothing_of_another_that_changed():
    project, _names = state('changed')
    project['Flight 2'].ordinate = project['Flight 2'].ordinate * 3.0
    offers = [each for said in found(project) for each in said['offers']]
    assert {each['params']['source'] for each in offers} == {'Flight 1', 'Flight 2'}
    keep = next(each for each in offers if each['params'] == {
        'derivation': 'Record', 'source': 'Flight 1', 'use': 'recorded'})
    press(project, keep)
    (left,) = [each for each in found(project) if each['offers']]
    assert 'on what has changed since' in left['finding']
    assert 'Flight 2 changed since' in left['effect'] and 'Flight 1' not in left['effect']


@pytest.mark.parametrize(('params', 'said'), [
    ({'by': ' '}, 'who chooses'), ({'source': 'Flight 2'}, 'is not a source of')])
def test_what_answers_nothing_is_refused(params, said):
    project, _names = state('changed')
    before = project['Record'].sha256, dict(source_of(project))
    answer = ask(project, 'answer_changed_source', **{
        'source': 'Flight 1', 'use': 'changed', 'by': 'A. Person', **RECORD, **params})
    assert answer.kind == 'refused' and said in answer.said
    assert (project['Record'].sha256, source_of(project)) == before


def test_it_is_a_persons_to_say():
    project, _names = state('changed')
    for use in ('changed', 'recorded'):
        answer = ask(project, 'answer_changed_source', agent='helper', source='Flight 1', use=use,
                     by='A. Person', **RECORD)
        assert answer.kind == 'refused' and 'person' in answer.said
    assert not project['Record'].acceptances


def blocking(project):
    """What holds the issue, but for that nothing was checked."""
    return [each for each in found(project) if each['severity'] == 'blocks'
            and not each['finding'].startswith('No check was made')]


def test_a_step_done_after_the_recorded_one_was_kept_rests_on_what_was_recorded():
    """The answer was of the steps there were then, by number, so one done later waited for ever."""
    project, names = state('changed')
    press(project, offered(project)['Keep the recorded one'])
    (margin,) = done(project, 'add_margin', specification=names['spec'], preset='free',
                     margin_db=3.0, reason='Agreed', **RECORD)
    assert not blocking(project)
    done(project, 'add_margin', specification=names['spec'], preset='free', margin_db=4.0,
         reason='Agreed', **RECORD)
    assert not blocking(project)
    accept_no_check(project)
    done(project, 'issue_derivation', specification=margin, by='A. Person', with_open=True,
         **RECORD)
    assert specify_status.status(project, 'Record', suggestions=False)['issued'][
        'inputs_changed'] == []


def test_a_step_that_reads_the_changed_file_after_all_is_said_and_answered_in_one_press():
    project, _names = state('changed')
    press(project, offered(project)['Keep the recorded one'])
    done(project, 'combine_sources', source='Flight 1', more='Flight 2', keep=True, **RECORD)
    said = [each['finding'] for each in found(project)]
    assert any('kept as it was recorded, and step 1 read it as it is now' in each for each in said)
    # the limit was replaced in the derivation, and by nobody outside it
    assert not any('outside the derivation' in each for each in said)
    # bringing the rest up to date does not take back what a person answered
    then = dict(source_of(project))
    done(project, 'bring_up_to_date', **RECORD)
    assert source_of(project) == then
    assert not blocking(project)
    (left,) = [each for each in found(project) if 'was kept as it was recorded' in each['finding']]
    assert left['severity'] == 'look'
    (offer,) = left['offers']
    assert offer['label'] == 'Use the changed file'
    assert press(project, offer).kind == 'ok'
    assert not any('was kept as it' in each['finding'] for each in found(project))


def test_the_steps_that_rest_on_a_source_may_be_accepted_after_the_source():
    """A person takes both, as the core lists them, and accepts them in turn: the first answers the second."""
    project, _names = state('changed')
    life = project['Life']
    both = [each.finding for each in open_findings(
        project, project['Record'], life, life.event('Cruise')) if each.severity == 'blocks']
    assert len(both) > 1
    for each in both:
        done(project, 'accept_derivation_finding', finding=each, by='A. Person', **RECORD)
    assert not blocking(project)


def test_what_a_revision_was_issued_with_open_is_still_listed():
    project, _names = state('random')
    accept_no_check(project)
    before = [each['finding'] for each in found(project)]
    assert before
    done(project, 'issue_derivation', specification=_names['spec'], by='A. Person',
         with_open=True, **RECORD)
    after = found(project)
    assert [each['finding'] for each in after] == before
    assert all('Revision A was issued with it open' in each['why_not_accepted']
               and not each['can_be_accepted'] for each in after)
