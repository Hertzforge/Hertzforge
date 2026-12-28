"""How a derivation report is laid out: its revisions in order, its tables of points at the back,
sheets of two revisions with the same rows, and no page left nearly blank."""

from __future__ import annotations

import re

import numpy as np
import pytest
from issue_checks import accept_no_check
from test_derivation_report import MANY, even, flight, issued, random, said_on_each_page

from hertzforge import Project
from hertzforge.core.data import TransientSpecification
from hertzforge.core.derivation import CHECKS, DerivationRecord
from hertzforge.core.environment import Environment
from hertzforge.core.report import Report
from hertzforge.core.specify_check import cannot
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.record import RecordError, find_chrome
from hertzforge.report import derivation as told
from hertzforge.report import derivation_kinds as kinds
from hertzforge.report import labels
from hertzforge.report.shown import in_units
from hertzforge.units import DEFAULT_SYSTEM

from .test_specify_report_print import revised  # noqa: F401

PARAM_Q = labels.param_of('project.reduce_data', 'q')


def with_steps(spec, *steps, kind='random', given=None):
    """`spec` issued from a record of these steps, an operation and its quality each, the first of
    which makes it and the rest of which read it."""
    p = Project('Steps')
    p.add('Flight', flight())
    life = Environment('Life')
    life.add_event('Event', kind=kind, duration_s=10.0)
    life.add_source('Event', 'Flight', p['Flight'], 'field')
    p.add('Life', life)
    p.add('Spec', spec)
    p.add('Record', DerivationRecord('Life', 'Event'))
    for k, (operation, quality) in enumerate(steps):
        asked = given or {}
        p.append_step('Record', 'combine' if not k else 'check_issue', operation, asked,
                      {name: {'by': 'default'} for name in asked},
                      ['Spec'] if k else ['Flight'], [] if k else ['Spec'],
                      quality=[{'record': 'Spec' if k else 'Flight', **quality}])
    accept_no_check(p)
    p.issue_derivation('Record', 'A. Person', specification='Spec')
    return p


def rows_of(p):
    return dict(told.sheet(p['Record'], p['Life'], p)['facts'])


def headings(p, name):
    return [line.lstrip('# ') for block in p[name].blocks if block['kind'] == 'text'
            for line in block['text'].split('\n') if line.startswith('#')]


# ---- the settings -------------------------------------------------------------------------------


@pytest.mark.parametrize('kind, listed, left_out', [
    ('random', ('Overlap', 'Stretch of a maximax'), ('Shock lines per octave', 'Shock Q')),
    ('shock', ('Shock lines per octave', 'Shock Q'), ('Overlap', 'Stretch of a maximax'))])
def test_the_settings_are_those_the_kind_of_event_uses(kind, listed, left_out):
    """A step records every setting its operation has; a random record lists none of a shock."""
    p = Project('Kind')
    p.add('Flight', flight())
    life = Environment('Life')
    life.add_event('Event', kind=kind, duration_s=10.0)
    life.add_source('Event', 'Flight', p['Flight'], 'field')
    p.add('Life', life)
    p.add('Spec', random())
    p.add('Record', DerivationRecord('Life', 'Event'))
    asked = {'overlap': 50.0, 'stretch_s': 1.0, 'per_octave': '12', 'q': 10.0}
    p.append_step('Record', 'reduce', 'project.reduce_data', asked,
                  {name: {'by': 'default'} for name in asked}, ['Flight'], ['Spec'])
    accept_no_check(p)
    p.issue_derivation('Record', 'A. Person', specification='Spec')
    text = '\n'.join(b['text'] for b in told.derivation_blocks(p) if b['kind'] == 'text')
    settings = text.split('### Settings')[1].split('\n#')[0]
    assert [name for name in (*listed, *left_out) if name in settings] == list(listed)
    # one that was given another value was set, and is still listed
    assert not PARAM_Q.unasked('random', 12.0) and PARAM_Q.unasked('random', PARAM_Q.default)


# ---- the sheet ----------------------------------------------------------------------------------


