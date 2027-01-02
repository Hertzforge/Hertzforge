"""How the derivation report and its sheet word what a record holds: names, units and numbers as a
reader has them, each fact once, and figures a level can be read from."""

from __future__ import annotations

import json
import re
import time

import numpy as np
import pytest
from issue_checks import accept_no_check
from test_derivation_report import (
    DENSITY,
    G,
    flight,
    issued,
    random,
    record_of_motion,
    told_of,
    tones,
)

from hertzforge import Project
from hertzforge.core.data import (
    SIM,
    Frf,
    ShockSpecification,
    Specification,
    Srs,
    TimeHistory,
    TransientSpecification,
)
from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.environment import Environment
from hertzforge.core.mixed_mode import Narrowband
from hertzforge.core.report import Report
from hertzforge.core.sine import SineSweepSpecification, SineTone
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.record import RecordError, _Chrome, find_chrome
from hertzforge.report import derivation as told
from hertzforge.report import derivation_body as body
from hertzforge.report import derivation_figures as figures
from hertzforge.report import derivation_kinds as kinds
from hertzforge.report import labels, standing
from hertzforge.report.views import page_blocks

MARK = '406f96a4'


def look(name, step=1, **more):
    return {'id': name, 'kind': 'k', 'stage': 'combine', 'step': step, 'steps': [step],
            'said': name, 'effect': '', 'action': '', 'severity': 'look', 'finding': name,
            'accepted': None, 'in_use': None, **more}


def counted(*names):
    return told._findings_said({'acceptances': [], 'findings': [look(each) for each in names]}, 330)


def test_a_finding_prints_as_a_sentence_and_without_the_mark_it_is_told_apart_by():
    assert counted(f'Sine profile notched (85 to 112 Hz) ({MARK})') == (
        '0 accepted by a person; 1 open, needs a look: Sine profile notched (85 to 112 Hz)')
    # the mark stays where two would read the same
    assert counted('Gap (00000001)', 'Gap (00000002)').endswith('Gap (00000001); Gap (00000002)')


@pytest.mark.parametrize('column', ['Unit', 'Rate'])
def test_a_unit_and_a_rate_are_no_names(column):
    assert told._cell('g²/Hz', column) == 'g²/Hz'
    assert told._cell('g²/Hz', 'Tone') == '`g²/Hz`'


def test_a_preset_of_the_program_prints_as_words_and_one_a_person_named_as_code():
    def said(name, reference=''):
        return told._preset_said({'operation': 'any.other', 'name': name,
                                  'reference': reference}, 330)

    assert said("Steepest slope, this project's own") == 'Steepest slope'
    assert said('P95/50', 'NASA-STD-7001C, 4.5.2') == 'P95/50'
    assert said('House') == '`House`'


def test_numbers_typed_with_commas_are_no_name():
    assert body.plain('-6, -3, 0, 3, 6') == '-6, -3, 0, 3, 6'
    assert body.plain('1,2') == '1,2'
    assert body.plain('Run 1,2') == '`Run 1,2`'


def sources(*entries):
    return told._sources({'inputs': [
        {'class': None, 'label': '', 'inherited': False, 'predicted': False, 'role': None,
         'mapped': False, **each}
        for each in entries]})


def test_what_a_source_is_is_said_once():
    table = {'class': 'table', 'inherited': True}
    model = {'class': 'model', 'predicted': True}
    assert sources({'class': 'field'}, {'class': 'field'}, {**model, 'label': SIM}) == (
        '3 records: 2 field, 1 model, 1 simulated')
    assert sources(table, table) == '2 inherited tables'
    assert sources({'class': 'field'}, table) == '2 records: 1 field, 1 inherited table'


