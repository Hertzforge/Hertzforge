"""The specification sheet and the derivation report of one derivation made as a person makes it on
the screen, from the example's records to an issued revision: what they print is what its steps
recorded, in words and in the units the project is shown in."""

from __future__ import annotations

import copy
import importlib.util
import json
import re
from pathlib import Path

import numpy as np
import pytest
from issue_checks import accept_no_check
from test_derivation_report import flight, issued, matrix, pages, said_on_each_page, short

from hertzforge import Project
from hertzforge.core.acts import PERSON
from hertzforge.core.compliance import specification_rms
from hertzforge.core.data import Specification
from hertzforge.core.derivation import open_findings
from hertzforge.core.environment import Environment
from hertzforge.core.ranges import figures
from hertzforge.core.report import Report
from hertzforge.io import report_template
from hertzforge.record import RecordError, find_chrome
from hertzforge.report import derivation as told
from hertzforge.report import derivation_body as body
from hertzforge.report import labels, recorded, render_html
from hertzforge.report.shown import in_units
from hertzforge.report.standing import margin_css
from hertzforge.report.views import page_blocks
from hertzforge.service.server import OPERATIONS
from hertzforge.units import SYSTEMS

EXAMPLE = (Path(__file__).resolve().parents[1] / 'examples' / 'specify_barc'
           / 'derive_specification.py')
CONTROL, LOOK = '113Z+', 'Origin not stated: Specification'


