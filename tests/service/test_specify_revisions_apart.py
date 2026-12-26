"""The next revision of an issued specification: every step reads what the step before it has just
made, and each revision is an object of its own."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.derivation import ends_of_chain
from hertzforge.project import _ISSUED_KINDS

from .specify_requests import done, flat, lived, made
from .test_specify_issue_form import accepted, begun
from .test_specify_mission import RULE

#: the last steps of a derivation, each written into the object it reads or made beside it
TAILS = {
    'a time': [('set_test_duration', {'test_duration': 600.0})],
    'two times': [('set_test_duration', {'test_duration': 600.0}),
                  ('set_test_duration', {'test_duration': 900.0})],
    'a level, then a time': [('scale_specification', {'decibels': 2.0}),
                             ('set_test_duration', {'test_duration': 600.0})],
    'a time, then a level': [('set_test_duration', {'test_duration': 600.0}),
                             ('scale_specification', {'decibels': 2.0})],
    'a time, then a margin': [('set_test_duration', {'test_duration': 600.0}),
                              ('add_margin', {'margin_db': 2.0, 'reason': 'more'}),
                              ('set_test_duration', {'test_duration': 900.0})],
    'a tolerance, then a time': [('set_tolerance', {'alarm_db': 2.0, 'abort_db': 4.0}),
                                 ('set_test_duration', {'test_duration': 600.0})],
    'a shorter test': [('set_test_duration', {'test_duration': 600.0}),
                       ('compress_test', {**RULE, 'test_duration': 300.0, 'keep': True})],
}


def derived(level, tail=()):
    """A derivation of two spectra, the second at `level`, taken to a margin and these steps."""
    project = lived(flat(1.0), flat(level))
    done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
         keep=True, derivation='R')
    done(project, 'shape_profile', max_breakpoints=12, limit=made(project), keep=True,
         derivation='R')
    done(project, 'add_margin', specification=made(project), margin_db=3.0, reason='ours',
         derivation='R')
    for op, given in tail:
        named = 'source' if op == 'compress_test' else 'specification'
        done(project, op, **{named: made(project)}, **given, derivation='R')
    return project


def end(project, derivation='R'):
    ends = ends_of_chain(project, project[derivation], _ISSUED_KINDS)
    assert len(ends) == 1, [each.name for each in ends]
    return ends[0].name


def issue(project, derivation='R', **given):
    accepted(project, derivation)
    done(project, 'issue_derivation', derivation=derivation, by='A. Person', with_open=True,
         **given)


@pytest.mark.parametrize('issued', [False, True], ids=['open', 'the next revision'])
@pytest.mark.parametrize('tail', TAILS)
def test_brought_up_to_date_it_ends_as_a_fresh_derivation_does(tail, issued):
    project, record = derived(2.0, TAILS[tail]), 'R'
    if issued:
        issue(project, name='Truck')
        record = begun(project)
    old = project[end(project, record)].ordinate.copy()
    project['S2'] = flat(8.0)
    done(project, 'bring_up_to_date', derivation=record)
    now, fresh = project[end(project, record)], derived(8.0, TAILS[tail])
    np.testing.assert_allclose(now.ordinate, fresh[end(fresh)].ordinate)
    assert not np.allclose(now.ordinate, old)
    assert [step['operation'] for step in project[record].steps] == [
        step['operation'] for step in fresh['R'].steps]


@pytest.mark.parametrize('tail', TAILS)
def test_bringing_up_to_date_undone_leaves_nothing_over(tail):
    project = derived(2.0, TAILS[tail])
    issue(project, name='Truck')
    record = begun(project)
    before = set(project)
    project['S2'] = flat(8.0)
    done(project, 'bring_up_to_date', derivation=record)
    assert set(project) > before, 'what was issued is kept, so each step makes another'
    done(project, 'undo_last_step', derivation=record)
    assert set(project) == before


def test_the_plot_says_which_limits_nobody_chose():
    project = derived(2.0)
    views = done(project, 'plot', data=end(project)).views
    names = [each['name'] for each in views[0]['series']]
    assert names[1:] == [f'{band}, {side}, usual ±{db} dB, which nobody chose'
                         for band, db in (('Alarm', 3), ('Abort', 6)) for side in ('lower', 'upper')]
    issue(project)
    issued = next(iter(project['Life'].issues()))['object']
    again = done(project, 'plot', data=issued).views[0]['series']
    assert [each['name'] for each in again[1:]] == names[1:]
    chosen = derived(2.0, TAILS['a tolerance, then a time'])
    drawn = done(chosen, 'plot', data=end(chosen)).views[0]['series']
    assert not any('nobody' in each['name'] for each in drawn)
