"""What a run's report judges is what the run held: one control error a control, the cross terms
of the matrix the run kept, and each pulse of a shock run at the level it was fired at. Read on
the golden runs (`schema/golden/runs/`)."""

from __future__ import annotations

import copy
import json
import math
import os
import re
import shutil

import numpy as np
import pytest

import hertzforge
from hertzforge import Project
from hertzforge.core.report import TEMPLATE_BUILDERS, TEST_TEMPLATES
from hertzforge.io import run_convert
from hertzforge.report import render_html
from hertzforge.report import run_records as rec

GOLDEN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      'schema', 'golden', 'runs')


@pytest.fixture(scope='module')
def projects(tmp_path_factory):
    held = {}
    for name in ('mimo_random', 'mimo_shock', 'srs', 'classical_shock'):
        folder = str(tmp_path_factory.mktemp('runs') / name)
        shutil.copytree(os.path.join(GOLDEN, name), folder)
        held[name] = Project.open(run_convert.convert(folder).path)
    return held


def _page(project):
    """The blocks of the run's report, and its words."""
    template = TEMPLATE_BUILDERS[TEST_TEMPLATES[project['Run Record'].test]]
    html = render_html(template(project, project.object_groups), project,
                       object_groups=project.object_groups, unit_system=hertzforge.SI)
    data = html.split('<script id="data" type="application/json">')[1].split('</script>')[0]
    blocks = json.loads(data.replace('<\\/', '</'))['blocks']
    return blocks, re.sub(r'\s+', ' ', ' '.join(
        re.sub(r'<[^>]+>', ' ', block.get('html', '')) for block in blocks))


def _of(blocks, caption):
    return next(block for block in blocks if block.get('caption', '').startswith(caption))


# ---- MIMO Random ----------------------------------------------------------------

def test_a_controls_error_is_one_number_and_says_what_it_is_against(projects):
    """The text, the bars and the ratio of the two levels printed beside it are one error."""
    from hertzforge.core.compliance import compare

    blocks, text = _page(projects['mimo_random'])
    report = projects['mimo_random']['Run Record'].end['report']
    bars = _of(blocks, 'RMS error by control channel')
    for k, (held, asked) in enumerate(zip(report['control_rms'], report['reference_rms'],
                                          strict=True)):
        error = 20.0 * math.log10(held / asked)
        assert (f'Control {k + 1} {held:.4g} g rms against its reference {asked:.4g} g rms, '
                f'{error:+.2f} dB') in text
    # the bars read the same loop, over the lines the specification covers: four of them here,
    # the first and the last by half
    project = projects['mimo_random']
    assert bars['values'] == [pytest.approx(compare(
        project['Specification'], project['control_spectra'], diagonal, 2 * k + 1, scale_db=0)[
            'difference_db'], abs=1e-3) for k, diagonal in enumerate((0, 4, 7, 9))]


def test_the_comparison_reads_the_last_loop_at_full_level(projects):
    """The first loop kept is a step below full level on any run that climbed."""
    project = copy.deepcopy(projects['mimo_random'])
    lines = project['Run Record'].results['control_spectra']['records']
    assert rec.full_level_records(project, 'control_spectra', last=True) == [1, 3, 5, 7]
    lines[0]['level_db'] = -6.0
    assert rec.full_level_records(project, 'control_spectra', last=True) == [1, 3, 5, 7]
    lines[1]['level_db'] = -3.0     # it never came to full level
    assert rec.full_level_records(project, 'control_spectra', last=True) is None


def test_the_cross_terms_of_a_run_that_kept_its_matrix_are_judged(projects):
    project = projects['mimo_random']
    blocks, text = _page(project)
    assert 'hold no cross terms' not in text and 'Matrix Grid NOT YET WRITTEN' not in text
    grid = _of(blocks, 'The control matrix against its specification')
    assert len(grid['rows']) == 4 and len(grid['headers']) == 5
    assert {cell.split(',')[0] for row in grid['rows'] for cell in row[1:]} <= {
        'within', 'outside', 'not judged'}
    terms = _of(blocks, 'Cross terms against the specification')
    assert len(terms['rows']) == 6
    for row in terms['rows']:
        assert row[1].split(':')[0] in ('in', 'out', 'not judged') and 'refused' not in str(row)
    # nothing is called out that the few averages of the matrix cannot tell
    assert 'scatter of 8 averages' in terms['caption']


