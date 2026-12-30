"""What a specification sheet lists after its one page: the sentences of the findings it rests on, as
they stood when it was issued. Every matrix here is simulated."""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest
from issue_checks import accept_no_check

from hertzforge.core import assumptions, system_data
from hertzforge.core.derivation import DerivationRecord
from hertzforge.report import derivation as told
from hertzforge.report import sheet_lists, system_lines
from hertzforge.service.ops_specify_issue import of_one_kind

from .specify_clients import Client
from .specify_states import ask, done, state
from .test_specify_allowance import along, checked, looks
from .test_specify_component_test import axes, compared, level
from .test_specify_mimo import GAUGES, G
from .test_specify_modal_map import made
from .test_specify_persons_notch import refused_to
from .test_specify_single_axis import (  # noqa: F401  (two fixtures)
    _flown,
    derivation,
    flown,
    single,
    still_open,
    taken,
)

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
    of_axis = listed(p, name, system_lines.OF_AXIS)
    assert (f'| Assumptions | {len(lines) + len(of_axis) - 1} and 1 known difference, on the page after, '
            'which the signature covers |') in blocks[0]['text']
    assert [bool(each.get('sign')) for each in blocks] == [False] * (len(blocks) - 1) + [True]
    assert blocks[-1]['new_page'] and BIAS in blocks[-1]['text']


def test_an_accepted_one_is_there_with_who_accepted_it_and_why(limited):
    p, name, where = limited
    (look,) = looks(p)
    p[where['derivation']].accept(look.finding, 'B. Person', 'The band has no mode.')
    issue(p, name, where)
    line = line_with(listed(p, name), BIAS)
    assert 'Accepted by `B. Person`, 20' in line and line.endswith(': `The band has no mode.`')


def test_the_records_the_lines_hold_for_are_said_once_over_them_and_on_a_line_of_others(limited):
    p, name, where = limited
    issue(p, name, where)
    held = [each for each in p[where['derivation']].issued['assumptions']
            if each['kind'] == 'axis_way']
    assert len(held) == 2 and held[0]['sheet'] == held[1]['sheet']
    lines = listed(p, name, system_lines.OF_AXIS)
    line = line_with(lines, 'is the envelope over the interface points')
    assert 'Table at Box' not in line and 'records' not in line
    assert 'Run 2' not in line_with(listed(p, name), UNCHECKED)
    # two that differ in their numbers are one line, with the range of each number
    assert 'Table at Box' not in line_with(lines, 'the three rotations carry')
    whole = text(p, name)[-1]
    for heading, records in ((system_lines.OF_AXIS, '`Table at Box`, `Run 2 at Box`'),
                             (sheet_lists.HEADING, '`Table`, `Run 2`')):
        part = whole.split(f'### {heading}\n')[1].split('\n### ')[0]
        assert part.count(f'Each line holds for both records, {records}, unless it names others') == 1
    # a line of some of them, of one, or of none of them says so
    held = [of_record(f'Thing {k}', 'A', records=records) for k, records in enumerate(
        (['A', 'B', 'C'], ['A', 'B', 'C'], ['A', 'B'], ['C'], []))]
    (block,) = sheet_lists.blocks({'system': [], 'assumptions': assumptions.once(held)}, 'Sheet')
    assert 'Each line holds for all 3 records, `A`, `B`, `C`, unless' in block['text']
    assert [each for each in block['text'].splitlines() if each.startswith('- ')] == [
        '- Thing 0.', '- Thing 1.', '- Thing 2. Of 2 records: `A`, `B`.', '- Thing 3. Of `C`.',
        '- Thing 4. Of the derivation as a whole.']


