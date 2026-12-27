"""A notch or a limit a person set belongs to the derivation: an agent undoes it by no route, and
where what is about to be issued no longer holds it, a finding says so that only a person accepts.

Each route is asked by an agent's connection and by a person's."""

from __future__ import annotations

import pytest

from hertzforge.core.derivation import open_findings
from hertzforge.core.environment import Environment, content_hash

from . import test_specify_sine as sine
from .specify_clients import Client
from .test_specify_agents import failed, judged
from .test_specify_notch_kept import notched  # noqa: F401 (fixture)
from .test_specify_tailor import CONTROL, WATCHED, accept_no_check, cache  # noqa: F401 (fixture)

KIND = 'person_set_undone'
FLAT = {'rows': CONTROL, 'breakpoints': '20, 0.02\n1900, 0.02'}


def clients(project):
    return Client(project), Client(project, 'Helper')


def undone(project, name, specification=None):
    """The findings of what a person set, of a derivation as Check and Issue asks for them."""
    record = project[name]
    life = project['Life']
    event = next(each for each in life.events if each['name'] == record.event_now(record.event))
    return [each for each in open_findings(project, record, life, event, specification)
            if each.kind == KIND]


def refused_to(answer):
    assert not answer.ok, answer.said
    assert answer.error['reason'] == 'person_only', answer.error
    assert 'Tell the person: ' in answer.error['message']
    return answer.error['message']


def typed(client, name, called='Typed'):
    """A specification of the levels before the notch, typed into the derivation."""
    answer = client.op('create_specification', name=called, derivation=name, **FLAT)
    assert answer.ok, answer.said
    return answer.added[-1]                             # after the channel table made for it


# ---- 1: the specification taken out, and typed again without the notch -----------------------


def test_an_agent_does_not_remove_what_a_person_notched(notched):  # noqa: F811
    project, _name, made = notched
    person, agent = clients(project)
    then = content_hash(project[made])
    said = refused_to(agent.ask('project.remove', names=[made]))
    assert made in said
    assert content_hash(project[made]) == then
    assert person.ask('project.remove', names=[made]).ok


def test_a_specification_typed_without_the_notch_blocks_the_issue(notched):  # noqa: F811
    project, name, made = notched
    person, agent = clients(project)
    again = typed(agent, name)
    (found,) = [each for each in undone(project, name, again) if 'notch' in each.finding]
    assert found.severity == 'blocks' and found.accepts
    assert '224 to 360 Hz' in found.finding and 'where the notch held' in found.finding
    assert not undone(project, name, made)
    said = judged('specify.ready_to_issue', project, derivation=name)
    assert 'nothing_blocks' in failed(said)
    accept_no_check(project)
    given = {'derivation': name, 'specification': again, 'by': 'A. Person', 'approve_agent': True,
             'with_open': True}
    stopped = person.op('issue_derivation', **given)
    assert not stopped.ok and "A person's notch" in stopped.error['message']
    for each in undone(project, name, again):
        accept = {'derivation': name, 'finding': each.finding, 'text': 'Agreed', 'by': 'A. Person'}
        assert agent.op('accept_derivation_finding', **accept).error['reason'] == 'person_only'
        person.do('accept_derivation_finding', **accept)
    assert not undone(project, name, again)
    person.do('issue_derivation', **given)
    kept = [each for each in project[name].issued['findings'] if each['kind'] == KIND]
    assert kept and all(each['accepted']['by'] == 'A. Person' for each in kept)
    report = person.ask('report.generate', template='specify', specification='Spec Revision B')
    assert report.ok, report.said
    said = [line for block in project[report.added[0]].blocks if block['kind'] == 'text'
            for line in block['text'].split('\n') if "A person's notch" in line]
    assert said and all('accepted by `A. Person`' in line for line in said)


