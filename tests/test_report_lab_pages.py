"""What a laboratory runs a test from: the sheet of a specification nobody has issued, and the page
of test requirements beside any."""

from __future__ import annotations

import html
import re

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core.data import SIM, Psd, Specification
from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.environment import Environment
from hertzforge.core.sine import SineSweepSpecification, SineTone
from hertzforge.record import RecordError, find_chrome
from hertzforge.report.lab_pages import ENTRIES, NOT_SPECIFIED, WORDS, find
from hertzforge.report.views import page_blocks
from hertzforge.service.ops_report import OPERATIONS
from hertzforge.units import SYSTEMS

G = 9.80665
NAME = 'Box, Vertical'


def random(channels=1, points=((20.0, 0.01), (80.0, 0.16), (500.0, 0.16), (1000.0, 0.02))):
    f, level = (np.array(each) for each in zip(*points, strict=True))
    dofs = [f'{k + 1}Z+' for k in range(channels)]
    held = np.tile(level * G ** 2, (channels, 1))
    return Specification(f, held, response_dof=dofs, reference_dof=dofs,
                         ordinate_dim='acceleration**2/frequency', ordinate_unit='g**2/Hz',
                         warning_lower=held / 2, warning_upper=held * 2,
                         abort_lower=held / 4, abort_upper=held * 4)


def project_of(spec=None):
    p = Project('Working')
    p.add(NAME, random() if spec is None else spec)
    return p


def pages(project, report, units='in-slinch-lbf-s (g)'):
    """The text of each text block of a report as its page has it."""
    drawn = page_blocks(project[report], project, SYSTEMS[units])
    return [re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', each['html']))
            for each in drawn if each['kind'] == 'text']


def the(pages, heading):
    return next(each for each in pages if heading in each)


def made_of(project, **entries):
    name = project.generate_report('specify', specification=NAME)
    if entries:
        project.report_test_requirements(name, NAME, **entries)
    return name


def rms(spec):
    f = np.geomspace(20.0, 1000.0, 200001)
    level = np.exp(np.interp(np.log(f), np.log(spec.abscissa), np.log(np.real(spec.ordinate[0]))))
    return [float(np.sqrt(np.trapezoid(level / (2 * np.pi * f) ** power, f)))
            for power in (0, 2, 4)]


# ---- the sheet of one that is not issued --------------------------------------------------------

def test_a_specification_nobody_issued_has_its_breakpoints_limits_and_slopes():
    project = project_of()
    text = the(pages(project, made_of(project)), 'Breakpoints')
    # the level and its limits at a point, and the slope: 12 dB over two octaves, level, and 9 dB
    # down over one
    for row in ('20 1.00E-02 6 5.00E-03 2.00E-02 2.50E-03 4.00E-02',
                '80 1.60E-01 0 8.00E-02 3.20E-01 4.00E-02 6.40E-01',
                '500 1.60E-01 -9 8.00E-02 3.20E-01 4.00E-02 6.40E-01',
                '1000 2.00E-02 1.00E-02 4.00E-02 5.00E-03 8.00E-02'):
        assert row in text.replace('−', '-'), (row, text)


def test_both_pages_give_three_significant_figures():
    project = project_of(random(points=((20.0, 0.0232), (47.3214, 0.718149), (177.83, 0.191867),
                                        (1258.925, 0.000196512))))
    said = pages(project, made_of(project, moving_mass=86.0 * 0.45359237, time_on_test=60.0))
    points = the(said, 'Breakpoints')
    assert '47.3 7.18E-01' in points and '178 1.92E-01' in points and '1260 1.97E-04' in points
    full = re.search(r'Full level, overall rms 1Z\+ (\S+) g ', the(said, 'Test Requirements'))
    assert len(full.group(1).replace('.', '')) == 3, full.group(0)
    # no number of either page has a fourth, once its leading zeros are off
    for text in (points, the(said, 'Test Requirements').split('What the Shaker Must Provide')[1]):
        for number in re.findall(r'(?<![\w.])\d[\d.]*(?:E[-+]\d+)?', text):
            digits = number.split('E')[0].replace('.', '').lstrip('0')
            assert len(digits) <= 3 or set(digits[3:]) == {'0'}, (number, text)

