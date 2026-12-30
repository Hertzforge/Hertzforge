"""Events of different level in one reference: what the project recommends is said as its reading, no
way of combining them is chosen for anyone, and what the sum costs is printed on the sheet."""

from __future__ import annotations

from pathlib import Path

import pytest

from hertzforge.core import reference_matrix as rm
from hertzforge.report import derivation as told
from hertzforge.service import ops_specify_mimo as mimo
from hertzforge.service.protocol import ProtocolError

from .test_environment_ops import run
from .test_specify_mimo import (  # noqa: F401
    ANNEX,
    FIT,
    LEVELS,
    SAME,
    TABLE,
    alike,
    issued_sheet,
    last,
    louder,
    made_by,
    project,
    table,
)

GUIDE = ' '.join((Path(__file__).parents[2] / 'docs/specify.md').read_text(
    encoding='utf-8').split())
BOTH = {op.id: op for op in mimo.OPERATIONS if op.id in (ANNEX, TABLE)}


def given_for(op, project, table):  # noqa: F811
    """A project with a second event, 6 dB over the first, and a request of `op` for the two."""
    p, source = (table, 'Table') if op == TABLE else (project, 'Run 1')
    louder(p, source)
    given = {**(FIT if op == TABLE else {**SAME, 'source': source}), 'exponent': 7.5,
             'service_seconds': 600.0, 'test_seconds': 600.0, 'more': 'Louder'}
    return p, source, {**given, 'states': '6dof'} if op == TABLE else given


@pytest.mark.parametrize('text', [BOTH[ANNEX].summary, BOTH[TABLE].summary, GUIDE],
                         ids=['reference_matrix', 'table', 'guide'])
def test_the_reading_is_said_as_a_reading(text):
    assert rm.COMBINE_READING in text
    for words in ('in turn', 'change its reference during the run', 'for the program to settle',
                  'damage-weighted sum', 'excess stated', 'axis by axis is not',
                  'reading of simulated results', 'not a tested procedure'):
        assert words in rm.COMBINE_READING, words


@pytest.mark.parametrize('op', [ANNEX, TABLE])
def test_no_way_of_combining_is_chosen_for_anyone(op, project, table):  # noqa: F811
    (param,) = [each for each in BOTH[op].params if each.name == 'combine_by']
    assert param.default == '' and param.options[0].value == '' and param.required_when
    p, _source, given = given_for(op, project, table)
    with pytest.raises(ProtocolError, match='Cruise and Climb') as refusal:
        made_by(p, op, **given)
    assert refusal.value.detail['param'] == 'combine_by' and 'in turn' in str(refusal.value)
    for by in ('annex', 'damage_weighted'):
        made_by(p, op, **given, combine_by=by)
        assert last(p)['params']['combine_by'] == by
        assert last(p)['chosen']['combine_by']['by'] == 'person'


def test_records_of_one_event_are_averaged_and_the_step_says_nobody_chose(project):  # noqa: F811
    made_by(project, ANNEX, **SAME, source='Run 1', more='Run 2')
    assert last(project)['params']['combine_by'] == 'annex'
    assert last(project)['chosen']['combine_by']['by'] == 'default'


def test_nothing_is_suggested_in_place_of_what_is_missing(project):  # noqa: F811
    said = mimo.suggest_combination(project, {'source': 'Run 1', 'derivation': 'Record'})
    assert said['value'] == '' and said['suggested'] is None


@pytest.mark.parametrize('op', [ANNEX, TABLE])
def test_the_excess_of_the_sum_is_on_the_step_the_sheet_and_the_report(op, project, table):  # noqa: F811
    p, _source, given = given_for(op, project, table)
    added, views = made_by(p, op, **given, combine_by='damage_weighted')
    held = next(each['sum_excess'] for each in last(p)['quality'] if 'sum_excess' in each)
    # half the time each, 6 dB apart: 2.21 dB over the average, which is 1.24 dB under
    assert held['over_the_band_db'] == pytest.approx(0.97, abs=0.01)
    assert held['words'].startswith(
        f'{held["over_the_band_db"]:.2f} dB over the level that does the events\' damage at ')
    assert 'a difference in level at the controls and not the excess in stress' in held['words']
    assert held['words'] in str(views)
    if op == ANNEX:
        assert issued_sheet(p, added)['Excess of the sum'] == held['words']
        text = str(told.derivation_blocks({name: p[name] for name in p}))
        assert f'the damage-weighted sum stands {held["words"]}' in text


@pytest.mark.parametrize('after', ['levels', 'margin', 'both'])
def test_the_excess_stays_with_the_matrix_through_the_steps_after_the_sum(after, project):  # noqa: F811
    p, _source, given = given_for(ANNEX, project, None)
    made, _views = made_by(p, ANNEX, **given, combine_by='damage_weighted')
    words = next(each['sum_excess'] for each in last(p)['quality'] if 'sum_excess' in each)['words']
    if after != 'levels':
        before = set(p)
        run(p, 'project.add_margin', derivation='Record', specification=made, margin_db=2.0,
            reason='Ours')
        made, = set(p) - before
    if after != 'margin':
        made, _views = made_by(p, LEVELS, source=made, cross='constant', coherence=0.5,
                               phase_deg=0.0)
    assert 'sum_excess' not in str(last(p)['quality'])
    assert issued_sheet(p, made)['Excess of the sum'] == words
    text = str(told.derivation_blocks({name: p[name] for name in p}))
    assert f'the damage-weighted sum stands {words}' in text


@pytest.mark.parametrize('hold', [3.0, 1.5])
def test_a_sum_a_hold_held_is_said_as_it_is_delivered(hold, project):  # noqa: F811
    p, _source, given = given_for(ANNEX, project, None)
    _made, views = made_by(p, ANNEX, **{**given, 'margin_db': 6.0}, combine_by='damage_weighted', hold_db=hold)
    held = next(each['sum_excess'] for each in last(p)['quality'] if 'sum_excess' in each)
    assert held['held_by_cap'] and held['margin_asked_db'] == 6.0
    # what is delivered over the level that does the damage, less the whole margin asked for: the
    # part a hold took is not given back as an excess
    assert held['over_the_band_db'] == pytest.approx(held['with_the_margin_db'] - 6.0, abs=2e-3)
    assert held['over_the_band_db'] < 0.0 and ' dB under the level' in held['words']
    assert (f'after the hold at {hold:g} dB above the highest measured level and less the 6 dB margin '
            'asked for') in held['words']
    assert held['words'] in str(views)


def test_a_sum_not_held_delivers_the_whole_margin(project):  # noqa: F811
    p, _source, given = given_for(ANNEX, project, None)
    made_by(p, ANNEX, **{**given, 'margin_db': 6.0}, combine_by='damage_weighted')
    held = next(each['sum_excess'] for each in last(p)['quality'] if 'sum_excess' in each)
    assert not held['held_by_cap'] and held['over_the_band_db'] == pytest.approx(0.97, abs=0.01)
    assert ' cap' not in held['words'] and 'hold' not in held['words']


def test_an_average_and_one_event_state_no_excess(project):  # noqa: F811
    p, _source, given = given_for(ANNEX, project, None)
    made_by(p, ANNEX, **given, combine_by='annex')
    assert 'sum_excess' not in str(last(p)['quality'])
    run(p, 'project.start_derivation', event='Cruise', name='One')
    run(p, ANNEX, derivation='One', **SAME, source='Run 1', more='Run 2',
        combine_by='damage_weighted')
    assert 'sum_excess' not in str(p['One'].steps[-1]['quality'])