def test_the_matrix_grid_gives_the_control_error_the_rest_of_the_report_gives(projects):
    """The last loop a run keeps is recorded as it stops, under level: neither the grid's diagonal
    nor its cross terms are read from it."""
    project = copy.deepcopy(projects['mimo_random'])
    kept = project['Run Record'].results
    kept['control_spectra']['records'][-1]['level_db'] = -33.0
    for matrix_loop in (2, 1):      # kept at the same loop, and at one before it
        kept['control_sdm']['records'][0]['loop_index'] = matrix_loop
        blocks, _text = _page(project)
        errors = _of(blocks, 'RMS error by control channel')['values']
        grid = _of(blocks, 'The control matrix against its specification')
        assert [row[k + 1].split(', ')[1] for k, row in enumerate(grid['rows'])] == [
            f'{error:+.1f} dB' for error in errors]
        said = ('loop 2, the last at 0 dB.' if matrix_loop == 2 else
                'the levels at loop 2, the last at 0 dB, and the cross terms at loop 1, the last '
                'matrix the run kept at that level.')
        assert said in grid['caption']
        assert f': loop {matrix_loop}, the last' in _of(
            blocks, 'Cross terms against the specification')['caption']


def test_the_drives_are_named_and_told_apart_by_pattern(projects):
    drives = _of(_page(projects['mimo_random'])[0], 'Drive spectra')
    named = [curve['label'] for curve in drives['curves']]
    assert [words.split(',')[0] for words in named] == [f'Shaker {k}' for k in (1, 3, 4, 2)]
    assert all('V rms' in words for words in named)
    assert len({curve['dash'] for curve in drives['curves']}) == 4
    assert 'record 0' not in json.dumps(drives)


def test_of_many_drives_the_worst_are_named_and_the_rest_are_a_band():
    from hertzforge.core.data import Psd
    from hertzforge.report.run_figures import drive_curves

    x = np.arange(10.0, 50.0)
    drives = Psd(x, np.array([np.full(x.size, 1.0 + k) for k in range(12)]),
                 response_dof=[str(k + 1) for k in range(12)], ordinate_dim=['voltage**2/frequency'] * 12,
                 ordinate_unit=['V**2/Hz'] * 12)
    curves = drive_curves(drives, list(range(12)), [f'Shaker {k + 1}' for k in range(12)],
                          hertzforge.SI)
    assert [curve['label'].split(',')[0] for curve in curves] == [
        'Shaker 12', 'Shaker 11', 'Shaker 10', 'The least of the other 9 drives',
        'The most of the other 9 drives']
    assert [curve['dash'] for curve in curves] == ['', 'dashed', 'dash-dot', 'dotted', 'dotted']


# ---- shock ----------------------------------------------------------------------

@pytest.mark.parametrize('name', ['mimo_shock', 'srs', 'classical_shock'])
def test_each_pulse_is_judged_at_the_level_it_was_fired_at(projects, name):
    project = projects[name]
    record = project['Run Record']
    blocks, _text = _page(project)
    srs, held = project['pulse_srs'], record.arrays['pulse_srs']['reference']
    controls = srs.num_records // 2
    channels = next(b for b in blocks if 'hock response spectra' in b.get('caption', '')
                    and b.get('channels'))['channels']
    assert sum(len(channel['responses']) for channel in channels) == srs.num_records
    # each pulse against its own target as the controller kept it, at the level it was fired at,
    # is the raised pulse against the full-level target
    for k in range(srs.num_records):
        control, pulse = divmod(k, 2)
        target = np.asarray(held[pulse] if held.ndim == 2 else held[pulse][control], float)
        error = 20.0 * np.log10(np.real(srs.ordinate[k]) / 9.80665 / target)
        channel = channels[control]
        drawn = 20.0 * (np.array(channel['responses'][pulse]['y'], float)
                        - np.array(channel['y'], float))
        assert np.sqrt(np.mean(drawn ** 2)) == pytest.approx(np.sqrt(np.mean(error ** 2)), abs=0.05)
    assert sum('at -6 dB' in each['label'] for channel in channels
               for each in channel['responses']) == controls


