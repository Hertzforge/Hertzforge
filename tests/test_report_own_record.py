"""A run of a module with no report template of its own is reported from its own record: what the
run says of itself, and nothing a template written for another test would read into it."""

from __future__ import annotations

import copy
import json
import os
import re
import shutil

import pytest

import hertzforge
from hertzforge import Project
from hertzforge.io import run_convert
from hertzforge.report import render_html
from hertzforge.service import reports

GOLDEN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      'schema', 'golden', 'runs')
#: each module, the template it borrowed, and its name as a report gives it
OWN = {'mimo_twr': ('transient', 'MIMO Time Waveform Replication'), 'mimo_sine': ('sine', 'MIMO Sine'),
       'mimo_mixed': ('mixed_mode', 'MIMO Mixed Mode')}


@pytest.fixture(scope='module')
def projects(tmp_path_factory):
    held = {}
    for name in OWN:
        folder = str(tmp_path_factory.mktemp('runs') / name)
        shutil.copytree(os.path.join(GOLDEN, name), folder)
        held[name] = Project.open(run_convert.convert(folder).path)
    return held


def _made(project, **params):
    """The report's title, its drawn blocks and their words."""
    project = copy.deepcopy(project)
    report = project[reports.generate(project, {'template': 'run', **params})]
    html = render_html(report, project, object_groups=project.object_groups,
                       unit_system=hertzforge.SI)
    data = html.split('<script id="data" type="application/json">')[1].split('</script>')[0]
    blocks = json.loads(data.replace('<\\/', '</'))['blocks']
    return report.title, blocks, re.sub(r'\s+', ' ', ' '.join(
        re.sub(r'<[^>]+>', ' ', block.get('html', '')) for block in blocks))


def _table(blocks, caption):
    return next(block for block in blocks if block.get('caption', '').startswith(caption))


@pytest.mark.parametrize('chosen', ['run', 'by name', 'borrowed'])
@pytest.mark.parametrize('name', OWN)
def test_a_run_with_no_template_of_its_own_is_reported_from_its_record(projects, name, chosen):
    borrowed, module = OWN[name]
    project = projects[name]
    title, blocks, text = _made(project, **{'run': {}, 'by name': {'run': 'Run Record'},
                                            'borrowed': {'template': borrowed}}[chosen])
    assert title == f'{module} Run Report'
    first = blocks[0]['html']
    assert 'no report template of its own yet' in first and module in first
    # nothing is drawn or judged by a template written for another test
    assert {block['kind'] for block in blocks} <= {'text', 'table'}
    record = project['Run Record']
    for said in (record.manifest['title'], record.end['end']['message'].rstrip('.'),
                 record.run_id, 'Operator', 'Levels', 'Highest level reached: 0 dB', 'SIM'):
        assert said in text, said
    assert 'no figure starts' not in text and 'not in the run record' not in _verdict(text)
    judged = _table(blocks, 'Each control against its tolerance')
    assert [row[0].partition(',')[0] for row in judged['rows']][:4] == [
        row['description'] for row in record.table['rows'][:4]]
    assert _table(blocks, 'Instrumentation')['rows']


def _verdict(text):
    return re.search(r'Against its tolerances: (.*?) What the record', text)[1]


def test_a_replication_runs_errors_are_the_records_own(projects):
    _title, blocks, _text = _made(projects['mimo_twr'])
    plays = [line['row'] for line in
             projects['mimo_twr']['Run Record'].results['plays']['records']]
    held = _table(blocks, 'Every play')
    assert [row[3] for row in held['rows']] == [
        f'{each["verdict"]["global_rms_error_pct"]:.2f} %' for each in plays]
    last = _table(blocks, f'Each control at play {len(plays)}, the last at 0 dB')
    assert [(row[1], row[2]) for row in last['rows']] == [
        ('passed' if each['passed'] else 'not passed', f'{each["rms_error_pct"]:.2f} %')
        for each in plays[-1]['verdict']['controls']]


