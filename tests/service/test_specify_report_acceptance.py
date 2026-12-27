"""Accepting a drafted finding or chronology of a report: a person's act where the report draws on
a derivation, for an agent at every level, and otherwise as the levels say."""

from __future__ import annotations

import copy

import pytest

from hertzforge.core.report import Report
from hertzforge.service import agent_levels
from hertzforge.service.protocol import ProtocolError

from .specify_clients import Client
from .test_hand_edits import run
from .test_specify_shock import service, shaped

FINDING, CHRONOLOGY = 'project.accept_finding', 'project.accept_chronology'


@pytest.fixture
def derived():
    p = service()
    shaped(p)
    return p


def report(p, *blocks):
    p.add('Report', Report('Report', [{'kind': 'text', 'text': '## Results'}, *blocks]))
    p.report_features('Report', enable=('skeleton_sections', 'findings', 'run_sections'))
    run(p, 'project.report_finding', report='Report')


def draws(name):
    return {'kind': 'plot', 'source': name, 'mode': 'curves', 'caption': 'Drawn'}


@pytest.mark.parametrize('source', ['Release shock specification', 'Drop A', 'Record',
                                    '@any:ShockSpecification'])
@pytest.mark.parametrize('decision', ['accept', 'discard'])
def test_a_finding_of_a_derivation_is_a_persons_to_accept(derived, source, decision):
    report(derived, draws(source))
    given = {'report': 'Report', 'number': 'D-1', 'decision': decision}
    if decision == 'accept':
        given['fact'] = 'It rang'
    with pytest.raises(ProtocolError, match="a person's act") as refusal:
        run(derived, FINDING, 'helper', **given)
    assert refusal.value.reason == 'person_only' and 'Record rests on' in str(refusal.value)
    # a person's is asked nothing of the sort
    try:
        run(derived, FINDING, **given)
    except ProtocolError as said:
        assert 'no fact draft waiting' in str(said)


def test_a_chronology_of_a_derivations_runs_is_a_persons_to_accept(derived):
    report(derived)
    with pytest.raises(ProtocolError, match='the derivation Record rests on') as refusal:
        run(derived, CHRONOLOGY, 'helper', report='Report', text='Two drops.')
    assert refusal.value.reason == 'person_only'
    run(derived, CHRONOLOGY, report='Report', text='Two drops.')


def test_outside_a_derivation_the_level_decides():
    p = service()
    report(p, draws('Drop A'))
    run(p, CHRONOLOGY, 'helper', report='Report', text='Two drops.')
    with pytest.raises(ProtocolError, match='no fact draft waiting'):
        run(p, FINDING, 'helper', report='Report', number='D-1')
    for op in (FINDING, CHRONOLOGY):
        assert agent_levels.OPERATIONS[op] == agent_levels.PLAN


def test_a_report_of_something_else_is_no_derivations(derived):
    p = derived
    p.add('Bench', copy.deepcopy(p['Drop A']))
    report(p, draws('Bench'))
    with pytest.raises(ProtocolError, match='no fact draft waiting'):
        run(p, FINDING, 'helper', report='Report', number='D-1')


WRITTEN = {'approval': 'A. Person, material review board', 'status': 'closed', 'fact': 'It rang',
           'remove': True}


def entered(p, *blocks):
    """A report with the deviation D-1, entered by a person, who names who authorizes it."""
    report(p, *blocks)
    run(p, 'project.report_finding', report='Report', kind='deviation', fact='It moved')
    run(p, 'project.report_identity', source='Report', authorized='A. Person')


def register(p):
    return copy.deepcopy(vars(p['Report']))


@pytest.mark.parametrize('part', WRITTEN)
def test_what_a_finding_comes_to_is_a_persons_to_write(derived, part):
    entered(derived, draws('Drop A'))
    given = {'report': 'Report', 'number': 'D-1', part: WRITTEN[part]}
    held = register(derived)
    with pytest.raises(ProtocolError, match='Tell the person: ') as refusal:
        run(derived, 'project.report_finding', 'helper', **given)
    assert refusal.value.reason == 'person_only' and register(derived) == held
    # what it may have seen, it may still say
    run(derived, 'project.report_finding', 'helper', report='Report', number='D-1', cause='Loose')
    run(derived, 'project.report_finding', **given)
    assert register(derived) != held


