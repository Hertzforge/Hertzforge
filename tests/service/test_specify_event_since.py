"""The event behind an issued revision, changed since: a person's act, and told wherever the
revision is shown until it is undone or the next revision is issued."""

from __future__ import annotations

import copy

import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core.derivation import replay
from hertzforge.recipes.checks import OPERATIONS as MEASURES
from hertzforge.recipes.data import read_project
from hertzforge.service import agent_levels
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.specify_status import status

from .test_hand_edits import asked, project, run  # noqa: F401 (a fixture)
from .test_specify_linked_tables import issued as issue_shock
from .test_specify_shock import service, shaped

EDIT = 'project.edit_environment_event'
ADD, REMOVE = 'project.add_environment_source', 'project.remove_environment_source'
CHANGES = {
    'kind': (EDIT, {'kind': 'shock'}, 'its kind went from random to shock'),
    'duration': (EDIT, {'duration_s': 90.0}, 'its duration in seconds went from 60.0 to 90.0'),
    'count': (EDIT, {'occurrences': 3}, 'its occurrences went from 1 to 3'),
    'place': (EDIT, {'location': 'Deck'}, 'its location went from blank to Deck'),
    'source gone': (REMOVE, {'name': 'Flight'}, 'Flight is no longer a source'),
    'source more': (ADD, {'source': 'Second', 'source_class': 'field'}, 'Second is a source now'),
}


def issue(p, specification='Made', derivation='Record'):
    accept_no_check(p)
    run(p, 'project.issue_derivation', with_open=True, derivation=derivation, specification=specification,
        by='A. Person')


@pytest.fixture
def released(project):  # noqa: F811
    project.add('Second', copy.deepcopy(project['Flight']))
    issue(project)
    return project


def now(p):
    """What the plan says the first revision is now."""
    (table,) = [each for each in run(p, 'project.plan_specifications', environment='Life')
                if 'Now' in each['columns']]
    return table['rows'][0][-1]


def states(p):
    return {each['state'] for each in status(p, 'Record', False)['stages']}


@pytest.mark.parametrize('change', CHANGES)
@pytest.mark.parametrize('level', range(4))
def test_an_agent_changes_no_event_a_revision_rests_on(released, change, level):
    op, given, _said = CHANGES[change]
    was = copy.deepcopy(released['Life'].events)
    try:
        agent_levels.admit(level, 'helper', 'op.run', {'op': op, 'params': given})
    except ProtocolError:
        assert level == agent_levels.OBSERVE
    with pytest.raises(ProtocolError, match="is a person's act") as refusal:
        asked(released, op, 'helper', environment='Life', event='Cruise', **given)
    assert refusal.value.reason == 'person_only' and 'revision A' in str(refusal.value)
    assert released['Life'].events == was and now(released) == 'As issued'


@pytest.mark.parametrize('change', CHANGES)
def test_a_persons_change_is_told_until_it_is_undone(released, change):
    op, given, said = CHANGES[change]
    was = copy.deepcopy(released['Life'].events)
    assert now(released) == 'As issued' and 'Done' in states(released)
    asked(released, op, environment='Life', event='Cruise', **given)
    assert 'Cruise' in released.journal[-1], 'it is recorded'
    held = status(released, 'Record', False)
    assert held['issued']['inputs_changed'] == [f'the event Cruise: {said}']
    assert 'Done' not in states(released) and 'Inputs changed since issue' in states(released)
    assert said in held['stages'][-1]['summary']
    assert f'Its inputs changed since issue: the event Cruise: {said}' in now(released)
    assert 'Cruise' in str(replay(released, released['Record'])['sources_changed'])
    released['Life'].events = was
    assert now(released) == 'As issued' and 'Done' in states(released)


