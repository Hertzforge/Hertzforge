"""What a report draws of where a line came from, for each kind that has such a line, and how it
sets out what a step said at length: every line told by its pattern, and nothing said twice."""

from __future__ import annotations

import re

import numpy as np
import pytest
from issue_checks import accept_no_check
from test_derivation_report import G, flight, issued, random, shock

from hertzforge import Project
from hertzforge.core.data import Srs
from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.environment import Environment
from hertzforge.report import derivation as told
from hertzforge.report import derivation_figures as figures
from hertzforge.report import page, render_html, shown
from hertzforge.report.views import page_blocks
from hertzforge.units import SYSTEMS

from .specify_states import state
from .test_specify_report_every_kind import INCHES, a_sweep, a_table

HEAD = '### From the Data to the Line'


def record_of(project):
    return next(obj for obj in project.values() if isinstance(obj, DerivationRecord) and obj.frozen)


def drawn(project, units=INCHES):
    """The figures under the heading, as built for a page: (caption, panels, legend)."""
    blocks = [block for block in told.derivation_blocks(project) if block.get('mode') == 'derived']
    return [(block, figures.lines_block(block, project[block['source']], project, units))
            for block in blocks]


def patterns(built):
    """{pattern: how many curves have it} of a figure's first plot."""
    out = {}
    for curve in curves_of(built):
        out[curve['dash']] = out.get(curve['dash'], 0) + 1
    return out


def curves_of(built):
    found = []

    def look(each):
        if isinstance(each, dict):
            if 'curves' in each:
                found.append(each['curves'])
                return
            for value in each.values():
                look(value)
        elif isinstance(each, list):
            for value in each:
                look(value)
    look(built)
    return found[0]


def test_the_spectra_a_shock_limit_was_taken_over_are_drawn():
    (block, built), = drawn(state('shock issued')[0])
    assert 'not drawn' not in block['caption']
    # eight events, more than are told apart one by one: the least and the most of them
    assert block['panels'][0]['measured']['count'] == 8 and block['panels'][0]['measured']['ends']
    assert patterns(built) == {'dotted': 2, 'dashed': 1, '': 1}
    limit = next(each for each in curves_of(built) if each['dash'] == 'dashed')
    most = [each for each in curves_of(built) if each['dash'] == 'dotted'][1]
    # the limit is the envelope of them, so the most of them is the limit
    at = np.interp(limit['x'], most['x'], most['y'])
    assert np.nanmax(np.abs(at - np.array(limit['y'], float))[2:-2]) < 0.02


def test_the_levels_a_sine_limit_was_taken_over_are_drawn():
    (_block, built), = drawn(a_sweep(margin=3.0))
    # two tables, the limit over them and what was issued
    assert patterns(built) == {'dash-dot': 2, 'dashed': 1, '': 1}
    line, limit = (next(each for each in curves_of(built) if each['dash'] == dash)
                   for dash in ('', 'dashed'))
    over = np.interp(1.5, line['x'], line['y']) - np.interp(1.5, limit['x'], limit['y'])
    assert 20 * over == pytest.approx(3.0, abs=0.1)


@pytest.mark.parametrize('units', ['m-kg-N-s (g)', 'mm-kg-N-s'])
def test_a_sine_figure_is_in_the_units_of_the_page(units):
    us = SYSTEMS[units]
    (_block, built), = drawn(a_sweep(), us)
    line = next(each for each in curves_of(built) if each['dash'] == '')
    top = 10 ** np.nanmax(np.array(line['y'], float))
    assert top == pytest.approx(us.from_si(2 * G, 'acceleration'), rel=0.01)


def with_a_table(kind):
    """A specification issued from a record and an inherited table of the same quantity."""
    if kind == 'shock':
        f = np.geomspace(20.0, 2000.0, 60)
        spec = shock()
        dims = {'ordinate_dim': spec.ordinate_dim[0], 'ordinate_unit': spec.ordinate_unit[0]}
        sources = [Srs(f, np.full((1, f.size), level * G), response_dof=['1Z+'], **dims)
                   for level in (20.0, 30.0)]
    else:
        spec, sources = random(), [flight(), flight()]
    p = Project('Report')
    life = Environment('Life')
    life.add_event('Event', kind=kind, duration_s=10.0)
    for name, obj, of in zip(('Flight', 'Table'), sources, ('field', 'table'), strict=True):
        p.add(name, obj)
        life.add_source('Event', name, p[name], of)
    p.add('Life', life)
    p.add('Record', DerivationRecord('Life', 'Event'))
    p.add('Spec', spec)
    p.append_step('Record', 'combine', 'someone.elses_operation', {}, {}, ['Flight', 'Table'],
                  ['Spec'])
    accept_no_check(p)
    p.issue_derivation('Record', 'A. Person', specification='Spec')
    return p