def test_a_margin_on_the_profile_before_the_notch_blocks_the_issue(notched):  # noqa: F811
    project, name, _made = notched
    _person, agent = clients(project)
    copy = agent.ask('project.duplicate', names=['Spec']).added[0]
    agent.do('add_margin', specification=copy, derivation=name, margin_db=1.0, reason='As agreed')
    found = undone(project, name, copy)
    assert found and {each.severity for each in found} == {'blocks'}


def test_what_a_person_undid_is_a_look(notched):  # noqa: F811
    project, name, made = notched
    person, _agent = clients(project)
    person.do('scale_specification', specification=made, derivation=name, decibels=3.0)
    found = undone(project, name, made)
    assert found and {each.severity for each in found} == {'look'}
    again = typed(person, name)
    found = undone(project, name, again)
    assert found and {each.severity for each in found} == {'look'}


# ---- 2: the model of a limit taken out, and the level raised ----------------------------------


def test_an_agent_does_not_remove_the_model_of_a_persons_limit(notched):  # noqa: F811
    project, _name, _made = notched
    person, agent = clients(project)
    assert 'Bracket' in refused_to(agent.ask('project.remove', names=['Bracket']))
    assert 'Bracket' in project
    assert person.ask('project.remove', names=['Bracket']).ok


def test_with_the_model_gone_a_limit_is_not_met(notched):  # noqa: F811
    project, name, made = notched
    person, agent = clients(project)
    raise_it = {'specification': made, 'derivation': name, 'row': 1, 'column': CONTROL,
                'value': '400'}
    assert WATCHED in refused_to(agent.op('set_breakpoint', **raise_it))
    assert person.ask('project.remove', names=['Bracket']).ok
    said = refused_to(agent.op('set_breakpoint', **raise_it))
    assert 'Bracket' in said and WATCHED in said and 'cannot be checked' in said
    # a level lowered needs no model
    assert agent.op('set_breakpoint', **{**raise_it, 'value': '0.001'}).ok
    assert person.op('set_breakpoint', **raise_it).ok
    (found,) = [each for each in undone(project, name, made) if WATCHED in each.finding]
    assert 'cannot be checked' in found.finding and 'Bracket' in found.finding


def test_a_limit_a_person_set_again_with_another_model_is_the_one_that_holds():
    """Also where both were done in one second."""
    from . import test_specify_tailor as tailor

    project = tailor.issued()
    tailor.tailored(project)
    project.add('Refreshed', tailor.article(f0=320.0, parent=project['Bracket'].model_hash))
    before = set(project)
    tailor.run(project, tailor.TAILOR, derivation='Record', article_model='Refreshed',
               limits=tailor.LIMITS)
    (name,) = [each for each in set(project) - before if hasattr(project[each], 'steps')]
    (made,) = [each for each in set(project) - before
               if content_hash(project[each]) == project[name].steps[-3]['produced'][0]['sha256']]
    for record in (each for each in project.values() if hasattr(each, 'steps')):
        for step in record._steps:
            step['at'] = '2099-01-01T00:00:00+00:00'     # after the issue
    assert not undone(project, name, made)


# ---- 3: a copy, with its channel renamed ------------------------------------------------------


@pytest.fixture
def renamed_copy(notched):  # noqa: F811
    """(project, derivation, specification, copy): the copy's channel under another name."""
    project, name, made = notched
    agent = Client(project, 'Helper')
    copy = agent.ask('project.duplicate', names=[made]).added[0]
    agent.do('rename_dof', source=copy, old=CONTROL, new='114Z+')
    return project, name, made, copy


def test_a_copy_keeps_the_notch_under_another_channel_name(renamed_copy):
    project, name, _made, copy = renamed_copy
    person, agent = clients(project)
    for given in ({}, {'derivation': name}):
        refused_to(agent.op('scale_specification', specification=copy, decibels=12.0, **given))
    assert agent.op('scale_specification', specification=copy, decibels=-1.0).ok
    assert person.op('scale_specification', specification=copy, decibels=12.0).ok