def test_the_findings_do_not_go_with_their_section(derived):
    entered(derived, draws('Drop A'))
    blocks = derived['Report'].blocks
    at = next(k for k, block in enumerate(blocks) if block.get('findings'))
    given = {'name': 'Report', 'op': 'remove', 'at': at}
    answer = Client(derived, 'helper').ask('report.operate', **given)
    assert not answer.ok and answer.error['reason'] == 'person_only', answer.said
    assert derived['Report'].blocks[at].get('findings')
    assert Client(derived).ask('report.operate', **given).ok


def test_who_authorizes_a_derivations_report_is_a_persons_to_say(derived):
    entered(derived, draws('Drop A'))
    held = register(derived)
    for authorized in ('B. Person', ''):
        with pytest.raises(ProtocolError, match="a person's act") as refusal:
            run(derived, 'project.report_identity', 'helper', source='Report',
                authorized=authorized)
        assert refusal.value.reason == 'person_only' and register(derived) == held
    run(derived, 'project.report_identity', 'helper', source='Report', authorized='A. Person',
        number='R-1')
    run(derived, 'project.report_identity', source='Report', authorized='B. Person')
    assert derived['Report'].identity['authorized'] == ['B. Person']


def test_in_another_report_an_agent_writes_them_and_is_named():
    p = service()
    entered(p, draws('Drop A'))
    for part in ('approval', 'status'):
        run(p, 'project.report_finding', 'helper', report='Report', number='D-1',
            **{part: WRITTEN[part]})
    run(p, 'project.report_identity', 'helper', source='Report', authorized='B. Person')
    assert 'helper' in str(run(p, 'project.report_check', report='Report'))


@pytest.mark.parametrize('given', [{'op': 'remove'}, {'op': 'field', 'field': 'source',
                                                      'value': 'Bench'}])
def test_an_agent_does_not_take_a_report_off_its_derivation(derived, given):
    derived.add('Bench', copy.deepcopy(derived['Drop A']))
    entered(derived, draws('Release shock specification'))
    at = next(k for k, block in enumerate(derived['Report'].blocks) if block.get('source'))
    held = register(derived)
    answer = Client(derived, 'helper').ask('report.operate', name='Report', at=at, **given)
    assert not answer.ok and answer.error['reason'] == 'person_only', answer.said
    assert 'Tell the person: ' in answer.said and register(derived) == held
    assert Client(derived).ask('report.operate', name='Report', at=at, **given).ok


def test_an_agent_may_rearrange_a_derivations_report(derived):
    entered(derived, draws('Drop A'), draws('Release shock specification'))
    at = max(k for k, block in enumerate(derived['Report'].blocks) if block.get('source'))
    assert Client(derived, 'helper').ask('report.operate', name='Report', op='remove', at=at).ok


def test_what_an_agent_settled_before_is_no_persons_once_a_derivation_is_drawn_on(derived):
    from hertzforge.report import render_html
    from hertzforge.report.identity import issue_ready

    from .test_report_who import IDENTITY  # which reads this module

    p = derived
    p.add('Bench', copy.deepcopy(p['Drop A']))
    entered(p, draws('Bench'))
    for part in ('approval', 'status'):
        run(p, 'project.report_finding', 'helper', report='Report', number='D-1',
            **{part: WRITTEN[part]})
    run(p, 'project.report_identity', 'helper', source='Report', **IDENTITY, location='Building 1',
        authorized='B. Person')

    def said():
        return [each for each in p.report_check('Report') if 'no person has' in each]

    assert not said()
    p.report_features('Report', enable=('test_requirement', 'report_identity'))
    p['Report'].blocks.append(draws('Drop A'))
    held = register(p)
    lines = said()
    assert len(lines) == 3 and all('helper' in each for each in lines), lines
    page = render_html(p['Report'], p)
    assert not [each for each in lines if each not in page]
    with pytest.raises(ValueError, match='no person has'):
        issue_ready(p['Report'], p)
    assert register(p) == held                          # marked, and nothing taken away
    # a person settles each by clearing it and entering it
    run(p, 'project.report_identity', source='Report', authorized='')
    run(p, 'project.report_identity', source='Report', authorized='B. Person')
    assert len(said()) == 2


def said_in_flash(p, agent, **given):
    return Client(p, agent).op('report_flash', report='Report', **given)