def test_a_function_read_for_a_notch_is_beside_the_sources():
    f = np.arange(5.0, 501.0, 5.0)
    transfer = Frf(f, np.ones((1, f.size), complex), ['7Z+'], ['1Z+'])
    project = Project('Report')
    life = Environment('Life')
    life.add_event('Event', kind='random', duration_s=10.0)
    project.add('Flight', flight())
    life.add_source('Event', 'Flight', project['Flight'], 'field')
    for name, held in (('Transfer', transfer), ('Life', life),
                       ('Record', DerivationRecord('Life', 'Event')), ('Spec', random())):
        project.add(name, held)
    project.append_step('Record', 'combine', 'any.notch', {}, {}, ['Flight', 'Transfer'], ['Spec'])
    accept_no_check(project)
    project.issue_derivation('Record', 'A. Person', specification='Spec')
    facts = dict(told.sheet(project['Record'], project['Life'], project)['facts'])
    assert facts['Sources'] == '1 field record; beside it, 1 frequency response'


def test_an_adder_applied_to_what_was_made_of_a_source_says_where():
    steps = [{'reads': [{'name': 'Model'}, {'name': 'Flight'}],
              'produced': [{'name': 'Model PSDs'}, {'name': 'Flight PSDs'}]}]
    quality = [{'record': 'Model PSDs', 'step': 2, 'applied': {'uncertainty_db': 3.0}}]
    assert told._applied_to(quality, 'Model PSDs')
    assert told._applied_through(steps, quality, 'Model') == told._applied_to(quality, 'Model PSDs')
    assert told._applied_through(steps, quality, 'Flight') == []
    held = {'weight': 1.0, 'uncertainty_db': 3.0, 'applied': [],
            'applied_through': [{'step': 2, 'weight': 1.0, 'uncertainty_db': 3.0}]}
    said, = told._terms_said(held)
    assert said == ('uncertainty adder 3 dB stated by the event and not applied to it but to what '
                    'was made of it, in step 2')


def test_a_readings_tables_that_two_steps_read_alike_are_one():
    entry = {'record': 'Flight', 'bands_read': [{'low_hz': 5.0, 'depth_db': 1e-9}]}
    held = {'findings': [], 'quality': [{**entry, 'step': 1, 'operation': 'a'},
                                        {**entry, 'step': 2, 'operation': 'a'}]}
    text = body.quality_text(held, set())
    assert text.count('####') == 1 and ', Steps 1, 2' in text
    marked = body.quality_text(held, set(), {1: 'that step 2 replaced'})
    assert '*Step 1: a step that step 2 replaced.*' in marked


def test_a_difference_of_rounding_is_no_difference():
    assert body._no_hair({'mean': 2.2e-15, 'most': 0.4}) == {'mean': 0.0, 'most': 0.4}


def test_the_same_found_by_two_steps_is_one_place():
    found = {**look('Spike'), 'title': 'Spike', 'of_record': 'Flight', 'of_channel': '1Z+'}
    text = body.findings_text({'findings': [found, {**found, 'step': 2}]}, {}, lambda _each: '')
    assert text == '- Steps 1, 2, needs a look: Spike'


def test_every_open_finding_that_is_counted_is_listed():
    """What could not be checked has no size, no channel and no band to be told apart by: each is
    still a line of its own, in the report, in its count and in the count of the sheet."""
    words = ['Peak acceleration: no acceleration limit was given',
             'Peak velocity: no velocity limit was given',
             'Peak travel: no stroke limit was given', 'Peak force: no moving mass was given']
    found = [SpecifyFinding.of('cannot_check', record_name='Flight', effect=each, facts={'what': k}
                               ).as_dict() for k, each in enumerate(words)]
    # what two steps found alike is one
    held = [{'record': 'Flight', 'findings': found}, {'record': 'Flight', 'findings': found[:1]}]
    sheet, report, _page = told_of('random', random(), quality=held)
    section = report.split('### Findings')[1].split('###')[0]
    assert all(section.count(each) == 1 for each in words), section
    open_ = [line for line in section.split('\n') if 'not accepted by anyone' in line]
    counted_, = re.findall(r'(\d+) findings that need a look were not accepted', report)
    in_sheet, = re.findall(r'(\d+) open, needs a look', sheet)
    # a line each, but for those of one kind, which are the rows of one table
    assert int(counted_) == int(in_sheet) == len(open_) - 1 + len(words)