def test_a_copy_an_agent_works_on_in_the_derivation_keeps_the_notch(renamed_copy):
    project, name, _made, copy = renamed_copy
    _person, agent = clients(project)
    agent.do('set_tolerance', specification=copy, derivation=name, alarm_db=2.0, abort_db=4.0)
    refused_to(agent.op('scale_specification', specification=copy, derivation=name, decibels=12.0))


def test_a_copy_takes_no_persons_specifications_place(notched):  # noqa: F811
    project, _name, made = notched
    person, agent = clients(project)
    copy = agent.ask('project.duplicate', names=[made]).added[0]
    refused_to(agent.ask('project.rename', name=made, to='Aside'))
    assert made in project and 'Aside' not in project
    # its own copy an agent calls what it likes, and takes out
    assert agent.ask('project.rename', name=copy, to='Mine').ok
    assert agent.ask('project.remove', names=['Mine']).ok
    assert person.ask('project.rename', name=made, to='Aside').ok


# ---- 5: a further derivation, or a sweep, from before the notch --------------------------------


def test_a_further_derivation_from_the_issued_revision_is_asked_of_the_notch(notched):  # noqa: F811
    project, name, _made = notched
    _person, agent = clients(project)
    sibling = agent.do('start_derivation', environment='Life', event='Cruise', name='Beside',
                       revises='Record', steps_kept='all').added[0]
    copy = agent.ask('project.duplicate', names=['Spec']).added[0]
    agent.do('scale_specification', specification=copy, derivation=sibling, decibels=3.0)
    found = undone(project, sibling, copy)
    assert found and {each.severity for each in found} == {'blocks'}
    assert name in found[0].finding, 'it says where the notch was set'


# ---- what is not over-tightened ----------------------------------------------------------------


def test_an_agent_lowers_a_notched_specification_with_no_finding(notched):  # noqa: F811
    project, name, made = notched
    _person, agent = clients(project)
    agent.do('set_breakpoint', specification=made, derivation=name, row=3, column=CONTROL,
             value='0.0001')
    assert not undone(project, name, made)


def test_where_no_person_notched_an_agent_copies_renames_and_removes(notched):  # noqa: F811
    project, _name, _made = notched
    _person, agent = clients(project)
    made = agent.op('create_specification', name='Own', **FLAT).added[-1]
    copy = agent.ask('project.duplicate', names=[made]).added[0]
    agent.do('rename_dof', source=copy, old=CONTROL, new='114Z+')
    agent.do('scale_specification', specification=copy, decibels=12.0)
    assert agent.ask('project.remove', names=[made]).ok
    assert agent.ask('project.rename', name=copy, to=made).ok


# ---- other ways round ----------------------------------------------------------------------------


def test_a_notch_raised_a_hair_at_a_time_is_found(notched):  # noqa: F811
    """Each step is within what is taken as the same level, and the sum of them is not."""
    project, name, made = notched
    _person, agent = clients(project)
    for _ in range(4):
        spec = project[made]
        agent.do('edit_specification', specification=made, derivation=name, breakpoints='\n'.join(
            f'{f}, {level.real * 10 ** 0.0009}'
            for f, level in zip(spec.abscissa, spec.ordinate[0], strict=True)))
    found = undone(project, name, made)
    assert found and {each.severity for each in found} == {'blocks'}


def test_a_specification_recorded_by_hand_as_made_of_nothing_is_found(notched):  # noqa: F811
    project, name, _made = notched
    _person, agent = clients(project)
    copy = agent.ask('project.duplicate', names=['Spec']).added[0]
    agent.do('add_derivation_step', derivation=name, stage='shape', operation='By hand',
             produced=copy)
    found = undone(project, name, copy)
    assert found and {each.severity for each in found} == {'blocks'}


def test_a_channel_nobody_measured_does_not_hide_the_notch(notched):  # noqa: F811
    project, name, _made = notched
    _person, agent = clients(project)
    again = agent.do('create_specification', name='Typed', derivation=name,
                     **{**FLAT, 'rows': '901Z+'}).added[-1]
    (found,) = undone(project, name, again)
    assert found.severity == 'blocks'
    assert 'cannot be checked' in found.finding and CONTROL in found.finding


