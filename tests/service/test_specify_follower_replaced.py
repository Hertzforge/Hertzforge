"""A step taken out, made again with other values, and the step after it run again in its place,
under a Check Feasibility that read what the first had made: in every kind of event the record can
be read, the check is out of date, and a person gets out by Undo or by removing a step."""

from __future__ import annotations

import pytest

from hertzforge.core.derivation import DerivationRecord, open_findings

from . import test_specify_shock_words as shocks
from . import test_specify_sine as sines
from .specify_requests import done, flat, lived, request


def of_sine():
    project = sines.service()
    done(project, 'limit_sines', source='Report', more='Model', statistic='envelope',
         derivation='Record')
    return project, ('shape_sine', 'limit', {}, {'shape': 'typed', 'segments': '10-500: 3 g'}), (
        'sweep_sine', 'source', {'rate': '8 oct/min'}, {'rate': '4 oct/min'})


def of_shock():
    project = shocks.service()
    done(project, 'limit_shocks', **shocks.GIVEN, statistic='envelope')
    alike = {'tolerance': 'MIL-STD-810H', 'dof': '1Z+'}
    return project, ('shape_shock', 'limit', alike, {**alike, 'band_high': 1000.0}), (
        'margin_shock', 'specification', {'margin_db': 3.0}, {'margin_db': 4.0})


def of_random():
    project = lived(flat(1.0), flat(2.0))
    done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
         keep=True, derivation='R')
    return project, ('shape_profile', 'limit', {'keep': True, 'max_breakpoints': 12},
                     {'keep': True, 'max_breakpoints': 12, 'high': 1000.0}), (
        'add_margin', 'specification', {'margin_db': 3.0, 'reason': 'ours'},
        {'margin_db': 4.0, 'reason': 'ours'})


KINDS = {'sine': of_sine, 'shock': of_shock, 'random': of_random}


def record_of(project):
    name, = [name for name, obj in project.items() if isinstance(obj, DerivationRecord)]
    return name


def read(project):
    """What is open, read as the stages read it."""
    held = project[record_of(project)]
    life = project[held.environment]
    for op in ('derivation_stages', 'open_findings'):
        done(project, op, derivation=record_of(project))
    return open_findings(project, held, life, life.event(held.event))


def last(project):
    held = project[record_of(project)]
    entry = held.steps[-1]['produced'][0]['name']
    return held.aliases.get(entry, entry)


@pytest.mark.parametrize('taken_out', [True, False], ids=['taken out', 'done again'])
@pytest.mark.parametrize('kind', KINDS)
def test_the_step_after_one_made_again_takes_its_own_place(kind, taken_out):
    project, (shape, of, first, other), (after, on, given, then) = KINDS[kind]()
    name = record_of(project)
    limit = last(project)
    done(project, shape, **{of: limit}, **first, derivation=name)
    done(project, after, **{on: last(project)}, **given, derivation=name)
    done(project, 'check_feasibility', specification=last(project), acceleration=5000.0,
         derivation=name)
    if taken_out:
        done(project, 'remove_derivation_step', derivation=name, step=2)
    done(project, shape, **{of: limit}, **other, derivation=name)
    made = next(each for each in reversed(project[name].steps)
                if each['operation'] == f'project.{shape}')['produced'][0]['name']
    made = project[name].aliases.get(made, made)
    said = request(project, after, **{on: made}, **then, derivation=name)
    assert said.kind == 'ok', said.said
    steps = [each['operation'].removeprefix('project.') for each in project[name].steps]
    assert steps.count(after) == 1 and steps.count(shape) == 1, steps
    open_ = read(project)
    check = steps.index('check_feasibility')
    # what it read was made again, by one name or, where the name says the margin, by another
    assert any(each.severity == 'blocks' and check in each.steps for each in open_), [
        each.finding for each in open_]
    # both ways out: the check removed, and the last step taken back
    done(project, 'remove_derivation_step', derivation=name, step=check + 1)
    assert not any(each.kind == 'step_stale' for each in read(project))
    for _ in range(3):
        done(project, 'undo_last_step', derivation=name)
        read(project)
