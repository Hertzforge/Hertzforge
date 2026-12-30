"""What an issued revision rests on, asked to be changed: refused for an agent whatever the
operation, allowed for a person and then told wherever the revision is shown. The operations are
walked from the served table, so one that is added is held to it too."""

from __future__ import annotations

import copy
from dataclasses import replace

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge.core.data import HARDWARE, TimeHistory
from hertzforge.core.derivation import replay, resting, since_issue
from hertzforge.core.environment import content_hash
from hertzforge.recipes.checks import OPERATIONS as MEASURES
from hertzforge.recipes.data import read_project
from hertzforge.service import acting, hand_edits, projects
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import EDIT_TITLES, OPERATIONS, Service
from hertzforge.service.specify_status import status

from .test_hand_edits import asked, project, run
from .test_specify_linked_tables import table
from .test_specify_tailor import article

HELD = ('Flight', 'Run', 'Channels', 'Solids', 'Given', 'Model', 'Compared')
#: the kinds an operation takes that no object here is, so that nothing here is said of them
NOT_HELD = {
    'coherence', 'component', 'component_map', 'derivation_record', 'element_shape_set',
    'element_stress', 'environment', 'frf', 'matched_modes', 'multiple_coherence', 'photos',
    'predictions', 'region', 'report', 'run_log_extract',
    'shape_set', 'shock_specification', 'sine_level', 'sine_level_set', 'sine_sweep_specification',
    'sine_target', 'spectrum', 'srs', 'stress_comparison', 'tailoring_policy', 'test_series',
    'transient_specification'}
#: values for the operations that do nothing, or refuse, on their defaults
GIVEN = {
    'project.rename_dof': {'old': '1Z+', 'new': '7Z+'},
    'project.delete_channels': {'ids': '1'},
    'project.set_filter': {'kind': 'low-pass', 'high': 100.0, 'keep': True},
    'project.delete_solids': {'solids': '1'}, 'project.copy_solids': {'solids': '1'},
}


@pytest.fixture(scope='module')
def _issued():
    """A revision that rests on an object of each kind: a random specification issued after a step
    that read them all."""
    p = project.__wrapped__()
    t = np.arange(8192) / 1024.0
    values = np.random.default_rng(1).standard_normal(t.size)
    values[4000:4020] += 40.0
    ride = TimeHistory(t, [values, 0.5 * values], response_dof=['1Z+', '2Z+'],
                       ordinate_dim='acceleration', ordinate_unit='m/s**2')
    ride.source = HARDWARE
    p.add('Run', ride)
    p.add('Channels', table(['response', 'response']))
    p.new_geometry('Solids')
    for _ in range(2):
        run(p, 'project.add_solid_block', geometry='Solids')
    p.add('Given', copy.deepcopy(p['Loose']))
    p.add('Model', article())
    p.add('Free', table(['response', 'response']))
    p.add('Modeled', copy.deepcopy(ride))
    p.compare_time_histories('Run', 'Modeled', name='Compared')
    p.append_step('Record', 'shape', 'Read elsewhere', {}, {}, HELD, ['Made'], by_hand=True,
                  recorded_by='person')
    accept_no_check(p)
    run(p, 'project.issue_derivation', with_open=True, derivation='Record', specification='Made', by='A. Person')
    return p


@pytest.fixture
def issued(_issued):
    assert set(HELD) <= set(resting(_issued)) and since_issue(_issued['Record'], _issued) == []
    return copy.deepcopy(_issued)


def hashes(p):
    return {name: content_hash(p[name]) for name in HELD if name in p}


def told(p, name):
    """What is said of the revision once `name` was changed, wherever it is shown."""
    (table_,) = [each for each in run(p, 'project.plan_specifications', environment='Life')
                 if 'Now' in each['columns']]
    held = status(p, 'Record', False)
    recipe = MEASURES['derivation_replays'](read_project(None, p), {'derivation': 'Record'}, {})
    return [table_['rows'][0][-1], str(held['issued']['inputs_changed']),
            held['stages'][-1]['summary'], str(recipe.rows[0].data['not_as_issued']),
            str(replay(p, p['Record'])['sources_changed'])]