def test_a_notch_recorded_before_its_levels_were_kept_is_read_from_what_it_made(notched):  # noqa: F811
    project, name, made = notched
    _person, agent = clients(project)
    for step in project[name]._steps:
        step['quality'] = [each for each in step.get('quality', ()) if 'notch_levels' not in each]
    again = typed(agent, name)
    assert any('where the notch held' in each.finding for each in undone(project, name, again))
    del project[made]
    assert any('cannot be checked' in each.finding for each in undone(project, name, again))


def test_a_copy_keeps_the_notch_in_a_saved_project(renamed_copy, tmp_path):
    project, _name, _made, copy = renamed_copy
    project.save(tmp_path / 'saved.hforge')
    agent = Client(type(project).open(tmp_path / 'saved.hforge'), 'Helper')
    refused_to(agent.op('scale_specification', specification=copy, decibels=12.0))


def test_what_a_person_issued_is_not_said_again(notched):  # noqa: F811
    project, name, _made = notched
    person, _agent = clients(project)
    made = typed(person, name)
    assert undone(project, name, made)
    accept_no_check(project)
    life = project['Life']
    for each in open_findings(project, project[name], life, life.events[0], made):
        if each.severity == 'blocks' and each.accepts:
            person.do('accept_derivation_finding', derivation=name, finding=each.finding,
                      by='A. Person', text='Seen')
    person.do('issue_derivation', derivation=name, specification=made, by='A. Person',
              with_open=True)
    assert {each['severity'] for each in project[name].issued['findings']
            if each['kind'] == KIND} == {'look'}
    said = person.do('start_derivation', environment='Life', event='Cruise', name='Next',
                     revises=name, steps_kept='all')
    assert said.ok and not undone(project, 'Next', made)


@pytest.fixture
def swept():
    """(project, profile, notched once, notched twice): a sine profile a person notched at 100 Hz
    and then at 40 Hz."""
    project = sine.service()
    profile, _ = sine.to_profile(project)
    person = Client(project)
    asked = {'how': 'hand', 'depth_db': 6.0, 'sides_db_per_octave': 60.0, 'why': 'Agreed',
             'derivation': 'Record'}
    once = person.do('notch_sine', source=profile, center_hz=100.0, width_hz=20.0, **asked).added[0]
    twice = person.do('notch_sine', source=once, center_hz=40.0, width_hz=8.0, **asked).added[0]
    return project, profile, once, twice


def of_sine(project, name):
    life = next(each for each in project.values() if isinstance(each, Environment))
    return [each for each in open_findings(project, project['Record'], life, life.events[0], name)
            if each.kind == KIND]


def test_a_sweep_of_the_profile_before_a_persons_notches_blocks_the_issue(swept):
    project, profile, once, twice = swept
    person, agent = clients(project)
    given = {'rate': '2 oct/min', 'sweeps': 1, 'derivation': 'Record'}
    for source, missing in ((profile, 2), (once, 1), (twice, 0)):
        made = agent.do('sweep_sine', source=source, **given).added[0]
        found = of_sine(project, made)
        assert len(found) == missing and {each.severity for each in found} <= {'blocks'}
        assert all('m/s² where the notch held' in each.finding for each in found)
        if source == profile:
            before = made
    # the person does the same step, in the place of the agent's
    person.do('sweep_sine', source=profile, **{**given, 'rate': '1 oct/min'})
    assert {each.severity for each in of_sine(project, before)} == {'look'}


def test_an_agent_raises_neither_of_two_sine_notches(swept):
    project, _profile, once, twice = swept
    _person, agent = clients(project)
    refused_to(agent.op('margin_sine', source=twice, margin_db=3.0, derivation='Record'))
    for each in (once, twice):
        refused_to(agent.ask('project.remove', names=[each]))
