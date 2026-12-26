"""Steps of a derivation in any order: nothing of one in which nothing was changed is stale, and
one brought up to date is issued and replays as it was."""

from __future__ import annotations

import random

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge.core import derivation
from hertzforge.core.derivation import SUPERSEDED, open_findings, replay
from hertzforge.core.environment import content_hash
from hertzforge.core.fingerprint import IDENTICAL, WITHIN, compare
from hertzforge.service import ops_specify_redo as redo
from hertzforge.service.ops_environment import _life_now, run_operation
from hertzforge.service.stale_together import STALE

from . import specify_states as st
from .specify_clients import RECORD, Client

SEEDS = range(10)
EVERY = {'statistic': 'envelope', 'keep': True, **RECORD}


def source(numbers):
    out = st.flat(1.0)
    out.ordinate = 0.01 * 10 ** (numbers.normal(0.0, 2.0, out.ordinate.shape) / 10.0)
    return out


def life(seed=0, count=3):
    numbers = np.random.default_rng(seed)
    return Client(st.life_of(*[source(numbers) for _ in range(count)]))


def stale(project):
    record = project['Record']
    return [each.words for each in open_findings(project, record, *_life_now(project, record))
            if each.kind in STALE]


def made(project, k=-1):
    record = project['Record']
    name = record.steps[k]['produced'][0]['name']
    return record.aliases.get(name, name)


def issued(person, name):
    accept_no_check(person.project)
    given = {'specification': name, 'by': 'A. Person', 'with_open': True, **RECORD}
    answer = person.op('issue_derivation', **given)
    if not answer.ok and 'is not where Record ends' in answer.said:
        answer = person.op('issue_derivation', earlier=True, **given)
    return answer


def combine(person, sources='S2\nS3'):
    return person.do('combine_sources', source='S1', more=sources, **EVERY).added[0]


def derive(person):
    return person.do('derive_specification', source='S1', more='S2\nS3', max_breakpoints=9,
                     **EVERY).added[0]


def shape(person, limit, count=7):
    person.do('shape_profile', limit=limit, max_breakpoints=count, keep=True, **RECORD)
    return made(person.project)


def margin(person, specification, decibels=3.0):
    person.do('add_margin', specification=specification, margin_db=decibels, reason='ours',
              **RECORD)
    return made(person.project)


def scale(person, specification, decibels=1.0):
    person.do('scale_specification', specification=specification, decibels=decibels, **RECORD)
    return made(person.project)


def edge(person, specification, decibels=5.0):
    person.do('set_band_edge', specification=specification, kind='abort', side='upper',
              segments='1', decibels=decibels, **RECORD)
    return made(person.project)


def combined_derived_shaped(person):
    limit = combine(person)
    derive(person)
    return shape(person, limit)


def derived_combined_margin(person):
    specification = derive(person)
    combine(person)
    return margin(person, specification)


def derived_margin_combined(person):
    out = margin(person, derive(person))
    combine(person)
    return out


def derived_combined_scaled(person):
    specification = derive(person)
    combine(person)
    return scale(person, specification)


def derived_combined_edge(person):
    specification = derive(person)
    combine(person)
    return edge(person, specification)


def two_ways_with_a_margin_each(person):
    """A margin on the derived one and one on the shaped one, and the first worked on after."""
    first = margin(person, derive(person))
    margin(person, shape(person, combine(person)))
    return scale(person, first)


@pytest.mark.parametrize('steps', [
    combined_derived_shaped, derived_combined_margin, derived_margin_combined,
    derived_combined_scaled, derived_combined_edge, two_ways_with_a_margin_each])
def test_two_operations_make_two_things_and_neither_replaces_the_other(steps):
    person = life()
    last = steps(person)
    assert not stale(person.project)
    answer = issued(person, last)
    assert answer.ok, answer.said


