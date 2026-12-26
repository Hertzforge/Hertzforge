"""What Screen and the stages say of a record: a gap filled, the actions a person has, the record
the next form opens with, and nothing of a kind of event the record is not of."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import screen_record as kept
from hertzforge.report.derivation import _read_by
from hertzforge.service import acting
from hertzforge.service.ops_specify_screen import actions_open

from .test_environment_ops import run, stage_rows
from .test_specify_screen import (
    REDUCE,
    SCREEN,
    act,
    flawed,
    history,
    life,
    noise,
    pulses,
)

NAME = 'Flight Screened'
STAGES = 'project.derivation_stages'


def opened_with(p, agent=None):
    """The sources each operation's form opens with."""
    (table,) = [view for view in run(p, STAGES, agent, derivation='Record')
                if view.get('title') == 'Sources each operation opens with']
    return dict(table['rows'])


def test_a_gap_filled_is_said_as_filled_and_not_as_changed():
    x = noise(1, 40)
    x[0, 1000:1004] = x[0, 9000:9004] = np.nan
    p = life({'Flight': history(x)})
    run(p, SCREEN, derivation='Record')
    views = str(act(p, 'missing', 'interpolate'))
    assert '8 missing samples filled' in views and 'changed, by 0' not in views
    assert 'by 0 at most' not in p['Record'].steps[-1]['note']


def test_a_count_of_samples_is_whole_with_its_thousands_apart():
    x = noise(1, 100)
    x[0, 20000:30010] = np.nan
    p = life({'Flight': history(x)})
    run(p, SCREEN, derivation='Record')
    (table,) = [view for view in run(p, 'project.screen_findings', data=NAME)
                if view.get('title') == f'Found in {NAME}']
    (row,) = [row for row in table['rows'] if row[1] == 'Missing values']
    assert row[3].startswith('10,010') and '1.001e' not in str(table)


def test_a_spike_repaired_says_how_much_it_changed():
    p = life({'Flight': flawed()})
    run(p, SCREEN, derivation='Record')
    assert 'at most' in str(act(p, 'spike', 'interpolate'))


def test_reduce_opens_with_the_screened_record_once_there_is_one():
    p = life({'Flight': flawed(), 'Flight 2': history(noise(3, 40, 5))})
    assert opened_with(p)[REDUCE].split('\n') == ['Flight', 'Flight 2']
    run(p, SCREEN, source='Flight', derivation='Record')
    assert sorted(opened_with(p)[REDUCE].split('\n')) == ['Flight 2', NAME]
    # and Screen Data with what was recorded: its screened copy has been screened
    assert opened_with(p)[SCREEN].split('\n') == ['Flight', 'Flight 2']


def test_reduce_says_how_many_findings_are_not_settled_and_which():
    p = life({'Flight': flawed()})
    run(p, SCREEN, derivation='Record')
    waiting = [str(number) for number, *_ in kept.waiting(kept.screen_of(p[NAME]))]
    said = str(run(p, REDUCE, source=NAME, derivation='Record'))
    assert f'{len(waiting)} finding{"s" * (len(waiting) != 1)} not settled: number' in said
    assert ', '.join(waiting) in said


@pytest.mark.parametrize('agent', [None, 'helper'])
def test_leave_is_an_agents_action_and_a_person_accepts_by_name(agent):
    p = life({'Flight': flawed()})
    run(p, SCREEN, agent, derivation='Record')
    for _name, _number, actions in acting.running_as(
            agent, actions_open, p, p['Record']).values():
        assert ('Leave' in actions.split(', ')) == (agent is not None)
        assert 'Leave Out Record' in actions
    for _number, _finding, said in kept.waiting(kept.screen_of(p[NAME])):
        assert 'eave the record out' in said


@pytest.mark.parametrize('kind', ['random', 'shock'])
def test_only_a_shock_has_a_highest_frequency_of_a_shock(kind):
    p = life({'Flight': flawed() if kind == 'random' else pulses()}, kind)
    run(p, SCREEN, derivation='Record')
    rows = stage_rows(p, derivation='Record')[3]
    shown = [row for row in rows if 'of a shock' in row['Parameter']]
    assert bool(shown) == (kind == 'shock')


@pytest.mark.parametrize('highest, said', [(0.0, False), (2000.0, True)])
def test_a_report_names_a_shocks_frequency_only_where_one_was_given(highest, said):
    read = _read_by({'params': {'lowest_hz': 5.0, 'highest_hz': highest}})
    assert ('highest_hz' in read) == said and read['lowest_hz'] == 5.0