def test_the_content_of_an_object_is_no_part_of_a_note():
    _sheet, report, _page = told_of('random', random(), note=(
        f'Bracket, sha256:{"ab" * 32}, level 1'))
    assert 'Bracket, level 1' in report


def test_an_issued_specification_is_not_said_to_be_unissued():
    _sheet, report, _page = told_of('random', random())
    assert 'Check and issue' not in report


def test_a_waveform_that_is_no_motion_has_neither_velocity_nor_displacement():
    t = np.arange(1000) / 1000.0
    volts = TransientSpecification(t, np.sin(2 * np.pi * 10.0 * t)[np.newaxis],
                                   response_dof=['Drive'], ordinate_dim=['voltage'],
                                   ordinate_unit=['V'])
    sheet, _report, page = told_of('replication', volts)
    (table,) = page['specified']['tables']
    assert table['columns'] == ['Channel', 'Peak', 'Unit']
    assert 'integrated' not in sheet
    assert 'integrated from rest' in told_of('replication', record_of_motion())[0]


def test_a_heading_says_a_word_the_event_and_the_object_share_once():
    def said(event, name, revision='A'):
        return told._family({'event': event, 'specification': name, 'revision': revision})

    assert said('Table', 'Table Table Reference') == 'Table Reference'
    assert said('Road Shock', 'Road Shock Shock Limit Revision B', 'B') == 'Road Shock Limit'
    # and nothing else of a name
    assert said('Event', 'Table Table Reference') == 'Table Table Reference'
    assert said('Table', 'Table Tablet Limit') == 'Table Tablet Limit'


def test_the_events_of_a_specification_are_not_said_where_it_is_the_only_one():
    held = {'title': {'event': 'Cruise'}, 'chain': [], 'quality': [
        {'events_counted': [{'event': 'Cruise', 'seconds': 60.0}]}]}
    assert kinds.events_said(held) == ''
    held['quality'][0]['events_counted'].append({'event': 'Climb', 'seconds': 30.0})
    assert 'Climb' in kinds.events_said(held)


def test_a_notchs_levels_have_their_unit_over_them():
    _sheet, report, _page = told_of('random', random(), quality=[{'record': 'Flight', 'notches': [
        {'kind': 'response', 'limit': 10.0 * G, 'covers_hz': [5.0, 500.0], 'level': G,
         'reason': 'Bracket limit load', 'by': 'A. Person', 'at': 'then'}]}])
    heads = next(line for line in report.splitlines() if line.startswith('| Kind |'))
    assert '| Limit (g) |' in heads and '| Level (g) |' in heads
    assert 'By' not in heads and '| Unit' not in heads


def test_a_level_of_a_density_is_in_the_pages_own_unit():
    cell, _unit = body._cell_of('level', 0.4049, {'unit': '(m/s²)²/Hz'})
    assert cell.dimension == 'acceleration**2/frequency'


def test_a_part_kept_is_to_a_hundredth_of_its_length():
    assert kinds._part(1.99951, 11.99951) == '2 to 12'


def test_a_sweep_with_limits_and_no_recorded_tolerance_says_the_limits_it_has():
    level = np.full((2, 1), 2.0 * G)
    tone = SineTone('Sweep', 0.0, [20.0, 200.0], level, [1], [2.0],
                    warning_lower=level * 10 ** (-1.5 / 20),
                    warning_upper=level * 10 ** (1.5 / 20))
    spec = SineSweepSpecification([tone], ['1Z+'], ordinate_dim='acceleration', ordinate_unit='g')
    facts = dict(told_of('random', spec)[2]['facts'])
    assert facts['Tolerance'] == 'alarm +1.5 dB, −1.5 dB'