@pytest.mark.parametrize('name, levels', [
    ('mimo_shock', '-6 dB at 8.0 s, 0 dB at 11.0 s'),
    ('classical_shock', '-6 dB at 14.0 s, 0 dB at 17.0 s')])
def test_the_levels_a_shock_run_climbed_are_listed(projects, name, levels):
    assert rec.field_value(projects[name]['Run Record'], 'level_changes') == levels


def test_a_mimo_shock_run_has_its_verdicts_and_its_ladder(projects):
    blocks, text = _page(projects['mimo_shock'])
    assert 'NOT YET WRITTEN' not in text.split('Each Control Against Its Target')[1].split(
        'The Structure')[0]
    pulses = _of(blocks, 'Every pulse')
    assert [row[:3] for row in pulses['rows']] == [['1', '-6 dB', 'passed'], ['2', '0 dB', 'passed']]
    assert '1 pulse at -6 dB, 1 passed; 1 pulse at 0 dB, 1 passed' in text


def test_a_run_nobody_signed_names_who_had_control(projects):
    record = copy.deepcopy(projects['mimo_shock']['Run Record'])
    record.manifest['operator'] = ''
    record.log = [each for each in record.log if 'by' not in (each.get('data') or {})]
    assert rec.field_value(record, 'ran_by') == rec.NOT_RECORDED
    record.log.append({'kind': 'note', 'text': 'start', 'data': {'by': 'First Shift (controller)'}})
    assert rec.field_value(record, 'ran_by') == 'First Shift, who had control'


def test_a_run_report_made_before_says_what_it_said(tmp_path, monkeypatch):
    """An issued report is written again only while its page hashes as it did. `reports_of_runs.json`
    holds the blocks each template made at commit 777b154b9 of each golden run, with that page's
    hash: a better reading of a run is another name or a flag of a block made since. The hash is
    made again, by what is done here, when `identity.content_hash` is of something else or the
    golden run itself says something else; the blocks never are."""
    from hertzforge.core.report import Report
    from hertzforge.report.identity import content_hash

    # a project of that time holds its run as it was converted then, with the frames of its first
    # seconds at full level; one converted now has them over all of it
    monkeypatch.setattr(run_convert, '_held_at_level', lambda *_args, **_more: None)
    with open(os.path.join(os.path.dirname(__file__), 'data', 'reports_of_runs.json'),
              encoding='utf-8') as file:
        held = json.load(file)
    moved = []
    for name, made in held.items():
        folder = str(tmp_path / name)
        shutil.copytree(os.path.join(GOLDEN, name), folder)
        project = Project.open(run_convert.convert(folder).path)
        page = render_html(Report(made['title'], made['blocks']), project, hertzforge.SI,
                           object_groups=project.object_groups)
        if content_hash(page) != made['content']:
            moved.append(name)
    assert len(held) == 14 and not moved


def test_a_channel_tables_abort_levels_are_in_the_projects_units(projects):
    project = copy.deepcopy(projects['mimo_random'])
    table = project['Channel Table']
    for k in range(table.num_channels):
        table.set_cell('abort_velocity_ips', k, 100.0)
        table.set_cell('abort_displacement_mil', k, 500.0)
    blocks, _text = _page(project)
    held = _of(blocks, 'Instrumentation')
    row = dict(zip(held['headers'], held['rows'][0], strict=True))
    assert not [head for head in held['headers'] if '(in/s)' in head or '(mil)' in head]
    assert row['Abort Velocity (m/s)'] == '2.54'
    assert row['Abort Displacement (m)'] == '0.0127'
    # and no column that nobody filled
    assert all(any(str(each[k]).strip() for each in held['rows']) for k in range(len(held['headers'])))