def test_a_dwell_is_called_a_dwell_at_its_frequency(projects):
    project = copy.deepcopy(projects['mimo_sine'])
    record = project['Run Record']
    assert 'a sweep from 80 to 81 Hz' in _made(project)[2]
    record.setup['config']['test'] = {'kind': 'dwell', 'freq_hz': 62}
    text = _made(project)[2]
    assert 'a dwell at 62 Hz' in text and 'sweep' not in text.replace('sweep pass', '')
    held = _table(_made(project)[1], 'Each control over the whole run')
    assert [row[1] for row in held['rows']] == [
        f'{round(each["worst_error_db"], 2) + 0.0:+.2f} dB' for each in record.end['report']['controls']]


def test_a_run_that_stopped_under_full_level_is_not_judged_at_it(projects):
    project = copy.deepcopy(projects['mimo_mixed'])
    record = project['Run Record']
    record.log[:] = [each for each in record.log if each['kind'] != 'level'
                     or each['data'].get('to_db', each['data'].get('level_db')) < 0]
    record.end['end'].update(outcome='aborted', level_db=-3.0,
                             message='Aborted (floor_envelope): the floor was outside.')
    record.end['outcome'].update(judged=[], all_within=None, full_level_s=None,
                                 judged_on='the tones and bands at every chunk at full level')
    record.arrays['drive_levels']['level_db'][record.arrays['drive_levels']['level_db'] == 0] = -3
    _title, blocks, text = _made(project)
    assert 'Highest level reached: -3 dB' in text and 'the floor was outside' in text
    assert _verdict(text).startswith('nothing was judged')
    assert 'did not reach full level' in _verdict(text)
    assert not [b for b in blocks if b.get('caption', '').startswith('Each control against its')]
    held = _table(blocks, 'Each control as the controller last read it')
    assert 'at -3 dB' in held['caption'] and len(held['rows']) == 4
    assert 'fail' not in text and 'one drive' not in text


def test_a_control_with_nothing_judged_is_not_within(projects):
    """A run stopped before full level: a count of none of none is no verdict."""
    for name in OWN:
        project = copy.deepcopy(projects[name])
        end = project['Run Record'].end
        end['outcome'].update(all_within=None, full_level_s=None)
        for each in end['outcome']['judged']:
            each.update(judged=0, within=0, fraction=None, worst=[])
        _title, blocks, text = _made(project)
        assert _verdict(text).startswith('nothing was judged'), name
        rows = _table(blocks, 'Each control against its tolerance')['rows']
        assert {(row[1], row[2], row[4]) for row in rows} == {('not judged', 'none judged', '-')}, name


def test_a_run_stopped_before_its_first_play_has_no_play_to_report(projects):
    project = copy.deepcopy(projects['mimo_twr'])
    record = project['Run Record']
    record.log[:] = [each for each in record.log if each['kind'] != 'play']
    record.results['plays']['records'] = []
    record.end['outcome'].update(judged=[], all_within=None, full_level_s=None)
    _title, blocks, text = _made(project)
    assert _verdict(text).startswith('nothing was judged') and 'Alarms: none' in text
    assert [b['caption'] for b in blocks if b['kind'] == 'table'] == ['Instrumentation']


def test_an_alarm_inside_a_play_is_listed_with_where_it_was(projects):
    text = _made(projects['mimo_twr'])[2]
    said = re.search(r'Alarms: (.*?) Overloads', text)[1]
    held = [each for entry in projects['mimo_twr']['Run Record'].log if entry['kind'] == 'play'
            for each in entry['data']['alarms']]
    assert held and said.count('in play') == len(held)
    assert 'in play 1 at' in said and '0.8647 against a bound of 0.8605' in said


def test_what_a_run_was_judged_on_is_said_without_the_names_of_its_files(projects):
    for name in OWN:
        said = _verdict(_made(projects[name])[2])
        assert not re.search(r'results |detail |control_|_level|, record ', said), said


def test_a_dwell_is_not_counted_as_a_sweep(projects):
    project = copy.deepcopy(projects['mimo_sine'])
    project['Run Record'].setup['config']['test'] = {'kind': 'dwell', 'freq_hz': 62}
    text = _made(project)[2]
    assert 'sweep' not in text and re.search(r'Counts: .*\bdwell', text)