def test_whether_it_can_be_run_is_the_feasibility_checks_own_verdict():
    """A matrix whose levels, coherence and phase agree is not one a station has the force for."""
    real = {'realizable': {'words': 'Yes, after a repair at 5 lines'}}
    over = {'notes': ['Over a limit, or short of the target'], 'findings': []}
    said = rows_of(with_steps(random(), ('any.combine', real), (CHECKS[0], over)))
    assert said['Can be run'].startswith('Over a limit, or short of the target (step 2')
    assert said['Realizable'] == 'Yes, after a repair at 5 lines'
    # with no check it is not said that it can
    assert rows_of(with_steps(random(), ('any.combine', real)))['Can be run'] == \
        'not checked against a station'


def test_the_verdict_a_check_records_in_words_is_all_that_is_said():
    real = {'realizable': {'words': 'Yes, as made'}}
    words = ('No: over a limit of the station, or short of the target, at Check Feasibility. '
             'The matrix by itself: yes, as made')
    p = with_steps(random(), ('any.combine', real), (CHECKS[0], {
        'notes': ['Over a limit, or short of the target'], 'findings': [],
        'realizable': {'realizable': False, 'words': words}}))
    said = rows_of(p)
    assert said['Can be run'] == words and 'Realizable' not in said
    text = '\n'.join(b['text'] for b in told.derivation_blocks(p) if b['kind'] == 'text')
    assert 'realizable: No' not in text


def test_the_sheet_of_a_waveform_says_what_check_feasibility_held_it_to():
    """It said it was not checked against a station beside the step that held three limits to it."""
    wave = TransientSpecification(np.arange(200) * 0.01, np.sin(np.arange(200) * 0.1)[None],
                                  response_dof=['1Z+'], ordinate_dim='acceleration',
                                  ordinate_unit='m/s**2')
    unread = [cannot('force', 'Peak force: no moving mass was given').as_dict()]
    limits = {'acceleration': 980.665, 'velocity': 1.778, 'stroke': 0.0508, 'force': 0.0}

    def said(limits, findings):
        p = with_steps(wave, ('any.wave', {'taper_s': 0.0}),
                       (CHECKS[0], {'notes': ['As found'], 'findings': findings}),
                       kind='replication', given=limits)
        return in_units(rows_of(p)['Station check'], DEFAULT_SYSTEM)

    held = said(limits, unread)
    assert held == ('at Check Feasibility (step 2): within acceleration 100 g, velocity '
                    '70 in/s and stroke 2 in; not checked: force')
    over = SpecifyFinding.of('peak_velocity', measured=2.0, limit=1.778, unit='m/s').as_dict()
    step = {'step': 2, 'operation': CHECKS[0], 'params': limits}
    assert in_units(kinds._held_to_station({'stages': {'check_issue': [step]}, 'quality': [
        {'step': 2, 'findings': [over, *unread]}]}), DEFAULT_SYSTEM) == (
        'at Check Feasibility (step 2): **over** velocity 70 in/s; within acceleration 100 g '
        'and stroke 2 in; not checked: force')
    none = dict.fromkeys(limits, 0.0)
    assert said(none, unread) == ('at Check Feasibility (step 2): no limit of a station was '
                                  'given, so nothing was held to one')


ATTACHED = ('project.attach_article_model', ['Spec', 'Bracket'], [])
TYPED = ('project.create_specification', [], ['Spec'])
NOTCHED = ('project.tailor_notches', ['Spec'], ['Spec'])
MOVED = ('project.set_breakpoint', ['Spec'], ['Spec'])
HELD = ('project.tailor_feasibility', ['Spec'], [])


@pytest.mark.parametrize('steps, words', [
    ([ATTACHED, NOTCHED, HELD], 'Tailored to Bracket;'),
    ([ATTACHED, NOTCHED, MOVED], 'Tailored to Bracket, then changed by hand in step 4;'),
    # typed anew after it was notched: nothing of the notching is left in it
    ([ATTACHED, NOTCHED, TYPED, HELD], 'Typed in step 4, not tailored to Bracket;'),
    ([TYPED, ATTACHED, HELD], 'Typed in step 2, not tailored to Bracket;'),
    ([ATTACHED, MOVED, HELD], 'Tailored by hand in step 3, with Bracket attached;'),
    ([ATTACHED, HELD], 'Not tailored: no step changed the level for Bracket;')])