@pytest.fixture
def flash():
    """A flash report that draws on no derivation, with a person's opinion and an agent's."""
    p = service()
    report(p, draws('Drop A'))
    p.report_features('Report', enable=('test_requirement', 'report_identity', 'flash_report'))
    assert said_in_flash(p, None, opinions='EF: sound', condition='No damage').ok
    assert said_in_flash(p, 'helper', opinions='EF: sound; me: loose').ok
    return p


def opinions(p):
    return [(each['by'], each['text']) for each in p['Report'].identity['flash']['opinions']]


@pytest.mark.parametrize('given', [
    {'opinions': 'me: loose'}, {'opinions': 'EF: unsound; me: loose'},
    {'opinions': 'GH: sound'}, {'condition': 'Cracked'}])
def test_an_agent_does_not_drop_or_alter_what_a_person_entered(flash, given):
    held = register(flash)
    answer = said_in_flash(flash, 'helper', **given)
    assert not answer.ok and answer.error['reason'] == 'person_only', answer.said
    assert 'Tell the person: ' in answer.said and register(flash) == held
    assert said_in_flash(flash, None, **given).ok


def test_an_agent_changes_its_own_entry_and_a_person_any(flash):
    (_, (mine, _text)) = opinions(flash)
    assert said_in_flash(flash, 'helper', opinions='EF: sound; me: tight').ok
    assert opinions(flash) == [('EF', 'sound'), (mine, 'tight')]
    assert said_in_flash(flash, 'helper', opinions='EF: sound', next_steps='Review').ok
    assert opinions(flash) == [('EF', 'sound')]
    assert said_in_flash(flash, 'helper', opinions='EF: sound; me: loose').ok
    assert said_in_flash(flash, None, opinions='GH: sound').ok
    assert opinions(flash) == [('GH', 'sound')]


@pytest.mark.parametrize('given', [
    {'fact': 'It did not'}, {'approval': 'B. Person'}, {'status': 'open'}, {'remove': True}])
def test_nor_what_a_person_wrote_of_a_finding_or_named(given):
    p = service()
    entered(p, draws('Drop A'))
    asked = {'report': 'Report', 'number': 'D-1'}
    run(p, 'project.report_finding', **asked, fact='It moved', approval='A. Person',
        status='closed')
    helper, held = Client(p, 'helper'), register(p)
    for answer in (helper.op('report_finding', **asked, **given),
                   helper.op('report_identity', source='Report', authorized='B. Person')):
        assert not answer.ok and answer.error['reason'] == 'person_only', answer.said
    assert register(p) == held
    assert helper.op('report_finding', **asked, cause='Loose').ok
    assert Client(p).op('report_finding', **asked, **given).ok


def removed(p, agent):
    return Client(p, agent).ask('project.remove', names=['Report'])


def only_named(p):
    run(p, 'project.report_identity', source='Report', authorized='A. Person')


def only_edited(p):
    assert Client(p).ask('report.operate', name='Report', op='text', at=0, value='Mine').ok


def written_by_nobody(p):
    p.report_finding('Report', kind='deviation', fact='It moved')


@pytest.mark.parametrize('did', [only_named, only_edited, written_by_nobody])
def test_an_agent_does_not_delete_a_report_that_holds_what_a_person_did(did):
    p = service()
    report(p, draws('Drop A'))
    did(p)
    held = register(p)
    answer = removed(p, 'helper')
    assert not answer.ok and answer.error['reason'] == 'person_only', answer.said
    assert 'Tell the person: ' in answer.said and register(p) == held
    assert removed(p, None).ok and 'Report' not in p


def test_an_agent_deletes_a_report_of_its_own():
    p = service()
    report(p, draws('Drop A'))
    helper = Client(p, 'helper')
    assert helper.op('report_finding', report='Report', kind='deviation', fact='It moved').ok
    assert helper.op('report_identity', source='Report', authorized='B. Person').ok
    assert helper.ask('report.operate', name='Report', op='text', at=0, value='Mine').ok
    assert removed(p, 'helper').ok and 'Report' not in p


