"""A notch or a limit a person set is a person's to loosen, whatever operation would do it: an
agent's edit, margin or fit over a tailored specification is refused as its tailoring is."""

from __future__ import annotations

import json

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge.core.compliance import record_at
from hertzforge.core.derivation import open_findings
from hertzforge.core.environment import content_hash
from hertzforge.service.protocol import ProtocolError

from .specify_clients import Client
from .test_specify_agents import ask, failed, judged
from .test_specify_tailor import WATCHED, agreed, cache, derived, issued, tailored  # noqa: F401 (fixture)

AT = 300.0
FLAT = '20, 0.02\n1900, 0.02'


@pytest.fixture
def notched():
    """(project, derivation, specification): one a person notched about 20.7 dB at 300 Hz."""
    project = agreed(issued())
    (name, made, _), _ = tailored(project, limits=f'{WATCHED}: 0.05')
    return project, name, made


def level(project, name, at=AT):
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


IN_PLACE = ['project.edit_specification', 'project.set_breakpoint', 'project.remove_breakpoint',
            'project.scale_specification']


@pytest.mark.parametrize('op', IN_PLACE)
def test_a_preview_refuses_what_the_run_would(notched, op):
    project, name, made = notched
    before = content_hash(project[made]), len(project[name].steps)
    said = [Client(project, 'Helper').op(op.removeprefix('project.'), preview=preview, **given(op, name, made))
            for preview in (True, False)]
    assert [each.ok for each in said] == [False, False]
    assert {each.error['reason'] for each in said} == {'person_only'}
    assert said[0].error['message'] == said[1].error['message']
    assert Client(project).op(op.removeprefix('project.'), preview=True, **given(op, name, made)).ok
    assert (content_hash(project[made]), len(project[name].steps)) == before


@pytest.fixture
def lowered():
    """(project, derivation, specification): levels a person lowered by 6 dB, with no notch."""
    project, name, made = derived(), 'Record', 'Spec'
    accept_no_check(project)
    scaled(project, None, name, made, -6.0)
    return project, name, made


def raised(project, name):
    return [each for step in project[name].steps for entry in step.get('quality', ())
            for each in entry.get('findings', ()) if each['kind'] == 'agent_raised']


def scaled(project, agent, name, made, decibels):
    """Every breakpoint typed again, as a hand edit does, this many dB up."""
    spec = project[made]
    levels = np.real(record_at(spec, 0, spec.abscissa)) * 10 ** (decibels / 10) / 9.80665 ** 2
    text = '\n'.join(f'{f:.12g}, {level:.12g}'
                     for f, level in zip(spec.abscissa, levels, strict=True))
    given = {'derivation': name} if name else {}
    ask(project, agent, 'project.edit_specification', specification=made, breakpoints=text, **given)


def test_levels_a_person_lowered_and_an_agent_raised_are_a_finding(lowered):
    project, name, made = lowered
    theirs = len(project[name].steps)
    scaled(project, 'Helper', name, made, -1.0)
    assert not raised(project, name)
    scaled(project, 'Helper', name, made, 4.0)
    (found,) = raised(project, name)
    assert found['measured'] == pytest.approx(4.0, abs=0.01) and found['person_only']
    assert f'step {theirs}, ' in found['effect'] and '"Helper"' in found['effect']
    # no agent accepts it, and nothing is ready while it is open
    waiting = [each for each in open_findings(project, project[name])
               if 'raised by an agent' in each.finding]
    assert waiting and waiting[0].severity == 'blocks'
    given = {'derivation': name, 'finding': waiting[0].finding, 'text': 'Looked at', 'by': 'A. Person'}
    with pytest.raises(ProtocolError) as no:
        ask(project, 'Helper', 'project.accept_derivation_finding', **given)
    assert no.value.reason == 'person_only'
    said = judged('specify.ready_to_issue', project, derivation=name)
    assert 'nothing_blocks' in failed(said) and 'raised by an agent' in json.dumps(said)
    ask(project, None, 'project.accept_derivation_finding', **given)
    assert not [each for each in open_findings(project, project[name])
                if 'raised by an agent' in each.finding and each.severity == 'blocks']


def test_a_persons_own_change_of_mind_is_no_finding(lowered):
    project, name, made = lowered
    scaled(project, None, name, made, 6.0)
    scaled(project, 'Helper', name, made, 2.0)
    assert not raised(project, name)


def test_an_edit_outside_the_derivation_is_a_persons_lowering_too(lowered):
    project, name, made = lowered
    scaled(project, None, name, made, 6.0)
    scaled(project, None, None, made, -3.0)
    scaled(project, 'Helper', name, made, 1.0)
    assert len(raised(project, name)) == 1