def test_the_sheet_says_what_was_done_for_the_article(steps, words):
    """One typed in place of a notched one was said to be tailored to the article."""
    p = Project('Tailored')
    p.add('Flight', flight())
    life = Environment('Life')
    life.add_event('Event', kind='random', duration_s=10.0)
    life.add_source('Event', 'Flight', p['Flight'], 'field')
    p.add('Life', life)
    p.add('Spec', random())
    p.add('Bracket', random())
    p.add('Record', DerivationRecord('Life', 'Event'))
    p.append_step('Record', 'combine', 'any.combine', {}, {}, ['Flight'], ['Spec'])
    for operation, reads, made in steps:
        p.append_step('Record', 'check_issue', operation, {}, {}, reads, made, quality=[
            {'record': 'Bracket', 'model_hash': 'none'}] if operation == ATTACHED[0] else ())
    accept_no_check(p)
    p.issue_derivation('Record', 'A. Person', specification='Spec')
    assert rows_of(p)['Tailored'].startswith(words)
    # and of one issued when its record said that of whatever was done
    kept = p['Record'].issued['tailoring']
    if kept['done']:
        kept['says'] = 'Tailored to Bracket; no policy that stood held all of it: no policy was named'
        assert rows_of(p)['Tailored'].startswith(words)


@pytest.mark.parametrize('held, words', [
    ({'one_record': 'Flight'}, 'One record, `Flight`: nothing to average'),
    ({}, "The records' weighted average, no statistic: no source recorded")])
def test_a_floor_of_one_record_is_said_to_be_no_average(held, words):
    """`one_record` is what the step that combines records where it was given one."""
    p = with_steps(random(), ('project.derive_reference_matrix', held),
                   given={'method': 'annex', 'combine_by': 'annex'})
    assert rows_of(p)['Statistic'] == words


def test_a_waveform_put_at_rest_says_so():
    wave = TransientSpecification(np.arange(200) * 0.01, np.sin(np.arange(200) * 0.1)[None],
                                  response_dof=['1Z+'], ordinate_dim='acceleration',
                                  ordinate_unit='m/s**2')
    held = {'part_kept_s': [0.0, 1.99], 'filters': {}, 'taper_s': 0.0}
    said = 'velocity and displacement returned to zero at the end'
    # as a step records it now, and as one did before it was a repair
    for its in ({'at_rest': True, 'repairs': [{'kind': 'return_to_rest', 'method': 'pulse'}]},
                {'at_rest': True}):
        rest = rows_of(with_steps(wave, ('any.wave', {**held, **its}), kind='replication'))
        assert rest['Repairs'] == said
    as_it_is = with_steps(wave, ('any.wave', {**held, 'at_rest': False}), kind='replication')
    assert rows_of(as_it_is)['Repairs'] == 'none recorded'


def test_the_sheets_of_two_revisions_have_the_same_rows():
    """The step that shaped the first read no damage: its sheet had no row for it, and the next
    had."""
    shaped = {'area_added_db': 1.1, 'limit_area_read': 'lines'}
    read = {**shaped, 'damage_added_db': 1.14, 'damage_q': 10.0, 'damage_b': 5.0}
    first, second = (rows_of(with_steps(random(), ('any.shape', each))) for each in (shaped, read))
    assert list(first) == list(second)
    assert first['Area added'].endswith('; damage not recorded')
    assert '; damage +1.14 dB of equal level' in second['Area added']


@pytest.mark.parametrize('name, said', [
    ('Cannot check (Spec): Peak force: no moving mass was given', None),
    ('Cannot check (Shelf Life Ascent Reference Matrix Revision A): Peak force: no moving mass',
     'named in the derivation report')])