def test_what_a_row_of_the_sheet_says_is_not_said_again_in_a_line(_flown):  # noqa: F811
    p = copy.deepcopy(_flown)
    checked(p)
    for record in ('Table', 'Run 2'):           # mapped again, since the check came after
        done(p, 'map_to_component', source=record, map='Map', derivation='Cruise at Box Derivation')
    name, where = along(p)
    (missed,) = [each for each in still_open(p, 'Z') if each.kind == 'map_check_failed'][:1]
    p[where['derivation']].accept(missed.finding, 'B. Person', 'Seen.')
    issue(p, name, where)
    assert not any('differed from a lab test by up to' in each for each in text(p, name)[-1].splitlines())
    row = block_rows(p, name)['Checked']
    assert 'dB worst' in row and '; over what was allowed in ' in row
    assert row.endswith(': `Seen.`)') and '(accepted by `B. Person`, ' in row
    assert text(p, name)[-1].count('a ceiling') == 1        # of the motion along the other axes


def test_lines_of_each_record_that_differ_by_band_are_one_with_the_figures_of_each():
    turned = 'Of the power, the three rotations carry, by band, {}. A test does not turn the interface.'
    held = [of_record(turned.format(said), name, kind='rotations_left_out') for name, said in (
        ('R1', '20 to 40 Hz: 15 percent; 40 to 80 Hz: 16 percent'), ('R2', '20 to 80 Hz: 15 percent'),
        ('R3', '20 to 40 Hz: 17 percent; 40 to 80 Hz: 18 percent'))]
    (one,) = assumptions.once(held)
    assert one['sheet'] == turned.format(
        '20 to 40 Hz: 15 to 17 percent; 40 to 80 Hz: 16 to 18 percent (R1, R3); 20 to 80 Hz: 15 percent (R2)')
    assert one['records'] == ['R1', 'R3', 'R2'] and one['open'] == 3
    bent = ('The reference treats the points of {} as one rigid part from 20 to 1000 Hz. They do not all move '
            'as one: the misfit is over its limit at {} of 491 lines, at {} Hz on {}.')
    (one,) = assumptions.once([of_record(bent.format(*each), each[0], kind='rigid_fit') for each in (
        ('R1', 436, 264, '4355X+'), ('R2', 437, 256, '3814X+'))])
    assert one['sheet'] == (
        'The reference treats the points of each of the 2 records as one rigid part from 20 to 1000 Hz. They '
        'do not all move as one: the misfit is over its limit at 436 of 491 lines, at 264 Hz on 4355X+ (R1); '
        'the misfit is over its limit at 437 of 491 lines, at 256 Hz on 3814X+ (R2).')


def test_findings_of_whole_records_are_counted_with_the_records_on_the_first(limited):
    p, _name, where = limited
    listed = next(each for each in ask(p, 'open_findings', derivation=where['derivation']).views
                  if each.get('title') == 'Open findings')
    rows = [dict(zip(listed['columns'], row, strict=True)) for row in listed['rows']]
    turned = [row for row in rows if 'Rotations left out of a single axis' in row['Shown']]
    assert [row['Of this kind'] for row in turned] == ['2, for Table at Box, Run 2 at Box', '']
    # and those of the derivation this one rests on, whose words begin with its name
    below = [SimpleNamespace(stage='reduce', kind='field_share', severity='note', finding=str(k), words=(
        f'Cruise at Box Derivation: Share of the field the map carries ({name}), at 400 to 1000 Hz: 0.99'))
        for k, name in enumerate(('Table', 'Run 2'))]
    assert of_one_kind(below) == {'0': '2, for Table, Run 2'}


@pytest.mark.parametrize('with_check', [True, False])
def test_the_note_of_a_mapping_says_its_check_or_that_none_was_made(_flown, with_check):  # noqa: F811
    p = copy.deepcopy(_flown)
    if with_check:
        checked(p)
        for name in ('Table', 'Run 2'):         # mapped again, since the check came after
            done(p, 'map_to_component', source=name, map='Map', derivation='Cruise at Box Derivation')
    _name, where = along(p)
    notes = [each['effect'] for step in p[where['derivation']].steps for entry in step['quality']
             for each in entry.get('findings', ()) if each['kind'] == 'rests_on_mapping']
    none = 'no check of that mapping against a measurement is held with it.'
    assert len(notes) > 2
    if not with_check:
        assert all(each.endswith(none) for each in notes)
        return
    # of a record along the axis and of the limit made of two, once
    assert all('no better than the check of that mapping: against Bench: ' in each for each in notes)
    assert all(each.count('against Bench') == 1 and none not in each for each in notes)