def test_an_entry_recorded_as_nobodys_is_held_as_a_persons():
    p = service()
    report(p, draws('Drop A'))
    p.report_features('Report', enable=('test_requirement', 'report_identity', 'flash_report'))
    p.report_finding('Report', kind='deviation', fact='It moved', status='open')
    p.report_identity('Report', authorized=['A. Person'])
    p.report_flash('Report', opinions=[('EF', 'sound')])
    p.accept_chronology('Report', 'Two drops.')
    held, helper = register(p), Client(p, 'helper')
    for op, given in (('report_finding', {'number': 'D-2', 'fact': 'It did not'}),
                      ('report_finding', {'number': 'D-2', 'status': 'closed'}),
                      ('report_finding', {'number': 'D-2', 'remove': True}),
                      ('report_flash', {'opinions': 'EF: unsound'}),
                      ('accept_chronology', {'text': 'Three drops.'})):
        answer = helper.op(op, report='Report', **given)
        assert not answer.ok and answer.error['reason'] == 'person_only', (op, given, answer.said)
        assert 'who wrote it is not recorded' in answer.said
    answer = helper.op('report_identity', source='Report', authorized='B. Person')
    assert not answer.ok and answer.error['reason'] == 'person_only', answer.said
    assert register(p) == held
    assert helper.op('report_finding', report='Report', number='D-2', cause='Loose').ok
    assert Client(p).op('report_finding', report='Report', number='D-2', fact='It did not').ok


#: what the panel sends: every feature, each on or off
def features(p, agent, *off):
    from hertzforge.report.features import FEATURES, enabled

    on = set(enabled(p['Report'])) - set(off)
    return Client(p, agent).op('report_features', source='Report',
                               **{key: key in on for key in FEATURES})


def page(p):
    from hertzforge import SI
    from hertzforge.report import _report_payload

    return ' '.join(str(block.get('html', '')) for block in
                    _report_payload(p['Report'], p, SI)['blocks'])


def with_sections(p):
    """A flash report that draws on a derivation, a person's entries under each of its features."""
    entered(p, draws('Drop A'))
    p.report_features('Report', enable=('test_requirement', 'report_identity', 'flash_report'))
    assert said_in_flash(p, None, condition='No damage').ok


OFF = {'flash_report': 'condition on release', 'findings': 'D-2, its fact',
       'report_identity': 'A. Person, named', 'skeleton_sections': 'D-2, its fact'}


@pytest.mark.parametrize('feature', OFF)
def test_an_agent_does_not_turn_off_a_section_a_person_entered_something_in(derived, feature):
    from hertzforge.report.features import FEATURES

    with_sections(derived)
    held = register(derived)
    answer = features(derived, 'helper', feature)
    assert not answer.ok and answer.error['reason'] == 'person_only', answer.said
    # what needs it goes with it, and the refusal names each
    assert FEATURES['findings' if feature == 'skeleton_sections' else feature].title in answer.said
    assert OFF[feature].lower() in answer.said.lower() and 'Tell the person: ' in answer.said
    assert register(derived) == held
    assert features(derived, None, feature).ok
    answer = Client(derived, 'helper').op('report_features', source='Report', preset='default')
    assert feature != 'flash_report' or not answer.ok


def test_an_agent_turns_off_an_empty_section_and_one_of_its_own(derived):
    p = derived
    p.add('Report', Report('Report', [draws('Drop A')]))
    p.report_features('Report', enable=('skeleton_sections', 'findings', 'report_identity'))
    assert features(p, 'helper', 'report_identity').ok
    p.report_features('Report', enable=('report_identity',))
    assert Client(p, 'helper').op('report_finding', report='Report', kind='deviation',
                                  cause='Loose').ok
    assert features(p, 'helper', 'findings').ok
    # one a person has entered in is told from it
    p.report_features('Report', enable=('findings',))
    assert Client(p).op('report_finding', report='Report', number='D-1', effect='None').ok
    assert not features(p, 'helper', 'findings').ok


def test_the_page_says_a_section_a_person_turned_off(derived):
    entered(derived, draws('Drop A'))
    said = 'Findings register turned off at the station, not named'
    assert features(derived, None, 'run_sections').ok and 'turned off' not in page(derived)
    assert features(derived, None, 'findings').ok
    check = Client(derived).op('report_check', report='Report')
    assert said in page(derived) and said in check.said
    derived.report_features('Report', enable=('findings',))
    assert said not in page(derived)


def test_a_report_with_a_persons_entries_is_not_made_again_without_them(derived):
    entered(derived, draws('Drop A'))
    held = register(derived)
    helper = Client(derived, 'helper')
    answer = removed(derived, 'helper')
    assert not answer.ok and answer.error['reason'] == 'person_only', answer.said
    again = helper.ask('report.generate', template='specify', name='Report')
    assert derived['Report'].identity == held['_identity'], again.said
    assert derived['Report'].blocks == held['blocks']