def test_an_open_finding_is_said_alike_however_full_the_page_is(name, said):
    """One revision's sheet named what the next one's, a line fuller, left to the report."""
    open_ = {'severity': 'look', 'at_issue': True, 'accepted': None, 'in_use': None, 'finding': name}
    p = issued('random', random(), MANY)
    held = told.content(p['Record'], p['Life'], p) | {'acceptances': [], 'findings': [open_]}
    assert {dict(told.sheet_facts(held, most=most))['Findings'] for most in told.SHEET_TEXTS} == {
        f'0 accepted by a person; 1 open, needs a look: {said or name}'}


def test_the_tones_beside_a_channel_are_not_counted_as_channels():
    """Four controls and the tones of each were "the first 4 of 8 channels"."""
    page = {'title': {'specification': 'Spec', 'revision': 'A', 'event': 'Event',
                      'environment': 'Life'}, 'plot': {'limits': [], 'panels': [
        *({'record': k} for k in range(4)), *({'record': k, 'beside': True} for k in range(4))]}}
    assert told._caption_said(page, 4) == 'Spec, revision A, without the tones beside it'
    assert told._caption_said(page, 3) == 'Spec, revision A, the first 3 of 4 channels'
    assert told._caption_said(page, 8) == 'Spec, revision A'


# ---- the report ---------------------------------------------------------------------------------


def test_revisions_are_listed_in_order(revised):  # noqa: F811
    p, _name = revised
    made = p.generate_report('specify')
    table = p[made].blocks[1]['text'].splitlines()
    letters = [cells[2].strip() for line in table if len(cells := line.split('|')) > 6
               and re.fullmatch(' [A-Z] ', cells[2])]
    assert letters == ['A', 'B'], table
    sections = [each for each in headings(p, made) if re.search(r', Revision [AB]\b', each)
                and 'Sheet' not in each]
    assert ['Revision A' in each for each in sections][:2] == [True, False], sections


def test_the_points_are_an_appendix_at_the_back_and_the_body_points_to_it():
    p = issued('random', even(12, 40), MANY)
    made = p.generate_report('specify')
    said = headings(p, made)
    at = {each: said.index(each) for each in said}
    points = at['Points of the Specification']
    assert points == len(said) - 1 and said[points - 1].startswith('Appendix: ')
    assert at['To Reproduce'] < points and next(
        k for each, k in at.items() if each.startswith('Specification Sheet')) < points
    body = '\n'.join(b.get('text', '') for b in p[made].blocks)
    assert 'Every point of it is listed in the appendix at the back' in body
    # one whose sheet lists every point has none
    short = issued('random', random(), MANY)
    assert not any('Appendix' in each for each in headings(short, short.generate_report('specify')))


# ---- as it prints -------------------------------------------------------------------------------


def printed(p, name, folder):
    try:
        find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    p.export_report_pdf(name, str(folder / 'report.pdf'))
    out = []
    for page in said_on_each_page(folder / 'report.pdf'):
        lines = [line.strip() for line in page.splitlines() if line.strip()]
        out.append([line for line in lines if not re.match(
            r'SIMULATED|Page \d|.*simulated data|.*Page \d+ of', line)])
    return out


def test_no_page_has_only_the_end_of_a_table_or_of_a_list(tmp_path):
    """Whatever comes before it, a list or a table does not leave its last bullet or its last row
    alone at the head of a page. Printed at every place on a page a line can start."""
    p, blocks = Project('Printed'), []
    for lines in range(12, 46, 3):
        blocks += [
            {'kind': 'text', 'new_page': True, 'text': '\n\n'.join(['Before.'] * lines)},
            {'kind': 'text', 'tables': True, 'exact': True, 'text': '### List\n\n' + '\n'.join(
                f'- bullet {k}' for k in range(6))},
            {'kind': 'text', 'tables': True, 'exact': True,
             'text': '### Table\n\n| Item | Said |\n| --- | --- |\n' + '\n'.join(
                 f'| row {k} | said |' for k in range(6))}]
    blocks[0]['standing'] = {'of': 'X', 'revision': 'A', 'marks': []}
    p.add('Long', Report('Long', blocks))
    pages = printed(p, 'Long', tmp_path)
    assert len(pages) > 14, 'some are cut over two pages'
    for page in pages:
        for word in ('bullet', 'row'):
            assert sum(word in line for line in page) != 1, page