def of_record(sheet, record, **other):
    return {'finding': f'{record}: {sheet}', 'kind': 'x', 'derivation': '', 'records': [record],
            'sheet': sheet, 'known_difference': False, 'accepted': None, **other}


def test_lines_that_differ_in_the_record_and_a_figure_are_one_with_the_range_of_the_figure():
    said = '20 to 40 Hz: {} percent; 40 to 80 Hz: 0.0 dB. Of {}, 0.9{} of the motion at 3646X+, {}, Table 514.8-II'
    (one,) = assumptions.once([
        of_record(said.format('61.3', 'Flight 1', 5, 'between X and Y'), 'Flight 1'),
        of_record(said.format('52.6', 'Flight 2', 7, 'between X and Z'), 'Flight 2', accepted={'by': 'B', 'at': ''}),
        of_record(said.format('55', 'Flight 10', 6, 'between X and Y'), 'Flight 10')])
    assert one['sheet'] == (
        '20 to 40 Hz: 52.6 to 61.3 percent; 40 to 80 Hz: 0.0 dB. Of each of the 3 records, 0.95 to 0.97 of '
        'the motion at 3646X+, between X and Y or between X and Z, Table 514.8-II')
    assert one['records'] == ['Flight 1', 'Flight 2', 'Flight 10']
    assert (one['open'], len(one['accepted'])) == (2, 1)


@pytest.mark.parametrize(('first', 'second'), [
    ('Off by 2 dB in 20 to 40 Hz', 'Off by 2 dB in 40 to 80 Hz'),           # where it is, no range can say
    ('Off by 2 dB at 101X+', 'Off by 2 dB at 102X+'),
    ('The lab test Run 1 has 3 dB', 'The lab test Run 2 has 3 dB'),         # a name that is not its record's
    ('Rigid body to 100 Hz', 'Rigid body to 120 Hz')])
def test_lines_that_differ_in_anything_else_stay_two(first, second):
    assert [each['sheet'] for each in assumptions.once([of_record(first, 'A'), of_record(second, 'B')])] \
        == [first, second]


def test_two_figures_of_one_record_and_a_line_somebody_added_stay_their_own():
    by = {'by': {'by': 'person', 'name': 'B. Person'}, 'at': ''}
    held = assumptions.once([of_record('Off by 2 dB', 'A'), of_record('Off by 3 dB', 'A'),
                             {**of_record('Off by 4 dB', 'B'), 'added': by, 'records': []}])
    assert [each['sheet'] for each in held] == ['Off by 2 dB', 'Off by 3 dB', 'Off by 4 dB']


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


def test_a_map_that_changed_after_the_records_were_mapped_is_said_with_what_changed(limited):
    p, name, where = limited
    p['Face'].notes = 'Two gauges were moved.'
    issue(p, name, where)
    line = line_with(listed(p, name), 'they were not mapped again')
    assert 'Face, which Map was made from or checked with, changed' in line


def test_the_list_is_as_it_was_issued_whatever_is_accepted_or_changed_after(limited):
    p, name, where = limited
    issue(p, name, where)
    before = text(p, name)
    checked(p, worst=9.0)
    p['Cruise at Box Derivation'].accept('Anything', 'B. Person', 'Later.')
    assert len(listed(p, name)) > 1 and text(p, name)[-1] == before[-1]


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