@pytest.mark.parametrize('kind', ['shock', 'random'])
def test_an_inherited_table_is_told_from_a_record_by_its_pattern(kind):
    (_block, built), = drawn(with_a_table(kind))
    seen = patterns(built)
    assert seen['dash-dot'] == 1 and seen['dotted'] >= 1 and seen[''] == 1


def test_a_page_keeps_the_pattern_of_every_line():
    project = a_sweep(margin=3.0)
    name = project.generate_report('specify')
    views = [view for block in page_blocks(project[name], project, INCHES)
             for view in block.get('views') or () if view.get('view') == 'spectrum']
    assert any({'dash-dot', 'dashed'} <= {each.get('dash_name') for each in view['series']}
               for view in views)
    assert 'dash-dot' in render_html(project[name], project)


def test_a_shock_whose_records_changed_since_is_said_to_be_undrawn():
    project = state('shock issued')[0]
    record = record_of(project)
    for step in record._steps:
        for entry in step['reads']:
            if entry['name'].startswith('Drop'):
                entry['sha256'] = '0' * 64
    assert not any('measured' in panel for block, _built in drawn(project)
                   for panel in block['panels'])


# ---- steps that say much --------------------------------------------------------------------------


def longest(project):
    """The longest stretch of a report's own words with nothing to break it: a paragraph, an item
    of a list or a cell of a table."""
    said = [block['text'] for block in told.derivation_blocks(project) if block.get('text')]
    parts = [cell for text in said for line in text.split('\n') for cell in line.split(' | ')]
    return max(parts, key=shown.length)


@pytest.mark.parametrize('kind', ['shock issued', 'replicated issued', 'tones issued', 'sweep',
                                  'table'])
def test_no_step_is_a_block_of_unbroken_text(kind):
    project = {'sweep': a_sweep, 'table': a_table}.get(kind, lambda: state(kind)[0])()
    assert shown.length(longest(project)) < 400, longest(project)


def test_what_a_step_said_at_length_is_a_list_and_is_not_said_again():
    note = ('Maximum envelope over 8 records; the set spans 2 DOFs; '
            + '; '.join(f'Drop {k}, 1Z+: the noise was read from 0.2 s and the event lasts 0.3 s, so '
                        'its margin at the low end is overstated' for k in range(1, 9)))
    project = issued('shock', shock(), note=note, quality=[
        {'record': 'Flight', 'notes': note.split('; ')}])
    texts = [block['text'] for block in told.derivation_blocks(project) if block.get('text')]
    steps = next(text for text in texts if 'What Each Step Did' in text)
    assert '\n- Maximum envelope over 8 records\n' in steps
    # one line for the eight events it is said of
    assert steps.count('the noise was read from 0.2 s') == 1
    assert 'Drop 1, 1Z+, Drop 2, 1Z+' in steps
    assert not any('the noise was read' in text for text in texts if text is not steps)


def test_a_short_step_stays_a_line_of_its_list():
    project = issued('shock', shock(), note='12 dB per octave to a knee; a plateau')
    steps = next(block['text'] for block in told.derivation_blocks(project)
                 if 'What Each Step Did' in block.get('text', ''))
    assert re.search(r'^- Step 1.*$', steps, re.MULTILINE)
    assert '12 dB per octave to a knee; a plateau' in steps


def test_a_report_with_the_plot_conventions_keeps_a_line_s_own_pattern():
    """They once drew every line that had a pattern with the same dash."""
    chooses = page.FEATURE_PAGE['plot_conventions'][1].split('function lineDash')[1].split('\n}')[0]
    assert 'LIMIT_DASH[curve.dash]' in chooses
