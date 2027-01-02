"""What an agent may do in the Specify workspace, walked route by route: which operations it
reaches, that nothing a person decides is reached by another way, and that what it chooses is
recorded as its own."""

from __future__ import annotations

import asyncio
import copy
import json
import re
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge.client import ServiceError
from hertzforge.core.data import Psd, TimeHistory
from hertzforge.core.derivation import open_findings
from hertzforge.core.environment import content_hash
from hertzforge.core.specify_findings import KINDS, SpecifyFinding
from hertzforge.project import Project
from hertzforge.service import agent_levels, projects
from hertzforge.service import ops_environment as env
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

from . import test_specify_mimo as mimo
from . import test_specify_random as rnd
from . import test_specify_screen as scr
from . import test_specify_shock as shock
from . import test_specify_sine as sine
from .test_agent_seat import (  # noqa: F401 (fixtures)
    Held,
    _client,
    _open,
    certificates,
    data_root,
    go,
    seat,
)
from .test_agent_seat import pytestmark as needs_openssl
from .test_agent_seat import setting as seat_file

OPS = {op.id: op for op in OPERATIONS}
SPECIFY = sorted({each.op for offered in env.STAGE_OPERATIONS.values() for each in offered})
#: what only a person does: accept a finding, issue, state a check of a model, sign a policy or
#: a test series, confirm what an import brought
A_PERSONS = {'project.accept_derivation_finding', 'project.answer_changed_source',
             'project.issue_derivation',
             'project.set_model_ledger', 'project.new_tailoring_policy',
             'project.sign_test_series', 'project.confirm_brought_in',
             'project.bring_up_to_date', 'project.remove_derivation_step',
             'project.undo_last_step', 'project.withdraw_acceptance', 'project.same_channels',
             'project.state_stood'}
#: a param by which somebody signs, accepts or approves, and what an agent's value of it does
SIGNS = {'by', 'approve_agent', 'signed_by', 'accepted_by', 'approved_by', 'signature',
         'ledger_path', 'ledger'}
SIGNS_FOR_NO_ONE = {
    'project.start_derivation': 'an agent is named as itself, whatever it sends',
    'project.tailor_specification': 'an agent is named as itself, whatever it sends',
    'project.import_article_model': 'a ledger is refused to an agent',
    'project.apply_finding_action': 'an agent is named as itself, whatever it sends',
    'project.add_assumption': 'an agent is named as itself, whatever it sends',
    'project.take_back_assumption': 'an agent is named as itself, whatever it sends',
}
#: a test series keeps who chose the values of each change itself
SERIES = {'project.new_test_series', 'project.add_series_test', 'project.edit_series_test',
          'project.remove_series_test', 'project.build_series_envelope',
          'project.set_series_terms'}


def hashes(project):
    return {name: content_hash(obj) for name, obj in project.items()}


def findings(project, event=0):
    record, life = project['Record'], project['Life']
    return open_findings(project, record, life, life.events[event])


def clipped():
    """Two clipped drops, each screened by a person as a step: findings that block."""
    p = shock.service(*(shock.record(1.0, change=shock.clip) for _ in range(2)))
    for name in ('Drop A', 'Drop B'):
        shock.run(p, 'screen_shocks', source=name, more='', per_octave='12', low=25.0,
                  high=2000.0, derivation='Record')
    return p


@pytest.fixture
def cruise():
    """The random event with its two sources and an open derivation."""
    return rnd.project.__wrapped__()


# ---- the tables -----------------------------------------------------------------------------


def test_every_specify_operation_has_a_level_and_a_persons_acts_are_a_persons():
    assert len(SPECIFY) >= 82
    assert set(SPECIFY) <= set(OPS)
    assert [op for op in SPECIFY if op not in agent_levels.OPERATIONS] == []
    assert {op for op in SPECIFY if agent_levels.OPERATIONS[op] is None} == A_PERSONS


def test_no_operation_an_agent_reaches_takes_a_signature():
    """A param that signs, accepts or approves, on an operation an agent may call, is one of
    those known to sign for nobody. An operation that gains one is looked at here first."""
    signing = {op for op in SPECIFY if agent_levels.OPERATIONS[op] is not None
               and SIGNS & {param.name for param in OPS[op].params}}
    assert signing == set(SIGNS_FOR_NO_ONE)


def test_every_operation_that_changes_a_project_records_who_chose():
    """An operation an agent may call works inside a derivation, whose steps say who chose
    each value; or it keeps who chose in the service life; or it changes nothing kept."""
    keeps_it_itself = {'project.add_environment_event', 'project.edit_environment_event',
                       'project.add_environment_source', 'project.set_source_origin',
                       'project.start_derivation',
                       'project.check_component_map'}      # in the check the map holds
    named_in_the_journal = {'project.remove_environment_event',
                            'project.remove_environment_source',
                            'project.import_files',   # brings in files, and chooses nothing
                            # marks on the record itself, offered at Screen
                            'project.detect_shocks', 'project.set_shock',
                            'project.remove_shock'}
    edits = {op for op in SPECIFY if OPS[op].edits and agent_levels.OPERATIONS[op] is not None}
    inside = {op for op in SPECIFY if 'derivation' in {p.name for p in OPS[op].params}}
    assert edits - inside - keeps_it_itself - named_in_the_journal == SERIES - {
        'project.new_test_series'}


# ---- the routes, over a real agent connection -----------------------------------------------


def on_a_seat(seat, certificates, calls, held=3, who='preparer'):  # noqa: F811
    """What `calls(client, connection)` gives on an agent's own connection at Run level."""
    async def check():
        from hertzforge.service.server import Connection, Service

        made = []
        start = Connection.__init__

        def kept(self, *args, **kwargs):
            start(self, *args, **kwargs)
            made.append(self)

        Connection.__init__ = kept
        try:
            agent, url = await _open(seat, Service(workers=1), Held(held))
            try:
                async with _client(url, certificates, who) as client:
                    return await calls(client, made)
            finally:
                await agent._unbind()
        finally:
            Connection.__init__ = start
    return go(check())


async def refusal(client, method, params):
    with pytest.raises(ServiceError) as error:
        await client.call(method, params)
    return error.value


@pytest.mark.skipif(needs_openssl[0].args[0] or needs_openssl[1].args[0],
                    reason='needs openssl and a seat setting')
