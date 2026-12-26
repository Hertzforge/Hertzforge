"""A series no person signed holds an agent, and an agent takes nothing out of its hold.

Every route is tried as the shell and an agent take it, through a connection, at each level an
agent can have; and by a person, who may."""

from __future__ import annotations

import asyncio
import copy

import pytest

from hertzforge.core.brought_in import waits
from hertzforge.core.data import HARDWARE
from hertzforge.core.environment import content_hash
from hertzforge.core.tailored import _says, _series
from hertzforge.core.test_series import TestSeries
from hertzforge.service import acting, agent_levels, hand_edits, projects, series_hold, signatures
from hertzforge.service import ops_specify_tailor as ops
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS, Connection, Service

from .specify_clients import Client
from .test_specify_brought_in import signed as signed_series
from .test_specify_tailor import project, series_of, sign, tailored  # noqa: F401 (a fixture)

LEVELS = [level for level in agent_levels.NAMES if level > agent_levels.OBSERVE]


@pytest.fixture
def draft(project):  # noqa: F811
    """The specification issued and tested by a series nobody signed."""
    series_of(project)
    return project


def connected(project, agent, call):  # noqa: F811
    """What `call(connection)` answers for the agent of a level, or for a person (None)."""
    async def one():
        connection = Connection(Service(workers=1), None)
        connection.project = projects.OpenProject(project)
        connection._asker = lambda: None if agent is None else acting.Agent('Helper', agent)
        connection.agent = None if agent is None else acting.Agent('Helper', agent)
        try:
            return await call(connection)
        finally:
            connection.service.close()
    return asyncio.run(one())


def op(op_id, **params):
    return lambda connection: connection.project_op({'op': op_id, 'params': params})


def method(called, **params):
    return lambda connection: connection.project_request(called, params)


def state(project):  # noqa: F811
    return ({name: content_hash(obj) for name, obj in project.items()}, list(project.journal),
            copy.deepcopy(project.object_groups))


#: each way to take what a series holds out of it, and what the refusal says of it
ROUTES = {
    'the test removed': (op('project.remove_series_test', series='Series', test='Spec'),
                         'the test Spec'),
    'the series removed': (method('project.remove', names=['Series']), 'the series Series'),
    'the series removed in company': (method('project.remove', names=['Policy', 'Series']),
                                      'the series Series')}


@pytest.mark.parametrize('level', LEVELS)
@pytest.mark.parametrize('route', ROUTES)
def test_an_agent_of_any_level_takes_nothing_out(draft, route, level):
    call, what = ROUTES[route]
    before = state(draft)
    with pytest.raises(ProtocolError) as refused:
        connected(draft, level, call)
    assert refused.value.reason == 'person_only'
    assert what in str(refused.value) and 'agent "Helper" may not' in str(refused.value)
    assert state(draft) == before
    with pytest.raises(ProtocolError, match='does not tailor'):
        tailored(draft, 'Helper', policy='Policy')


NONE_HOLDS = 'no signed test series holds this specification'


@pytest.mark.parametrize('route', ROUTES)
def test_a_person_may_and_an_agent_still_tailors_nothing_unsigned(draft, route):
    call, _what = ROUTES[route]
    if 'company' in route:
        call = method('project.remove', names=['Series'])
    connected(draft, None, call)
    if 'Series' in draft:
        said = draft['Series'].chosen[-1]
        assert (said['operation'], said['test']) == ('project.remove_series_test', 'Spec')
        assert {each['by'] for each in said['chosen'].values()} == {'person'}
    else:
        assert 'remove' in draft.journal[-1] and 'Series' in draft.journal[-1]
    before = state(draft)
    with pytest.raises(ProtocolError, match=NONE_HOLDS) as refused:
        tailored(draft, 'Helper', policy='Policy')
    assert refused.value.reason == 'person_only' and state(draft) == before
    assert tailored(draft, policy='Policy')[0]


def of_another(series):
    """The signed series of another specification than the one here."""
    for each in (series.tests[0]['specification'], series.tests[0]['derivation']):
        each['sha256'] = '0' * 64
    series.signatures[0]['tests'][0].update(specification='0' * 64, derivation='0' * 64)