def test_what_the_sheet_will_list_can_be_read_before_the_issue_and_is_what_it_lists_after(limited):
    p, name, where = limited

    def lines():
        answer = ask(p, 'sheet_assumptions', derivation=where['derivation'])
        (view,) = answer.views
        # a column with nothing in it is not sent
        rows = [dict(zip(view['columns'], row, strict=True)) for row in view['rows']]
        return [[row.get(name, '') for name in
                 ('What It Says', 'Kind', 'Said by', 'At', 'Records', 'Number')] for row in rows]

    found = lines()
    assert found and {row[2] for row in found} == {'Hertzforge'} and {row[5] for row in found} == {''}
    assert any(row[4].isdecimal() and int(row[4]) > 1 for row in found)
    done(p, 'add_assumption', text='The fixture was taken as stiff.', by='C. Person', **where)
    done(p, 'add_assumption', agent='helper', text='The bay was empty.', kind='known_difference',
         **where)
    added = [row for row in lines() if row[5]]
    # what is a known difference comes first; each has the number it is taken back by
    assert [(row[0], row[1], row[2], row[5]) for row in added] == [
        ('The bay was empty.', 'Known difference', 'Agent helper', '2'),
        ('The fixture was taken as stiff.', 'Assumption', 'C. Person', '1')]
    done(p, 'take_back_assumption', line=added[0][5], by='A. Person', **where)
    before = lines()
    assert [row[0] for row in before if row[5]] == ['The fixture was taken as stiff.']
    # the finding that nothing checked it is accepted by a line of its own at the issue
    issue(p, name, where)
    assert [row[:4] for row in lines()] == [row[:4] for row in before]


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


def test_an_agent_is_told_that_a_persons_line_is_a_persons_to_take_back_and_so_in_a_revision():
    p, names = state('listed')
    asked = {'line': '1', 'derivation': 'Record'}
    helper = Client(p, 'Helper')
    then = p['Record'].sha256
    refused_to(helper.op('take_back_assumption', **asked))
    # its number and its words are one line, and a line that is not there is still said to be missing
    refused_to(helper.op('take_back_assumption', **{**asked, 'line': 'The bay was empty.'}))
    none = helper.op('take_back_assumption', **{**asked, 'line': '2'})
    assert not none.ok and none.error.get('reason') != 'person_only'
    assert p['Record'].sha256 == then
    # the next revision carries the line, and who added it
    issue(p, names['spec'], {'derivation': 'Record'})
    p.add('Next', p['Record'].revise(0))
    refused_to(Client(p, 'Helper').op('take_back_assumption', **{**asked, 'derivation': 'Next'}))
    assert [each['text'] for each in p['Next'].sheet_lines] == ['The bay was empty.']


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
    assert system_lines.HEADING not in said and system_lines.OF_AXIS not in said


# ---- from system data ---------------------------------------------------------------------------


def block_rows(p, name, heading=system_lines.HEADING):
    """A block's lines, by name."""
    (block,) = [each for each in text(p, name) if f'### {heading}\n' in each]
    after = block.split(f'### {heading}\n')[1].split('\n### ')[0]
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


# ---- one axis at a time -------------------------------------------------------------------------


def test_a_single_axis_sheet_names_its_axis_and_way_and_keeps_what_the_test_leaves_out_together(limited):
    p, name, where = limited
    record = p[where['derivation']]
    (look,) = [each for each in still_open(p, 'Z') if each.kind == 'interface_not_rigid'][:1]
    record.accept(look.finding, 'B. Person', 'The mount is stiff.')
    issue(p, name, where)
    assert block_rows(p, name, system_lines.OF_AXIS) == {
        'Axis': 'Z', 'Taken as': 'Envelope over the interface points',
        'Control that matches it': 'Control on the maximum of the interface points',
        'Motion along the other axes': 'Limited to the mapped level',
        'Tests along the other axes': 'None derived beside it'}
    lines, rest = listed(p, name, system_lines.OF_AXIS), listed(p, name)
    # the simulated figures are always there, first, once, and said to be simulated
    assert lines[0].startswith('- **Known difference.** In simulation, ') and '1.6 dB' in lines[0]
    assert '1.0 dB on a box family and 1.7 dB on a frame family' in lines[0]
    assert sum('lost about 1.6 dB' in each for each in lines) == 1
    for words in ('three rotations carry', 'largest coherence between two', 'is not rigid',
                  'response to the single-axis tests was not computed', 'along the other two axes is limited'):
        assert any(words in each for each in lines) and not any(words in each for each in rest), words
    assert 'Accepted by `B. Person`' in line_with(lines, 'The part of the interface\'s motion that is not')
    whole = text(p, name)[-1]
    assert whole.index(system_lines.HEADING) < whole.index(system_lines.OF_AXIS) < whole.index(BIAS)