def test_a_persons_acts_are_refused_on_every_route(seat, certificates):  # noqa: F811
    """Called, previewed, named as a step and replayed: each at the highest level there is, and
    the project is the same after as before."""
    from .test_agent_seat import _write

    _write(seat.file, json.dumps(seat_file(certificates, clients=[('preparer', 3)])), 0o644)
    given = {'project.accept_derivation_finding': {'finding': 'x', 'by': 'A. Person'},
             'project.answer_changed_source': {'source': 'x', 'use': 'changed',
                                               'by': 'A. Person'},
             'project.issue_derivation': {'by': 'A. Person', 'approve_agent': True},
             'project.set_model_ledger': {'path': 'x'},
             'project.new_tailoring_policy': {'by': 'A. Person', 'basis': 'As agreed',
                                             'two_people': 'required'},
             'project.sign_test_series': {'series': 'x', 'phase': 'before_measuring',
                                          'by': 'A. Person'},
             'project.confirm_brought_in': {'object': 'x', 'by': 'A. Person'},
             'project.remove_derivation_step': {'step': 1, 'why': 'x', 'by': 'A. Person'},
             'project.undo_last_step': {'by': 'A. Person'},
             'project.bring_up_to_date': {'by': 'A. Person'},
             'project.withdraw_acceptance': {'finding': 'x', 'by': 'A. Person'},
             'project.same_channels': {'pairs': 'a = b', 'by': 'A. Person'},
             'project.state_stood': {'component': 'x', 'environment': 'x', 'event': 'x',
                                     'source': 'x', 'stood': 'nothing'}}
    assert set(given) == A_PERSONS

    async def calls(client, made):
        (connection,) = made
        project = rnd.project.__wrapped__()
        connection.project = projects.OpenProject(project)
        before, said = hashes(project), []
        for op, params in given.items():
            for more in ({}, {'preview': True}):
                said.append(await refusal(client, 'op.run', {'op': op, 'params': params, **more}))
            said.append(await refusal(client, 'op.run', {
                'op': 'project.add_derivation_step',
                'params': {'derivation': 'Record', 'stage': 'check_issue', 'operation': op,
                           'params': json.dumps(params)}}))
        assert hashes(project) == before
        # and nothing but `op.run` runs an operation by its name
        for method, params in (('op.run_many', {}), ('op.batch', {}), ('project.run_script', {})):
            assert (await refusal(client, method, params)).code in ('refused', 'unknown_method')
        # a step holding one, as a forged file could, is not run by a replay
        record = project['Record']
        record.append_step('check_issue', 'project.issue_derivation', {'by': 'A. Person'},
                           {'by': 'person'})
        before = hashes(project)
        out = await client.call('op.run', {'op': 'project.replay_derivation',
                                           'params': {'derivation': 'Record'}})
        assert out['views'][0]['rows'][0]['status'] != 'pass'
        assert hashes(project) == before and not record.frozen
        return said

    said = on_a_seat(seat, certificates, calls)
    assert len(said) == 3 * len(A_PERSONS) and {error.code for error in said} == {'refused'}


def test_only_the_known_requests_run_an_operation():
    """`op.run` is judged by the operation it names. Any other request that ran one would be
    judged by its own level, so the service has only the one caller, and a replay."""
    folder = Path(env.__file__).parent
    callers = {path.name for path in folder.glob('*.py')
               if re.search(r'\bop\.run\(|\brun_operation\(', path.read_text(encoding='utf-8'))}
    assert callers <= {
        'server.py', 'ops_environment.py',
        'ops_specify_derive_component.py',  # one mapping step a record, at its own level
        'ops_specify_flow.py',      # the stages' operations, at the level it has itself
        'ops_specify_map.py',       # a map and its checks, made again as they were made
        'ops_specify_redo.py',      # the steps of a record, run again for a person
        'ops_specify_tailor.py',    # its own steps, one after another
        'ops_specify_tones.py',     # the text of a journal line
        'show.py'}, callers         # a reading of an object, by a table of its own


def test_a_preview_by_an_agent_changes_nothing(cruise):
    limit, _ = rnd.combine(cruise)
    profile, _ = rnd.make(cruise, rnd.SHAPE, max_breakpoints=12, limit=limit, derivation='Record')
    before = hashes(cruise)
    for op, params in ((rnd.COMBINE, {'source': 'Flight 1', 'more': 'Flight 2', 'keep': False}),
                       (rnd.SHAPE, {'limit': limit, 'max_breakpoints': 12, 'keep': False}),
                       (rnd.MARGIN, {'specification': profile, 'preset': 'smc_qualification'})):
        ask(cruise, 'helper', op, True, derivation='Record', **params)
        assert hashes(cruise) == before, op


# ---- what an agent leaves behind ------------------------------------------------------------


def test_a_step_an_agent_records_by_hand_clears_no_finding():
    """A step recorded by hand under the name of the operation that found something, on the same
    records, would stand in for the run that found it."""
    p = clipped()
    before = [each.finding for each in findings(p)]
    assert sum(each.severity == 'blocks' for each in findings(p)) == len(before) > 0
    step = p['Record'].steps[1]
    for params in ('{}', '{"low": 25.0}'):
        with pytest.raises(ProtocolError, match='records itself'):
            shock.run(p, 'add_derivation_step', 'helper', derivation='Record',
                      stage=step['stage'], operation=step['operation'], reads='Drop B',
                      params=params)
    assert [each.finding for each in findings(p)] == before


def test_an_acceptance_does_not_follow_a_name_to_another_record():
    p = clipped()
    given = next(each.finding for each in findings(p) if 'Drop A' in each.finding)
    shock.accept(p, given)
    held = {each.finding for each in findings(p)}
    p.rename('Drop A', 'Aside')
    p.rename('Drop B', 'Drop A')
    # what is open is what was open, by the names the records have now
    now = {'Drop A': 'Aside', 'Drop B': 'Drop A'}
    assert {each.finding for each in findings(p)} == {
        re.sub('Drop [AB]', lambda name: now[name.group()], each) for each in held}


def test_a_specification_an_agent_makes_in_a_derivation_is_a_step_that_says_so(cruise):
    ask(cruise, None, 'project.new_channel_table', name='Channel Table')
    ask(cruise, None, 'project.add_channels', table='Channel Table', count=1)
    for column, value in (('channel_type', 'acceleration'), ('node', '101'),
                          ('direction', 'Z+')):
        ask(cruise, None, 'project.set_channel_cell', table='Channel Table', row=1,
            column=column, value=value)
    create = 'project.create_specification'
    given = {'table': 'Channel Table', 'rows': '1', 'name': 'Sheet'}
    ask(cruise, 'helper', create, **{**given, 'name': 'Alone'})
    assert 'Alone' in cruise and cruise['Record'].steps == []
    ask(cruise, 'helper', create, derivation='Record', **given)
    (step,) = cruise['Record'].steps
    assert (step['stage'], step['operation']) == ('sources', create)
    assert [each['name'] for each in step['reads']] == ['Channel Table']
    assert [each['name'] for each in step['produced']] == ['Sheet']
    assert step['chosen']['rows'] == {'by': 'agent', 'name': 'helper'}
    out = ask(cruise, None, 'project.replay_derivation', derivation='Record')
    assert out['views'][0]['rows'][0]['status'] == 'pass'