def test_the_sheet_says_nobody_approved_it_and_has_the_level_and_the_tolerance():
    project = project_of()
    text = the(pages(project, made_of(project)), 'Specification Sheet')
    assert 'Not Issued' in text and 'No person has approved it' in text
    assert f'{rms(random())[0] / G:.3g} g' in text and '1 control channel' in text
    assert 'alarm +3.01 dB' in text and 'abort +6.02 dB' in text
    assert 'not recorded for these levels' in text


def test_the_sheet_and_the_table_follow_a_level_changed_after_the_report_was_made():
    project = project_of()
    name = made_of(project)
    before = pages(project, name)
    project[NAME].ordinate[:] *= 4.0
    after = pages(project, name)
    level = rms(random())[0] / G
    assert f'{level:.3g} g' in the(before, 'Specification Sheet')
    assert f'{2 * level:.3g} g' in the(after, 'Specification Sheet')
    assert '20 4.00E-02 ' in the(after, 'Breakpoints')


def test_one_on_a_controllers_lines_says_how_many_points_and_gives_no_slope():
    f = np.arange(20.0, 1001.0, 5.0)
    project = project_of(random(points=[(each, 0.1) for each in f]))
    project[NAME].interpolation = 'bin'
    text = the(pages(project, made_of(project)), 'Breakpoints')
    assert f'{f.size} points' in text and 'Slope' not in text


def derived(seconds=60.0):
    """A project with an open derivation: a tolerance limit of three flights, the envelope of it
    with another limit, and the time on test."""
    project = Project('Derived')
    f = np.arange(20.0, 1001.0, 5.0)
    life = Environment('Life')
    life.add_event('Landing', kind='random', duration_s=10.0)
    for k in (1, 2, 3):
        flown = Psd(f, np.full((1, f.size), 0.01 * k * G ** 2), response_dof=['1Z+'],
                    reference_dof=['1Z+'], ordinate_dim='acceleration**2/frequency',
                    ordinate_unit='g**2/Hz')
        flown.source = SIM
        project.add(f'Flight {k}', flown)
        life.add_source('Landing', f'Flight {k}', project[f'Flight {k}'], 'field')
    project.add('Life', life)
    project.add('Limit', random())
    project.add(NAME, random(points=((20.0, 0.02), (1000.0, 0.02))))
    project.add('Record', DerivationRecord('Life', 'Landing'))
    def step(stage, operation, params, reads, made):
        project.append_step('Record', stage, operation, params, dict.fromkeys(params, 'person'),
                            reads, [made])

    step('combine', 'project.combine_sources',
         {'statistic': 'P95/50', 'coverage': 0.95, 'confidence': 0.5},
         [f'Flight {k}' for k in (1, 2, 3)], 'Limit')
    step('combine', 'project.combine_sources', {'statistic': 'envelope'}, ['Limit'], NAME)
    if seconds:
        step('margin_duration', 'project.set_test_duration', {'test_duration': seconds}, [NAME],
             NAME)
    return project


def test_an_open_derivation_says_how_the_levels_were_found_and_that_they_are_simulated():
    project = derived()
    text = the(pages(project, made_of(project)), 'Specification Sheet')
    assert 'Envelope' in text and 'over levels found as' in text and '95' in text
    assert 'Simulated data: in it' in text and 'on test 60 s' in text
    assert 'Not Issued' in text and 'Issued Revision' not in text
    # reading it for the page neither issues it nor changes it
    record = project['Record']
    assert not record.frozen and record.issued is None and record.specification is None


def test_levels_changed_since_the_derivation_made_them_have_none_of_its_statements():
    project = derived()
    name = made_of(project)
    project[NAME].ordinate[:] *= 2.0
    said = pages(project, name)
    assert 'not recorded for these levels' in the(said, 'Specification Sheet')
    assert '95' not in the(said, 'Specification Sheet').split('Specified as')[1].split('Tolerance')[0]
    assert re.search(rf'Time at full level {NOT_SPECIFIED}', the(said, 'Test Requirements'))


def test_a_time_beside_the_one_the_derivation_set_is_refused():
    project = derived()
    name = made_of(project)
    assert re.search(r'Time at full level 60 s Calculated',
                     the(pages(project, name), 'Test Requirements'))
    with pytest.raises(ValueError, match='sets 60 s on test'):
        project.report_test_requirements(name, NAME, time_on_test=30.0)
    project.report_test_requirements(name, NAME, time_on_test=60.0)


