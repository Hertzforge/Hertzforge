"""What a sheet and a report say of a specification that is no longer in force, of an acceptance
that no longer holds, and of a step, a number or a file: as the app has them, and true."""

from __future__ import annotations

import copy
import functools
import re

import numpy as np
import pytest
from test_derivation_report import MANY, even, issued

from hertzforge import Project
from hertzforge.core.derivation import DerivationRecord, open_findings
from hertzforge.core.ranges import figures
from hertzforge.core.report import Report
from hertzforge.core.wording import when_said
from hertzforge.report import derivation as told
from hertzforge.report import derivation_body as body
from hertzforge.report import derivation_kinds as kinds
from hertzforge.report import one_page, standing
from hertzforge.report.shown import InSI
from hertzforge.report.viewer import read_viewer
from hertzforge.service import report_editor, reports

from .specify_requests import done
from .test_specify_report_print import revised  # noqa: F401
from .test_specify_screen import history, noise

RECORD = {'derivation': 'Record'}


def climbing(seed):
    """A record whose level rises, which a screen finds."""
    x = noise(1, 40, seed)
    return history(x * np.linspace(1.0, 1.4, x.shape[-1]))


@functools.cache
def _derived():
    """Two climbs screened, reduced, combined, shaped and given a margin, each finding accepted."""
    p = Project('Climbs')
    done(p, 'new_environment', name='Life')
    done(p, 'add_environment_event', event='Climb', kind='random', duration_s=1200.0)
    for k, name in enumerate(('Run 1', 'Run 2'), 1):
        p.add(name, climbing(k))
        done(p, 'add_environment_source', event='Climb', source=name, source_class='field')
    done(p, 'start_derivation', event='Climb', name='Record')

    def step(op, **given):
        done(p, op, **given, **RECORD)
        return [each['name'] for each in p['Record'].steps[-1]['produced']]

    one, two = step('screen_data', source='Run 1', more='Run 2')
    one, two = step('reduce_data', source=one, more=two)
    limit, = step('combine_sources', source=one, more=two, statistic='P95/50', keep=True)
    profile, = step('shape_profile', limit=limit, max_breakpoints=12, keep=True)
    step('add_margin', specification=profile, margin_db=3.0, reason='Program margin')
    for each in found_in(p):
        if each.step is not None:
            done(p, 'accept_derivation_finding', finding=each.finding, by='A. Person',
                 text='Known', **RECORD)
    return p


def found_in(p):
    life = p['Life']
    return open_findings(p, p['Record'], life, life.event('Climb'))


@pytest.fixture
def derived():
    return copy.deepcopy(_derived())


def checked(p):
    """What is issued, held against ratings it is well inside of."""
    done(p, 'check_feasibility', specification='Climb Limit Profile with Margin', acceleration=1e5,
         velocity=1e3, stroke=1e2, force=1e8, moving_mass=10.0, **RECORD)


def text_of(p):
    checked(p)
    done(p, 'issue_derivation', by='A. Person', with_open=True, **RECORD)
    return '\n'.join(block.get('text', '') for block in told.derivation_blocks(p))


def test_an_acceptance_of_what_changed_since_no_longer_holds_and_is_not_counted(derived):
    derived['Run 2'].ordinate = derived['Run 2'].ordinate * 1.3
    done(derived, 'bring_up_to_date', **RECORD)
    left = [each.finding for each in found_in(derived) if each.step is not None]
    assert len(left) == 3, left    # what was said of Run 2 was of the data it had
    # a person accepts one of them again, of what the record is now
    done(derived, 'accept_derivation_finding', finding=left[0], by='B. Person', text='Seen again',
         **RECORD)
    text = text_of(derived)
    assert '| Findings | 2 accepted by a person; ' in text
    void = [line for line in text.splitlines() if 'No longer holds' in line]
    assert [line.partition(' (')[0] for line in void] == [
        '- Level not steady', '- Fewer records than the limit needs',
        '- Profile higher over its limit than wanted']
    assert all(line.endswith('**No longer holds: the data changed**') for line in void)