def test_what_an_agent_takes_out_is_named_in_the_journal(cruise):
    """A service life keeps nothing of an event or a source taken out, so the journal says who
    did it; a person's removal is the line it always was."""
    rnd.run(cruise, 'project.remove_environment_source', event='Cruise', name='Flight 2')
    assert 'agent' not in cruise.journal[-1]
    rnd.run(cruise, 'project.remove_environment_source', 'helper', event='Cruise',
            name='Flight 1')
    assert "'helper'" in cruise.journal[-1] and "'Flight 1' of 'Cruise'" in cruise.journal[-1]
    rnd.run(cruise, 'project.remove_environment_event', 'helper', event='Cruise')
    assert "'helper'" in cruise.journal[-1] and "event 'Cruise'" in cruise.journal[-1]


def test_an_agent_removes_no_record_and_nothing_an_issue_rests_on(cruise):
    from hertzforge.service import acting

    limit, _ = rnd.combine(cruise)
    spec, _ = rnd.make(cruise, rnd.SHAPE, max_breakpoints=12, limit=limit, derivation='Record')
    cruise.add('Aside', copy.deepcopy(cruise['Flight 1']))

    def take(agent, *names, parts=None):
        state = projects.OpenProject(cruise)
        call = ((projects.delete_parts, {'parts': parts}) if parts else
                (projects.remove, {'names': list(names)}))
        return acting.running_as(agent, call[0], state, call[1])

    def refused(*names, **parts):
        before = hashes(cruise)
        with pytest.raises(ProtocolError, match='a person\'s act') as error:
            take('helper', *names, **parts)
        assert error.value.reason == 'person_only' and hashes(cruise) == before
        return str(error.value)

    assert 'Record is a derivation record' in refused('Record')
    for each in findings(cruise):
        if each.accepts:
            rnd.run(cruise, 'project.accept_derivation_finding', by='A. Person',
                    finding=each.finding)
    rnd.run(cruise, 'project.issue_derivation', with_open=True, by='A. Person', specification=spec)
    # by the name it has now, and in company
    cruise.rename('Flight 2', 'Second Flight')
    for name in ('Record', 'Life', 'Flight 1', 'Second Flight', limit, spec):
        said = refused('Aside', name)
        assert name in said and (name == 'Record' or 'revision A' in said)
    refused(parts={'Flight 1': [0]})
    before = hashes(cruise)                             # merging replaces its parts
    with pytest.raises(ProtocolError, match='a person\'s act'):
        ask(cruise, 'helper', 'project.merge', first='Aside', second='Flight 1')
    assert hashes(cruise) == before
    take('helper', 'Aside')
    assert 'Aside' not in cruise
    take(None, 'Second Flight')
    assert 'Second Flight' not in cruise


def ask(project, agent, op, preview=False, **params):
    """What the service answers one `op.run` with, for the agent named or for a person."""
    async def one():
        from hertzforge.service.server import Connection, Service

        connection = Connection(Service(workers=1), None)
        connection.project = projects.OpenProject(project)
        connection.agent = SimpleNamespace(name=agent) if agent else None
        try:
            return await connection.project_op({'op': op, 'params': params,
                                                **({'preview': True} if preview else {})})
        finally:
            connection.service.close()
    return asyncio.run(one())


def test_an_agent_works_only_inside_a_derivation(cruise):
    """Outside one, nothing would say that the agent chose the values; a person may."""
    given = {'source': 'Flight 1', 'more': 'Flight 2', 'keep': True}
    before = hashes(cruise)
    for preview in (False, True):
        with pytest.raises(ProtocolError, match='name the derivation') as error:
            ask(cruise, 'helper', rnd.COMBINE, preview, **given)
        assert error.value.reason == 'needs_derivation' and hashes(cruise) == before
    ask(cruise, None, rnd.COMBINE, **given)
    assert cruise['Record'].steps == []
    ask(cruise, 'helper', rnd.COMBINE, derivation='Record', **given)
    chosen = rnd.last(cruise)['chosen']
    assert {by['by'] for by in chosen.values()} == {'agent', 'default'}
    assert (chosen['source']['by'], chosen['source']['name']) == ('agent', 'helper')
    # a replay runs the steps outside the record, whoever asked for it
    out = ask(cruise, 'helper', 'project.replay_derivation', derivation='Record')
    assert out['views'][0]['rows'][0]['status'] == 'pass'


def test_what_an_agent_changes_in_place_outside_a_derivation_is_found(cruise):
    limit, _ = rnd.combine(cruise)
    cruise[limit].ordinate[:] *= 0.5
    assert any(f'{limit} changed since step 1 made it' in each.finding and not each.accepts
               for each in findings(cruise))


# ---- where a derivation stands, as data -------------------------------------------------------


def status_of(project, **more):
    from hertzforge.service import specify_status

    return specify_status.request(projects.OpenProject(project),
                                  {'derivation': 'Record', **more})


def test_the_status_is_what_the_workspace_shows_and_changes_nothing():
    p = clipped()
    before, journal = hashes(p), list(p.journal)
    said = status_of(p)
    json.dumps(said)
    assert hashes(p) == before and p.journal == journal
    stages, waiting, *_ = env.stages(p, {'derivation': 'Record', 'environment': '', 'event': ''})
    assert [(each['state'], each['summary']) for each in said['stages']] \
        == [(row[1], row[2]) for row in stages['rows']]
    held = findings(p)
    assert [(each['stage'], each['severity'], each['finding'], each['can_be_accepted'])
            for each in said['findings']] \
        == [(each.stage, each.severity, each.finding, each.accepts) for each in held]
    # what clears each is said in the words the list of findings shows
    shown = OPS['project.open_findings'].run(p, {'derivation': 'Record'})[1]['rows']
    assert [(each['finding'], each['clears']) for each in said['findings']] \
        == [(row[2], row[4]) for row in shown]
    assert [each['finding'] for each in said['for_a_person'][:-1]] \
        == [row[1] for row in waiting['rows']]
    last = said['for_a_person'][-1]
    assert last['operation'] == 'project.issue_derivation' and last['or'].startswith('No step')


def test_the_status_lists_what_an_agent_chose_and_the_suggestions_with_reasons(cruise):
    ask(cruise, 'helper', rnd.COMBINE, derivation='Record', source='Flight 1', more='Flight 2',
        keep=True)
    said = status_of(cruise)
    assert {each['agent'] for each in said['to_approve']} == {'helper'}
    assert 'source' in {each['param'] for each in said['to_approve']}
    assert said['suggestions'] and all(each['reason'] for each in said['suggestions'])
    assert 'suggestions' not in status_of(cruise, suggestions=False)


def test_the_status_of_nothing_is_refused(cruise):
    from hertzforge.service import specify_status

    for name in ('Life', 'No such'):
        with pytest.raises(ProtocolError, match='no derivation'):
            specify_status.request(projects.OpenProject(cruise), {'derivation': name})


# ---- a step recorded by hand stands in for nothing ------------------------------------------


def by_hand(project, agent=None, **more):
    """A step recorded by hand, past the operation's own refusal of a served name, as a file or
    a script could hold it."""
    from hertzforge.core.canonical import choice

    who = choice('agent', agent) if agent else choice('person')
    given = more.pop('params', {})
    project.append_step('Record', more.pop('stage'), more.pop('operation'), given,
                        dict.fromkeys(given, who), **more, by_hand=True, recorded_by=who)