# ---- the test requirements ----------------------------------------------------------------------

def test_every_entry_nobody_made_prints_as_not_specified_and_is_counted():
    project = project_of()
    text = the(pages(project, made_of(project)), 'Test Requirements')
    # the words, the moving mass and the force it gives, and the time no derivation set
    owed = len(WORDS) + 3
    assert text.count(NOT_SPECIFIED) == owed and f'{owed} entries are not specified' in text
    for rows in ENTRIES.values():
        for _name, title, _what in rows:
            assert title in text


def test_what_is_entered_prints_with_who_set_it_and_is_no_longer_counted():
    project = project_of()
    name = made_of(project, fixture='Magnesium cube | first mode {{x.y}} at **1400 Hz**')
    text = the(pages(project, name), 'Test Requirements')
    assert 'Magnesium cube | first mode' in text and '**1400 Hz**' in text
    assert f'{len(WORDS) + 2} entries are not specified' in text
    assert re.search(r'1400 Hz\*\* Entered', text)


def test_the_projects_article_stands_where_nobody_entered_one():
    project = project_of()
    name = made_of(project, mounting='Bolted')
    before = the(pages(project, name), 'Test Requirements')
    project.set_details(article='Bracket', part_number='123-4')
    page = the(pages(project, name), 'Test Requirements')
    assert "Article Bracket, part number 123-4 The project's details" in html.unescape(page)
    assert before.count(NOT_SPECIFIED) == page.count(NOT_SPECIFIED) + 1
    project.report_test_requirements(name, NAME, article='Housing')
    assert 'Article Housing Entered' in the(pages(project, name), 'Test Requirements')


def test_the_shaker_is_asked_for_three_sigma_of_the_specification():
    project = project_of()
    mass = 20.0
    name = made_of(project, moving_mass=mass, time_on_test=60.0)
    acceleration, velocity, displacement = rms(random())
    text = the(pages(project, name), 'Test Requirements')
    inch, pound = 0.0254, 4.4482216
    for label, size, unit in (
            ('Acceleration', 3 * acceleration / G, 'g'),
            ('Velocity', 3 * velocity / inch, 'in/s'),
            ('Displacement', 6 * displacement / inch, 'in peak to peak'),
            ('Force', mass * acceleration / pound, 'lbf rms')):
        found = re.search(rf'{label} ([\d.,]+) {re.escape(unit)}', text)
        assert found, (label, text)
        assert float(found.group(1).replace(',', '')) == pytest.approx(size, rel=6e-3), label
    force = re.search(r'lbf rms, ([\d.,]+) lbf at 3 sigma', text)
    assert float(force.group(1).replace(',', '')) == pytest.approx(
        3 * mass * acceleration / pound, rel=6e-3)
    assert re.search(r'Time at full level 60 s Entered', text)
    # what a scale reads, in either system, and never slinches
    assert 'Moving mass 44.1 lb Entered' in text
    assert 'Moving mass 20 kg Entered' in the(pages(project, name, 'm-kg-N-s (g)'),
                                              'Test Requirements')


def test_it_prints_on_two_pages(tmp_path):
    try:
        find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    project = derived()
    path = tmp_path / 'sheet.pdf'
    project.export_report_pdf(made_of(project, axis='Z', moving_mass=20.0), str(path))
    assert len(re.findall(rb'/Type\s*/Page\b', path.read_bytes())) == 2


def test_a_swept_sine_is_asked_for_at_its_peaks_and_not_at_sigma():
    sine = SineSweepSpecification(
        [SineTone('Sweep', 0.0, [20.0, 200.0], np.full((2, 1), 2.0 * G), [0], [2.0])],
        ['1Z+'], ordinate_dim='acceleration', ordinate_unit='g')
    project = project_of(sine)
    text = the(pages(project, made_of(project)), 'Test Requirements')
    assert re.search(r'Acceleration 2(\.0+)? g peak', text) and 'sigma' not in text