@pytest.mark.parametrize('op', [op.id for op in OPERATIONS if op.edits])
def test_no_operation_that_edits_gets_past(issued, monkeypatch, op):
    """Whatever the operation does, and whether or not it says so beforehand."""
    def edit(p, _values):
        p['Free'].set_cell('daq_range', 0, '7')
        p.add('Extra', copy.deepcopy(p['Free']))
        p['Channels'].set_cell('daq_range', 0, '7')
        p.record_call('Channels', 'set_cell', 'daq_range', 0, '7')
        return []

    served = Service.operation
    monkeypatch.setattr(Service, 'operation', lambda self, params: replace(
        served(self, params), params=(), run=edit, edits_when=None))
    was, names, lines = hashes(issued), list(issued), len(issued.journal)
    with pytest.raises(ProtocolError, match='rests on Channels') as refusal:
        asked(issued, op, 'helper')
    assert refusal.value.reason == 'person_only' and 'revision A' in str(refusal.value)
    assert hashes(issued) == was and list(issued) == names and len(issued.journal) == lines
    asked(issued, op)
    assert hashes(issued) != was and len(issued.journal) > lines
    assert since_issue(issued['Record'], issued) == ['Channels was changed']


def _takes(op, p, name):
    kind, verbs = projects.kind_of(p[name]), projects.verbs_of(p, name)
    return [param.name for param in op.params if kind in param.kinds or param.verb in verbs]


@pytest.mark.parametrize('op', OPERATIONS, ids=lambda op: op.id)
def test_every_operation_as_it_is(issued, op):
    """Each on every object it takes. One that changes nothing for a person is no edit, and is
    left to the agent; one that does is refused it."""
    was = hashes(issued)
    for name in HELD:
        for param in _takes(op, issued, name):
            given = {param: name, **GIVEN.get(op.id, {})}
            mine, theirs = copy.deepcopy(issued), copy.deepcopy(issued)
            try:
                asked(mine, op.id, **given)
            except ProtocolError:
                pass
            changed = [each for each in was if hashes(mine).get(each) != was[each]]
            try:
                asked(theirs, op.id, 'helper', **given)
            except ProtocolError as refusal:
                assert not changed or refusal.reason == 'person_only', refusal
            else:
                assert not changed
            assert hashes(theirs) == was
            if changed:
                assert len(mine.journal) > len(issued.journal), 'it is recorded'
                assert all(any(each in said for said in since_issue(mine['Record'], mine))
                           for each in changed)
    if op.id in GIVEN:
        assert changed, 'these values are here to make it change something'


def test_every_kind_an_operation_takes_is_held_or_said_not_to_be(issued):
    taken = {kind for op in OPERATIONS for param in op.params for kind in param.kinds}
    assert taken - {projects.kind_of(issued[name]) for name in HELD} == NOT_HELD


def _moved(op):
    """Each param of an operation at a value other than its default, one at a time: some change
    nothing, or refuse, until one is."""
    for param in op.params:
        if param.type in ('number', 'integer'):
            start = param.default if isinstance(param.default, (int, float)) else param.min
            value = (start or 0) + (param.step or 1)
            yield {param.name: value if param.max is None else min(value, param.max)}
        elif param.type == 'boolean':
            yield {param.name: not param.default}
        elif param.type == 'enum' and not param.options_from:
            yield from ({param.name: each.value} for each in param.options
                        if each.value != param.default)


@pytest.mark.parametrize('op', [op for op in OPERATIONS if not op.edits], ids=lambda op: op.id)
def test_an_operation_not_said_to_edit_is_refused_what_it_changes_at_other_values(issued, op):
    """What an agent runs is looked over only where the operation says that it edits, so one that
    does not say so has to ask before it changes anything. A person's run tells what it does: an
    agent's is refused before it starts where the operation is a step of a derivation."""
    was = hashes(issued)
    for name in HELD:
        for param in _takes(op, issued, name):
            mine = copy.deepcopy(issued)
            for moved in _moved(op):
                given = {**moved, param: name}
                try:
                    asked(mine, op.id, **given)
                except ProtocolError:
                    pass
                if hashes(mine) == was:
                    continue
                theirs, mine = copy.deepcopy(issued), copy.deepcopy(issued)
                with pytest.raises(ProtocolError, match='rests on'):
                    asked(theirs, op.id, 'helper', **given)
                assert hashes(theirs) == was, given


@pytest.mark.parametrize('method', EDIT_TITLES)
def test_a_request_that_is_no_operation_is_held_the_same(issued, method):
    was = hashes(issued)
    with pytest.raises(ProtocolError, match='rests on Channels') as refusal:
        acting.running_as('helper', hand_edits.running, EDIT_TITLES[method], {},
                          lambda p: p['Channels'].set_cell('daq_range', 0, '7'), issued)
    assert refusal.value.reason == 'person_only' and hashes(issued) == was