@pytest.mark.parametrize('agent', ['helper', None])
def test_no_hand_step_clears_what_an_operation_found(agent):
    p, (_limit, spec) = shocked()
    before = {each.finding for each in findings(p) if each.severity == 'blocks'}
    assert before
    for step in p['Record'].steps:
        by_hand(p, agent, stage=step['stage'], operation=step['operation'],
                reads=[each['name'] for each in step['reads']],
                produced=[each['name'] for each in step['produced']])
    assert before <= {each.finding for each in findings(p)}
    with pytest.raises(ProtocolError, match='accepts the finding'):
        shock.run(p, 'issue_derivation', with_open=True, by='A. Person', specification=spec, approve_agent=True)


def shocked():
    p = shock.service()
    return p, shock.shaped(p, full_scale=103 * shock.G)


@pytest.mark.parametrize('agent', ['helper', None])
def test_no_hand_step_hides_an_in_place_change(cruise, agent):
    limit, _ = rnd.combine(cruise)
    spec, _ = rnd.make(cruise, rnd.SHAPE, max_breakpoints=12, limit=limit, derivation='Record')
    cruise[spec].ordinate[:] *= 0.1
    changed = next(each for each in findings(cruise) if f'{spec} changed since' in each.finding)
    assert not changed.accepts
    by_hand(cruise, agent, stage='shape', operation='work.elsewhere', reads=[limit],
            produced=[spec])
    said = next(each for each in findings(cruise) if f'{spec} changed since' in each.finding)
    assert said.severity == 'blocks' and 'recorded by hand' in said.finding
    with pytest.raises(ProtocolError, match='changed since'):
        rnd.run(cruise, 'project.issue_derivation', with_open=True, by='A. Person', specification=spec,
                approve_agent=True)
    # a person who looked at it may accept the change by name, and the report says all of it
    rnd.run(cruise, 'project.accept_derivation_finding', finding=said.finding, by='A. Person')
    if agent:
        with pytest.raises(ProtocolError, match='an agent chose .*step 3'):
            rnd.run(cruise, 'project.issue_derivation', with_open=True, by='A. Person', specification=spec)
    accept_no_check(cruise)
    rnd.run(cruise, 'project.issue_derivation', with_open=True, by='A. Person', specification=spec,
            approve_agent=bool(agent))
    text = printed(cruise)
    assert 'recorded by hand' in text and ('helper' in text) == bool(agent)


def test_no_hand_step_hides_a_changed_input(cruise):
    limit, _ = rnd.combine(cruise)
    cruise['Flight 1'].ordinate[:] *= 0.1
    stale = {each.finding for each in findings(cruise) if 'rests on what has changed' in
             each.finding}
    assert stale
    by_hand(cruise, 'helper', stage='screen', operation='work.elsewhere', produced=['Flight 1'])
    by_hand(cruise, 'helper', stage='combine', operation='work.elsewhere', produced=[limit])
    assert any('Step 1 rests on what has changed' in each.finding for each in findings(cruise))


def test_no_hand_step_makes_stale_work_good(cruise):
    """Neither one like the step that is stale, nor one between it and what was made from it."""
    def stale():
        return {k for k in range(1, 5) if any(
            f'Step {k} rests on what has changed' in each.finding for each in findings(cruise))}
    limit, _ = rnd.combine(cruise)
    by_hand(cruise, 'helper', stage='combine', operation='work.elsewhere', produced=[limit])
    rnd.make(cruise, rnd.SHAPE, max_breakpoints=12, limit=limit, derivation='Record')
    assert stale() == set()
    cruise['Flight 1'].ordinate[:] *= 0.1
    assert stale() == {1, 3}
    by_hand(cruise, 'helper', stage='combine', operation=rnd.COMBINE,
            reads=['Flight 1', 'Flight 2'], produced=[limit])
    assert stale() == {1, 3}


def test_no_hand_step_stands_in_for_stale_work_nothing_rests_on(cruise):
    cruise.append_step('Record', 'screen', 'any.check', {}, {}, ['Flight 1'])
    rnd.make(cruise, rnd.SHAPE, max_breakpoints=12, limit=rnd.combine(cruise, more='')[0], derivation='Record')
    cruise['Flight 1'].ordinate[:] *= 0.1

    def said():
        return any('Step 1 rests on what has changed' in each.finding
                   for each in findings(cruise))
    assert said()
    by_hand(cruise, 'helper', stage='screen', operation='any.check', reads=['Flight 1'])
    assert said()
    cruise.append_step('Record', 'screen', 'any.check', {}, {}, ['Flight 1'])
    assert not said()


def printed(project):
    from hertzforge.report import derivation as told

    held = told.content(project['Record'], project['Life'], project)
    return '\n'.join(each['text'] for each in told.blocks_from(held, 'Record'))


def test_every_step_from_a_seat_is_the_agent_s_and_waits_for_a_person(cruise):
    """With no value given there is still the step, which an issue holds for and the report
    names."""
    rnd.run(cruise, 'project.add_derivation_step', 'helper', derivation='Record',
            stage='screen', operation='work.elsewhere')
    record = cruise['Record']
    assert record.steps[0]['by_hand'] is True
    assert record.steps[0]['recorded_by'] == {'by': 'agent', 'name': 'helper'}
    assert record.unapproved() == [(0, 'the step itself')]
    assert [each['agent'] for each in status_of(cruise)['to_approve']] == ['helper']
    limit, _ = rnd.combine(cruise)
    spec, _ = rnd.make(cruise, rnd.SHAPE, max_breakpoints=12, limit=limit, derivation='Record')
    with pytest.raises(ProtocolError, match='the step itself in step 1'):
        rnd.run(cruise, 'project.issue_derivation', with_open=True, by='A. Person', specification=spec)
    accept_no_check(cruise)
    rnd.run(cruise, 'project.issue_derivation', with_open=True, by='A. Person', specification=spec,
            approve_agent=True)
    assert record.steps[0]['recorded_by']['approved_by'] == 'A. Person'
    assert 'by an agent (helper), approved by A. Person' in printed(cruise).replace('`', '')


def test_nobody_records_by_hand_an_operation_that_records_itself(cruise):
    for agent in ('helper', None):
        with pytest.raises(ProtocolError, match='records itself'):
            rnd.run(cruise, 'project.add_derivation_step', agent, derivation='Record',
                    stage='combine', operation=rnd.COMBINE)
        # one that takes no derivation has no other way into the record
        rnd.run(cruise, 'project.add_derivation_step', agent, derivation='Record',
                stage='reduce', operation='project.integrate')
        step = cruise['Record'].steps[-1]
        assert step['by_hand'] and step['operation'] == 'project.integrate'


# ---- a re-run keeps what a person stated and decided ----------------------------------------


