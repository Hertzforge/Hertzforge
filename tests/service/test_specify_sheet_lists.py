"""What a specification sheet lists after its one page: the sentences of the findings it rests on, as
they stood when it was issued. Every matrix here is simulated."""

from __future__ import annotations

import copy

import pytest
from issue_checks import accept_no_check

from hertzforge.core import assumptions, system_data
from hertzforge.core.derivation import DerivationRecord
from hertzforge.report import derivation as told
from hertzforge.report import sheet_lists, system_lines

from .specify_states import ask, done, state
from .test_specify_allowance import along, checked, looks
from .test_specify_mimo import GAUGES
from .test_specify_modal_map import made
from .test_specify_single_axis import _flown, flown, still_open  # noqa: F401  (fixtures)

BIAS = 'The error of a map is a bias of one structure'
UNCHECKED = 'No lab test checked the map at the component'


def issue(p, name, where):
    accept_no_check(p)
    done(p, 'issue_derivation', with_open=True, specification=name, by='A. Person', **where)


def text(p, name):
    """The sheet of an issued specification, its blocks' texts."""
    return [each.get('text', '') for each in told.sheet_report(p, name).blocks]


def listed(p, name, heading=sheet_lists.HEADING):
    """The lines under a heading of the lists."""
    (block,) = [each for each in text(p, name) if f'### {heading}\n' in each]
    after = block.split(f'### {heading}\n')[1].split('\n### ')[0]
    return [each for each in after.splitlines() if each.startswith('- ')]


def line_with(lines, words):
    (line,) = [each for each in lines if words in each]
    return line


@pytest.fixture(scope='module')
def _limited(_flown):  # noqa: F811
    """A limit of one axis and its profile, over a map whose check missed what was allowed."""
    p = copy.deepcopy(_flown)
    checked(p)
    return p, *along(p)


@pytest.fixture
def limited(_limited):
    return copy.deepcopy(_limited)


def test_the_sentence_of_an_open_look_is_on_the_sheet_and_the_signature_is_under_it(limited):
    p, name, where = limited
    (look,) = looks(p)
    issue(p, name, where)
    assert look.sheet in [each['sheet'] for each in p[where['derivation']].issued['assumptions']
                          if each['accepted'] is None and not each['derivation']]
    lines = listed(p, name)
    assert len(lines) == len(set(lines)) and 'Accepted' not in line_with(lines, BIAS)
    # the one page says how many there are and that they are signed for, and is signed after them
    blocks = told.sheet_report(p, name).blocks
    assert f'| Assumptions | {len(lines)}, on the page after, which the signature covers |' in \
        blocks[0]['text']
    assert [bool(each.get('sign')) for each in blocks] == [False] * (len(blocks) - 1) + [True]
    assert blocks[-1]['new_page'] and BIAS in blocks[-1]['text']


def test_an_accepted_one_is_there_with_who_accepted_it_and_why(limited):
    p, name, where = limited
    (look,) = looks(p)
    p[where['derivation']].accept(look.finding, 'B. Person', 'The band has no mode.')
    issue(p, name, where)
    line = line_with(listed(p, name), BIAS)
    assert 'Accepted by `B. Person`, 20' in line and line.endswith(': `The band has no mode.`')


def test_a_sentence_of_several_records_is_one_line_that_counts_them(limited):
    p, name, where = limited
    issue(p, name, where)
    held = [each for each in p[where['derivation']].issued['assumptions']
            if each['kind'] == 'axis_way']
    assert len(held) == 2 and held[0]['sheet'] == held[1]['sheet']
    line = line_with(listed(p, name), 'is the envelope over the interface points')
    assert line.endswith('Of 2 records: `Table at Box`, `Run 2 at Box`.')
    # two that differ in their numbers are two lines, each with the record it is of
    turned = [each for each in listed(p, name) if 'the three rotations carry' in each]
    assert [each.rpartition(' Of ')[2] for each in turned] == ['`Table at Box`.', '`Run 2 at Box`.']


def test_what_a_derivation_below_found_is_there_with_whichever_acceptance_it_has(limited):
    p, name, where = limited
    below = 'Cruise at Box Derivation'
    for given in ('', 'here', 'there'):
        q = copy.deepcopy(p)
        (look,) = [each for each in still_open(q, 'Z') if each.kind == 'map_not_at_component']
        if given == 'here':
            q[where['derivation']].accept(look.finding, 'B. Person', 'Seen.')
        elif given:
            its = str(look.finding).removeprefix(f'{below}: ')
            q[below].accept(its, 'B. Person', 'Seen.')
        issue(q, name, where)
        (held,) = [each for each in q[where['derivation']].issued['assumptions']
                   if each['kind'] == 'map_not_at_component']
        assert held['derivation'] == below and held['records'] == ['Table', 'Run 2']
        line = line_with(listed(q, name), UNCHECKED)
        assert ('Accepted by `B. Person`' in line) is bool(given), (given, line)


