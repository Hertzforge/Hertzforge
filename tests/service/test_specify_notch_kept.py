"""A notch or a limit a person set is a person's to loosen, whatever operation would do it: an
agent's edit, margin or fit over a tailored specification is refused as its tailoring is."""

from __future__ import annotations

import json

import numpy as np
import pytest

from hertzforge.core.environment import content_hash
from hertzforge.service.protocol import ProtocolError

from .test_specify_agents import ask
from .test_specify_tailor import WATCHED, agreed, cache, issued, tailored  # noqa: F401 (fixture)

AT = 300.0
FLAT = '20, 0.02\n1900, 0.02'


@pytest.fixture
def notched():
    """(project, derivation, specification): one a person notched about 20.7 dB at 300 Hz."""
    project = agreed(issued())
    (name, made, _), _ = tailored(project, limits=f'{WATCHED}: 0.05')
    return project, name, made


def level(project, name, at=AT):
    from hertzforge.core.compliance import record_at

    return float(np.real(record_at(project[name], 0, np.array([at]))[0]))


#: each way to raise a level a person lowered: the operation, and what it is sent beside the
#: specification
RAISING = {
    'project.edit_specification': {'breakpoints': FLAT},
    'project.set_breakpoint': {'row': 3, 'column': '101Z+', 'value': '0.02'},
    'project.remove_breakpoint': {'frequency': 225.0},
    'project.scale_specification': {'decibels': 3.0},
    'project.add_margin': {'margin_db': 3.0, 'reason': 'As agreed'},
    'project.damage_test_margin': {'preset': 'free', 'decibels': 3.0, 'keep': True},
    'project.workmanship_floor': {'floor': 'free', 'levels': '20: 0.04; 1900: 0.04',
                                  'unit': 'g2', 'reason': 'As agreed'},
    'project.compress_test': {'test_duration': 60.0, 'exponent': 8.0, 'q': 10.0,
                              'convention': 'rms_exponent', 'basis': 'As agreed',
                              'allowed_db': 20.0, 'steady_gaussian': True, 'keep': True},
}


def given(op, name, made):
    key = 'source' if op in ('project.damage_test_margin', 'project.compress_test') \
        else 'specification'
    return {key: made, 'derivation': name, **RAISING[op]}


@pytest.mark.parametrize('op', RAISING)
def test_an_agent_raises_no_level_a_person_notched(notched, op):
    project, name, made = notched
    before = {each: content_hash(obj) for each, obj in project.items()}
    with pytest.raises(ProtocolError, match='for a person to loosen.*Tell the person: ') as no:
        ask(project, 'Helper', op, **given(op, name, made))
    assert no.value.reason == 'person_only'
    assert {each: content_hash(obj) for each, obj in project.items()} == before
    # a person may, and the record says that a person did
    steps = len(project[name].steps)
    ask(project, None, op, **given(op, name, made))
    (step,) = project[name].steps[steps:]
    assert 'recorded_by' not in step
    assert {who['by'] for who in step['chosen'].values()} <= {'person', 'default'}


def test_an_agent_may_lower_or_change_what_no_notch_is_about(notched):
    project, name, made = notched
    then = level(project, made)
    ask(project, 'Helper', 'project.set_breakpoint', specification=made, derivation=name, row=3,
        column='101Z+', value='0.0001')
    assert level(project, made) < then
    # raised away from the notch, where the gauge stays under its limit
    ask(project, 'Helper', 'project.set_breakpoint', specification=made, derivation=name, row=6,
        column='101Z+', value='0.02')
    assert level(project, made, 1900.0) == pytest.approx(0.02 * 9.80665 ** 2, rel=1e-3)
    assert project[name].steps[-1]['recorded_by'] == {'by': 'agent', 'name': 'Helper'}


def test_a_level_raised_away_from_the_notch_keeps_the_persons_limit(notched):
    """Not a line the person lowered, but the gauge they limited would be over all the same."""
    project, name, made = notched
    with pytest.raises(ProtocolError, match=f'a person set the limit 0.05 at {WATCHED}') as no:
        ask(project, 'Helper', 'project.set_breakpoint', specification=made, derivation=name, row=1,
            column='101Z+', value='4')
    assert no.value.reason == 'person_only'


def test_a_notch_is_not_undone_in_two_steps(notched):
    """The second works on what the agent itself made, which no notching did."""
    project, name, made = notched
    ask(project, 'Helper', 'project.set_tolerance', specification=made, derivation=name,
        alarm_db=2.0, abort_db=4.0)
    with pytest.raises(ProtocolError, match='for a person to loosen'):
        ask(project, 'Helper', 'project.scale_specification', specification=made,
            derivation=name, decibels=6.0)


def test_a_step_recorded_by_hand_undoes_no_notch(notched):
    """An operation no stage offers is run for one: with its channel under another name the
    specification would no longer be held to the notch."""
    project, name, made = notched
    then = content_hash(project[made])
    with pytest.raises(ProtocolError, match='for a person to loosen'):
        ask(project, 'Helper', 'project.add_derivation_step', derivation=name, stage='shape',
            operation='project.rename_dof', run=True,
            params=json.dumps({'source': made, 'old': '101Z+', 'new': '901Z+'}))
    assert content_hash(project[made]) == then


def test_with_what_a_person_notched_gone_an_agent_does_not_notch_it_again(notched):
    """How deep theirs was cannot be read any more, so nothing says that this is as deep."""
    project, _name, made = notched
    del project[made]
    with pytest.raises(ProtocolError, match='for a person to loosen') as no:
        tailored(project, 'Helper', policy='Policy', limits=f'{WATCHED}: 0.05')
    assert no.value.reason == 'person_only'