@pytest.fixture
def ranged():
    """A record a person screened, with a channel no check could be made of, a finding that blocks,
    and with a range it goes beyond, a caution."""
    p = scr.life({'Flight': unread()})
    scr.run(p, scr.SCREEN, derivation='Record', full_scale=2.0)
    return p


def unread():
    """The flawed record, its last channel with a value lost in every second."""
    held = scr.flawed()
    held.ordinate[2, ::400] = np.nan
    return held


def standing(project, event='Cruise', severities=('blocks', 'look')):
    record, life = project['Record'], project['Life']
    return {each.finding for each in open_findings(project, record, life, life.event(event))
            if each.severity in severities and each.accepts}


def blocking(project, event='Cruise'):
    return standing(project, event, ('blocks',))


def again(project, agent=None, **given):
    return scr.run(project, scr.SCREEN, agent, derivation='Record', **given)


@pytest.mark.parametrize('given', [{}, {'full_scale': 0.0}, {'full_scale': 1e6},
                                   {'signal': 'shock'}, {'source': 'Flight'}])
def test_no_agents_re_run_clears_what_a_persons_screen_found(ranged, given):
    before, all_of = blocking(ranged), standing(ranged)
    assert any('Check not made' in each for each in before)
    assert any('beyond the range' in each for each in all_of)
    for _twice in range(2):
        views = again(ranged, 'helper', **given)
        assert before <= blocking(ranged) and all_of <= standing(ranged)
    step = ranged['Record'].steps[-1]
    assert step['params']['full_scale'] == 2.0
    assert step['chosen']['full_scale'] == {'by': 'person'}
    assert step['recorded_by'] == {'by': 'agent', 'name': 'helper'}
    assert 'as a person stated' in step['note'] and 'as a person stated' in json.dumps(views)
    assert 'Run by agent helper' in json.dumps(env.stages(
        ranged, {'derivation': 'Record', 'environment': '', 'event': ''})[2])
    assert scr.replayed(ranged) == 'Every step gave what was recorded, to the bit'


def test_a_persons_re_run_keeps_the_range_until_a_person_changes_it(ranged):
    before = standing(ranged)
    assert any('beyond the range' in each for each in before)
    again(ranged)
    assert standing(ranged) == before
    again(ranged, full_scale=1e6)
    assert not any('beyond the range' in each for each in standing(ranged))
    assert ranged['Record'].steps[-1]['params']['full_scale'] == 1e6


@pytest.mark.parametrize('agent', ['helper', None])
def test_a_re_run_keeps_what_a_person_decided_and_accepted(ranged, agent):
    scr.act(ranged, 'offset', 'remove_mean')
    scr.act(ranged, 'spike', 'mask')
    for said in ('Check not made', 'beyond the range'):
        accepted = next(each for each in standing(ranged) if said in each)
        scr.run(ranged, 'project.accept_derivation_finding', finding=accepted, by='A. Person')
    before, copy = standing(ranged), content_hash(ranged['Flight Screened'])
    again(ranged, agent)
    assert standing(ranged) == before
    assert content_hash(ranged['Flight Screened']) == copy
    done = ranged['Record'].steps[-2:]
    assert [each['params']['action'] for each in done] == ['remove_mean', 'mask']
    assert {each['chosen']['action']['by'] for each in done} == {'person'}
    assert scr.replayed(ranged) == 'Every step gave what was recorded, to the bit'
    # a person starts afresh by saying so, and an agent may not
    with pytest.raises(ProtocolError, match='a person') as error:
        again(ranged, 'helper', afresh=True)
    assert error.value.reason == 'person_only'
    again(ranged, afresh=True)
    assert ranged['Record'].steps[-1]['params']['full_scale'] == 0.0


def test_an_agents_re_run_keeps_the_name_of_the_person_who_decided(ranged):
    scr.act(ranged, 'spike', 'mask', by='A. Person', why='A connector was bumped')
    for _twice in range(2):
        again(ranged, 'helper')
        step = ranged['Record'].steps[-1]
        assert step['operation'] == scr.APPLY
        assert 'Decided by A. Person: A connector was bumped.' in step['note']
        assert 'Decided by helper' not in step['note']
        assert 'agent helper, which screened the record again' in step['note']
    again(ranged)
    assert 'helper' not in ranged['Record'].steps[-1]['note']


def test_an_agent_cannot_lose_a_persons_screen_with_its_copy(ranged):
    before = blocking(ranged)
    held = ranged['Flight Screened']
    held.ordinate[:] *= 0.01
    with pytest.raises(ProtocolError, match='a person screens it again'):
        again(ranged, 'helper')
    assert len(ranged['Record'].steps) == 1 and before


def test_records_screened_with_different_ranges_are_screened_apart():
    p = scr.life({'One': scr.history(scr.noise()), 'Two': scr.history(scr.noise(seed=2))})
    scr.run(p, scr.SCREEN, derivation='Record', source='One', full_scale=50.0)
    steps = len(p['Record'].steps)
    with pytest.raises(ProtocolError, match='screen them apart'):
        again(p, 'helper')
    assert len(p['Record'].steps) == steps
    again(p, 'helper', source='Two')
    again(p, 'helper', source='One')
    held = {step['reads'][0]['name']: step['params']['full_scale'] for step in p['Record'].steps}
    assert held == {'One': 50.0, 'Two': 0.0}, 'each is one step, in the place it had'


@pytest.mark.parametrize('agent', ['helper', None])
def test_a_shock_screened_or_limited_again_keeps_what_a_person_stated(agent):
    p = shock.service()
    given = {'derivation': 'Record', 'per_octave': '12', 'low': 25.0, 'high': 2000.0}
    shock.run(p, 'screen_shocks', full_scale=2e4, **given)
    shock.run(p, 'limit_shocks', statistic='envelope', reject='Drop A event 1, 1Z+', **given)
    for op, stated in (('screen_shocks', {'full_scale': 2e4, 'low': 25.0}),
                       ('limit_shocks', {'statistic': 'envelope', 'reject': 'Drop A event 1, 1Z+'})):
        sent = {'per_octave': '6', 'low': 50.0} if agent else {'per_octave': '6'}
        views = shock.run(p, op, agent, derivation='Record', **sent)
        step = [each for each in p['Record'].steps if each['operation'] == f'project.{op}'][-1]
        assert {key: step['params'][key] for key in stated} == stated
        assert {step['chosen'][key]['by'] for key in stated} == {'person'}
        # a person changes one by sending it, and an agent does not
        assert step['params']['per_octave'] == ('12' if agent else '6')
        assert 'as a person stated it in step' in step['note']
        assert 'Kept from Before' in [view.get('title') for view in views]
        if agent:
            assert 'agent helper asked for 50.0' in step['note']
            with pytest.raises(ProtocolError, match='a person') as error:
                shock.run(p, op, agent, afresh=True, derivation='Record', **sent)
            assert error.value.reason == 'person_only'
    shock.run(p, 'limit_shocks', afresh=True, **given)
    assert p['Record'].steps[-1]['params']['reject'] == ''