class Walk:
    """A derivation taken in a random order, and what was made in it. `limits` and `specified` map
    each product to whether something was made from it."""

    def __init__(self, seed):
        self.choose, self.person = random.Random(seed), life(seed)
        self.limits, self.specified, self.log = {}, {}, [seed]
        #: every step that can be done again with another value: (operation, what it read)
        self.can, self.names = [], 0

    def named(self, old, new):
        for held in (self.limits, self.specified):
            if old in held:
                held[new] = held.pop(old)
        self.can = [(op, new if of == old else of) for op, of in self.can]

    def new(self):
        """One step more, of work not done before."""
        can = [each for each in ('combine', 'derive') if (each, '') not in self.can]
        can += [('shape', each) for each in self.limits if ('shape', each) not in self.can]
        can += [('margin', each) for each in self.specified if ('margin', each) not in self.can]
        # what something was made from is not changed under it
        can += [(op, each) for each, used in self.specified.items() if not used
                for op in ('scale', 'edge')]
        op, of = each if isinstance(each := self.choose.choice(can), tuple) else (each, '')
        self.log.append((op, of))
        person = self.person
        if op in ('scale', 'edge'):
            {'scale': scale, 'edge': edge}[op](person, of, self.choose.choice([1.0, 2.0]))
            return
        self.can.append((op, of))
        if op == 'combine':
            self.limits[combine(person)] = False
        elif op == 'derive':
            self.specified[derive(person)] = False
        else:
            self.specified[{'shape': shape, 'margin': margin}[op](person, of)] = False
            (self.limits if op == 'shape' else self.specified)[of] = True

    def rename(self):
        held = [*self.limits, *self.specified]
        if held:
            old = self.choose.choice(held)
            self.names += 1
            self.log.append(('rename', old))
            self.person.project.rename(old, f'Named {self.names}')
            self.named(old, f'Named {self.names}')

    def again(self):
        """A step done again with another value, and what rests on it brought up to date."""
        can = [(op, of) for op, of in self.can if op in ('shape', 'margin')]
        if can:
            op, of = self.choose.choice(can)
            self.log.append(('again', op, of))
            {'shape': shape, 'margin': margin}[op](self.person, of, {'shape': 5, 'margin': 6.0}[op])
            self.brought()

    def brought(self):
        if stale(self.person.project):
            answer = self.person.op('bring_up_to_date', **RECORD)
            assert answer.ok, (self.log, answer.said)

    def undo_new(self):
        """A step taken back at once, of what it made and no more."""
        held = dict(self.limits), dict(self.specified), list(self.can)
        self.new()
        self.log.append(('undo',))
        self.person.do('undo_last_step', by='A. Person', **RECORD)
        self.limits, self.specified, self.can = held

    def clear(self):
        assert not stale(self.person.project), (self.log, stale(self.person.project))


@pytest.mark.parametrize('seed', SEEDS)
def test_a_sequence_with_nothing_changed_has_nothing_stale_and_is_issued(seed):
    walk = Walk(seed)
    for _turn in range(walk.choose.randint(4, 9)):
        walk.choose.choice([walk.new, walk.new, walk.new, walk.rename, walk.again,
                            walk.undo_new])()
        walk.clear()
    if walk.specified:
        answer = issued(walk.person, walk.choose.choice(list(walk.specified)))
        assert answer.ok or not any(word in answer.said for word in (
            'stale', 'out of date', 'replaced', 'made again')), (walk.log, answer.said)
        assert answer.ok, (walk.log, answer.said)


# ---- brought up to date ------------------------------------------------------------------------


def prints(project):
    """For each step, whether the record holds a fingerprint of what it made, and one that agrees
    with the object where the project still has it so."""
    record, out = project['Record'], []
    for step in record.steps:
        for entry in step['produced']:
            held = record.fingerprint(entry['name'], entry['sha256'])
            out.append(held is not None and held['fields'] != {})
    return out


def margins(person):
    first = margin(person, derive(person))
    return first, margin(person, first, 6.0)


def longer(person, seconds=90.0):
    person.do('edit_environment_event', environment='Life', event='E', duration_s=seconds)


@pytest.mark.parametrize('edge_first', [True, False])
def test_a_record_brought_up_to_date_and_renamed_replays_as_it_was_issued(edge_first):
    person = life()
    middle, last = margins(person)
    assert all(prints(person.project))
    if edge_first:
        edge(person, last)
    longer(person)
    person.do('bring_up_to_date', **RECORD)
    assert all(prints(person.project))
    if not edge_first:
        edge(person, last)
    person.project.rename(middle, 'Ours')
    assert issued(person, last).ok
    said = replay(person.project, person.project['Record'], run_operation)
    assert said['matches'], [(each['status'], each['why']) for each in said['steps']]


@pytest.mark.parametrize('undo', ['undo_last_step', 'remove_derivation_step'])
def test_a_step_taken_back_leaves_the_others_their_fingerprints(undo):
    person = life()
    _middle, last = margins(person)
    margin(person, last)
    longer(person)
    person.do('bring_up_to_date', **RECORD)
    person.do(undo, by='A. Person', **RECORD, **({'step': 4} if undo.startswith('rem') else {}))
    assert all(prints(person.project))