def test_the_list_is_as_it_was_issued_whatever_is_accepted_or_changed_after(limited):
    p, name, where = limited
    issue(p, name, where)
    before = text(p, name)
    checked(p, worst=9.0)
    p['Cruise at Box Derivation'].accept('Anything', 'B. Person', 'Later.')
    assert listed(p, name) == [each for each in before[-1].splitlines() if each.startswith('- ')]


def test_a_known_difference_is_said_in_words_and_comes_first():
    lines = [{'sheet': 'One thing.', 'known_difference': False, 'kind': 'a', 'records': ['R'],
              'accepted': None},
             *({'sheet': 'Known difference. The bay was empty.', 'known_difference': True, 'kind': 'b',
                'records': [each], 'accepted': given}
               for each, given in (('R', None), ('S', {'by': 'P', 'at': '2026-12-01T00:00:00+00:00',
                                                      'text': ''})))]
    once = assumptions.once(lines)
    assert [(each['sheet'], each['records'], each['open']) for each in once] == [
        ('One thing.', ['R'], 1), ('The bay was empty.', ['R', 'S'], 1)]
    held = {'system': [], 'assumptions': once}
    (block,) = sheet_lists.blocks(held, 'Sheet')
    first, second = [each for each in block['text'].splitlines() if each.startswith('- ')]
    assert first.startswith('- **Known difference.** The bay was empty. Of 2 records: `R`, `S`.')
    assert first.endswith('1 of the findings that say it is open.') and 'One thing' in second
    assert sheet_lists.fact(held)[0][1].startswith('1 and 1 known difference, on the page after')


# ---- lines somebody adds ------------------------------------------------------------------------


def test_a_line_somebody_adds_is_under_the_packages_and_marked_with_who_added_it(limited):
    p, name, where = limited
    done(p, 'add_assumption', text='The fixture  is taken\nas stiff.', by='C. Person', **where)
    done(p, 'add_assumption', agent='helper', text='The bay was empty.', kind='known_difference',
         by='C. Person', **where)
    # and one in the derivation below is the specification's too
    done(p, 'add_assumption', text='The gauges were not moved.', by='D. Person',
         derivation='Cruise at Box Derivation')
    issue(p, name, where)
    lines = listed(p, name)
    known, stiff, moved = lines[-3:]
    assert stiff.startswith('- The fixture is taken as stiff. Added by `C. Person`, 20')
    assert known.startswith('- **Known difference.** The bay was empty. Added by an agent (`helper`), ')
    assert 'C. Person' not in known and 'Added by `D. Person`' in moved
    assert not any('Added by' in each for each in lines[:-3])


def test_a_line_is_taken_back_with_both_acts_kept_and_a_persons_only_by_a_person():
    p, _names = state('listed')
    record = p['Record']
    done(p, 'add_assumption', agent='helper', text='Another.', derivation='Record')
    said = ask(p, 'take_back_assumption', 'helper', line='1', derivation='Record')
    assert said.kind == 'refused' and 'only what an agent added' in said.said
    done(p, 'take_back_assumption', agent='helper', line='Another.', derivation='Record')
    done(p, 'take_back_assumption', line='1', by='C. Person', derivation='Record')
    assert record.sheet_lines == []
    assert [(each['what'], each['by'], each['line']['text']) for each in record.history[-2:]] == [
        ('line_taken_back', {'by': 'agent', 'name': 'helper'}, 'Another.'),
        ('line_taken_back', {'by': 'person', 'name': 'C. Person'}, 'The bay was empty.')]
    again = DerivationRecord.from_json(record.to_json())
    assert again.sha256 == record.sha256 and again.history == record.history


@pytest.mark.parametrize('given, said', [
    ({'text': ' ', 'by': 'A. Person'}, 'this one is empty'), ({'text': 'A.'}, 'names the person'),
    ({'text': 'The bay was empty.', 'by': 'A. Person'}, 'has that line already')])
def test_a_line_that_is_none_or_nobodys_or_there_already_is_refused_in_words(given, said):
    p, _names = state('listed')
    answer = ask(p, 'add_assumption', derivation='Record', **given)
    assert answer.kind == 'refused' and said in answer.said
    assert len(p['Record'].sheet_lines) == 1


def test_an_issued_list_is_closed_and_the_next_revision_carries_the_line():
    p, names = state('listed')
    issue(p, names['spec'], {'derivation': 'Record'})
    assert '| Assumptions | 1, on the page after' in text(p, names['spec'])[0]
    answer = ask(p, 'add_assumption', text='More.', by='A. Person', derivation='Record')
    assert answer.kind == 'refused' and 'issued as revision A' in answer.said
    (held,) = p['Record'].revise(0).sheet_lines
    assert held['carried_from'] == 'A' and held['text'] == 'The bay was empty.'
    assert DerivationRecord.from_json(p['Record'].to_json()).sheet_lines == p['Record'].sheet_lines