# ---- every blocking finding, by every route ---------------------------------------------------


@pytest.mark.parametrize('kind', sorted(KINDS))
def test_no_kind_of_finding_is_cleared_by_a_hand_step_or_an_agents_re_run(cruise, kind):
    """Every kind a check can give, found by a step a person ran: the same work written down by
    hand by anyone, or run again by an agent and finding nothing, leaves it open. A person who
    runs it again clears it."""
    from hertzforge.core.canonical import choice

    found = SpecifyFinding.of(kind, record_name='Flight 1')
    work = ('screen', 'any.check', {}, {}, ['Flight 1'])
    cruise.append_step('Record', *work, quality=[{
        'record': 'Flight 1', 'findings': [{**found.as_dict(), 'severity': 'blocks'}]}])
    held = blocking(cruise)
    assert len(held) == 1
    for agent in (None, 'helper'):
        by_hand(cruise, agent, stage='screen', operation='any.check', reads=['Flight 1'])
        assert blocking(cruise) == held
    cruise.append_step('Record', *work, recorded_by=choice('agent', 'helper'))
    assert blocking(cruise) == held
    cruise.append_step('Record', *work)
    assert blocking(cruise) == set()


def test_no_route_of_an_agent_clears_a_blocking_finding():
    """Each project that holds findings which block: a hand step like each of its steps, and each
    of its operations run again by an agent with nothing filled in but what it reads."""
    def reduced():
        p = scr.life({'Flight': unread()})
        scr.run(p, scr.SCREEN, derivation='Record', full_scale=2.0)
        scr.run(p, scr.REDUCE, derivation='Record', spectrum='density', frame_s=0.5)
        return p

    def unscreened():
        p = scr.life({'Flight': scr.flawed()})
        scr.run(p, scr.REDUCE, derivation='Record', source='Flight', spectrum='density')
        return p

    seen, ran, refused = set(), set(), {}
    for make in (reduced, unscreened, clipped, lambda: shocked()[0]):
        p = make()
        event = p['Record'].event
        before = blocking(p, event)
        assert before
        seen |= {finding['kind'] for step in p['Record'].steps
                 for entry in step.get('quality', ()) for finding in entry.get('findings', ())}
        steps = p['Record'].steps
        for step in steps:
            by_hand(p, 'helper', stage=step['stage'], operation=step['operation'],
                    reads=[each['name'] for each in step['reads']],
                    produced=[each['name'] for each in step['produced']])
            assert before <= blocking(p, event), ('by hand', step['operation'])
        for step in steps:
            op = OPS[step['operation']]
            named = {key: step['params'][key] for key in ('source', 'more')
                     if key in step['params']}
            while True:
                try:
                    ask(p, 'helper', op.id, derivation='Record', **named)
                    ran.add(op.id)
                except ProtocolError as error:
                    needs = re.search(r' needs (.+)$', str(error))
                    asked = needs and next((each.name for each in op.params if each.label.split(
                        ',')[0].split(' (')[0] == needs[1]), None)
                    if asked:                        # it takes no default: as a person gave it
                        named[asked] = step['params'][asked]
                        continue
                    refused[op.id] = str(error)      # so nothing is cleared
                break
            assert before <= blocking(p, event), ('again', op.id)
        seen |= {each.split(' (')[0] for each in before}
    assert {scr.SCREEN, scr.REDUCE, 'project.screen_shocks'} <= ran, refused
    assert len(seen) >= 4, seen


# ---- the recipes that judge a derivation ------------------------------------------------------


def judged(recipe, project=None, run=None, agent=None, **parameters):
    """The verdict of a built-in recipe, on the open project or on a saved one."""
    from hertzforge.recipes import service as recipes
    from hertzforge.service import acting

    params = {'id': recipe, 'version': 1, 'parameters': parameters}
    if run is not None:
        params['run'] = str(run)
    before = None if project is None else (hashes(project), list(project.journal))
    out = acting.running_as(agent, recipes.request, 'recipe.run', params, project)
    assert project is None or (hashes(project), list(project.journal)) == before
    assert recipes.request('recipe.verify', {'verdict': out}) == {'genuine': True}
    # none fails without a reason
    unsaid = [each for each in out['checks'] if each['result'] == 'fail' and not each.get('why')]
    assert not unsaid and (out['verdict'] == 'pass' or out['reasons']), (unsaid, out['reasons'])
    return out


def failed(verdict):
    return {each['criterion'] for each in verdict['checks'] if each['result'] == 'fail'}


def checks_of(verdict, criterion):
    return [each for each in verdict['checks'] if each['criterion'] == criterion]


def shaped(cruise, agent=None):
    limit, _ = rnd.combine(cruise, agent)
    return rnd.make(cruise, rnd.SHAPE, agent, limit=limit, max_breakpoints=12, derivation='Record')[0]


def test_ready_to_issue_is_what_an_issue_would_do(cruise):
    assert failed(judged('specify.ready_to_issue', cruise)) == {'made'}
    spec = shaped(cruise, 'helper')
    assert 'No check was made' in json.dumps(judged('specify.ready_to_issue', cruise))
    accept_no_check(cruise)
    said = judged('specify.ready_to_issue', cruise, agent='helper')
    assert said['verdict'] == 'pass'
    assert 'An agent chose' in json.dumps(said['checks'])
    level = cruise[spec].ordinate.copy()
    cruise[spec].ordinate[:] *= 0.5
    said = judged('specify.ready_to_issue', cruise)
    assert failed(said) == {'nothing_blocks'} and 'changed since step' in json.dumps(said)
    cruise[spec].ordinate[:] = level
    rnd.run(cruise, 'project.issue_derivation', with_open=True, by='A. Person', approve_agent=True)
    assert failed(judged('specify.ready_to_issue', cruise, derivation='Record')) == {'open'}


def complete(kind):
    """(a project whose derivation of `kind` made what an issue takes, the derivation's name)."""
    from . import test_specify_mimo as mimo
    from . import test_specify_shock as shock
    from . import test_specify_tailor as tailor
    from . import test_specify_tones as tones

    if kind == 'random':
        p = rnd.project.__wrapped__()
        shaped(p)
    elif kind == 'random_and_tones':
        p = tones.lived(('Run 1', tones.tonal(1, 100.0)), ('Run 2', tones.tonal(2, 102.0)))
        tones.run(p, 'project.lift_tones', classes=tones.CLASSES, **tones.BOTH)
        tones.mixed(p, 3.0)
    elif kind in ('shock', 'pulse'):
        p = shock.service()
        shock.shaped(p)
        spec = p['Record'].steps[-1]['produced'][0]['name']
        shock.run(p, 'margin_shock', specification=spec, margin_db=3.0,
                  derivation='Record')
        if kind == 'pulse':
            shock.run(p, 'synthesize_shock_pulse', derivation='Record',
                      specification=p['Record'].steps[-1]['produced'][0]['name'])
    elif kind == 'replication':
        p = shock.service()
        shock.run(p, 'replicate_shock', source='Drop A', event=2, high_pass=1.0,
                  derivation='Record')
    elif kind == 'several_shakers':
        p = mimo.project.__wrapped__()
        mimo.made_by(p, mimo.ANNEX, source='Run 1', more='Run 2', **mimo.SAME)
    else:
        p = tailor.project.__wrapped__()
        return p, tailor.tailored(p)[0][0]
    return p, 'Record'