@pytest.mark.parametrize('level', LEVELS)
def test_an_agent_tailors_only_where_a_signed_series_holds_the_specification(
        project, level):  # noqa: F811
    """No series at all, then one signed for another specification, then one that has it."""
    from .test_specify_tailor import LIMITS

    call = op(ops.TAILOR, derivation='Record', article_model='Bracket', policy='Policy',
              limits=LIMITS)
    for signed in (False, True):
        if signed:
            series_of(project)
            sign(project, 'before_measuring', policy='Policy')
            of_another(project['Series'])
            assert series_hold.unsigned(project) == {}
        before = state(project)
        with pytest.raises(ProtocolError) as refused:
            connected(project, level, call)
        assert refused.value.reason == 'person_only' and NONE_HOLDS in str(refused.value)
        assert state(project) == before
        if signed:
            project.remove('Series')
    series_of(project)
    sign(project, 'before_measuring', policy='Policy')
    connected(project, level, call)


def renamed(name):
    def go(p):
        connected(p, agent_levels.RUN, method('project.rename', name=name, to='Other'))
    return go


def copied_life(p):
    connected(p, agent_levels.RUN, method('project.duplicate', names=['Life']))
    (life,) = [name for name in p if name.startswith('Life') and name != 'Life']
    connected(p, agent_levels.RUN, op('project.start_derivation', environment=life,
                                      event='Cruise', name='Aside'))


def copied_event(p):
    connected(p, agent_levels.RUN, op('project.add_environment_event', environment='Life',
                                      event='Cruise Again', kind='random', duration_s=60.0))
    connected(p, agent_levels.RUN, op('project.start_derivation', environment='Life',
                                      event='Cruise Again', name='Aside'))


def new_life(p):
    connected(p, agent_levels.RUN, op('project.new_environment', name='Mine'))
    connected(p, agent_levels.RUN, op('project.add_environment_event', environment='Mine',
                                      event='E', kind='random', duration_s=60.0))
    connected(p, agent_levels.RUN, op('project.start_derivation', environment='Mine',
                                      event='E', name='Aside'))


@pytest.mark.parametrize('name', ['Life', 'Series', 'Spec', 'Record'])
def test_a_new_name_holds_as_the_old_one_did(draft, name):
    if name in ('Series',):
        renamed(name)(draft)
    else:
        draft.rename(name, 'Other')
    with pytest.raises(ProtocolError, match='does not tailor'):
        tailored(draft, 'Helper', policy='Policy',
                 derivation='Other' if name == 'Record' else 'Record')


@pytest.mark.parametrize('way', [copied_life, copied_event, new_life])
@pytest.mark.parametrize('copy_of', [True, False])
def test_a_copy_tailored_elsewhere_is_held_too(draft, way, copy_of):
    """The specification copied to an object of its own, and or derived anew a little otherwise, and
    tailored in a derivation of another life or event."""
    way(draft)
    if copy_of:
        connected(draft, agent_levels.RUN, method('project.duplicate', names=['Spec']))
        (name,) = [each for each in draft if each.startswith('Spec') and each != 'Spec']
        connected(draft, agent_levels.RUN, op('project.scale_specification', specification=name,
                                              decibels=0.5, derivation='Aside'))
    else:
        connected(draft, agent_levels.RUN, op(
            'project.derive_specification', source='Flight 1', more='Flight 2', margin_db=0.1,
            derivation='Aside'))
    name = draft['Aside'].steps[-1]['produced'][0]['name']
    draft['Bracket'].header['provenance']['source'] = HARDWARE
    before = state(draft)
    with pytest.raises(ProtocolError, match=NONE_HOLDS) as refused:
        connected(draft, agent_levels.RUN, op(
            ops.ATTACH, specification=name, article_model='Bracket', policy='Policy',
            derivation='Aside'))
    assert refused.value.reason == 'person_only' and state(draft) == before
    assert 'A person signs a series that tests it before measuring' in str(refused.value)
    # a person may
    connected(draft, None, op(ops.ATTACH, specification=name, article_model='Bracket',
                              policy='Policy', derivation='Aside'))