@pytest.mark.parametrize(('name', 'op', 'given'), [
    ('Flight', 'project.rename_dof', {'source': 'Flight', 'old': '1Z+', 'new': '7Z+'}),
    ('Channels', 'project.set_channel_cell', {
        'table': 'Channels', 'row': 1, 'column': 'daq_range', 'value': '7'}),
    ('Solids', 'project.add_node', {'geometry': 'Solids'}),
    ('Given', 'project.scale_specification', {'specification': 'Given', 'decibels': 1.0}),
    ('Compared', 'project.set_time_comparison_window', {
        'source': 'Compared', 'start': 0.5, 'stop': 2.0})])
def test_a_persons_edit_is_told_everywhere_until_it_is_undone(issued, name, op, given):
    was = copy.deepcopy(issued[name])
    assert not any(f'{name} was changed' in said for said in told(issued, name))
    asked(issued, op, **given)
    assert all(f'{name} was changed' in said for said in told(issued, name)), told(issued, name)
    dict.__setitem__(issued, name, was)
    assert not any(f'{name} was changed' in said for said in told(issued, name))


def test_an_agent_does_not_move_the_window_of_a_comparison_a_revision_rests_on(issued):
    given = {'source': 'Compared', 'start': 0.5, 'stop': 2.0}
    was, lines = hashes(issued), len(issued.journal)
    with pytest.raises(ProtocolError, match='rests on Compared') as refusal:
        asked(issued, 'project.set_time_comparison_window', 'helper', **given)
    assert refusal.value.reason == 'person_only'
    assert hashes(issued) == was and len(issued.journal) == lines
    # one nothing issued rests on is the agent's to score, and looking at this one is too
    issued.compare_time_histories('Run', 'Modeled', name='Other')
    asked(issued, 'project.set_time_comparison_window', 'helper', **{**given, 'source': 'Other'})
    assert issued['Other'].start == 0.5
    held = issued['Compared']
    asked(issued, 'project.set_time_comparison_window', 'helper', source='Compared',
          start=held.start, stop=held.stop)


def test_an_edit_that_is_refused_midway_leaves_nothing(issued):
    def edit(p):
        p['Run'].ordinate[:] *= 2.0
        raise ValueError('no more')

    was = hashes(issued)
    with pytest.raises(ValueError, match='no more'):
        acting.running_as('helper', hand_edits.running, 'Edit', {}, edit, issued)
    assert hashes(issued) == was


def test_reading_leaves_no_settings_on_what_a_revision_rests_on(issued):
    for agent in (None, 'helper'):
        made = asked(issued, 'project.compute_psds', agent, history='Run')
        assert made['views'] and since_issue(issued['Record'], issued) == []
    assert issued.stale() == {}


def test_a_filter_stated_for_several_is_an_edit_of_each(issued):
    issued.add('Second', copy.deepcopy(issued['Run']))
    given = {'source': 'Second', 'more': 'Run', 'kind': 'low-pass', 'high': 100.0, 'keep': True}
    was = hashes(issued)
    with pytest.raises(ProtocolError, match='rests on Run'):
        asked(issued, 'project.set_filter', 'helper', **given)
    assert hashes(issued) == was and issued['Second'].filtering is None
    asked(issued, 'project.set_filter', **given)
    assert since_issue(issued['Record'], issued) == ['Run was changed']


def test_other_objects_are_an_agents_to_edit_still(issued):
    asked(issued, 'project.set_channel_cell', 'helper', table='Free', row=1, column='daq_range',
          value='7')
    asked(issued, 'project.scale_specification', 'helper', specification='Loose', decibels=1.0)
    assert since_issue(issued['Record'], issued) == []


def test_a_change_a_person_accepted_before_the_issue_is_as_issued(project):
    project['Flight'].ordinate[:] *= 1.1
    for each in status(project, 'Record', False)['findings']:
        # what a press would settle is not offered to be accepted, and a person still can
        if each['can_be_accepted'] or 'on what has changed since' in each['finding']:
            run(project, 'project.accept_derivation_finding', derivation='Record',
                finding=each['finding'], by='A. Person')
    run(project, 'project.issue_derivation', with_open=True, derivation='Record', specification='Made',
        by='A. Person')
    assert since_issue(project['Record'], project) == []
    project['Flight'].ordinate[:] *= 1.1
    assert since_issue(project['Record'], project) == ['Flight was changed']