@pytest.mark.parametrize('kind', ['random', 'random_and_tones', 'shock', 'pulse',
                                  'replication', 'several_shakers', 'tailored'])
def test_every_kind_is_ready_when_it_is_complete_and_not_before(kind):
    p, name = complete(kind)
    said = judged('specify.ready_to_issue', p, derivation=name)
    assert 'made' not in failed(said), said['reasons']
    # what a person settles is all that is left
    for row in checks_of(said, 'nothing_blocks'):
        for finding in row['context']['findings']:
            rnd.run(p, 'project.accept_derivation_finding', derivation=name, finding=finding,
                    by='A. Person', text='Looked at.')
    said = judged('specify.ready_to_issue', p, derivation=name)
    assert said['verdict'] == 'pass' and not said['reasons'], said['reasons']
    made = checks_of(said, 'made')[0]['context']['made']
    # an issue takes the same one with none named; a floor with its sines beside it is named
    copied = copy.deepcopy(p)
    rnd.run(copied, 'project.issue_derivation', with_open=True, derivation=name, by='A. Person',
            **({'specification': made[0]} if kind == 'random_and_tones' else {}))
    assert copied[p[name].environment].revision_of(name)['specification'] in (
        made[0], 'Spec Revision B')
    # work taken up again at an earlier stage after it was made is not finished
    source = next(each for each in p if isinstance(p[each], (Psd, TimeHistory)))
    p.add('Again', copy.deepcopy(p[source]))
    p.append_step(name, 'reduce', 'any.reduce', {}, {}, [source], ['Again'])
    said = judged('specify.ready_to_issue', p, derivation=name)
    assert failed(said) == {'made'}
    assert any('Not met' in each and 'at an earlier stage' in each for each in said['reasons'])


def test_a_verdict_that_is_no_pass_says_why_in_its_reasons(cruise):
    said = judged('specify.ready_to_issue', cruise)
    assert said['verdict'] == 'fail' and 'no step is recorded' in ' '.join(said['reasons'])
    limit, _ = rnd.combine(cruise)
    said = judged('specify.ready_to_issue', cruise)
    assert 'no step has made a specification' in ' '.join(said['reasons'])
    said = judged('specify.issued_replays', cruise, derivation='Record')
    assert 'a person issues it' in ' '.join(said['reasons'])
    spec = rnd.make(cruise, rnd.SHAPE, max_breakpoints=12, limit=limit, derivation='Record')[0]
    said = judged('specify.seed_as_issued', cruise, specification=spec, module='random')
    assert said['verdict'] != 'pass' and said['reasons']


def test_an_issued_specification_replays_from_its_file(cruise, tmp_path):
    spec = shaped(cruise)
    assert failed(judged('specify.issued_replays', cruise, derivation='Record')) \
        == {'issued', 'as_issued'}
    accept_no_check(cruise)
    rnd.run(cruise, 'project.issue_derivation', with_open=True, by='A. Person')
    assert judged('specify.issued_replays', cruise)['verdict'] == 'pass'
    path = tmp_path / 'issued.hforge'
    cruise.save(path)
    held = path.read_bytes()
    said = judged('specify.issued_replays', run=path)
    assert said['verdict'] == 'pass' and path.read_bytes() == held
    assert said['data']['project_file'] == str(path) and len(said['data']['project_sha256']) == 64
    cruise['Flight 1'].ordinate[:] *= 2.0
    assert failed(judged('specify.issued_replays', cruise)) == {'as_issued', 'matches', 'step'}
    cruise[spec].ordinate[:] *= 2.0
    assert 'as_issued' in failed(judged('specify.issued_replays', cruise))


def test_a_replay_a_person_alone_may_do_is_not_judged_for_an_agent(ranged):
    scr.act(ranged, 'offset', 'remove_mean')
    scr.act(ranged, 'spike', 'mask')
    mine = judged('specify.issued_replays', ranged, derivation='Record')
    theirs = judged('specify.issued_replays', ranged, agent='helper', derivation='Record')
    assert 'matches' not in failed(mine) | failed(theirs)
    assert [each['result'] for each in theirs['checks'] if each['criterion'] == 'matches'] \
        == ['not_judged']


def test_a_tailored_revision_is_held_to_its_policy():
    from . import test_specify_tailor as tailor

    p = tailor.project.__wrapped__()
    tailor.tailored(p, policy='Policy')
    name = next(each for each in reversed(list(p)) if any(
        step['operation'] == 'project.tailor_notches'
        for step in getattr(p[each], 'steps', None) or ()))
    assert name != 'Record'
    said = judged('specify.tailored_in_policy', p, derivation=name)
    assert said['verdict'] == 'pass', said['checks']
    assert any(each['criterion'] == 'notch_in_policy' for each in said['checks'])
    step = next(each for each in p[name].steps if each['operation'] == 'project.tailor_notches')
    made = step['produced'][0]['name']
    p[made].ordinate[:] *= 0.5
    said = judged('specify.tailored_in_policy', p, derivation=name)
    assert failed(said) == {'as_worked_out'} and 'by no step' in ' '.join(said['reasons'])
    p[made].ordinate[:] *= 2.0
    tailor.run(p, 'project.set_breakpoint', specification=made, row=3, column='101Z+',
               value='0.0001', derivation=name)
    said = judged('specify.tailored_in_policy', p, derivation=name)
    assert failed(said) == {'as_worked_out'}
    assert f'by step {len(p[name].steps)} (' in ' '.join(said['reasons']), said['reasons']


def test_a_revision_outside_its_policy_fails():
    from . import test_specify_tailor as tailor

    p = tailor.project.__wrapped__()
    tight = tailor.run(p, 'project.new_tailoring_policy', name='Tight', by='A. Person',
                       notches='without_person', basis='As agreed', two_people='required',
                       deepest_db=0.5, widest_octaves=1.0, most=2)
    assert tight and 'Tight' in p
    before = set(p)
    tailor.tailored(p, policy='Tight')
    name = next(each for each in set(p) - before if hasattr(p[each], 'steps'))
    said = judged('specify.tailored_in_policy', p, derivation=name)
    assert {'in_policy', 'notch_in_policy'} <= failed(said)


@pytest.mark.parametrize('module', ['random', 'sine', 'mimo_random', 'mimo_sine',
                                    'mimo_shock', 'mimo_mixed', 'mimo_twr', 'playback'])