def test_a_shocks_table_has_the_knee_its_step_recorded():
    x = np.array([25.0, 50.0, 100.0, 200.0, 211.9, 400.0, 2016.0])
    points = [{'frequency_hz': f, 'level': level} for f, level in (
        (25.0, 16.0), (201.1, 1035.0), (2016.0, 1035.0))]
    level = np.exp(np.interp(np.log(x), np.log([25.0, 201.1, 2016.0]),
                             np.log([16.0, 1035.0, 1035.0]))) * 2.0     # a margin put on since
    at, held = kinds.defining(x, np.array([level, level * 1.4]), points)
    assert at.tolist() == [25.0, 201.1, 2016.0]
    assert held[0] == pytest.approx([32.0, 2070.0, 2070.0])
    assert held[1] == pytest.approx(1.4 * held[0])
    # and not breakpoints that are of another line
    points[1]['level'] *= 1.1
    assert kinds.defining(x, np.array([level]), points) is None


def test_a_figure_from_the_data_to_the_line_is_over_the_band_issued():
    project = issued('random', Specification(
        [50.0, 500.0], np.full((1, 2), 0.1 * G ** 2), response_dof=['1Z+'],
        reference_dof=['1Z+'], **DENSITY))
    blocks = told.derivation_blocks(project)
    project.add('Printed', Report('Before', blocks))
    views = [view for block in page_blocks(project['Printed'], project)
             for view in block.get('views') or () if view['view'] == 'spectrum'
             and len(view['series']) > 1]
    assert views and views[0]['x_home'] == pytest.approx([50.0, 500.0])


def test_a_narrowband_is_drawn_over_its_floor():
    band = Narrowband(100.0, 0.2 * G ** 2, width=20.0, name='Band 1')
    project = issued('random_and_tones', random(narrowbands=[band]), beside=[('Tones', tones())])
    (_name, record), = told._issued_in(project)
    (_held, page, _of, _record), = told._read([('Record', record)], project)
    project.add('Printed', Report('Before', told.sheet_blocks(page)))
    floor = next(view for block in page_blocks(project['Printed'], project)
                 for view in block.get('views') or () if view['view'] == 'spectrum')
    drawn = next(each for each in floor['series'] if 'Band 1' in each['name'])
    assert max(drawn['y']) == pytest.approx(0.3, rel=1e-3)
    assert [min(drawn['x']), max(drawn['x'])] == pytest.approx([90.0, 110.0], rel=1e-3)


def test_a_small_plot_has_no_blank_where_its_axis_has_no_name(tmp_path):
    """22 of the 134 pixels of a small plot were kept for the name of an axis that has none."""
    try:
        chrome = find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    t = np.arange(1000) / 1000.0
    y = 3.0 * G * np.sin(2 * np.pi * 10.0 * t)
    spec = TransientSpecification(t, np.array([y, y]), response_dof=['1Z+', '2Z+'],
                                  ordinate_dim=['acceleration'] * 2, ordinate_unit=['g'] * 2)
    project = issued('replication', spec)
    (_name, record), = told._issued_in(project)
    (_held, page, _of, _record), = told._read([('Record', record)], project)
    project.add('Printed', Report('Before', told.sheet_blocks(page)))
    (tmp_path / 'page.html').write_text(project._viewer_export('Printed'), encoding='utf-8')
    browser = _Chrome(chrome, 1000, 1000)
    try:
        browser.call('Page.enable')
        browser.call('Page.navigate', {'url': (tmp_path / 'page.html').as_uri()})
        deadline, found = time.monotonic() + 30, None
        while not found and time.monotonic() < deadline:
            found = browser.evaluate(
                "(() => { const p = document.querySelector('.panel'), "
                "o = p && p.querySelector('.u-over'); return o && o.clientHeight > 0 ? "
                "JSON.stringify([p.clientHeight, o.clientHeight]) : null; })()")
            time.sleep(0.1)
    finally:
        browser.close()
    panel, plot = json.loads(found)
    assert panel - plot < 50, (panel, plot)