def test_an_entry_stays_until_it_is_taken_out():
    project = project_of()
    name = made_of(project, mounting='Four bolts', axis='Z')
    project.report_test_requirements(name, NAME, axis='')
    at = find(project[name], NAME)
    assert project[name].blocks[at]['entries'] == {'mounting': 'Four bolts'}
    project.report_test_requirements(name, NAME, replace=True, axis='X')
    assert project[name].blocks[at]['entries'] == {'axis': 'X'}
    assert sum(b.get('lab_page') == 'requirements' for b in project[name].blocks) == 1


@pytest.mark.parametrize('given, said', [
    ({'colour': 'red'}, "no entry 'colour'"), ({'moving_mass': 0.0}, 'above zero'),
    ({'moving_mass': float('nan')}, 'above zero'), ({'time_on_test': -1.0}, 'above zero')])
def test_an_entry_the_page_cannot_use_is_refused_and_nothing_changes(given, said):
    project = project_of()
    name = made_of(project, axis='Z')
    with pytest.raises(ValueError, match=said):
        project.report_test_requirements(name, NAME, mounting='Bolts', **given)
    assert project[name].blocks[find(project[name], NAME)]['entries'] == {'axis': 'Z'}


def test_only_a_specification_has_test_requirements():
    project = project_of()
    name = made_of(project)
    project.add('Flight', Psd([20.0, 40.0], np.ones((1, 2)), response_dof=['1Z+']))
    with pytest.raises(TypeError, match='not a specification'):
        project.report_test_requirements(name, 'Flight', axis='Z')


def test_a_report_of_every_specification_has_a_sheet_each_and_no_page_of_blanks():
    project = project_of()
    project.add('Box, Lateral', random())
    name = project.generate_report('specify')
    said = pages(project, name)
    assert sum('Specification Sheet' in each for each in said) == 2
    assert not any('Test Requirements' in each for each in said)


def test_the_page_survives_a_save_and_a_rename(tmp_path):
    project = project_of()
    name = made_of(project, axis='Z axis of the box')
    project.rename(NAME, 'Renamed')
    path = tmp_path / 'saved.hforge'
    project.save(path)
    text = the(pages(Project.open(path), name), 'Test Requirements')
    assert 'Renamed' in text and 'Z axis of the box' in text


def test_an_issued_specification_has_the_page_right_after_its_own_sheet():
    project = derived()
    accept_no_check(project)
    project.issue_derivation('Record', 'A. Person', specification=NAME)
    name = made_of(project, fixture='Cube')
    said = pages(project, name)
    at = next(k for k, each in enumerate(said) if 'Test Requirements' in each)
    sheet = max(k for k, each in enumerate(said) if 'Specification Sheet' in each)
    assert 'Not Issued' not in said[at] and 'Cube Entered' in said[at]
    # the sheet, the table of its points, and then the page
    assert at == sheet + 2 and 'Frequency (Hz) Level' in said[at - 1]


def test_the_page_comes_after_the_lists_an_issued_sheet_is_signed_under():
    project = derived()
    project['Record'].add_sheet_line('The bay was empty.', 'A. Person')
    accept_no_check(project)
    project.issue_derivation('Record', 'A. Person', specification=NAME)
    name = made_of(project, fixture='Cube')
    blocks = project[name].blocks
    at = find(project[name], NAME)
    assert blocks[at - 1]['sign'] and 'The bay was empty.' in blocks[at - 1]['text']


def test_the_form_enters_a_line_and_leaves_what_was_there():
    project = project_of()
    name = made_of(project, axis='Z')
    operation = next(each for each in OPERATIONS if each.id == 'project.report_test_requirements')
    values = {each.name: each.default for each in operation.params}
    (reading,) = operation.run(project, {**values, 'report': name, 'specification': NAME,
                                         'fixture': 'Cube', 'moving_mass': 20.0})
    shown = {row['label']: row['value'] for row in reading['rows']}
    assert shown['Fixture'] == 'Cube' and shown['Test axis'] == 'Z'
    assert shown['Pass criteria'] == 'not specified'
    assert project[name].blocks[find(project[name], NAME)]['entries'] == {
        'axis': 'Z', 'fixture': 'Cube', 'moving_mass': 20.0}


def test_the_form_has_a_field_for_every_line_a_person_writes():
    operation = next(each for each in OPERATIONS
                     if each.id == 'project.report_test_requirements')
    assert set(WORDS) <= {each.name for each in operation.params}
