"""What a derivation's record does at its edges: replays of renamed sources and of readings, and
the work its findings take as sources are added."""

from __future__ import annotations

import threading

import pytest

from hertzforge.core import derivation
from hertzforge.core.data import Psd
from hertzforge.core.derivation import replay
from hertzforge.service import ops_environment as env

from .specify_states import RECORD, ask, done, flat, life_of, request, state

NOT_SO = 'It does not give what was recorded'


@pytest.mark.parametrize('which', ['random', 'reference', 'shock', 'tones'])
def test_a_renamed_source_replays_as_recorded(which):
    project, _names = state(which)
    source = next(iter(project['Record'].inputs()))
    project.rename(source, 'Again')
    said = replay(project, project['Record'])
    assert said['matches'], [each['why'] for each in said['steps']]
    assert NOT_SO not in ask(project, 'replay_derivation', **RECORD).said


@pytest.mark.parametrize('kept', [True, False])
def test_a_result_that_differs_is_still_told_beside_a_renamed_source(kept):
    """Compared with the object the step made, and, once that is gone, with the record."""
    project, names = state('random')
    project.rename('Flight 1', 'Again')
    step = project['Record']._steps[0]
    step['params']['statistic'] = 'P99/90'
    if not kept:
        project.remove(names['spec'])
        project.remove(names['limit'])
    said = replay(project, project['Record'])
    assert not said['matches'] and said['steps'][0]['status'] == derivation.DIFFERS
    assert any('data/ordinate' in each for each in said['steps'][0]['produced'][0]['where'])


@pytest.mark.parametrize('kept', [True, False])
def test_a_comment_that_says_another_count_is_not_a_rename(kept):
    project, names = state('random')
    project.rename('Flight 1', 'Again')
    run = env.run_operation

    def fewer(scratch, op_id, params):
        views = run(scratch, op_id, params)
        for obj in scratch.values():
            if isinstance(obj, Psd):
                obj.comment = [each.replace('6 records', '5 records') for each in obj.comment]
        return views

    if not kept:
        project.remove(names['spec'])
        project.remove(names['limit'])
    said = replay(project, project['Record'], fewer)
    assert said['steps'][0]['status'] == derivation.DIFFERS and not said['matches']


def test_a_derivation_of_a_reading_alone_replays():
    project, params = request('life_damage')
    done(project, 'life_damage', **params)
    assert not project['Record'].steps[-1]['produced']
    said = ask(project, 'replay_derivation', **RECORD).said
    assert NOT_SO not in said and 'none of them made an object to compare' in said
    # and one whose source changed since does not
    project['Cruise PSD'].ordinate[:] *= 2.0
    assert not replay(project, project['Record'])['matches']


def test_a_record_with_no_step_or_one_written_down_by_hand_is_not_said_to_replay():
    project = life_of(flat(1.0))
    assert not replay(project, project['Record'])['matches']
    done(project, 'add_derivation_step', stage='shape', operation='Looked at', reads='S1',
         **RECORD)
    assert not replay(project, project['Record'])['matches']


def _work(monkeypatch, count: int) -> tuple[int, int]:
    """(entries copied, comparisons of a name) while the findings of a derivation of `count`
    sources are listed."""
    project = life_of(*[flat(1.0, 1.0 + k / 9.0) for k in range(4)])
    more = [f'More {k}' for k in range(count - 4)]
    life = project['Life']
    for name in more:
        project.add(name, flat(1.5))
        life.add_source('E', name, project[name], 'field')
    done(project, 'combine_sources', source='S1', statistic='envelope', keep=True,
         more='\n'.join(['S2', 'S3', 'S4', *more]), **RECORD)
    record, copied, made_by = project['Record'], [], []
    whole, asked = derivation.copy.deepcopy, derivation._made_by

    def entries(held):
        return sum(map(entries, held.values() if isinstance(held, dict) else held)) + 1 \
            if isinstance(held, (dict, list)) else 1

    # `copy.deepcopy` is the whole process's: a thread another test left running is not counted
    here = threading.get_ident()
    with monkeypatch.context() as patch:
        patch.setattr(derivation.copy, 'deepcopy', lambda held, *a: (
            threading.get_ident() == here and copied.append(entries(held))) or whole(held, *a))
        patch.setattr(derivation, '_made_by', lambda *a: made_by.append(1) or asked(*a))
        derivation.open_findings(project, record, life, life.event('E'))
    return sum(copied), len(made_by)


def test_the_findings_of_many_sources_grow_with_them(monkeypatch):
    """Twice the sources is twice the work, and not four times."""
    works = [_work(monkeypatch, count) for count in (50, 100, 200)]
    for less, more in ((works[0], works[1]), (works[1], works[2])):
        assert all(two < 2.5 * one + 1 for one, two in zip(less, more, strict=True)), works


def test_a_whole_number_past_any_float_is_refused_in_words():
    project, params = request('add_environment_event')
    said = ask(project, 'add_environment_event', **{**params, 'duration_s': 10 ** 400})
    assert said.kind == 'refused' and 'too large' in said.said