def test_a_record_is_drawn_over_the_band_issued_and_no_further():
    """What a record has under and over the band took the axis decades below the line."""
    project = issued('random', Specification(
        [50.0, 500.0], np.full((1, 2), 0.1 * G ** 2), response_dof=['1Z+'],
        reference_dof=['1Z+'], **DENSITY))
    blocks = told.derivation_blocks(project)
    project.add('Printed', Report('Before', blocks))
    views = [view for block in page_blocks(project['Printed'], project)
             for view in block.get('views') or () if view['view'] == 'spectrum'
             and len(view['series']) > 1]
    assert views
    for each in views[0]['series']:
        assert min(each['x']) >= 50.0 * (1 - 1e-6), each['name']
        assert max(each['x']) <= 500.0 * (1 + 1e-6), each['name']


@pytest.mark.parametrize('label, words, value', [
    ('Shocks to run on each axis (0: not stated)', 'Shocks to run on each axis', 'not stated'),
    ('To, 0 for the band they share', 'To', 'the band they share')])
def test_a_label_that_says_what_zero_is_gives_the_value_its_words(label, words, value):
    assert body._HINT.fullmatch(label).group(1, 3) == (words, value)


def test_a_table_of_a_few_points_is_drawn_to_the_ends_of_the_band():
    x, y = figures._over(np.array([25.0, 2016.0]), np.array([20.0, 200.0, 2500.0]),
                         np.array([10.0, 100.0, 100.0]), table=True)
    np.testing.assert_allclose(x, [25.0, 200.0, 2016.0])
    np.testing.assert_allclose(y, [12.5, 100.0, 100.0])


@pytest.mark.parametrize('count, said', [
    (2, '; not drawn: the time histories Drop 1, Drop 2'), (5, '; not drawn: 5 time histories'),
    (0, 'from the data to the line')])
def test_a_figure_names_the_time_histories_it_cannot_draw(count, said):
    """A shock limit reads the drops themselves: the figure had the one table beside them, under a
    legend that says each source record is in it."""
    project = Project('Report')
    life = Environment('Life')
    life.add_event('Event', kind='shock', duration_s=0.02)
    f = np.geomspace(20.0, 2000.0, 41)
    drops = [f'Drop {k + 1}' for k in range(count)]
    for each in drops:
        project.add(each, TimeHistory(np.arange(100) / 1000.0, np.ones((1, 100)),
                                      response_dof=['1Z+']))
    level = np.full((1, f.size), 10.0 * G)
    kind = {'response_dof': ['1Z+'], 'ordinate_dim': 'acceleration', 'ordinate_unit': 'm/s**2'}
    for each in ('Old Levels', 'Limit'):
        project.add(each, Srs(f, level, **kind))
    for each in (*drops, 'Old Levels'):
        life.add_source('Event', each, project[each], 'field')
    project.add('Life', life)
    project.add('Record', DerivationRecord('Life', 'Event'))
    project.add('Spec', ShockSpecification(f, 2.0 * level, **kind))
    project.append_step('Record', 'combine', 'any.limit', {}, {}, [*drops, 'Old Levels'], ['Limit'])
    project.append_step('Record', 'shape', 'any.shape', {}, {}, ['Limit'], ['Spec'])
    for each in drops:
        project['Record'].accept(
            f'Record not screened ({each}): Nobody looked for faults in it: a spike or a clipped '
            'stretch in it is in the specification', 'A. Person', 'Seen.')
    accept_no_check(project)
    project.issue_derivation('Record', 'A. Person', specification='Spec')
    drawn, = (each for each in told.derivation_blocks(project) if each.get('mode') == 'derived')
    assert drawn['caption'].endswith(said)