def test_a_modules_seed_is_what_was_issued(module):
    from hertzforge.core.test_setup import TestSetup
    from hertzforge.io import seeds
    from hertzforge.io.drive_convert import read_reference

    from .test_specify_issue import issued_from

    p, name = issued_from(module)
    given = {'specification': name, 'module': module}
    said = judged('specify.seed_as_issued', p, **given)
    assert said['verdict'] == 'pass'
    # a setup for several controls is read back, and its levels are the specification's
    # (Playback's drive is not written until its draft takes the seed)
    assert module in ('random', 'sine', 'playback') or any(
        each['criterion'] == 'level' for each in said['checks'])
    part = seeds.seed(p, name, module)
    config = seeds.apply({}, part['sets'])
    if module == 'mimo_twr':
        folder = part['imports'][0]['params']['path']
        config['reference']['sha256'] = read_reference(folder).sidecar['sha256']
        seeds.discard(part)
    if module == 'playback':
        config['drive'] = {'folder': 'drives/one', 'sha256': '0' * 64}
    p.add('Setup', TestSetup(module, config))
    said = judged('specify.seed_as_issued', p, **given, setup='Setup')
    # which drive file the setup holds is not something a seed can say, so it is not passed
    assert said['verdict'] == ('not_judged' if module == 'playback' else 'pass')
    assert any(each['criterion'] == 'setting' for each in said['checks'])
    p.add('Empty', TestSetup(module, {}))
    assert failed(judged('specify.seed_as_issued', p, **given, setup='Empty')) == {'setting'}
    if module in ('sine', 'mimo_sine'):
        p[name].tones[0].amplitude[:] *= 2.0
    else:
        p[name].ordinate[:] *= 2.0
    assert 'as_issued' in failed(judged('specify.seed_as_issued', p, **given))


def test_a_recipe_of_a_project_is_not_judged_without_one():
    with pytest.raises(ProtocolError, match='needs the project file'):
        judged('specify.ready_to_issue')
    assert judged('specify.ready_to_issue', scr.Project('Empty'))['verdict'] == 'not_judged'


# ---- the worked sequences, played by a client with no model behind it --------------------------

SKILL = Path(__file__).resolve().parents[2] / 'skills' / 'hertzforge-specify'
#: the headings of the worked sequences
WORKED = ('Random', 'Shock', 'Swept Sine', 'Component, One Axis', 'Several Shakers')


def sequences():
    """The skill's worked sequences: the calls of each, by its heading."""
    out, heading = {}, ''
    for line in (SKILL / 'references' / 'sequences.md').read_text(encoding='utf-8').splitlines():
        if line.startswith('## '):
            heading = line[3:]
        elif line.startswith('{'):
            out.setdefault(heading, []).append(json.loads(line))
    return out


def sources(heading):
    """A small synthetic project with what a sequence starts from, and its file's name."""
    p = Project('Service')
    if heading == 'Random':
        p.add('Flight 1', rnd.spectra(1.0, seed=1))
        p.add('Flight 2', rnd.spectra(2.0, seed=2))
        return p, 'random'
    if heading == 'Shock':
        p.add('Drop A', shock.record(1.0))
        p.add('Drop B', shock.record(1.3, seed=1))
        return p, 'shock'
    if heading == 'Swept Sine':
        p.add('Report', sine.document())
        p.add('Model', sine.document(0.5))
        return p, 'sine'
    if heading == 'Component, One Axis':
        from .specify_states import state
        from .test_specify_derive_component import record

        p.add('Fixture', state('table')[0]['Fixture'])
        p.add('Flight 1', record(5))
        p.add('Flight 2', record(6))
        return p, 'component'
    for k in (1, 2):
        p.add(f'Run {k}', mimo.psd_of(mimo.F, mimo.density(3, k), mimo.THREE))
    return p, 'shakers'


@pytest.mark.skipif(needs_openssl[0].args[0] or needs_openssl[1].args[0],
                    reason='needs openssl and a seat setting')
@pytest.mark.parametrize('heading', WORKED)
def test_a_worked_sequence_ends_waiting_for_a_person(seat, certificates, data_root,  # noqa: F811
                                                     heading):
    """Every call of the skill's sequence as it is written there, through the MCP tools over an
    agent's own TLS connection; then what is left is a person's, and stays a person's."""
    mcp = pytest.importorskip('mcp')
    from hertzforge.mcp.server import build
    from hertzforge.service.server import Service

    assert set(sequences()) == set(WORKED)
    # the derivation it ends in: one an operation started, of a component's event, is named by it
    derivation = sequences()[heading][-2]['arguments']['derivation']
    project, name = sources(heading)
    project.save(data_root / f'{name}.hforge')
    measured = hashes(project)

    async def play():
        agent, url = await _open(seat, Service(workers=1), Held(2))
        said = []
        try:
            server, _adapter = build(_client(url, certificates, 'preparer'))
            async with mcp.Client(server) as session:
                offered = {tool.name for tool in (await session.list_tools()).tools}
                for call in sequences()[heading]:
                    assert call['tool'] in offered
                    text = json.dumps(call['arguments']).replace('<data>', str(data_root))
                    answer = await session.call_tool(call['tool'], json.loads(text))
                    assert not answer.is_error, (call, answer.content[0].text)
                    said.append(json.loads(answer.content[0].text))
                for op, params in (
                        ('project.issue_derivation', {'by': 'A. Person', 'approve_agent': True}),
                        ('project.accept_derivation_finding', {'finding': 'x', 'by': 'A. Person'})):
                    answer = await session.call_tool('op_run', {
                        'op': op, 'params': {'derivation': derivation, **params}})
                    assert answer.is_error
                    assert json.loads(answer.content[0].text)['code'] == 'refused'
        finally:
            await agent._unbind()
        return said

    said = go(play())
    verdict, status = said[-3], said[-2]
    assert verdict['verdict'] == 'pass', verdict['reasons']
    assert status['issued'] is None
    assert status['for_a_person'][-1]['operation'] == 'project.issue_derivation'
    assert status['to_approve'] and {each['agent'] for each in status['to_approve']} == {'preparer'}
    kept = Project.open(data_root / f'{name} derived.hforge')
    assert {key: content_hash(kept[key]) for key in measured} == measured
    record = kept[derivation]
    assert not record.frozen and record.unapproved()
    # a person opens the file, approves what the agent chose and issues it
    rnd.run(kept, 'project.issue_derivation', with_open=True, derivation=derivation, by='A. Person',
            approve_agent=True)
    assert kept[derivation].frozen and not kept[derivation].unapproved()


def test_what_a_source_became_follows_a_rename_of_an_issued_record():
    from hertzforge.service.ops_environment import became

    from .specify_states import state

    project, _names = state('sines issued')
    (record,) = [name for name in project if type(project[name]).__name__ == 'DerivationRecord']
    before = [(made, step) for made, _source, step in became(project, record)]
    assert len(before) > 2
    for name in ('Run 1', 'Run 1 Floor'):
        project.rename(name, f'{name} New')
    assert [(made, step) for made, _source, step in became(project, record)] == [
        (f'{name} New' if name in ('Run 1', 'Run 1 Floor') else name, step)
        for name, step in before]