def test_a_finding_is_at_the_step_the_app_has_it_at_and_an_acceptance_is_said_once(derived):
    text = text_of(derived)
    assert '- Step 1, needs a look: Level not steady' in text
    assert '| Findings | 4 accepted by a person; 1 open, needs a look: No time on test' in text
    # each is under its finding, so there is no list of some of them
    assert text.count('; accepted by `A. Person`') == 3 and '### Acceptances' not in text
    assert '1 record read' not in text


def test_a_start_that_is_rounding_is_zero():
    said = body.prose('Read from -2.35787e-10 to 40 s, at 2e-05 to 3 Hz')
    assert said == 'Read from 0 to 40 s, at 2e-05 to 3 Hz'
    assert body._range(-2.35787e-10, 40.0) == '0 to 40'


def pages(p, name):
    """The report as the screen, a print and a saved page have it."""
    return {'screen': reports.page_views(p, {'name': name})['marking'],
            'print': str(read_viewer(reports.print_page(p, {'name': name, 'anyway': True})['html'])),
            'core': reports.render(p, {'name': name})}


def test_the_editor_says_who_issued_the_specification_a_report_is_of(revised, validate):  # noqa: F811
    p, name = revised
    made = [reports.generate(p, {'template': 'specify_sheet', 'specification': name, 'revision': letter})
            for letter in 'AB']
    records = {each.revision: each for each in p.values() if isinstance(each, DerivationRecord)
               and each.frozen}
    for letter, sheet in zip('AB', made, strict=True):
        said = report_editor.editor(p, sheet, None)
        validate(said, 'reportEditorResult')
        ((only),) = said['issued']
        assert (only['revision'], only['by']) == (letter, records[letter].issued['by'])
        assert only['when'] == when_said(records[letter].issued['at'])
    # a report of nothing issued is still offered to be
    p.add('Notes', Report('Notes', []))
    assert 'issued' not in report_editor.editor(p, 'Notes', None)


def test_a_sheet_made_before_a_later_revision_says_it_is_superseded(revised, tmp_path):  # noqa: F811
    p, name = revised
    old, new = (reports.generate(p, {'template': 'specify_sheet', 'specification': name,
                                     'revision': letter}) for letter in 'AB')
    said, = standing.now(p[old], p)
    assert re.fullmatch(r'Superseded by revision B on \d{4}-\d\d-\d\d', said)
    assert all(said in page for page in pages(p, old).values())
    assert not standing.now(p[new], p) and not any('uperseded' in page for page in pages(p, new).values())
    assert f'**{said[0].lower()}{said[1:]}**' in p[old].blocks[0]['text']
    wrote = reports.export(p, {'name': old, 'path': str(tmp_path / 'A.html'), 'anyway': True})
    assert said in wrote['note'] and said in str(
        read_viewer((tmp_path / 'A.html').read_text('utf-8')))
    # the report itself is as it was, and one of both revisions says which is which without it
    assert p[old].marking == ''
    assert not standing.now(p[p.generate_report('specify')], p)
    # a report an earlier version made names no record, and is told of as well
    for block in p[old].blocks:
        block.get('standing', {}).pop('record', None)
    assert standing.now(p[old], p) == [said]


def test_a_sheet_of_a_stale_specification_says_it_is_not_current(derived):
    checked(derived)
    done(derived, 'issue_derivation', by='A. Person', with_open=True, **RECORD)
    before = reports.generate(derived, {'template': 'specify_sheet'})
    assert not standing.now(derived[before], derived)
    derived['Run 2'].ordinate = derived['Run 2'].ordinate * 1.3
    said, = standing.now(derived[before], derived)
    assert said == 'Not current: inputs changed since issue'
    assert all(said in page for page in pages(derived, before).values())
    after = reports.generate(derived, {'template': 'specify_sheet'})
    assert 'inputs changed since issue: Run 2 was changed' in derived[after].blocks[0]['text']