def files_of(project, *names):  # noqa: F811
    return connected(project, None, method('project.drag_out', names=list(names)))['paths']


@pytest.mark.parametrize('signed', [False, True])
def test_what_is_held_goes_to_another_project_by_its_content(draft, signed):
    """Exported and imported: held there where a person confirms the signed series and the policy
    an agent brought, and by no draft that comes along."""
    from hertzforge import Project

    if signed:
        sign(draft, 'before_measuring', policy='Policy')
    there = Project('Second')
    names = ('Life', 'Record', 'Spec', 'Flight 1', 'Flight 2', 'Bracket', 'Policy')
    for name, path in zip(names, files_of(draft, *names), strict=True):
        before = set(there)
        connected(there, agent_levels.RUN, method('project.import', path=path))
        (added,) = set(there) - before
        if added != name:
            there.rename(added, name)
        if waits(there[name]):
            connected(there, None, op('project.confirm_brought_in', object=name, by='A. Person'))
    with pytest.raises(ProtocolError, match=NONE_HOLDS):
        tailored(there, 'Helper', policy='Policy')
    (path,) = files_of(draft, 'Series')
    if signed:
        before = set(there)
        connected(there, agent_levels.RUN, method('project.import', path=path))
        with pytest.raises(ProtocolError, match='not confirmed at this station'):
            tailored(there, 'Helper', policy='Policy')
        (name,) = set(there) - before
        connected(there, None, op('project.confirm_brought_in', object=name, by='A. Person'))
    else:
        connected(there, None, method('project.import', path=path))
    if signed:
        assert tailored(there, 'Helper', policy='Policy')[0]
    else:
        with pytest.raises(ProtocolError, match='does not tailor'):
            tailored(there, 'Helper', policy='Policy')
        assert tailored(there, policy='Policy')[0]


@pytest.mark.parametrize('way', ['a copy', 'an import'])
def test_the_same_content_beside_a_draft_names_the_series_that_has_it(draft, way):
    """Under another name, in a derivation of a life of the agent's own."""
    new_life(draft)
    draft['Bracket'].header['provenance']['source'] = HARDWARE
    before = set(draft)
    if way == 'a copy':
        connected(draft, agent_levels.RUN, method('project.duplicate', names=['Spec']))
    else:
        connected(draft, agent_levels.RUN, method('project.import', path=files_of(
            draft, 'Spec')[0]))
    (name,) = set(draft) - before
    connected(draft, agent_levels.RUN, op('project.scale_specification', specification=name,
                                          decibels=0.0, derivation='Aside'))
    made = draft['Aside'].steps[-1]['produced'][-1]['name']
    held = state(draft)
    with pytest.raises(ProtocolError, match=NONE_HOLDS) as refused:
        connected(draft, agent_levels.RUN, op(
            ops.ATTACH, specification=made, article_model='Bracket', policy='Policy',
            derivation='Aside'))
    assert refused.value.reason == 'person_only' and state(draft) == held
    assert 'Series, test Spec, has it and is not signed before measuring: it was never signed' \
        in str(refused.value)
    # outside every derivation there is nothing an agent may tailor in
    with pytest.raises(ProtocolError):
        connected(draft, agent_levels.RUN, op(
            ops.NOTCHES, specification=name, article_model='Bracket', policy='Policy',
            limits='102Z+: 1.0'))
    assert state(draft) == held


@pytest.mark.parametrize('names', [['Life'], ['Record'], ['Policy'], ['Bracket', 'Spec']])
def test_an_agent_takes_nothing_the_series_holds_to_a_file_without_it(draft, names):
    with pytest.raises(ProtocolError, match='without the series Series'):
        connected(draft, agent_levels.RUN, method('project.drag_out', names=names))
    assert connected(draft, None, method('project.drag_out', names=names))['paths']
    assert connected(draft, agent_levels.RUN, method('project.drag_out', project=True))['paths']