@pytest.mark.parametrize('seed', SEEDS)
def test_whatever_was_done_a_record_issued_replays_as_it_was(seed):
    walk = Walk(1000 + seed)
    person = walk.person
    for turn in range(walk.choose.randint(4, 8)):
        walk.choose.choice([walk.new, walk.new, walk.new, walk.rename, walk.again,
                            walk.undo_new, lambda turn=turn: longer(person, 70.0 + turn)])()
        walk.brought()
        walk.clear()
        assert all(prints(person.project)), walk.log
    if not walk.specified:
        return
    name = walk.choose.choice(list(walk.specified))
    walk.rename()
    name = name if name in person.project else f'Named {walk.names}'
    answer = issued(person, name)
    assert answer.ok, (walk.log, answer.said)
    project = person.project
    said = replay(project, project['Record'], run_operation)
    assert said['matches'], (walk.log, [(each['status'], each['why']) for each in said['steps']])
    record = project['Record']
    for step in record.steps:
        for entry in step['produced']:
            called = record.aliases.get(entry['name'], entry['name'])
            if called in project and content_hash(project[called]) == entry['sha256']:
                held = record.fingerprint(entry['name'], entry['sha256'])
                assert compare(held, project[called])['verdict'] in (IDENTICAL, WITHIN), walk.log


def level(project, name):
    return np.asarray(project[name].ordinate).copy()


@pytest.mark.parametrize(('work', 'rests'), [(scale, 'itself'), (edge, 'itself'),
                                             (margin, 'its input')])
def test_bringing_up_to_date_runs_a_step_once_whatever_it_is_told_it_rests_on(
        work, rests, monkeypatch):
    """The bound is its own: here every step is said to rest on something changed, for ever."""
    person = life()
    first = derive(person)
    last = work(person, first)
    before = level(person.project, last)
    runs = []
    one = redo._run_again
    monkeypatch.setattr(redo, '_run_again', lambda *given: (runs.append(given[4]), one(*given)))
    truly = redo.what_stands

    def wrongly(objects, record):
        return [[each._replace(state=SUPERSEDED, now=(each.name, each.sha256), by=0)
                 for each in rests] if k else rests
                for k, rests in enumerate(truly(objects, record))]
    monkeypatch.setattr(derivation, 'what_stands', wrongly)
    monkeypatch.setattr(redo, 'what_stands', wrongly)
    announced = person.op('bring_up_to_date', keep=False, **RECORD)
    answer = person.op('bring_up_to_date', **RECORD)
    assert answer.ok and announced.ok, answer.said
    assert len(runs) == 1 and 'Steps to run again | 1' in announced.said
    assert 'step 2' in answer.said and 'still rests on what has changed' in answer.said
    np.testing.assert_allclose(level(person.project, last), before, rtol=1e-12)


def test_every_edit_in_place_that_was_lost_is_done_again_in_order():
    person = life(25)
    limit = combine(person)
    profile = shape(person, limit)
    scale(person, profile)
    edge(person, profile)
    before = level(person.project, profile)
    shape(person, limit, 5)                    # the same profile, from fewer points
    (said,) = stale(person.project)
    assert 'without what steps 3 and 4 did to it' in said
    person.do('bring_up_to_date', **RECORD)
    assert not stale(person.project)
    np.testing.assert_allclose(level(person.project, profile), before, rtol=1e-12)


# ---- what is said of it ------------------------------------------------------------------------


def limit_again(person):
    """A limit under two profiles with a margin each, combined again over another band."""
    limit = combine(person)
    margin(person, shape(person, limit))
    margin(person, shape(person, limit, 9))
    margin(person, made(person.project, 1))
    person.project.rename(made(person.project, 0), 'Ascent Limit')
    person.do('combine_sources', source='S1', more='S2\nS3', low=30.0, high=800.0, **EVERY)


def renamed_then_longer(person):
    margins(person)
    person.project.rename(made(person.project, 0), 'Ascent')
    longer(person)


def made_under_new_names(person):
    """What the steps made was removed and their limit renamed: they are named after it anew."""
    limit = combine(person)
    profile = shape(person, limit)
    last = margin(person, profile)
    person.project.remove(profile, last)
    person.project.rename(limit, 'Ascent Limit')
    person.do('combine_sources', source='S1', more='S2\nS3', low=30.0, high=800.0, **EVERY)


@pytest.mark.parametrize('case', [limit_again, renamed_then_longer, made_under_new_names])
def test_the_answer_names_each_step_as_the_record_has_it_when_the_call_ends(case):
    person = life()
    case(person)
    answer = person.op('bring_up_to_date', **RECORD)
    assert answer.ok, answer.said
    (table,) = [each for each in answer.result['views'] if each.get('title') == 'Run again']
    steps = person.project['Record'].steps
    assert table['rows']
    for number, operation, names in table['rows']:
        step = steps[int(number) - 1]
        assert redo._op_title(step['operation']) == operation
        assert names == ', '.join(each['name'] for each in step['produced'])