def test_what_was_done_to_a_waveform_has_its_numbers_by_their_own_names():
    """The two factors of what ends a waveform at rest are `a` and `b`; `b` was printed as a
    fatigue exponent, in a table of ten columns with two or three cells filled a row."""
    said, tables = body._readings({'conditioning': [
        {'step': 'taper', 'samples': 2048, 'taper_s': 1.0},
        {'step': 'end_at_rest', 'a': [0.1, 0.2], 'b': [0.3, 0.4]}]})
    (words, first, found), = tables
    _title, columns, cells = body._tabled(words, first, found)
    assert not said and columns[1:] == ['What was done', 'With']
    assert cells[0][2] == 'samples 2048; taper 1 s'
    assert cells[1][2] == 'a 0.1, 0.2; b 0.3, 0.4'
    assert body._with({'step': 'x', 'method': "a sin(t), T the record's length"}) == (
        "method a sin(t), T the record's length")


def test_a_reading_in_words_is_no_name_and_a_density_has_its_capitals():
    said, _tables = body._readings({'cross_terms': "the records' weighted average coherence",
                                    'asd_ratio': 0.8318})
    assert said == ["cross terms the records' weighted average coherence", 'PSD ratio 0.8318']


def test_a_name_in_a_narrow_column_is_not_broken_inside_a_word(tmp_path):
    """Beside a long sentence the column of names was one letter short of `specification`."""
    try:
        chrome = find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    (tmp_path / 'page.html').write_text(
        f'<style>{standing._LONG}</style><section class="reads" style="width: 640px; '
        'font-size: 13px"><table><tr><td>4, 5</td><td><code>shock <span>specification</span>'
        f'</code></td><td>{"over the limit on average " * 40}</td></tr></table></section>',
        encoding='utf-8')
    browser = _Chrome(chrome, 800, 800)
    try:
        browser.call('Page.enable')
        browser.call('Page.navigate', {'url': (tmp_path / 'page.html').as_uri()})
        deadline, lines = time.monotonic() + 30, None
        while not lines and time.monotonic() < deadline:
            lines = browser.evaluate("(() => { const s = document.querySelector('span'); "
                                     "return s ? s.getClientRects().length : 0; })()")
            time.sleep(0.1)
    finally:
        browser.close()
    assert lines == 1


def test_a_measured_curve_ends_at_its_last_line_in_the_band_and_not_at_an_emptied_one():
    x, y = figures._over(np.array([20.0, 2000.0]), np.array([10.0, 100.0, 1884.0, 2114.0]),
                         np.array([1.0, 1.0, 1.0, 1e-13]))
    np.testing.assert_allclose(x, [100.0, 1884.0])
    np.testing.assert_allclose(y, [1.0, 1.0])


def test_a_choice_kept_as_a_number_is_given_in_its_words():
    assert labels.option('project.octave_bands', 6, 'per_octave') == '1/6 octave'


@pytest.mark.parametrize('name, words', [('full_scale', 'not given'), ('interval_s', 'as recorded'),
                                         ('quiet_to_s', 'none named')])
def test_a_zero_that_states_nothing_is_said_to(name, words):
    assert body.setting_said('project.screen_data', name, 0.0)[1] == words
    assert body.setting_said('project.screen_data', name, 2.0)[1] != words


def test_a_finding_named_by_its_number_is_named():
    held = {'quality': [{'step': 2, 'findings': [SpecifyFinding.of('missing', record_name='A').as_dict()]}]}
    assert body._numbered(held, 2, '1') == '1: missing values' and body._numbered(held, 2, '4') == '4'


def test_a_taper_is_told_in_words():
    said = body.repair_said({'kind': 'taper', 'channel': '1Z+', 'seconds': 0.004063, 'samples': 208})
    assert said.endswith(' tapered over 4.063 ms at each end, 208 samples in all')