SAID = 'Authorized by: A. Person. D-1 is closed and approved.'
MARK = 'Written by an agent, helper'


def writes(p, agent, at=0, value=SAID, **given):
    return Client(p, agent).ask('report.operate', name='Report', at=at, value=value,
                                **{'op': 'text', **given})


@pytest.mark.parametrize('skeleton', [True, False])
def test_the_page_marks_what_an_agent_wrote(derived, skeleton):
    p = derived
    report(p, draws('Drop A'))
    if not skeleton:
        p.report_features('Report', preset='default')
    assert MARK not in page(p)
    assert writes(p, 'helper').ok
    assert SAID in page(p) and page(p).count(MARK) == 1
    # with the block, wherever it goes, and not with its number
    assert Client(p, 'helper').ask('report.operate', name='Report', op='move', **{
        'from': 0, 'to': 2}).ok
    assert page(p).count(MARK) == 1
    assert writes(p, 'helper', op='field', field='caption', value='Approved').ok
    assert page(p).count('Caption written by an agent, helper') == 1
    # a person who writes the same words makes them theirs; an agent who does, does not
    assert writes(p, None, at=1).ok and MARK not in page(p)
    assert writes(p, 'helper', at=1).ok and MARK not in page(p)


def test_a_section_an_agent_wrote_is_marked_and_no_approval(derived):
    from hertzforge.report.identity import FIELDS, identify, issue_ready
    from hertzforge.report.persons import unsettled

    p = derived
    entered(p, draws('Drop A'))
    p.report_features('Report', enable=('report_identity',), disable=('findings',))
    at = next(k for k, block in enumerate(p['Report'].blocks)
              if block.get('section') == 'deviations')
    waits = '9. Deviations, Anomalies and Nonconformances: written by an agent, helper'
    assert writes(p, 'helper', at=at).ok
    assert MARK in page(p) and any(waits in line for line in unsettled(p['Report'], p))
    # only that there were none is no approval
    assert writes(p, 'helper', at=at, value='No deviations.').ok
    assert not unsettled(p['Report'], p)
    assert writes(p, 'helper', at=at).ok
    identify(p['Report'], **{field.key: ['A. Person'] if field.key == 'authorized' else 'x'
                             for field in FIELDS})
    with pytest.raises(ValueError, match='written by an agent, helper'):
        issue_ready(p['Report'], p)
    assert writes(p, None, at=at).ok and not unsettled(p['Report'], p)


def test_an_issued_page_keeps_the_marks_it_was_issued_with(derived):
    from hertzforge.report.identity import mark_issued

    p = derived
    report(p, draws('Drop A'))
    assert writes(p, 'helper').ok
    mark_issued(p['Report'], 'issued', p)
    del p['Record']
    assert MARK in page(p)
    q = service()
    report(q, draws('Drop A'))
    assert writes(q, 'helper').ok
    mark_issued(q['Report'], 'issued', q)
    shaped(q)
    assert MARK not in page(q)


@pytest.mark.parametrize('part', [{'cause': 'Loose bolt'}, {'effect': 'None'}, {'run': '7'},
                                  {'low': 20.0, 'high': 40.0}])
def test_an_agent_writes_a_part_nobody_has_and_changes_its_own(derived, part):
    p = derived
    entered(p, draws('Drop A'))
    asked = {'report': 'Report', 'number': 'D-2'}
    other = {key: 'Other' if isinstance(value, str) else value + 1 for key, value in part.items()}
    helper = Client(p, 'helper')
    assert helper.op('report_finding', **asked, **part).ok
    assert helper.op('report_finding', **asked, **other).ok
    assert Client(p).op('report_finding', **asked, **part).ok
    held = register(p)
    answer = helper.op('report_finding', **asked, **other)
    assert not answer.ok and answer.error['reason'] == 'person_only', answer.said
    assert register(p) == held
    # sent again as it stands, it stays the person's
    assert helper.op('report_finding', **asked, **part).ok
    label = 'Band' if 'low' in part else next(iter(part)).capitalize()
    check = Client(p).op('report_check', report='Report')
    assert f'{label} written at the station, not named' in check.said