def test_an_agent_saves_no_held_object_by_itself(draft, tmp_path):
    given = {'object': 'Spec', 'format': 'hforge', 'path': str(tmp_path / 'spec.hforge')}
    with pytest.raises(ProtocolError, match='without the series Series'):
        connected(draft, agent_levels.RUN, op('project.save_as', **given))
    assert not list(tmp_path.iterdir())
    connected(draft, None, op('project.save_as', **given))
    assert list(tmp_path.iterdir())


def test_a_signed_series_is_held_by_its_signature(draft):
    sign(draft, 'before_measuring', policy='Policy')
    assert series_hold.unsigned(draft) == {}
    with pytest.raises(ProtocolError, match='leave a signature not standing'):
        connected(draft, agent_levels.PLAN, ROUTES['the test removed'][0])
    assert len(draft['Series'].tests) == 1


#: what each operation that takes a series may do to its hold
TAKES_OUT = {'project.remove_series_test'}
KEEPS = {'project.add_series_test', 'project.edit_series_test', 'project.set_series_terms',
         'project.build_series_envelope'}


def test_every_operation_that_changes_a_series_is_sorted():
    of_series = {each.id for each in OPERATIONS if each.edits and any(
        param.options_from == 'objects:test_series' for param in each.params)}
    assert of_series == TAKES_OUT | KEEPS | {'project.sign_test_series'}
    assert agent_levels.OPERATIONS['project.sign_test_series'] is agent_levels.PERSON_ONLY


def test_whatever_an_operation_does_the_hold_is_looked_at_after(draft):
    """One nobody thought of, which empties the series, is refused and put back."""
    def empties(p, _params):
        p['Series'].tests.clear()
        return []

    before = state(draft)
    with pytest.raises(ProtocolError, match='takes the test of Cruise out of the series'):
        acting.running_as('Helper', hand_edits.running, 'Any', {}, empties, draft, {})
    assert state(draft) == before
    acting.running_as(None, hand_edits.running, 'Any', {}, empties, draft, {})
    assert draft['Series'].tests == []


# ---- a series that is signed ----------------------------------------------------------------


@pytest.fixture
def three():
    """A series of three tests, signed before measuring."""
    made = signed_series()
    person = Client(made)
    for name in ('Second', 'Third'):
        assert person.ask('op.run', op='project.add_series_test', void_signatures=True, params={
            'series': 'Series', 'specification': 'Spec', 'name': name}).ok
    person.do('sign_test_series', series='Series', phase='before_measuring', by='A. Person')
    assert series_hold.unsigned_first(made, made['Series']) == ''
    return made


WAYS = [('remove_series_test', {'test': 'Second'},
         'Second was signed before measuring and is not in the series now'),
        ('edit_series_test', {'test': 'Third', 'before': 'Spec'},
         'its tests are not in the order signed before measuring'),
        ('edit_series_test', {'test': 'Second', 'note': 'x', 'axis': 'Lateral'},
         'what was said of Second changed')]


@pytest.mark.parametrize(('way', 'params', 'why'), WAYS)
def test_a_signed_test_gone_moved_or_changed_leaves_the_series_not_signed(three, way, params, why):
    before = three['Series'].as_dict()
    for level in LEVELS:
        answer = Client(three, 'Helper', level).op(way, series='Series', **params)
        assert not answer.ok and answer.error['reason'] == 'person_only' and why in answer.said
        assert three['Series'].as_dict() == before
    person = Client(three)
    asked = {'op': f'project.{way}', 'params': {'series': 'Series', **params}}
    assert why in person.ask('op.run', **asked).said
    assert three['Series'].as_dict() == before, 'asked first'
    answer = person.ask('op.run', **asked, void_signatures=True)
    assert answer.ok and why in answer.said, answer.said
    assert why in series_hold.unsigned_first(three, three['Series'])
    assert why in person.do('test_series', series='Series').said


def test_the_last_test_of_a_signed_series_is_a_persons_to_take_out():
    made = signed_series()
    for level in LEVELS:
        answer = Client(made, 'Helper', level).op('remove_series_test', series='Series', test='Spec')
        assert not answer.ok and len(made['Series'].tests) == 1