def test_a_table_of_points_is_said_to_be_written_when_it_is(tmp_path):
    p = issued('random', even(11, 1981), MANY)
    p.add('Printed', Report('Printed', told.derivation_blocks(p)))
    text = '\n'.join(block.get('text', '') for block in p['Printed'].blocks)
    assert 'Printing this report writes no table file' in text and 'exported' not in text
    printed = reports.print_page(p, {'name': 'Printed', 'anyway': True})
    assert 'Save as Web Page' in printed['note']
    path = tmp_path / 'Many.html'
    assert reports.export(p, {'name': 'Printed', 'path': str(path), 'anyway': True})['files']
    assert 'writes no table file' not in str(read_viewer(path.read_text('utf-8')))
    # and its sheet has what a person can use of so many controls, never a count of characters
    assert ' at 1Z+ to ' in text and '| 11 channels, ' in text and 'characters' not in text


def test_an_article_nothing_was_tailored_to_is_no_breach_of_a_policy(derived):
    record = derived['Record']
    record._steps[2]['chosen']['statistic'] = {'by': 'agent', 'name': 'helper', 'policy': 'Shelf'}
    checked(derived)
    done(derived, 'issue_derivation', by='A. Person', with_open=True, approve_agent=True, **RECORD)
    record.issued['tailoring'] = {
        'article': {'object': 'Example', 'design': 'Example Article'}, 'done': [], 'policies': [],
        'series': [], 'inside': None, 'outside': [],
        'says': 'Tailored to Example Article; no policy that stood held all of it: nothing was '
                'tailored yet'}
    said = kinds.tailoring_said(record, derived)['says']
    assert said.startswith('Nothing was tailored: Example Article is attached')
    assert said.endswith('What an agent chose is inside the policy Shelf')


def test_no_level_is_longer_than_the_page_is_measured_for():
    """Limits under 0.0001 g²/Hz were one figure longer, and the last column of a sheet's table
    was over the edge of the paper."""
    room = one_page._across(InSI(1.0, 'acceleration'), 1.0)
    for power in range(-9, 13):
        said = figures(9.859 * 10.0 ** power)
        assert one_page._across(said, 1.0) <= room + 1e-9, said


def test_a_record_a_person_reads_is_not_called_a_default(derived):
    rows = [line for line in text_of(derived).splitlines() if line.startswith('| ')]
    picked = [line for line in rows if '`Run ' in line and ('| Record |' in line or '| With |' in line
                                                            or '| Measured |' in line)]
    assert picked and not [line for line in picked if 'default' in line]


def test_a_report_says_one_thing_of_a_revision_however_many_came_since(tmp_path):
    from .test_specify_issue_form import begun
    from .test_specify_revisions_apart import derived as line
    from .test_specify_revisions_apart import issue

    p = line(2.0)
    issue(p, name='Truck')
    second = begun(p)
    issue(p, derivation=second, unchanged=True)
    name = p.generate_report('specify')
    kept = copy.deepcopy(p[name].blocks)
    before = set(p)
    done(p, 'start_derivation', environment=p['R'].environment, event=p['R'].event, revises=second)
    (third,) = set(p) - before
    issue(p, derivation=third, unchanged=True)
    said = [block['text'] for block in standing.marked(p[name], p).blocks if block.get('text')]
    (table,) = [text for text in said if '| Stands |' in text]
    rows = [line.split(' | ')[-1] for line in table.splitlines()[2:]]
    assert len(rows) == 2 and all(row.startswith('superseded by revision C on ') for row in rows)
    assert not any(re.search('(?i)superseded by revision B', text) for text in said)
    assert any('Revision A, Superseded by Revision C' in text for text in said)
    assert p[name].blocks == kept
    assert all('in force' not in page for page in pages(p, name).values())
