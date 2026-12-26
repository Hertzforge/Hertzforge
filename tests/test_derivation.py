"""A derivation's record: its hash, who chose what, its revisions, and
running it again."""

import json
import re

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core.canonical import DEEPEST, canonical, choice, plain, text
from hertzforge.core.channel_table import ChannelTable
from hertzforge.core.data import HARDWARE, Psd, Specification
from hertzforge.core.derivation import (
    DIFFERS,
    FAILED,
    IDENTICAL,
    IN_PLACE,
    NOT_RUN,
    SAID_ONLY,
    SCHEMA,
    UNCONFIRMED,
    WITHIN,
    DerivationRecord,
    StageCache,
    acceptance_of,
    being_replayed,
    diff,
    findings,
    next_revision,
    open_findings,
    replay,
)
from hertzforge.core.environment import Environment, content_hash
from hertzforge.core.geometry import Geometry
from hertzforge.core.specify_findings import KINDS, SpecifyFinding

A, B = 'a' * 64, 'b' * 64


def flat(level, kind=Psd):
    f = np.arange(20.0, 501.0, 5.0)
    made = kind(f, [level * np.ones(f.size)], response_dof=['1Z+'],
                ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')
    made.source = HARDWARE              # an origin not stated is a finding, and another test's
    return made


class Steps:
    """Two operations no part of Hertzforge knows, by name, and how often
    each ran."""

    def __init__(self):
        self.ran = []

    def __call__(self, project, operation, params):
        if operation not in ('test.scale', 'test.larger'):
            raise KeyError(operation)
        self.ran.append(operation)
        if operation == 'test.scale':
            return project.add('Scaled', flat(
                float(project[params['source']].ordinate[0, 0]) * params['factor']))
        both = [float(project[name].ordinate[0, 0]) for name in params['sources']]
        return project.add('Larger', flat(max(both), Specification))

    def record(self, project, record, operation, params, stage='reduce', by='person'):
        made = self(project, operation, params)
        reads = params.get('sources') or [params['source']]
        project.append_step(record, stage, operation, params, dict.fromkeys(params, by),
                            reads, [made])
        return made


@pytest.fixture
def worked():
    """A derivation of three steps: scale one source, scale the other, keep
    the larger."""
    p, steps = Project(), Steps()
    p.add('One', flat(1.0))
    p.add('Two', flat(3.0))
    p.new_environment('Life')
    p['Life'].add_event('Cruise', 'random', 60.0)
    for name in ('One', 'Two'):
        p['Life'].add_source('Cruise', name, p[name], 'field')
    record = p.start_derivation('Life', 'Cruise')
    first = steps.record(p, record, 'test.scale', {'source': 'One', 'factor': 2.0})
    second = steps.record(p, record, 'test.scale', {'source': 'Two', 'factor': 0.5})
    steps.record(p, record, 'test.larger', {'sources': [first, second]}, 'combine')
    steps.ran.clear()
    return p, p[record], steps


def open_record():
    record = DerivationRecord('Life', 'Cruise')
    record.append_step('sources', 'a.b', {'x': 1, 'y': 'µ'}, {'x': 'person', 'y': 'default'},
                       [('In', A)], [('Out', B)])
    return record


def test_the_hash_is_of_canonical_json_and_does_not_move():
    record = open_record()
    first = record.sha256
    assert record.sha256 == first
    assert DerivationRecord.from_json(record.to_json()).sha256 == first
    # the same content with its keys in another order
    shuffled = json.dumps(dict(reversed(json.loads(record.to_json()).items())), indent=2)
    assert DerivationRecord.from_json(shuffled).sha256 == first
    assert canonical({'b': np.float64(0.1), 'a': (1, np.int64(2))}) == b'{"a":[1,2],"b":0.1}'
    record.append_step('screen', 'c.d', {}, {})
    assert record.sha256 != first


def test_what_json_cannot_hold_is_refused():
    record = DerivationRecord()
    for value, error in ((float('nan'), ValueError), (object(), TypeError)):
        with pytest.raises(error):
            record.append_step('screen', 'a.b', {'x': value}, {'x': 'person'})
    assert record.steps == []


def test_every_parameter_says_who_chose_it_and_it_survives():
    record = DerivationRecord()
    with pytest.raises(ValueError, match='who chose y'):
        record.append_step('shape', 'a.b', {'x': 1, 'y': 2}, {'x': 'person'})
    with pytest.raises(ValueError, match='no parameter z'):
        record.append_step('shape', 'a.b', {'x': 1}, {'x': 'person', 'z': 'person'})
    chosen = {'x': choice('person', 'A. Person'), 'y': 'default',
              'z': choice('agent', 'helper', approved_by='A. Person'),
              'w': choice('agent', 'helper')}
    record.append_step('shape', 'a.b', dict.fromkeys(chosen, 1), chosen)
    held = DerivationRecord.from_json(record.to_json())
    assert held.steps[0]['chosen'] == {**chosen, 'y': {'by': 'default'}}
    assert held.unapproved() == [(0, 'w')]
    with pytest.raises(ValueError, match='only an agent'):
        choice('person', 'A. Person', approved_by='B. Person')


def test_an_issued_record_does_not_change():
    record = open_record()
    assert record.issue('A. Person', 'Out', B) == 'A'
    sealed = record.sha256
    for change in (lambda: record.append_step('screen', 'c.d', {}, {}),
                   lambda: record.accept('f', 'A. Person'),
                   lambda: record.approve('A. Person'),
                   lambda: record.issue('A. Person', 'Out', B)):
        with pytest.raises(ValueError, match='revision A was issued'):
            change()
    record.steps[0]['params']['x'] = 2                # a copy
    assert record.sha256 == sealed and record.intact


def test_a_changed_issued_record_says_so():
    record = open_record()
    record.issue('A. Person', 'Out', B)
    text = record.to_json().replace('"x":1', '"x":2')
    assert not DerivationRecord.from_json(text, record.seal).intact
    assert 'changed since' in DerivationRecord.from_json(text, record.seal).describe()
    assert DerivationRecord.from_json(record.to_json(), record.seal).intact


def test_an_issue_needs_a_step_that_made_it_and_an_approver_for_an_agent():
    record = open_record()
    with pytest.raises(ValueError, match='no step'):
        record.issue('A. Person', 'Other', B)
    with pytest.raises(ValueError, match='has changed since'):
        record.issue('A. Person', 'Out', A)
    record.append_step('shape', 'c.d', {'k': 2}, {'k': choice('agent', 'helper')})
    with pytest.raises(ValueError, match='an agent chose k in step 2'):
        record.issue('A. Person', 'Out', B)
    assert record.approve('A. Person') == 1
    record.issue('A. Person', 'Out', B)
    assert record.steps[1]['chosen']['k'] == {'by': 'agent', 'name': 'helper',
                                              'approved_by': 'A. Person'}


def test_an_acceptance_names_its_finding_and_person():
    record = open_record()
    record.accept('Low averages', 'A. Person', 'Three flights were all there were.')
    with pytest.raises(ValueError, match='names the finding'):
        record.accept('Low averages', '')
    (held,) = DerivationRecord.from_json(record.to_json()).acceptances
    assert (held['finding'], held['by'], held['text']) == (
        'Low averages', 'A. Person', 'Three flights were all there were.')


def test_revisions_run_a_to_z_then_aa():
    assert [next_revision(r) for r in (None, 'A', 'Z', 'AZ', 'ZZ')] == ['A', 'B', 'AA', 'BA',
                                                                       'AAA']
    with pytest.raises(ValueError):
        next_revision('1')


def test_a_change_makes_the_next_revision(worked):
    p, record, steps = worked
    first = p.name_of(record)
    accept_no_check(p)
    assert p.issue_derivation(record, 'A. Person') == 'A'
    second = p.start_derivation('Life', 'Cruise', revises=first, keep=1)
    assert len(p[second].steps) == 1
    made = steps.record(p, second, 'test.scale', {'source': 'Two', 'factor': 0.9})
    steps.record(p, second, 'test.larger', {'sources': ['Scaled', made]}, 'combine')
    accept_no_check(p)
    assert p.issue_derivation(second, 'A. Person') == 'B'
    (issued,) = p['Life'].specifications
    assert [each['revision'] for each in issued['revisions']] == ['A', 'B']
    assert p[second].supersedes == {'specification': 'Larger', 'revision': 'A',
                                    'sha256': p[first].seal}
    assert p[first].intact and p[first].revision == 'A'
    changed = diff(p[first], p[second])
    assert [(each['change'], each['first'], each['second']) for each in changed] == [
        ('changed', 1, 1), ('changed', 2, 2)]
    assert changed[0]['params'] == {'factor': (0.5, 0.9)} and changed[0]['produced']
    assert not changed[0]['reads']


def test_a_step_added_or_removed_is_said_as_one():
    first, second = open_record(), open_record()
    assert diff(first, second) == []
    second.append_step('shape', 'c.d', {}, {})
    assert [each['change'] for each in diff(first, second)] == ['added']
    assert [each['change'] for each in diff(second, first)] == ['removed']


def test_a_replay_gives_what_was_recorded_and_changes_nothing(worked):
    p, record, steps = worked
    before = {name: id(obj) for name, obj in p.items()}
    said = replay(p, record, steps)
    assert said['matches'] and [each['status'] for each in said['steps']] == [IDENTICAL] * 3
    assert list(said['objects']) == ['Scaled', 'Scaled (2)', 'Larger']
    assert {name: id(obj) for name, obj in p.items()} == before


def test_a_replay_follows_renames_since_the_issue(worked):
    p, record, steps = worked
    accept_no_check(p)
    p.issue_derivation(record, 'A. Person')
    p.rename('One', 'Flight One')
    p.add('One', flat(9.0))
    assert replay(p, record, steps)['matches'], 'the new One is another object'


def test_a_replay_says_which_source_changed_and_what_it_reaches(worked):
    p, record, steps = worked
    p['Two'].ordinate[:] = 5.0
    said = replay(p, record, steps)
    assert not said['matches']
    assert [(each['name'], each['matches']) for each in said['inputs']] == [
        ('One', True), ('Two', False)]
    assert [each['status'] for each in said['steps']] == [IDENTICAL, DIFFERS, DIFFERS]
    assert 'Scaled (2) differs by as much as 0.4' in said['steps'][1]['why']
    assert 'data/ordinate' in said['steps'][1]['why']
    assert record.invalidated(record.current_inputs(p)) == [1, 2]


class Nudged(Steps):
    """The same operations, each result `by` times what it should be."""

    def __init__(self, by):
        super().__init__()
        self.by = by

    def __call__(self, project, operation, params):
        made = super().__call__(project, operation, params)
        project[made].ordinate[:] *= self.by
        return made


@pytest.mark.parametrize('still_held', [True, False])
def test_a_last_bit_is_within_the_tolerance_and_a_real_change_is_not(worked, still_held):
    p, record, steps = worked
    if not still_held:                      # only the fingerprint is left to compare by
        for name in ('Scaled', 'Scaled (2)', 'Larger'):
            p.remove(name)
    said = replay(p, record, Nudged(np.nextafter(1.0, 2.0)))
    assert said['matches'] and not said['identical']
    assert [each['status'] for each in said['steps']] == [WITHIN] * 3
    (made,) = said['steps'][0]['produced']
    assert made['found'] != made['recorded'] and made['tolerance'] == 1e-9
    assert made['by'] == ('values' if still_held else 'summary')
    assert made['difference'] == pytest.approx(2.2e-16, rel=0.1)
    assert 'e-16' in said['steps'][0]['why'] and '1e-09' in said['steps'][0]['why']

    said = replay(p, record, Nudged(1.0 + 1e-6))
    assert not said['matches'] and [e['status'] for e in said['steps']] == [DIFFERS] * 3
    assert said['steps'][0]['produced'][0]['difference'] == pytest.approx(1e-6, rel=1e-3)
    assert 'data/ordinate' in said['steps'][0]['why']
    assert replay(p, record, Nudged(1.0 + 1e-6), tolerance=1e-5)['matches']
    assert replay(p, record, Nudged(np.nextafter(1.0, 2.0)), tolerance=0.0)['matches'] is False
    assert replay(p, record, steps)['identical']


def test_a_source_rounded_differently_is_still_the_source(worked):
    p, record, steps = worked
    p['Two'].ordinate[:] *= np.nextafter(1.0, 2.0)
    said = replay(p, record, steps)
    assert said['matches'] and [each['verdict'] for each in said['inputs']] == [IDENTICAL, WITHIN]


def test_a_record_that_holds_only_hashes_says_it_cannot_compare(worked):
    p, record, _steps = worked
    for step in record._steps:
        for entry in (*step['reads'], *step['produced']):
            entry.pop('fingerprint', None)
    p.remove('Scaled')
    first = replay(p, record, Nudged(np.nextafter(1.0, 2.0)))['steps'][0]
    assert first['status'] == DIFFERS and 'nothing else to compare by' in first['why']


@pytest.mark.parametrize('wrong', [-1.0, float('nan'), float('inf')])
def test_a_tolerance_is_a_finite_number(worked, wrong):
    p, record, steps = worked
    with pytest.raises(ValueError, match='tolerance'):
        replay(p, record, steps, tolerance=wrong)


def test_a_source_that_is_gone_stops_what_reads_it(worked):
    p, record, steps = worked
    p.remove('One')
    said = replay(p, record, steps)
    assert [each['status'] for each in said['steps']] == [NOT_RUN, IDENTICAL, NOT_RUN]
    assert "'One' is not there" in said['steps'][0]['why'] and not said['matches']


def test_an_operation_that_fails_or_is_unknown_is_said():
    p = Project()
    p.add('One', flat(1.0))
    record = DerivationRecord()
    p.add('Record', record)
    p.append_step('Record', 'reduce', 'gone.away', {}, {}, ['One'], [('Out', A)])
    p.append_step('Record', 'shape', 'test.scale', {'source': 'One'}, {'source': 'person'},
                  ['One'], [('Out 2', A)])
    first, second = replay(p, record, Steps())['steps']
    assert first['status'] == NOT_RUN and 'no operation' in first['why']
    assert second['status'] == FAILED and 'factor' in second['why']


def test_only_the_steps_a_change_reaches_run_again(worked):
    p, record, steps = worked
    cache = StageCache()
    replay(p, record, steps, cache)
    assert len(steps.ran) == 3
    steps.ran.clear()
    again = replay(p, record, steps, cache)
    assert steps.ran == [] and again['matches'] and all(e['cached'] for e in again['steps'])
    p['Two'].ordinate[:] = 5.0
    said = replay(p, record, steps, cache)
    assert steps.ran == ['test.scale', 'test.larger']
    assert [each['cached'] for each in said['steps']] == [True, False, False]
    assert said['objects']['Larger'].ordinate[0, 0] == 2.5


def test_a_cache_holds_the_steps_used_last():
    cache = StageCache(most=2)
    for key in 'abc':
        cache.put(key, [('Out', flat(1.0))])
    assert cache.get('a') is None and cache.get('c') is not None


def test_the_file_keeps_the_seal_and_the_new_names(worked, tmp_path):
    p, record, steps = worked
    name = p.name_of(record)
    accept_no_check(p)
    p.issue_derivation(record, 'A. Person')
    p.rename('One', 'Flight One')
    p.save(tmp_path / 'r.hforge')
    held = Project.open(tmp_path / 'r.hforge')
    assert held[name].seal == record.seal and held[name].aliases == {'One': 'Flight One'}
    assert replay(held, held[name], steps)['matches']


@pytest.mark.parametrize('lost', ['a word', 'the hash'])
def test_a_record_changed_in_its_file_opens_and_says_so(worked, tmp_path, lost):
    import h5py

    p, record, _steps = worked
    name = p.name_of(record)
    accept_no_check(p)
    p.issue_derivation(record, 'A. Person')
    p.save(tmp_path / 'r.hforge')
    assert Project.open(tmp_path / 'r.hforge')[name].intact
    with h5py.File(tmp_path / 'r.hforge', 'a') as f:
        (group,) = (g for g in f['objects'].values() if g.attrs['kind'] == 'derivation')
        if lost == 'the hash':
            del group.attrs['sha256']
        else:
            group['record'][()] = group['record'][()].replace(b'"factor":2.0', b'"factor":3.0')
    held = Project.open(tmp_path / 'r.hforge')[name]
    assert held.frozen and not held.intact and 'changed since' in held.describe()


def test_another_schema_is_refused():
    with pytest.raises(ValueError, match=f'not a {SCHEMA} record; it says'):
        DerivationRecord.from_json('{"schema": "other/1"}')


def test_a_rearranged_source_does_not_replay_as_the_same(worked):
    """The largest, the smallest, the sums and the sample of a source are all as recorded, its
    values are elsewhere, and the step reads only its first: nothing but the source shows it."""
    p, _record, steps = worked
    values = np.random.default_rng(2).chisquare(20, (3, 1981))
    f = np.arange(20.0, 2001.0)
    p.add('Three', Psd(f, values, response_dof=['1Z+', '2Z+', '3Z+'],
                       ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz'))
    record = p[p.start_derivation('Life', 'Cruise', 'Rearranged')]
    steps.record(p, record, 'test.scale', {'source': 'Three', 'factor': 2.0})
    held = record.steps[0]['reads'][0]['fingerprint']['fields']['data/ordinate']['sampled']
    free = ~np.isin(values, [*held, values.min(), values.max(), values[0, 0]])
    lines = free[0] & free[2]
    moved = p['Three'].ordinate
    moved[0, lines], moved[2, lines] = values[2, lines], values[0, lines]
    said = replay(p, record, steps)
    assert not said['matches'] and said['inputs'][0]['verdict'] == DIFFERS
    assert said['steps'][0]['status'] == IDENTICAL, 'the source alone is what differs'


def test_a_record_with_only_a_sample_is_not_confirmed(worked):
    p, record, steps = worked
    for step in record._steps:
        for entry in (*step['reads'], *step['produced']):
            for field in entry.get('fingerprint', {}).get('fields', {}).values():
                field.pop('projections', None)
    p['One'].comment = ['']                           # another hash, the same numbers
    p['One'].ordinate[:] *= np.nextafter(1.0, 2.0)
    p.remove('Scaled')
    said = replay(p, record, steps)
    assert said['inputs'][0]['verdict'] == UNCONFIRMED and not said['matches']
    assert said['steps'][0]['status'] == UNCONFIRMED
    assert 'cannot be confirmed' in said['steps'][0]['why']


@pytest.mark.parametrize('value', [
    '\ud800', 'caf\udce9.csv', {'a': ['x', '\udfff']}, {'\ud800': 1}, np.str_('\ud800'),
    np.datetime64('2026-01-01', 'ns'), np.timedelta64(5, 'ns'), np.array(['2026'], 'M8[ns]'),
    np.void(b'ab'), b'ab', 1 + 2j, np.complex128(1), 10**5000, np.longdouble('nan'), {1: 2}],
    ids=lambda value: type(value).__name__)
def test_what_no_file_holds_is_refused_where_it_is_given(value):
    """Found when the project was saved, it would keep the whole project from being saved."""
    record = DerivationRecord('Life', 'Cruise')
    with pytest.raises((TypeError, ValueError)):
        record.append_step('reduce', 'op', {'value': value}, {'value': 'person'})
    with pytest.raises((TypeError, ValueError)):
        record.append_step('reduce', 'op', {}, {}, reads=[{
            'name': 'One', 'sha256': A, 'fingerprint': {'fields': value}}])
    assert not record.steps


def test_a_value_that_holds_itself_is_refused():
    itself: list = []
    itself.append(itself)
    with pytest.raises(ValueError, match='deep at most'):
        plain(itself)
    deep: list = []
    for _ in range(DEEPEST - 1):
        deep = [deep]
    assert json.loads(canonical(deep)) == deep


@pytest.mark.parametrize('value, held', [
    (np.longdouble('0.5'), 0.5), (np.array([0.25, 0.5], np.longdouble), [0.25, 0.5]),
    (np.float32(0.5), 0.5), (np.True_, True), (np.uint64(2**64 - 1), 2**64 - 1),
    (np.str_('a'), 'a'), (np.array([[1, 2]]), [[1, 2]]), (np.array(3.0), 3.0),
    (np.array(['a', 'b']), ['a', 'b']), ({np.str_('k'): (1, None)}, {'k': [1, None]})])
def test_numpy_values_are_held_as_plain_ones(value, held):
    said = plain(value)
    assert said == held and json.loads(canonical(value)) == held
    flat_out = said if isinstance(said, list) else [said]
    assert all(type(each).__module__ == 'builtins' for each in flat_out)


@pytest.mark.parametrize('bad', ['\ud800', 'a\0b'])
def test_no_text_of_a_record_is_one_a_file_cannot_hold(bad):
    record = DerivationRecord('Life', 'Cruise')
    given = [lambda: DerivationRecord('Life', bad), lambda: DerivationRecord(bad),
             lambda: record.append_step('reduce', bad, {}, {}),
             lambda: record.append_step('reduce', 'op', {}, {}, note=bad),
             lambda: record.append_step('reduce', 'op', {}, {}, references=[bad]),
             lambda: record.append_step('reduce', 'op', {}, {}, reads=[(bad, A)]),
             lambda: record.append_step('reduce', 'op', {'x': 1},
                                        {'x': {'by': 'agent', 'name': bad}}),
             lambda: record.accept(bad, 'A. Person'), lambda: record.accept('f', bad),
             lambda: record.accept('f', 'A. Person', bad), lambda: record.approve(bad)]
    for each in given:
        with pytest.raises(ValueError, match='a file cannot hold'):
            each()
    assert not record.steps and not record.acceptances
    record.append_step('reduce', 'op', {}, {}, produced=[('Spec', A)])
    with pytest.raises(ValueError, match='a file cannot hold'):
        record.issue(bad, 'Spec', A)
    assert not record.frozen and text(np.str_('µ')) == 'µ'


def test_a_changed_input_does_not_match_though_every_output_does():
    """The step keeps one number of its source, so nothing it gives shows the change."""
    p, steps = Project(), Steps()
    p.add('One', flat(1.0))
    record = DerivationRecord()
    p.add('Record', record)
    steps.record(p, 'Record', 'test.scale', {'source': 'One', 'factor': 2.0})
    p['One'].ordinate[0, 1:] = 7.0
    said = replay(p, record, steps)
    assert [each['status'] for each in said['steps']] == [IDENTICAL]
    assert not said['matches'] and not said['identical']
    assert [each['matches'] for each in said['inputs']] == [False]


def test_a_replay_leaves_every_object_as_it_was():
    """Its operation changes what it is given, and what is linked to that."""
    p = Project()
    p.add('One', flat(1.0))
    p.add('Geometry', Geometry([1, 2], [[0, 0, 0], [1, 0, 0]]))
    p.link('One', 'Geometry')

    def double(project, _operation, params):
        project[params['source']].ordinate[:] *= 2.0
        project.geometry_for(params['source'])[1].node_xyz[:] += 1.0
        return project.add('Out', flat(5.0))

    record = DerivationRecord()
    p.add('Record', record)
    p.append_step('Record', 'reduce', 'test.double', {'source': 'One'}, {'source': 'person'},
                  ['One'], [p.add('Out', flat(5.0))])
    was = {name: content_hash(obj) for name, obj in p.items()}
    assert replay(p, record, double)['matches']
    assert {name: content_hash(obj) for name, obj in p.items()} == was


def test_a_step_with_another_parameter_or_version_is_not_taken_from_the_cache(monkeypatch):
    p, steps, cache = Project(), Steps(), StageCache()
    p.add('One', flat(1.0))
    records = []
    for name, factor in (('First', 2.0), ('Second', 3.0)):
        records.append(DerivationRecord())
        p.add(name, records[-1])
        steps.record(p, name, 'test.scale', {'source': 'One', 'factor': factor})
        records[-1]._steps[0]['produced'][0]['name'] = 'Out'      # the same but for the factor
    assert replay(p, records[0], steps, cache)['matches']
    (step,) = replay(p, records[1], steps, cache)['steps']
    assert not step['cached'] and step['status'] == IDENTICAL
    assert replay(p, records[0], steps, cache)['steps'][0]['cached']
    monkeypatch.setattr('hertzforge.core.derivation.software', lambda: 'another')
    assert not replay(p, records[0], steps, cache)['steps'][0]['cached']


def test_the_names_a_step_gives_are_in_the_key():
    p, steps, cache = Project(), Steps(), StageCache()
    p.add('One', flat(1.0))
    for name in ('First', 'Second'):
        p.add(name, DerivationRecord())
        steps.record(p, name, 'test.scale', {'source': 'One', 'factor': 2.0})
    assert p['First'].steps[0]['produced'][0]['name'] != p['Second'].steps[0]['produced'][0]['name']
    for name in ('First', 'Second'):
        assert replay(p, p[name], steps, cache)['matches']


def beside(kind):
    """A project with a step whose result rests on an object of `kind` that no parameter names."""
    p = Project()
    p.add('One', flat(1.0))
    if kind == 'channel table':
        p.add('Beside', ChannelTable({
            'channel': [1], 'node': [1], 'direction': ['Z+'], 'unit': ['g'], 'comment': ['first']}))
        p.link('One', 'Beside')
    else:
        p.add('Beside', Geometry([1, 2], [[0, 0, 0], [1, 0, 0]]))
        if kind == 'geometry':
            p.link('One', 'Beside')
        else:
            assert p.object_group_of('One') is None and p.active_geometry == 'Beside'

    def run(project, _operation, params):
        name = params['source']
        level = (len(project.channel_table_for(name)[1].frame['comment'][0]) if kind == 'channel table'
                 else 1.0 + float(project.geometry_for(name)[1].node_xyz.sum()))
        return project.add('Out', flat(level))

    p.add('Record', DerivationRecord())
    p.append_step('Record', 'reduce', 'test.beside', {'source': 'One'}, {'source': 'person'},
                  ['One'], [run(p, '', {'source': 'One'})])
    return p, run


@pytest.mark.parametrize('kind', ['geometry', 'active geometry', 'channel table'])
def test_a_linked_object_that_changed_is_run_again_and_named(kind):
    p, run = beside(kind)
    record, cache = p['Record'], StageCache()
    assert [each['name'] for each in record.steps[0]['linked']] == ['Beside']
    assert replay(p, record, run, cache)['matches']
    again = replay(p, record, run, cache)['steps'][0]
    assert again['cached'] and again['linked'] == []
    if kind == 'channel table':
        p['Beside'].frame.loc[0, 'comment'] = 'another'
    else:
        p['Beside'].node_xyz[:] += 1.0
    (step,) = replay(p, record, run, cache)['steps']
    assert not step['cached'] and step['status'] == DIFFERS
    assert [each['name'] for each in step['linked']] == ['Beside']
    assert 'Beside, linked to what it read, changed since' in step['why']


@pytest.mark.parametrize('frozen', [False, True])
def test_a_linked_object_renamed_is_the_one_recorded(frozen):
    p, run = beside('geometry')
    record = p['Record']
    if frozen:
        record.issue('A. Person', 'Out', content_hash(p['Out']))
    p.rename('Beside', 'Article')
    said = replay(p, record, run)
    assert said['matches'] and said['steps'][0]['linked'] == []


def test_a_step_taken_from_the_cache_is_linked_as_when_it_ran():
    """The second step finds the geometry through what the first made."""
    p, _run = beside('geometry')

    def run(project, operation, params):
        name = params['source']
        if operation == 'test.copy':
            made = project.add('Copy', flat(1.0))
            project.link(name, made)
            project.provenance[made] = {'verb': 'copy', 'source': name, 'params': {}}
            return made
        assert project.provenance[name]['source'] == 'One'
        return project.add('Read', flat(1.0 + float(
            project.geometry_for(name)[1].node_xyz.sum()) + params['more']))

    record = DerivationRecord()
    p.add('Two Steps', record)
    p.active_geometry = None
    for operation, params in (('test.copy', {'source': 'One'}),
                              ('test.read', {'source': 'Copy', 'more': 0.0})):
        p.append_step('Two Steps', 'reduce', operation, params, dict.fromkeys(params, 'person'),
                      [params['source']], [run(p, operation, params)])
    cache = StageCache()
    assert replay(p, record, run, cache)['matches']
    record._steps[1]['params']['more'] = 1.0
    first, second = replay(p, record, run, cache)['steps']
    assert first['cached'] and not second['cached'] and second['status'] == DIFFERS


@pytest.mark.parametrize('params,param', [
    ({'source': 'One', 'factor': 2.0}, 'source'),
    ({'sources': ['Two', 'One']}, 'sources'),
    ({'lines': 'Two\nOne'}, 'lines'),
    ({'source': 'One', 'reference': 'One'}, 'source\nreference')])
def test_a_rename_is_followed_in_a_step_that_did_not_say_which_parameter(params, param):
    p = Project()
    p.add('One', flat(1.0))
    p.add('Record', DerivationRecord())
    p.append_step('Record', 'reduce', 'op', params, dict.fromkeys(params, 'person'), ['One'])
    assert p['Record'].steps[0]['reads'][0]['param'] == param
    p.rename('One', 'Flight One')
    held = p['Record'].steps[0]['params']
    assert held == json.loads(json.dumps(params).replace('"One"', '"Flight One"').replace(
        '\\nOne', '\\nFlight One'))


def test_a_renamed_source_replays_in_an_open_record(worked):
    p, record, steps = worked
    p.rename('One', 'Flight One')
    assert replay(p, record, steps)['matches']


def test_a_source_the_derivation_changed_in_place_is_said_to_be():
    """In a project nobody touched since. The step that changed it cannot be run again; the one
    after it can."""
    p = Project()
    p.add('One', flat(1.0))
    p.new_environment('Life')
    p['Life'].add_event('Cruise', 'random', 60.0)
    record = p[p.start_derivation('Life', 'Cruise')]

    def run(project, operation, params):
        held = project[params['source']]
        if operation == 'test.repair':
            held.ordinate[:] *= 2.0
            return params['source']
        return project.add('Out', flat(float(held.ordinate[0, 0])))

    was = ('One', content_hash(p['One']))
    for operation in ('test.repair', 'test.read'):
        p.append_step(record, 'reduce', operation, {'source': 'One'}, {'source': 'person'},
                      [was if operation == 'test.repair' else 'One'],
                      [run(p, operation, {'source': 'One'})])
    said = replay(p, record, run)
    assert [each['status'] for each in said['steps']] == [IN_PLACE, IDENTICAL]
    assert 'step 1 changed One in place' in said['steps'][0]['why'] and not said['matches']
    assert said['inputs'][0]['where'] == ['step 1 changed it in place']
    life = p['Life']
    life.add_source('Cruise', 'One', p['One'], 'table')
    assert [each[1].split(' (')[0] for each in open_findings(
        p, record, life, life.event('Cruise'))] == ['Cannot be screened']
    p['One'].ordinate[:] *= 2.0                           # and a change of somebody else's
    assert replay(p, record, run)['steps'][0]['status'] != IN_PLACE
    assert findings(p, record, life, life.event('Cruise'))


@pytest.mark.parametrize('kind', ['environment', 'derivation'])
def test_a_file_with_an_environment_or_a_record_says_it_needs_this_schema(tmp_path, kind):
    """A build that reads no later than schema 9 would otherwise open it and not know them."""
    import h5py

    p = Project()
    if kind == 'environment':
        p.new_environment('Life')
    else:
        p.add('Record', DerivationRecord())
    p.save(tmp_path / 'p.hforge')
    with h5py.File(tmp_path / 'p.hforge') as f:
        assert f.attrs['hertzforge_schema'] == 10


def change(p, kind):
    """The linked object as it is after an edit in place."""
    if kind == 'channel table':
        p['Beside'].frame.loc[0, 'comment'] += ' again'
    else:
        p['Beside'].node_xyz[:] += 1.0


def listed(p, specification=None):
    life = p['Life']
    # that a source without a time history cannot be screened or that no time on test is set, which
    # hold nothing, and that nothing was checked, are other tests'
    return [each for each in open_findings(p, p['Record'], life, life.event('Cruise'),
                                           specification)
            if not each.finding.startswith((
                'Cannot be screened', 'No time on test', 'No check was made'))]


def with_a_record(p):
    """The project with an environment, its event and an open record of it."""
    p.add('Life', Environment())
    p['Life'].add_event('Cruise', 'random', 60.0)
    for name in ('One', 'Two', 'Flight 1', 'Flight 2'):
        if name in p:
            p['Life'].add_source('Cruise', name, p[name], 'field')
    p.add('Record', DerivationRecord('Life', 'Cruise'))
    return p


def in_a_life(kind):
    """`beside`, of an event of an environment, with a specification to issue."""
    p, _run = beside(kind)
    del p['Record']
    with_a_record(p)
    p.add('Spec', flat(2.0, Specification))
    p.append_step('Record', 'reduce', 'test.beside', {}, {}, ['One'], ['Out'])
    p.append_step('Record', 'combine', 'test.keep', {}, {}, ['Out'], ['Spec'])
    return p


@pytest.mark.parametrize('kind', ['geometry', 'active geometry', 'channel table'])
def test_a_linked_object_that_changed_blocks_the_issue_until_accepted_by_name(kind):
    p = in_a_life(kind)
    change(p, kind)
    with pytest.raises(ValueError, match='Beside, linked to what was read, changed since'):
        p.issue_derivation('Record', 'A. Person')
    assert not p['Record'].frozen
    (found,) = listed(p)
    assert (found.stage, found.severity, found.accepts, found.step) == ('reduce', 'blocks', True, 0)
    assert 'steps 1, 2 used it' in found.finding, 'what was made from it waits with it'
    p['Record'].accept(found.finding, 'A. Person')
    # what was accepted is that change, not the next one
    change(p, kind)
    with pytest.raises(ValueError, match='Beside, linked to what was read, changed since'):
        p.issue_derivation('Record', 'A. Person')
    p['Record'].accept(listed(p)[0].finding, 'A. Person')
    accept_no_check(p)
    assert p.issue_derivation('Record', 'A. Person') == 'A'


def test_a_linked_object_that_changed_stops_blocking_when_the_steps_are_done_again():
    p = in_a_life('geometry')
    change(p, 'geometry')
    p.append_step('Record', 'reduce', 'test.beside', {}, {}, ['One'], ['Out'])
    (found,) = listed(p, 'Spec')
    assert 'used it' in found.finding, 'the specification still rests on the first'
    p.append_step('Record', 'combine', 'test.keep', {}, {}, ['Out'], ['Spec'])
    accept_no_check(p)
    assert listed(p, 'Spec') == []
    p.issue_derivation('Record', 'A. Person')


def test_a_linked_object_that_is_gone_waits_and_one_linked_since_does_not():
    p = in_a_life('active geometry')
    p.add('Later', ChannelTable({'channel': [1], 'node': [1], 'direction': ['Z+'],
                                 'unit': ['g'], 'comment': ['']}))
    p.link('One', 'Later')
    assert listed(p, 'Spec') == []
    p.remove('Beside')
    (found,) = listed(p, 'Spec')
    assert 'Beside, linked to what was read, is gone since' in found.finding


def test_the_same_operation_on_another_record_does_not_stand_in_for_a_stale_step():
    p = Project()
    for name in ('One', 'Two', 'From one', 'From two'):
        p.add(name, flat(1.0))
    with_a_record(p)
    p.append_step('Record', 'reduce', 'test.scale', {}, {}, ['One'], ['From one'])
    p['One'].ordinate[:] *= 2.0
    p.append_step('Record', 'reduce', 'test.scale', {}, {}, ['Two'], ['From two'])
    p['Life'].remove_source('Cruise', 'One')
    p['Life'].add_source('Cruise', 'One', p['One'], 'field')
    assert {each.step for each in listed(p)} == {0}
    p.append_step('Record', 'reduce', 'test.scale', {}, {}, ['One'], ['From one'])
    assert listed(p) == []


def found_by(p, reads, made, *found):
    p.append_step('Record', 'screen', 'test.screen', {}, {}, [reads], [made],
                  quality=[{'record': reads, 'findings': [each.as_dict() for each in found]}])


#: a way of clearing said where a person's accepting it is what is meant
AS_IT_IS = re.compile(r'as it is|by name|[Aa]ccept|\blook', re.IGNORECASE)


@pytest.mark.parametrize('kind', KINDS)
def test_what_clears_a_finding_of_each_kind_is_one_sentence(kind):
    p = Project()
    p.add('One', flat(1.0))
    p.add('Clean', flat(1.0))
    with_a_record(p)
    found_by(p, 'One', 'Clean', SpecifyFinding.of(kind, channel_name='9X+'))
    life = p['Life']
    (one,) = [each for each in open_findings(p, p['Record'], life, life.event('Cruise'))
              if each.kind == kind and '9X+' in each.finding]
    said = one.clearing
    assert said.endswith(', or accept it as it is') and one.accepts
    doing = said.removesuffix(', or accept it as it is')
    assert not AS_IT_IS.search(doing), said
    # but for one the step done again only says once more, which sends nobody back to it
    assert doing.count('step 1 again') == (kind not in SAID_ONLY)
    assert doing.startswith('Nothing to do') == (kind in SAID_ONLY)
    # one sentence in sentence case: no stop, and no capital but a name's
    assert said[0].isupper() and not re.search(r'[.()]', said)
    names = 'Update Model Checks|Sine Limit|Gaussian'
    assert not re.findall(r'(?<=[\s;])[A-Z][a-z]+', re.sub(names, '', doing)), said
    # each way once
    ways = re.split(r'; (?:or )?|,? and do step 1 again', doing)
    assert len(set(ways)) == len(ways), said


def test_what_clears_a_finding_reads_as_a_person_says_it():
    p = Project()
    p.add('One', flat(1.0))
    p.add('Clean', flat(1.0))
    with_a_record(p)
    found_by(p, 'One', 'Clean', *map(SpecifyFinding.of, (
        'coherence_disagrees', 'tone_phase_assumed', 'profile_ends_short')))
    assert [each.clearing for each in listed(p)] == [
        *['Add records to the set and do step 1 again, or accept it as it is'] * 2,
        'Do step 1 again, or accept it as it is']


def test_what_a_step_found_is_listed_worst_first_and_what_blocks_waits_for_a_person():
    p = Project()
    p.add('One', flat(1.0))
    p.add('Clean', flat(1.0))
    with_a_record(p)
    found = (SpecifyFinding.of('pseudo_velocity', effect='High.'),
             SpecifyFinding.of('gap', effect='Four samples are missing.'),
             SpecifyFinding.of('net_velocity', measured=2.0, unit='m/s', effect='It moves on.'))
    found_by(p, 'One', 'Clean', *found)
    said = listed(p)
    assert [each.severity for each in said] == ['blocks', 'look', 'note']
    assert all(each.accepts and each.step == 0 and 'One' in each.finding for each in said)
    assert 'and do step 1 again' in said[1].action
    assert [each[1] for each in findings(p, p['Record'], p['Life'],
                                             p['Life'].event('Cruise'))] == [said[0].finding]
    p['Record'].accept(said[0].finding, 'A. Person')
    assert [each.severity for each in listed(p)] == ['look', 'note']
    found_by(p, 'One', 'Clean')
    assert listed(p) == [], 'done again, and nothing found'


def test_what_the_issued_specification_rests_on_keeps_its_findings():
    """The same operation run again on the same record, made something else."""
    p = Project()
    for name in ('One', 'First', 'Second'):
        p.add(name, flat(1.0))
    with_a_record(p)
    found_by(p, 'One', 'First', SpecifyFinding.of('net_velocity', effect='It moves on.'))
    found_by(p, 'One', 'Second')
    assert listed(p, 'Second') == []
    assert [each.step for each in listed(p, 'First')] == [0]


def test_a_finding_that_cannot_be_listed_is_refused_when_it_is_recorded():
    p = Project()
    p.add('One', flat(1.0))
    with_a_record(p)
    with pytest.raises(ValueError, match='unknown kind'):
        p.append_step('Record', 'screen', 'test.screen', {}, {}, ['One'], [], quality=[
            {'record': 'One', 'findings': [{'kind': 'odd'}]}])
    assert p['Record'].steps == []


def test_a_replayed_operation_finds_the_step_it_is_and_the_cache_holds_what_it_kept():
    """An operation that reads the environment has none in a replay: it reads what its own
    step recorded, which is then part of what the result rests on."""
    p = Project()
    p.add('One', flat(1.0))
    p.add('Out', flat(3.0))
    p.add('Record', DerivationRecord())
    p.append_step('Record', 'reduce', 'any', {}, {}, ['One'], ['Out'],
                  quality=[{'record': 'One', 'level': 3.0}])

    def run(project, _operation, _params):
        record, k = being_replayed()
        project.add('Out', flat(record.steps[k]['quality'][0]['level']))

    cache = StageCache()
    assert replay(p, p['Record'], run, cache)['matches']
    assert replay(p, p['Record'], run, cache)['steps'][0]['cached']
    p['Record']._steps[0]['quality'][0]['level'] = 4.0
    said = replay(p, p['Record'], run, cache)
    assert not said['steps'][0]['cached'] and not said['matches']


# ---- what was accepted follows a rename ----------------------------------------------------


@pytest.mark.parametrize('new', ['First Flight', 'One 2', 'Beside One'])
def test_what_was_accepted_of_an_object_stands_when_it_is_renamed(new):
    """Of what changed since a step used it, of what a step found of it, and of what was made
    from it; and a change after the rename is still a new one."""
    p = in_a_life('geometry')
    found = SpecifyFinding.of('clipped', record_name='One', channel_name='1Z+', measured=3.0,
                              unit='samples', severity='blocks')
    p.append_step('Record', 'reduce', 'test.read', {}, {}, ['One'], ['Out'],
                  quality=[{'record': 'One', 'findings': [found.as_dict()]}])
    p['One'].ordinate[:] *= 2.0
    change(p, 'geometry')
    waits = [each.finding for each in listed(p, 'Spec')]
    assert len(waits) >= 3
    for each in waits:
        p['Record'].accept(each, 'A. Person')
    assert listed(p, 'Spec') == []
    p.rename('One', new)
    p.rename('Beside', 'Fixture')
    assert listed(p, 'Spec') == []
    p[new].ordinate[:] *= 2.0
    assert listed(p, 'Spec')


def test_a_rename_leaves_what_was_accepted_of_a_longer_name():
    p = Project()
    for name in ('One', 'One 2'):
        p.add(name, flat(1.0))
    with_a_record(p)
    p.append_step('Record', 'reduce', 'test.read', {}, {}, ['One', 'One 2'])
    p['Record'].accept('One 2 changed, and One, and Oneness', 'A. Person')
    p.rename('One', 'Two')
    assert p['Record'].acceptances[0]['finding'] == 'One 2 changed, and Two, and Oneness'


def quality_of(name, measured=3.0):
    found = SpecifyFinding.of('clipped', record_name=name, channel_name='1Z+', measured=measured,
                              unit='samples', severity='blocks')
    return [{'record': name, 'findings': [found.as_dict()]}]


@pytest.mark.parametrize('renamed', [True, False])
def test_what_was_accepted_of_one_object_does_not_carry_to_another_of_its_name(renamed):
    """The words are the same to the letter; the content is not."""
    p = Project()
    p.add('One', flat(1.0))
    with_a_record(p)
    p.add('Out', flat(2.0))
    p.append_step('Record', 'reduce', 'test.read', {}, {}, ['One'], ['Out'],
                  quality=quality_of('One'))
    (found,) = listed(p)
    p['Record'].accept(found.finding, 'A. Person')
    assert listed(p) == []
    if renamed:
        p.rename('One', 'Was One')
        assert listed(p) == []
        p.add('One', flat(3.0))
    else:
        p['One'] = flat(3.0)
    p.append_step('Record', 'reduce', 'test.read', {}, {}, ['One'], ['Out'],
                  quality=quality_of('One'))
    assert found.finding in [each.finding for each in listed(p)]
    p['Record'].accept(found.finding, 'A. Person')
    assert found.finding not in [each.finding for each in listed(p)]


def test_an_acceptance_given_ahead_of_a_step_holds_only_for_what_was_there():
    p = with_a_record(Project())
    p.add('One', flat(1.0))
    p['Record'].accept('Use One although', 'A. Person', of=[content_hash(p['One'])])
    assert acceptance_of(p['Record'], 'Use One although', p)
    p['One'] = flat(3.0)
    assert acceptance_of(p['Record'], 'Use One although', p) is None
    back = DerivationRecord.from_json(p['Record'].to_json())
    assert back.acceptances == p['Record'].acceptances