def test_a_signature_on_the_tailored_setups_covers_every_test_signed():
    tests = [{'name': name, 'said': 's', 'specification': 'a', 'derivation': 'b', 'controls': [],
              'article_model': None, 'level': None} for name in ('One', 'Two')]
    series = TestSeries('Life')
    held = {'policy': None, 'envelope': None, 'terms': dict(series.terms), 'tests': tests}
    series.signatures.append({'phase': 'tailored_setups', 'by': 'A', 'at': '', 'text': '', **held})
    series._covers = lambda phase, only=None: {**held, 'tests': now}
    now = tests
    assert series.changed_since('tailored_setups') == []
    series.tests = [{'name': 'One'}]
    now = tests[:1]
    assert series.changed_since('tailored_setups') == [
        'Two was signed on the tailored setups and is not in the series now']


# ---- both signatures under one name -----------------------------------------------------------


ONE_NAME = 'second signature is under the name of its first, A. Person, and its policy asks for two'


@pytest.fixture
def one_name(draft):
    """The series signed twice by two people, with the second name made the first's, as a file
    brought in may have it: every hash in it is still right."""
    sign(draft, 'before_measuring', policy='Policy')
    sign(draft, 'tailored_setups')
    assert draft['Series'].covered(draft, 'Spec') and series_hold.unsigned(draft) == {}
    held = draft['Series'].as_dict()
    held['signatures'][-1]['by'] = 'A. Person'
    draft['Series'] = TestSeries.from_dict(held)
    return draft


def test_a_series_signed_twice_by_one_name_is_unsigned_wherever_it_is_asked(one_name):
    series = one_name['Series']
    assert ONE_NAME in series_hold.unsigned_first(one_name, series)
    assert series_hold.unsigned(one_name) == {'Series': series}
    why, signed = series_hold.not_held(one_name, content_hash(one_name['Spec']), lambda _name: '')
    assert ONE_NAME in why and signed == []
    assert signatures.standing(one_name) == {}
    record = one_name['Record']
    assert [each[2] for each in ops._unsigned(one_name, record)] == [
        series_hold.unsigned_first(one_name, series)]
    (said,) = [each for each in _series(one_name, record) if each['name'] == 'Series']
    assert said['signed'] == []
    assert not series.covered(one_name, 'Spec')


@pytest.mark.parametrize('level', LEVELS)
def test_an_agent_does_not_tailor_under_a_series_signed_twice_by_one_name(one_name, level):
    from .test_specify_tailor import LIMITS

    call = op(ops.TAILOR, derivation='Record', article_model='Bracket', policy='Policy',
              limits=LIMITS)
    before = state(one_name)
    with pytest.raises(ProtocolError, match=ONE_NAME) as refused:
        connected(one_name, level, call)
    assert refused.value.reason == 'person_only' and state(one_name) == before
    # another person gives the second, and it goes
    sign(one_name, 'tailored_setups')
    connected(one_name, level, call)


def test_a_series_signed_twice_by_one_name_says_so_where_it_is_shown(one_name):
    said = Client(one_name).do('test_series', series='Series').said
    assert f'It does not count: its {ONE_NAME}' in said and 'Not covered' in said


def test_taking_out_the_policy_that_lets_one_person_sign_asks_first(draft):
    from hertzforge.core.tailoring_policy import TailoringPolicy

    draft['Policy'] = TailoringPolicy.from_dict(
        {**draft['Policy'].as_dict(), 'two_people': 'not_required'})
    for phase in ('before_measuring', 'tailored_setups'):
        sign(draft, phase, by='A. Person', policy='Policy')
    before = signatures.standing(draft)
    (held,) = before.values()
    assert set(held[2]) == {'before_measuring', 'tailored_setups'}
    said = _says({'article': {'design': 'Bracket', 'object': 'Bracket'}, 'policies': [],
                  'outside': [], 'inside': True, 'series': _series(draft, draft['Record'])}, [])
    assert 'both signatures of Series are by the same person' in said
    draft.remove('Policy')
    gone = signatures.lost(before, draft)
    assert len(gone) == 2 and all('is not in the project' in each for each in gone)