def test_the_recipes_say_it_too(released):
    def judged(op, **given):
        found = MEASURES[op](read_project(None, released), given, {})
        return found.rows[0]

    seeded = {'specification': 'Made', 'module': 'random'}
    assert judged('derivation_replays', derivation='Record').measures['as_issued'] == 1.0
    assert judged('seed_as_issued', **seeded).measures['as_issued'] == 1.0
    asked(released, EDIT, environment='Life', event='Cruise', duration_s=90.0)
    row = judged('derivation_replays', derivation='Record')
    assert row.measures['as_issued'] == 0.0
    assert 'inputs changed since issue: the event Cruise' in str(row.data['not_as_issued'])
    # the seed is still what was issued, and what changed is a note on it
    row = judged('seed_as_issued', **seeded)
    assert row.measures['as_issued'] == 1.0 and row.data['not_as_issued'] == []
    assert 'the event Cruise' in str(row.data['inputs_changed_since_issue'])


CHANGED = 'inputs changed since issue: the event Cruise: its duration in seconds went from'


@pytest.mark.parametrize('agent', [None, 'helper'])
def test_a_seed_and_a_test_of_it_carry_what_changed(released, agent):
    def said():
        part = asked(released, method='project.seed', agent=agent, name='Made', module='random')
        views = asked(released, 'project.issue_to_random', agent, specification='Made')
        name = f'Series {len(released)}'
        asked(released, 'project.new_test_series', agent, environment='Life', name=name)
        added = asked(released, 'project.add_series_test', agent, series=name,
                      specification='Made', axis='Z')
        return part['notes'], views['views'], added['views'][0]['rows'], name

    *before, _name = said()
    assert 'changed since issue' not in str(before)
    asked(released, EDIT, environment='Life', event='Cruise', duration_s=90.0)
    notes, views, rows, name = said()
    assert any(each.startswith(CHANGED) for each in notes) and CHANGED[1:] in str(views)
    assert len(rows) == 2 and all(CHANGED in str(row) for row in rows)
    series = released[name]
    assert all(not each for each in series.states(released).values()), 'it stops no signature'


def test_a_changed_source_is_carried_the_same(released):
    released['Flight'].ordinate[:] *= 2.0
    part = asked(released, method='project.seed', name='Made', module='random')
    assert 'inputs changed since issue: Flight was changed' in part['notes']


def test_a_new_name_is_no_change(released):
    asked(released, EDIT, environment='Life', event='Cruise', new_name='Transit')
    released.rename('Flight', 'Long Flight')
    assert now(released) == 'As issued' and 'Done' in states(released)
    assert replay(released, released['Record'])['sources_changed'] == []
    with pytest.raises(ProtocolError, match='rests on the event Transit'):
        asked(released, EDIT, 'helper', environment='Life', event='Transit', duration_s=90.0)


def test_the_next_revision_settles_it(released):
    asked(released, EDIT, environment='Life', event='Cruise', duration_s=90.0)
    run(released, 'project.start_derivation', event='Cruise', revises='Record', steps_kept='none',
        name='Again', by='A. Person')
    before = set(released)
    run(released, 'project.derive_specification', source='Flight', derivation='Again')
    (made,) = set(released) - before
    issue(released, made, 'Again')
    assert now(released) == 'Superseded by revision B'
    assert status(released, 'Again', False)['issued']['inputs_changed'] == []


def test_an_event_nothing_was_issued_from_stays_an_agents_to_change(released):
    asked(released, 'project.add_environment_event', 'helper', environment='Life', event='Climb',
          kind='random', duration_s=30.0)
    asked(released, EDIT, 'helper', environment='Life', event='Climb', duration_s=40.0)
    assert now(released) == 'As issued'


def test_a_shock_event_is_held_the_same():
    p = service()
    _limit, spec = shaped(p)
    issue_shock(p, spec)
    with pytest.raises(ProtocolError, match='rests on the event Release'):
        asked(p, REMOVE, 'helper', environment='Life', event='Release', name='Drop A')
    asked(p, REMOVE, environment='Life', event='Release', name='Drop A')
    assert status(p, 'Record', False)['issued']['inputs_changed'] == [
        'the event Release: Drop A is no longer a source']


def test_it_is_told_after_a_save(released, tmp_path):
    asked(released, EDIT, environment='Life', event='Cruise', duration_s=90.0)
    path = tmp_path / 'life.hforge'
    released.save(str(path))
    assert 'the event Cruise' in now(Project.open(str(path)))