def test_a_specification_that_rests_on_no_map_has_neither_block():
    p, names = state('issued')
    assert not {'assumptions', 'system_data'} & set(p['Record'].issued)
    said = '\n'.join(text(p, names['spec']))
    assert sheet_lists.HEADING not in said and '| Assumptions |' not in said
    assert system_lines.HEADING not in said


# ---- from system data ---------------------------------------------------------------------------


def block_rows(p, name):
    """The block's lines, by name."""
    (block,) = [each for each in text(p, name) if f'### {system_lines.HEADING}\n' in each]
    after = block.split(f'### {system_lines.HEADING}\n')[1].split('\n### ')[0]
    return dict(each.strip('| ').split(' | ', 1) for each in after.splitlines()
                if each.startswith('| ') and not each.startswith(('| Item', '| ---')))


def test_a_sheet_that_rests_on_a_map_says_what_the_data_of_the_system_was(limited):
    p, name, where = limited
    issue(p, name, where)
    assert block_rows(p, name) == {
        'System and environment': '`Life`, event `Cruise`', 'Component': '`Box`',
        'Field records': '2, none simulated', 'Reference gauges': '1, 2, 3; 9 channels',
        'Routes by band': 'Rigid body 20 to 200 Hz', 'Made from': '`Face` (region), `Fixture` (geometry)',
        'Checked': 'Against `Bench` at 1 point: 2.0 dB median by band, 5.0 dB worst (4Z+)',
        'In the component\'s place': 'Not stated (field records); not stated (`Bench`, the lab test '
                                     'that checks it)',
        'Expansion allowance': 'None was added'}
    whole = text(p, name)[-1]
    assert whole.index(f'### {system_lines.HEADING}') < whole.index(f'### {sheet_lists.HEADING}')
    assert f'| {system_lines.HEADING} | Yes, as the page after says |' in text(p, name)[0]


def test_what_is_stated_simulated_and_allowed_is_said_with_how_many_and_by_whom(limited):
    p, name, where = limited
    p['Life'].event('Cruise')['sources'][1]['label'] = 'SIM'
    p['Box'].state_stood('Life', 'Cruise', 'Run 2', 'same_design', by='person')
    record = p[where['derivation']]
    (raised,) = done(p, 'add_expansion_allowance', specification=name, allowance='20-100: 2\n100-200: 3',
                     basis='As the check | by judgement', keep=True, agent='helper', **where)
    held = system_data.at_issue(p, record, raised)
    said = dict(system_lines.rows(held[0]))
    assert said['Field records'] == '2, 1 simulated'
    assert said['In the component\'s place'].startswith(
        'Another unit of the same design in 1, not stated in 1 (field records)')
    assert said['Expansion allowance'] == \
        '2 dB 20 to 100 Hz, 3 dB 100 to 200 Hz, by an agent (`helper`): As the check | by judgement'
    # the profile it was put on was not raised, and is said not to be
    assert dict(system_lines.rows(system_data.at_issue(p, record, name)[0]))['Expansion allowance'] == \
        'None was added'
    assert 'the check \\| by' in '\n'.join(system_lines.text(held))


def test_each_band_says_its_route_and_the_ones_no_lab_test_covered_are_named():
    p, _names = state('field')
    done(p, 'declare_component', name='Box', geometry='Bar', interface_points='6\n23')
    done(p, 'declare_region', name='Face', channels='\n'.join(GAUGES))
    name = made(p, geometry='Bar', first_mode=2000.0, basis='As the last test',
                bands='300-900: rigid\n900-1800: modal\n1800-3000: stated 0.01 g^2/Hz')

    def said(span):
        return dict(system_lines.rows({
            'derivation': '', 'environment': 'Life', 'event': 'Cruise', 'component': '', 'records': [],
            'maps': [system_data._of_map(p, name, span)], 'allowances': []}))
    whole = said((300.0, 3000.0))
    assert whole['Routes by band'] == ('Rigid body 300 to 900 Hz; modal, model shapes, 900 to 1800 Hz; '
                                       'stated level or factor 1800 to 3000 Hz')
    count = len(p[name].bands[1]['conditions']['modes_hz'])
    assert whole['Made from'].endswith(f'`Bar Modes` (mode shapes, simulated), {count} modes')
    assert whole['Checked'] == 'Not against a lab test at the component'
    assert whole['Not checked'] == whole['Routes by band'].replace(', model shapes,', '')
    assert whole['Component'] == whole['Field records'] == 'Not stated'
    checked(p, name, low=300.0, high=1200.0)
    assert said((300.0, 3000.0))['Not checked'] == \
        'Modal 1200 to 1800 Hz; stated level or factor 1800 to 3000 Hz'
    # only what the specification covers is said, and nothing is left unchecked there
    low = said((300.0, 800.0))
    assert low['Routes by band'] == 'Rigid body 300 to 800 Hz' and 'Not checked' not in low
    assert low['Made from'].endswith('(mode shapes, simulated)'), 'no modal band is used there'