def test_a_way_and_a_cross_axis_somebody_chose_and_the_tests_beside_it_are_said(flown):  # noqa: F811
    single(flown, way='average', cross_axis='free')
    where = {'derivation': derivation(flown, 'X')}
    first, second = taken(flown, 'X').values()
    (limit,) = done(flown, 'combine_sources', source=first, more=second, statistic='envelope', keep=True,
                    **where)
    (held,) = system_data.at_issue(flown, flown[where['derivation']], limit)
    said = dict(system_lines.axis_rows(held['axis']))
    assert (said['Axis'], said['Taken as']) == ('X', 'Average over the interface points')
    assert said['Control that matches it'] == 'Control on the average of the interface points'
    assert said['Motion along the other axes'] == 'Left free, and measured'
    assert said['Tests along the other axes'] == \
        'Y in `Box in Life along Y`, Z in `Box in Life along Z`'


def test_the_sheet_of_one_axis_says_whether_the_station_can_run_it_and_how_far_over_its_limit_it_is(limited):
    p, name, where = limited
    bare = copy.deepcopy(p)
    issue(bare, name, where)
    assert '| Can be run | not checked against a station |' in text(bare, name)[0]
    done(p, 'check_feasibility', specification=name, acceleration=1.0, velocity=100.0, **where)
    # the profile here is of five breakpoints, which cannot follow the limit
    (over,) = [each for step in p[where['derivation']].steps for entry in step.get('quality', ())
               for each in entry.get('findings', ()) if each['kind'] == 'profile_overshoot']
    issue(p, name, where)
    page = text(p, name)[0]
    row = next(line for line in page.splitlines() if line.startswith('| Can be run |'))
    assert '**No**: peak acceleration ' in row and ' against ' in row and 'velocity' not in row
    assert f'| Over its limit | {over["measured"]:.2f} dB at ' in page


def test_the_response_to_the_three_tests_is_said_where_it_was_compared(flown):  # noqa: F811
    names, given = axes(flown, scale=0.1)
    f, held = flown['Field'].abscissa, flown['Field'].ordinate[0].real / G ** 2
    flown['Field'] = level([*held, *held[-2:]], ['50Z+'], [*f, f[-1] + 5.0, f[-1] + 10.0])
    record = flown[derivation(flown, 'Y')]
    assert system_data.at_issue(flown, record, names['Y'])[0]['axis']['compared'] == []
    compared(flown, **given)
    # it was compared in the derivation of X, and is the other two tests' as well
    held = system_data.at_issue(flown, record, names['Y'])
    (one,) = held[0]['axis']['compared']
    assert one['points'] == ['50Z+'] and 9.0 < one['largest_db'][1] < 10.0
    line = line_with(system_lines.axis_said(held), 'As predicted from')
    assert 'the largest of the 3 tests gives at 50Z+ is ' in line and 'that of `Field`, by band' in line
    assert f'{one["largest_db"][1]:+.1f} dB' in line and 'their damage, as a level' in line
    # and that the field goes on above them
    assert '`Field` at 50Z+ has 2 lines above the top line of every test, ' in line