def _example():
    spec = importlib.util.spec_from_file_location('derive_specification_walk', EXAMPLE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


example = _example()


@pytest.fixture(scope='module')
def derived(tmp_path_factory):
    """The derivation up to its issue, as a file, with the profile that has its margin and the one
    that is compressed too."""
    session = example.Session()
    made, project = example.made_up_records(session), session.project
    example.service_life(session)
    life, name = example.LIFE, example.ONE
    # a table nobody said the origin of, a source of the event that no step reads
    project.add('Specification', Specification(
        [20.0, 2000.0], np.ones((1, 2)), response_dof=[CONTROL], reference_dof=[CONTROL],
        ordinate_dim='acceleration**2/frequency'))
    session.run('add_environment_source', environment=life, event='Descent',
                source='Specification', source_class='table')
    row = 1 + next(k for k, each in enumerate(made['gauges']) if each.startswith('113Z'))
    session.run('start_derivation', environment=life, event='Descent', name=name)
    example.screened(session, name)
    banded = []
    for each in session.run('reduce_data', derivation=name, spectrum='density', frame_s=0.5):
        banded += session.run('octave_bands', derivation=name, spectrum=each, records=str(row),
                              per_octave=6, keep=True)
    (limit,) = session.run('combine_sources', derivation=name, source=banded[0],
                           more='\n'.join(banded[1:]), statistic='P95/50', keep=True)
    (profile,) = session.run('shape_profile', max_breakpoints=12, derivation=name, limit=limit, shape='lines',
                             low=20.0, high=1800.0, keep=True)
    (margin,) = session.run('add_margin', derivation=name, specification=profile,
                            preset='nasa_protoflight', reason='An example of a protoflight margin')
    (compressed,) = session.run(
        'compress_test', derivation=name, source=margin, test_duration=60.0, exponent=7.0,
        convention='rms_exponent', q=10.0, basis='Example values, not a recommendation',
        allowed_db=1.0, steady_gaussian=True, keep=True)
    path = str(tmp_path_factory.mktemp('walk') / 'derived.hforge')
    project.save(path)
    return path, margin, compressed


def issue_of(path, specification, earlier=False):
    session = example.Session()
    session.project = project = Project.open(path)
    record, life = project[example.ONE], project[example.LIFE]
    for each in open_findings(project, record, life, life.event('Descent'), specification):
        if each.finding != LOOK:
            session.run('accept_derivation_finding', derivation=example.ONE,
                        finding=each.finding, by='Example Analyst', text='Seen')
    session.run('issue_derivation', with_open=True, derivation=example.ONE, by='Example Analyst',
                specification=specification, earlier=earlier)
    return project


@pytest.fixture(scope='module')
def compressed(derived):
    return issue_of(derived[0], derived[2])


@pytest.fixture(scope='module')
def uncompressed(derived):
    """The profile before the time on test was set is the one issued."""
    return issue_of(derived[0], derived[1], earlier=True)


def facts(project):
    return dict(told.sheet(project[example.ONE], project[example.LIFE], project)['facts'])


def test_the_duration_is_the_time_on_test_the_derivation_set(compressed):
    assert facts(compressed)['Duration'] == (
        'In service 2 min (120 s) each time, 10 times in the life (the event); on test 60 s for '
        f'20 min (1,200 s) of service, level added 3.717 dB, at exponent 7 on the rms: both chosen by {PERSON}')


def test_a_time_set_for_another_specification_is_said_to_be_of_that_one(uncompressed, derived):
    said = facts(uncompressed)['Duration']
    assert 'on test' not in said.replace('time on test', ''), said
    assert said.endswith(f'no step set a time on test for this specification; step 9 set 60 s '
                         f'for `{derived[2]}`, which is not the one issued'), said


#: the settings in seconds that are no time on test, of the operations a derivation records
NO_TEST_TIME = {
    # what a fatigue reading is taken over: it makes no specification
    ('project.fatigue', 'duration'), ('project.fatigue', 'test_duration'),
    # what the damage of a comparison at Check is taken over: it makes no specification either
    ('project.compare_component_test', 'test_seconds'),
    ('project.compare_component_test', 'service_seconds'),
    ('project.derive_reference_matrix', 'service_seconds'),
    ('project.derive_table_reference', 'service_seconds'),
    ('project.screen_data', 'quiet_from_s'), ('project.screen_data', 'quiet_to_s'),
    ('project.screen_data', 'interval_s'), ('project.reduce_data', 'frame_s'),
    ('project.reduce_data', 'stretch_s'), ('project.synthesize_shock_pulse', 'duration'),
    ('project.tailor_specification', 'duration_s'), ('project.tailor_feasibility', 'duration_s'),
    ('project.mixed_specification', 'sweep_seconds'), ('project.replication_reference', 'taper_s'),
    ('project.track_sweep', 'onset_s'), ('project.check_feasibility', 'duration'),
    *((operation, name) for operation in
      ('project.propose_shocks', 'project.propose_shocks_of_several') for name in
      ('lead', 'longest', 'separation', 'shortest', 'tail', 'window'))}


@pytest.mark.parametrize('params, said', [
    pytest.param({name: 90.0}, f'on test 90 s: chosen by {PERSON}', id=f'{operation}-{name}')
    for operation, name in sorted(told.TIMES_ON_TEST)])
def test_every_way_to_set_a_time_on_test_is_read(params, said):
    held = {'title': {'specification': 'Spec', 'duration_s': None}, 'presets': [], 'quality': [],
            'choices': [{'step': 1, 'param': name, 'by': 'person'} for name in params],
            'defaults': [], 'stages': {'margin_duration': [{
                'step': 1, 'operation': 'project.any', 'params': params, 'read': [],
                'made': ['Spec']}]}}
    assert told._duration(held) == said


def test_an_operation_with_a_new_time_is_one_the_sheet_was_told_of():
    """A setting in seconds of an operation a derivation records is a time on test the sheet
    reads, or is said here to be none."""
    times = {(op.id, param.name) for op in OPERATIONS
             if any(each.name == 'derivation' for each in op.params)
             for param in op.params if param.unit == 's'}
    assert times == set(told.TIMES_ON_TEST) | NO_TEST_TIME
    assert not set(told.TIMES_ON_TEST) & NO_TEST_TIME


def section(project, heading):
    """The lines of a section of the derivation report."""
    text = '\n\n'.join(block['text'] for block in told.derivation_blocks(project)
                       if block['kind'] == 'text')
    return re.split(r'\n#{2,3} ', text.split(f'### {heading}\n\n')[1])[0].strip().split('\n')


@pytest.mark.parametrize('case', ['compressed', 'uncompressed'])
def test_a_finding_left_open_is_counted_and_named(case, request):
    project = request.getfixturevalue(case)
    # one acceptance is of what the compressed test found, and the profile before it holds none of it
    accepted = len(project[example.ONE].acceptances) - (case == 'uncompressed')
    assert accepted
    assert facts(project)['Findings'] == (
        f'{accepted} accepted by a person; 1 open, needs a look: {LOOK}')
    assert [line for line in section(project, 'Findings') if LOOK in line] == [
        (f'- Sources, needs a look: {LOOK}: Every page of its report says that simulated data '
         'is not ruled out; not accepted by anyone')]


def test_the_findings_are_those_open_when_it_was_issued(compressed):
    """Without the project at hand, and with its event changed since, as it was issued."""
    record, life = compressed[example.ONE], compressed[example.LIFE]
    alone = told.content(record)['findings']
    assert [each['finding'] for each in alone if each['accepted'] is None] == [LOOK]
    held = life.event('Descent')['sources']
    source = next(each for each in held if each['object'] == 'Specification')
    label = source.get('label')
    try:
        source['label'] = 'HARDWARE'
        assert LOOK in facts(compressed)['Findings']
    finally:
        source['label'] = label


def test_open_findings_are_counted_by_how_much_they_matter():
    def said(*found):
        return told._findings_said({'acceptances': [], 'findings': [
            {'severity': severity, 'finding': finding, 'accepted': None, 'in_use': None}
            for severity, finding in found]}, told.SHEET_TEXTS[0])

    assert said() == '0 accepted by a person; none open'
    assert said(('note', 'Low'), ('look', 'Gap'), ('blocks', 'Spike'), ('look', 'Gap')) == (
        '0 accepted by a person; 1 open, blocks issue: Spike; 1 open, needs a look: Gap; '
        '1 open, note: Low')
    many = said(*(('look', f'Gap {k}') for k in range(5)))
    assert many == '0 accepted by a person; 5 open, needs a look: named in the derivation report'


OWN = "this project's own"


def limited(statistic):
    """A project whose limit over three sources is by this statistic, issued."""
    given = {'tolerance': {'coverage': 0.9, 'confidence': 0.6}, 'mean_k': {'k': 2.0},
             'distribution_free': {'coverage': 0.6, 'confidence': 0.5},
             'mean_db': {'above_db': 3.0}}.get(statistic, {})
    session = example.Session()
    project, life = session.project, Environment('Life')
    life.add_event('Event', kind='random', duration_s=10.0)
    for k in range(3):
        project.add(f'Flight {k}', flight())
        project[f'Flight {k}'].ordinate *= 1.0 + 0.01 * k       # three records, and no copies
        life.add_source('Event', f'Flight {k}', project[f'Flight {k}'], 'field')
    project.add(example.LIFE, life)
    session.run('start_derivation', environment=example.LIFE, event='Event', name=example.ONE)
    (limit,) = session.run('combine_sources', derivation=example.ONE, source='Flight 0',
                           more='Flight 1\nFlight 2', statistic=statistic, keep=True, **given)
    (made,) = session.run('shape_profile', max_breakpoints=12, derivation=example.ONE, limit=limit, shape='lines',
                          low=20.0, high=1800.0, keep=True)
    accept_no_check(session.project)
    session.run('issue_derivation', with_open=True, derivation=example.ONE, by='Example Analyst',
                specification=made)
    return project


LIMITS = {
    'P95/50': ('P95/50, maximum expected environment (k = 1.938, 3 records): NASA-STD-7001C (2026), 4.5.2 (the '
               'maximum expected flight level); SMC-S-016 (2014), 3.27 (the maximum predicted environment, '
               'random vibration) and 3.51 (the statistic, not its fixed 4.9 dB)'),
    'P99/90': 'P99/90, qualification level (k = 7.34, 3 records): SMC-S-016 (2014), B.1.1',
    'P99/50': 'P99/50, program convention (k = 2.764, 3 records): A program convention, not a requirement of any standard read',
    'tolerance': f'Tolerance limit 90 / 60 (k = 1.806, 3 records): {OWN}',
    'distribution_free': f'Distribution-free limit 60 / 50 (3 records): {OWN}',
    'envelope': f'Envelope (3 records): chosen by {PERSON}',
    'mean_k': f'Mean plus k sigma (k = 2, 3 records): {OWN}',
    'mean_db': f'Mean plus a margin of 3 dB (3 records): {OWN}'}


def test_every_limit_the_form_offers_is_one_the_sheet_is_asked_for():
    (op,) = [op for op in OPERATIONS if op.id == 'project.combine_sources']
    (param,) = [each for each in op.params if each.name == 'statistic']
    assert {each.value for each in param.options} == set(LIMITS)


@pytest.mark.parametrize('statistic', LIMITS)
def test_a_statistic_and_its_source_are_each_said_once(statistic):
    project = limited(statistic)
    assert facts(project)['Statistic'] == LIMITS[statistic]
    # and the report prints no coverage or factor beside it that the limit was not made with
    said = ' '.join(section(project, 'Settings'))
    assert ('Coverage' in said) == (statistic in ('tolerance', 'distribution_free'))
    assert ('Above the mean' in said) == (statistic == 'mean_db')


@pytest.fixture(scope='module')
def example_project():
    return example.derive()[0].project


#: a name that is code's and no word's, but for a hash or a file's name, which are as they are
CODE = re.compile(r'[a-z]+_[a-z_]+|project\.')


def printed(project):
    """Every line of the report of a project's specifications, its sheet first, and captions."""
    for block in told.specification_blocks(project):
        yield from block.get('text', block.get('caption', '')).split('\n')


@pytest.mark.parametrize('case', ['compressed', 'uncompressed'])
def test_nothing_printed_is_a_name_only_the_code_has(case, request):
    files = re.compile(r'`[^`]*\.[a-z0-9]{2,5}` \(SHA-256')
    lines = list(printed(request.getfixturevalue(case)))
    assert len(lines) > 100
    assert [line for line in lines if CODE.search(files.sub('', line))] == []


def test_the_margin_is_named_as_the_form_names_it(compressed):
    (op,) = [op for op in OPERATIONS if op.id == 'project.add_margin']
    label = next(option.label for param in op.params for option in param.options
                 if option.value == 'nasa_protoflight')
    assert label == 'NASA-STD-7001 protoflight, +3 dB'
    assert facts(compressed)['Margin'].startswith(f'{label}: NASA-STD-7001C (2026), Table 1. '
        'Reason: `An example of a protoflight margin`; ')
    chosen = section(compressed, 'Settings')
    assert any(line.startswith(f'Where the last column names nobody, set by {PERSON}')
               for line in chosen)
    assert '|  | Reason | `An example of a protoflight margin` |  |' in chosen
    assert '|  | Lowest frequency of interest | not given | default |' in chosen


def test_a_name_a_person_gave_is_not_put_in_other_words():
    assert labels.in_words('sweep_rate_1 of my_data') == 'sweep_rate_1 of my_data'
    assert labels.in_words('project.add_margin by nasa_protoflight', 'project.add_margin') == (
        'Add Margin by NASA-STD-7001 protoflight, +3 dB')
    assert labels.setting('project.not_there', 'wobble') is None


#: the systems a project is shown in, with what each calls a density and an rms, and how many of
#: them are in the m/s² of SI
SHOWN = [('in-slinch-lbf-s (g)', 'g²/Hz', 'g', 9.80665), ('m-kg-N-s (g)', 'g²/Hz', 'g', 9.80665),
         ('m-kg-N-s', '(m/s²)²/Hz', 'm/s²', 1.0)]


def drawn(project, system):
    """The sheet as a page has it in a unit system: its texts and its views."""
    blocks = told.derivation_blocks(project)
    end = next(k for k, block in enumerate(blocks)
               if block.get('text', '').startswith('## Derivation of'))
    page = page_blocks(Report('Sheet', blocks[:end]), project, SYSTEMS[system])
    return (re.sub(r'<[^>]+>', ' ', ' '.join(block.get('html', '') for block in page)),
            [view for block in page if block['kind'] == 'figure' for view in block['views']])


@pytest.mark.parametrize(('system', 'density', 'rms', 'size'), SHOWN)
def test_the_sheet_is_in_the_units_the_project_is_shown_in(compressed, system, density, rms, size):
    spec = compressed[compressed[example.ONE].specification['name']]
    text, views = drawn(compressed, system)
    level = np.real(spec.ordinate[0]) / size ** 2
    # one channel in one unit: both are said once, over the table
    assert re.search(rf'{re.escape(CONTROL)}\s*, every level in\s+{re.escape(density)}', text)
    for value in level:
        assert re.search(rf'\s{re.escape(figures(value))}\s', text)
    assert f'Overall rms: {CONTROL} {figures(specification_rms(spec, 0) / size)} {rms}' in text
    assert '{{' not in text
    assert density in ('g²/Hz',) or 'g²/Hz' not in text
    assert len(views) == 1
    for view in views:
        assert view['y']['unit'] == density
        # drawn at points of its own, on the lines between those of the table
        line = np.exp(np.interp(np.log(view['series'][0]['x']), np.log(spec.abscissa),
                                np.log(level)))
        assert np.allclose(view['series'][0]['y'], line, rtol=1e-3)


def test_a_setting_typed_in_other_units_is_printed_in_those_shown():
    label, said = body.setting_said('project.synthesize_shock_pulse', 'stroke', 0.0254)
    assert label == 'Stroke, peak to peak'
    assert in_units(said, SYSTEMS['in-slinch-lbf-s (g)']) == '1 in'
    assert in_units(said, SYSTEMS['m-kg-N-s']) == '0.0254 m'


def test_what_a_person_wrote_is_no_quantity():
    for text in ('{{si:lots:force}}', '{{si:1.0:wobble}}', '{{Data.num_records}}', 'si:1.0:force'):
        assert in_units(text, SYSTEMS['m-kg-N-s']) == text


@pytest.mark.parametrize('controls', [1, 2])
def test_the_limits_go_by_one_name_on_the_plot_and_in_the_table(controls):
    """The name the control service gives the same pair (`core.limit_words`)."""
    project = short() if controls == 1 else issued('random', matrix(2, 3))
    blocks = told.derivation_blocks(project)
    words = ' '.join(str(block) for block in blocks)
    figures = [block for block in page_blocks(Report('One', blocks), project)
               if block['kind'] == 'figure']
    words += ' '.join(str(each) for block in figures for each in (
        block['caption'], block.get('panels'), *(line['name'] for view in block['views']
                                                 for line in view['series'])))
    assert 'Alarm low' in words and 'Alarm high' in words and 'alarm limits dashed' in words
    assert ('Alarm, upper' if controls == 1 else 'Alarm limits') in words
    assert not re.search('tolerance limit|warning (low|high|limit)|tolerance, ', words, re.IGNORECASE)


@pytest.mark.parametrize('of', ['compressed', 'uncompressed', 'example_project'])
def test_one_control_of_a_few_points_has_its_plot_and_its_table(of, request, tmp_path):
    """On one printed page, with nothing left out, and what a screen found of the data on the next."""
    project = request.getfixturevalue(of)
    blocks = told.derivation_blocks(project)
    after = next(k for k, block in enumerate(blocks)
                 if block.get('text', '').startswith('## Derivation of'))
    assert [block['kind'] for block in blocks[:after]] == ['text', 'plot', 'text', 'text']
    assert blocks[3]['new_page'] and '400 samples with no value' in blocks[3]['text']
    assert blocks[1]['caption'].startswith(f'{blocks[1]["source"]}, revision A')
    assert 'Not here' not in blocks[0]['text']
    note, _blank, heads, *_lines = blocks[2]['text'].splitlines()
    assert note.startswith(f'`{CONTROL}`, every level in ')
    assert '| Frequency (Hz) |' in heads and 'Channel' not in heads and 'Unit' not in heads
    assert CONTROL not in blocks[2]['text'].partition('\n')[2]
    try:
        find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    printed = Project('Printed')
    printed.add(blocks[1]['source'], project[blocks[1]['source']])
    printed.add('Sheet', Report('Sheet', [
        {'kind': 'text', 'text': 'Before.'}, *blocks[:after],
        {'kind': 'text', 'text': 'After.', 'new_page': True}]))
    with open(printed.export_report_pdf('Sheet', str(tmp_path / 'sheet.pdf')), 'rb') as file:
        assert pages(file.read()) == 4, 'before, the sheet, its list, after'


@pytest.mark.parametrize('of', ['compressed', 'uncompressed'])
def test_the_sheet_alone_is_one_printed_page_and_the_page_of_what_it_rests_on(of, request, tmp_path):
    project = request.getfixturevalue(of)
    whole = told.derivation_blocks(project)
    end = next(k for k, block in enumerate(whole)
               if block.get('text', '').startswith('## Derivation of'))
    alone = told.sheet_report(project)
    name = project[example.ONE].specification['name']
    *sheet, rests_on = whole[:end]
    assert rests_on['new_page'] and rests_on['text'].startswith('### Assumptions and Known')
    assert alone.blocks == [*({key: each for key, each in block.items() if key != 'new_page'}
                              for block in sheet), rests_on]
    assert alone.title == f'Specification Sheet: {name}, Revision A' and alone.marking == ''
    assert told.sheet_report(project, whole[1]['source']).blocks == alone.blocks
    # its heading is its title, drawn once
    assert '#report > h1 { display: none; }' in margin_css(alone)
    assert 'h1 {' not in margin_css(Report('Another', alone.blocks))
    try:
        find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    printed = Project('Printed')
    printed.add(whole[1]['source'], project[whole[1]['source']])
    printed.add('Sheet', alone)
    path = printed.export_report_pdf('Sheet', str(tmp_path / 'sheet.pdf'))
    with open(path, 'rb') as file:
        assert pages(file.read()) == 2
    words, _rests_on = said_on_each_page(path)
    assert words.count('Specification Sheet') == 1 and 'UNCLASSIFIED' not in words


def test_the_sheet_alone_is_of_one_issued_specification():
    with pytest.raises(ValueError, match='none is issued'):
        told.sheet_report(Project('Empty'))
    with pytest.raises(ValueError, match='holds no specification'):
        told.sheet_report(short(), 'Another')


@pytest.mark.parametrize('marking', ['', 'Handle with Care'])
def test_a_marking_is_on_a_page_only_where_a_person_set_one(marking, uncompressed, tmp_path):
    """As it was typed, top and bottom; the general report and the sheet alike."""
    general = Report('General', [{'kind': 'text', 'text': 'Words.'}])
    assert general.marking == '' and margin_css(general) == ''
    sheet = told.sheet_report(uncompressed)
    for report in (general, sheet):
        report.marking = marking
        css = margin_css(report)
        assert css.count('Handle with Care') == 2 * bool(marking)
        assert 'UNCLASSIFIED' not in css
        page = render_html(report, uncompressed)
        assert f'"marking": "{marking}"' in page.replace('":"', '": "')
        # an empty box would still hold its line
        assert 'content: ""' not in css
    # what a page says of its data is no marking, and stays
    assert 'SIMULATED' in margin_css(sheet)


def test_a_file_that_holds_a_marking_keeps_it(tmp_path):
    """One saved when a report was marked UNCLASSIFIED by default cannot be told from one a
    person marked so."""
    for marking in ('', 'UNCLASSIFIED'):
        project = Project('One')
        project.add('Report', Report('R', [], marking=marking))
        project.save(str(tmp_path / 'one.hforge'))
        assert Project.open(str(tmp_path / 'one.hforge'))['Report'].marking == marking
        path = tmp_path / 'one.hftemplate'
        report_template.save(project['Report'], str(path))
        assert report_template.load(path).marking == marking
    held = json.loads(path.read_text(encoding='utf-8'))
    del held['marking']
    path.write_text(json.dumps(held), encoding='utf-8')
    assert report_template.load(path).marking == ''


def test_what_was_open_at_issue_is_read_from_the_record_that_holds_it(uncompressed):
    record = uncompressed[example.ONE]
    read = told.content(record, None, uncompressed)['findings']
    held = copy.deepcopy(record)
    for open_then in ([], [{'step': 0, 'severity': 'look', 'finding': 'Seen at issue',
                            'effect': 'Of no matter'}]):
        held.issued[recorded.OPEN_FINDINGS] = open_then
        found = [each for each in told.content(held, None, uncompressed)['findings']
                 if each['severity'] == 'look' and each['accepted'] is None]
        assert [(each['step'], each['finding']) for each in found] == [
            (each['step'] + 1, each['finding']) for each in open_then]
    assert LOOK in [each['finding'] for each in read]


def test_the_time_in_service_a_damage_test_records_is_said():
    step = {'step': 1, 'operation': 'project.damage_test',
            'params': {'test_duration': 60.0, 'b': 5.0}}
    for service, words in (({}, 'on test'), ({recorded.SERVICE_DURATION: 1200.0},
                                             '60 s for 20 min (1,200 s) of service')):
        held = {'quality': [{'step': 1, **service}], 'presets': [], 'choices': [
            {'step': 1, 'param': 'test_duration', 'by': 'person', 'name': 'A. Person'},
            {'step': 1, 'param': 'b', 'by': 'agent', 'name': 'helper'}], 'defaults': []}
        said = told._time_said(held, step, 'test_duration')
        assert said.startswith('60 s') and ('of service' in said) == bool(service)
        assert words in f'on test {said}'
        assert said.endswith(': chosen by a person; at exponent 5 on the rms: chosen by an agent')


def test_a_preset_is_said_in_the_words_recorded_beside_its_name():
    entry = {'step': 1, 'operation': 'any', 'name': 'a_name', 'reference': 'Book 1', 'sets': {}}
    assert told._preset_label(entry) is None
    assert told._preset_label({**entry, recorded.PRESET_LABEL: 'A margin'}) == 'A margin'
    margins = {'margins': [{'name': 'a_name', recorded.PRESET_LABEL: 'A margin', 'db': 3.0}]}
    assert told._labeled(margins) == {'margins': [{'name': 'A margin', 'db': 3.0}]}
