"""A derivation's record: its hash, who chose what, its revisions, and
running it again."""

import json

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.canonical import DEEPEST, canonical, choice, plain, text
from hertzforge.core.data import Psd, Specification
from hertzforge.core.derivation import (
    DIFFERS,
    FAILED,
    IDENTICAL,
    NOT_RUN,
    SCHEMA,
    UNCONFIRMED,
    WITHIN,
    DerivationRecord,
    StageCache,
    diff,
    next_revision,
    replay,
)

A, B = 'a' * 64, 'b' * 64


def flat(level, kind=Psd):
    f = np.arange(20.0, 501.0, 5.0)
    return kind(f, [level * np.ones(f.size)], response_dof=['1Z+'],
                ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')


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
    assert p.issue_derivation(record, 'A. Person') == 'A'
    second = p.start_derivation('Life', 'Cruise', revises=first, keep=1)
    assert len(p[second].steps) == 1
    made = steps.record(p, second, 'test.scale', {'source': 'Two', 'factor': 0.9})
    steps.record(p, second, 'test.larger', {'sources': ['Scaled', made]}, 'combine')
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
