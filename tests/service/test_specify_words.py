"""What the service tells an agent or a person of a derivation: what waits, what clears it, what to
do about a refusal, and nothing that is not so."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.service.ops_specify_issue import list_findings
from hertzforge.service.ops_specify_mimo import suggest_controls
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.specify_status import status

from . import test_specify_mimo as mimo
from . import test_specify_random as rnd
from . import test_specify_screen as scr
from . import test_specify_shock as shock
from .test_environment_ops import OPS


def test_an_agent_is_offered_the_next_stages_suggestions_as_a_person_is():
    offered = {}
    for who in ('person', 'agent'):
        p = rnd.project.__wrapped__()
        given = {'source': 'Flight 1', 'more': 'Flight 2', 'keep': True, 'derivation': 'Record'}
        if who == 'agent':
            rnd.run(p, 'project.combine_sources', 'Helper', **given)
        else:
            rnd.run(p, 'project.combine_sources', **given)
        said = status(p, 'Record')
        offered[who] = {each['param'] for each in said['suggestions']
                        if each['stage'] == 'shape'}
    assert 'max_breakpoints' in offered['person'] and offered['agent'] == offered['person']


def test_what_an_agent_chose_of_the_event_and_its_sources_is_listed_to_approve():
    p = rnd.project.__wrapped__()
    life = p[p['Record'].environment]
    rnd.run(p, 'project.edit_environment_event', 'Helper', environment=p['Record'].environment,
             event=p['Record'].event, duration_s=77.0)
    held = [each for each in status(p, 'Record', suggestions=False)['to_approve']
            if each['step'] is None]
    assert {'step': None, 'of': p['Record'].event, 'param': 'duration_s', 'value': 77.0,
            'agent': 'Helper'} in held
    assert len(held) == len(life.unapproved(p['Record'].event))


def test_nothing_is_said_ready_to_issue_before_a_specification_is_made():
    p = rnd.project.__wrapped__()
    assert 'no step has made anything' in status(p, 'Record', suggestions=False)['can_be_issued']
    rnd.run(p, 'project.combine_sources', source='Flight 1', more='Flight 2', keep=True,
            derivation='Record')
    assert status(p, 'Record', suggestions=False)['can_be_issued'] != \
        'Nothing found stands in the way'
    life = p[p['Record'].environment]
    record = p['Record']
    for finding in status(p, 'Record', suggestions=False)['findings']:
        rnd.run(p, 'project.accept_derivation_finding', derivation='Record',
                finding=finding['finding'], by='A. Person', text='Looked at')
    assert 'no step has made a specification' in status(
        p, 'Record', suggestions=False)['can_be_issued']
    (row,) = [each for each in life.plan(p) if each['event'] == record.event]
    assert row['needs'] == 'go on in Record: no step has made a specification yet'


def test_a_shock_channel_left_out_is_cleared_where_an_operation_leaves_it_out():
    p = shock.service()
    held = np.array(p['Drop A'].ordinate)
    shock.clip(held)
    p['Drop A'].ordinate = held
    given = {'source': 'Drop A', 'more': 'Drop B', 'per_octave': '12', 'low': 25.0, 'high': 2000.0,
             'derivation': 'Record'}
    shock.run(p, 'screen_shocks', **given)
    rows = list_findings(p, {'derivation': 'Record'})[1]['rows']
    clears = [row[4] for row in rows if '(Drop A event 1, 1Z+)' in row[2]]
    assert clears and clears[0].startswith(
        'Type "Drop A event 1, 1Z+" under "Leave out" in Shock Limit')
    # and what it says to type is taken
    shock.run(p, 'limit_shocks', **given, statistic='envelope',
              reject='Drop A event 1, 1Z+')


def test_a_screens_findings_say_what_each_would_do():
    p = scr.screened.__wrapped__(scr.project.__wrapped__())
    rows = list_findings(p, {'derivation': 'Record'})[1]['rows']
    spikes = [row for row in rows if row[2].startswith(('Spikes', 'High kurtosis'))]
    assert spikes and all(row[3] for row in spikes)


def test_weights_that_leave_too_few_records_say_what_to_type():
    p = rnd.project.__wrapped__()
    given = {'source': 'Flight 1', 'more': 'Flight 2', 'derivation': 'Record'}
    with pytest.raises(ProtocolError) as refusal:
        rnd.run(p, 'project.combine_sources', **given, records='1', more_records='1',
                weights='Flight 1: 1; Flight 2: 5')
    said = str(refusal.value)
    assert 'Flight 1 1, Flight 2 5' in said and 'count as 1.38' in said
    for way in ('Weight per source', 'Std. dev. stated', 'take the limit'):
        assert way in said
    assert '`' not in said and 'sigma_db' not in said, 'a field is called by its label'
    # each way it names is taken
    for way in ({'weights': 'Flight 1: 1; Flight 2: 1'},
                {'weights': 'Flight 1: 1; Flight 2: 5', 'sigma_db': 3.0},
                {'weights': 'Flight 1: 1; Flight 2: 5', 'statistic': 'mean_db'}):
        rnd.run(p, 'project.combine_sources', **given, records='1', more_records='1', **way)


def test_a_choice_of_nothing_says_there_is_nothing():
    op = OPS['project.shape_profile']
    with pytest.raises(ProtocolError, match=r'not one of the choices: the project has nothing it takes \(psd\)\. It is not one limit'):
        op.resolve({'limit': 'Limit'}, objects={})
    with pytest.raises(ProtocolError, match='name the screened record first'):
        from hertzforge.service.ops_specify_screen import high_pass_corner
        high_pass_corner(scr.Project(), {})


def test_too_few_control_points_name_the_param_that_asks_for_more():
    field = mimo.field.__wrapped__(mimo.bar.__wrapped__())
    few = suggest_controls(field, {**mimo.MAPPED, 'count': 1})['reason']
    assert 'not told apart' in few and 'ask for more under "Points for Suggest to choose"' in few
    assert '`count`' not in suggest_controls(field, {**mimo.MAPPED, 'count': 12})['reason']
