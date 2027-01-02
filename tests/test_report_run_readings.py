"""What a new report reads of a run where the first readings fell short: its alarms wherever the module
keeps them, one clock, the level it started at, and a run that kept no time history."""

from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.data import TimeHistory
from hertzforge.core.report import only_the_run
from hertzforge.io import run_convert
from hertzforge.report import render_html, run_records
from hertzforge.report.viewer import viewer_html
from hertzforge.report.views import page_blocks
from hertzforge.service import reports

GOLDEN = Path(__file__).resolve().parents[1] / 'schema' / 'golden' / 'runs'
#: every module that keeps a run record a report reads
KINDS = ('classical_shock', 'explorer', 'mimo_mixed', 'mimo_random', 'mimo_shock', 'mimo_sine',
         'mimo_twr', 'mixed', 'playback', 'random', 'recorder', 'sine', 'srs', 'twr')


@pytest.fixture(scope='module')
def projects(tmp_path_factory):
    held = {}
    for name in KINDS:
        folder = tmp_path_factory.mktemp('runs') / name
        shutil.copytree(GOLDEN / name, folder)
        held[name] = Project.open(run_convert.convert(str(folder)).path)
    return held


def _alone(project):
    """`project` as a run made with its streams switched off, beside a recording of something else."""
    project = copy.deepcopy(project)
    project.remove(*(name for name, obj in project.items() if isinstance(obj, TimeHistory)))
    project['Flight'] = TimeHistory(np.arange(256) / 256.0, np.zeros((1, 256)), response_dof=['1Z+'])
    return project


def _said(project, field):
    return run_records.field_value(project['Run Record'], field)


@pytest.mark.parametrize('kind', KINDS)
def test_a_run_with_its_streams_off_says_it_kept_no_time_history(projects, kind):
    project = _alone(projects[kind])
    for params in ({}, {'run': 'Run Record'}):
        report = project[reports.generate(project, {'template': 'run', **params})]
        page = ' '.join(block.get('html', '') + block.get('caption', '') for block in page_blocks(
            report, project, object_groups=project.object_groups))
        assert '256 Hz' not in page and 'Flight' not in str(report.blocks)
        text = ' '.join(block['text'] for block in report.blocks if block['kind'] == 'text')
        assert '@basis:TimeHistory' not in str(report.blocks)
        # the places left open are for the article's own geometry, which may still be added
        assert not re.findall(r'\[no (?:value|table)|\[no figure (?!starts "Test geometry)', page)
        # the three with no template of their own report nothing of the streams, nor does Signals
        assert kind in ('mimo_twr', 'mimo_sine', 'mimo_mixed', 'playback') or (
            'kept no time history' in text)


def _alarms_held(record):
    """How many alarms `record` holds, by where each module keeps them."""
    kinds = [entry['kind'] for entry in record.log]
    inside = sum(len(entry['data'].get('alarms') or ()) + bool(entry['data'].get('trip'))
                 for entry in record.log if entry['kind'] == 'play')
    return kinds.count('alarm') + inside


@pytest.mark.parametrize('kind', KINDS)
def test_every_alarm_a_run_kept_is_listed(projects, kind):
    record = projects[kind]['Run Record']
    said = _said(projects[kind], 'run_alarms')
    held = _alarms_held(record)
    if kind == 'mixed':     # which logs none: a part's alarm is a reading beside its level
        held += sum(int((np.nanmax(record.arrays[name]['alarm'], axis=-1) == 1).sum())
                    for name in ('floor_levels', 'tone_levels', 'band_levels')
                    if name in record.arrays)
    assert (said == 'none') == (held == 0), said
    assert said == 'none' or len(said.split('; ')) >= held


def test_a_mixed_runs_alarm_readings_are_named_with_their_part(projects):
    project = copy.deepcopy(projects['mixed'])
    record = project['Run Record']
    levels = record.arrays['tone_levels']
    levels['alarm'] = np.zeros(levels['error_db'].shape)
    levels['alarm'][..., 0, :2] = 1
    levels['error_db'][..., 0, :2] = -4.0
    said = _said(project, 'run_alarms')
    assert record.results['tone_levels']['parts'][0] in said and 'worst -4.00 dB' in said


def test_a_pulse_with_bands_outside_and_no_alarm_entry_is_an_alarm(projects):
    project = copy.deepcopy(projects['srs'])
    record = project['Run Record']
    record.log[:] = [each for each in record.log if each['kind'] != 'alarm']
    pulse = next(each for each in record.log if each['kind'] == 'pulse')
    pulse['data'].update(alarm_bands=3, abort_bands=1)
    said = _said(project, 'run_alarms')
    assert '3 bands outside the alarm band' in said and '1 band outside the abort band' in said


def test_a_level_says_what_the_run_started_at_on_the_stations_clock(projects):
    project = copy.deepcopy(projects['mimo_random'])
    record = project['Run Record']
    record.manifest['start']['station_frame'] = 1000
    rate = record.manifest['grid']['fs_hz']
    record.log[:] = [
        {'at_unix': 0.0, 'frame': None, 'kind': 'state', 'text': 'a', 'data': {'to': 'armed'}},
        {'at_unix': 1.0, 'frame': 1000 + 10 * rate, 'kind': 'state', 'text': 'b',
         'data': {'to': 'engaged'}},
        {'at_unix': 1.5, 'frame': 1000 + 20 * rate, 'kind': 'level', 'text': 'c',
         'data': {'from_db': -6.0, 'to_db': 0.0}}]
    assert _said(project, 'run_levels') == '-6 dB at 10.0 s, 0 dB at 20.0 s'
    record.log.pop()
    record.setup['resolved']['schedule']['levels'] = [{'db': -3.0, 'dwell_s': None}]
    assert _said(project, 'run_levels') == '-3 dB at 10.0 s'


def test_the_grid_says_its_rule_and_how_high_a_narrow_band_reads():
    from types import SimpleNamespace

    from hertzforge.report.run_figures import _grid_rule

    def of(n):
        lines = 160.0 + 2.0 * np.arange(n)
        return _grid_rule(SimpleNamespace(frequency=lines, levels=[SimpleNamespace(
            result={'lines': n, 'band': (lines[0], lines[-1])})]))

    assert 'within 3 dB' in of(400) and 'read high' not in of(400)
    assert 'On a band of 4 lines' in of(4) and 'high by about 1.2 dB' in of(4)


def test_a_printed_page_has_no_placeholder(projects, tmp_path):
    """The Report screen's own words, printed: a run with its streams off, beside a recording of
    something else."""
    from hertzforge.figure import print_pdf
    from hertzforge.record import RecordError, find_chrome

    try:
        find_chrome()
    except RecordError as reason:
        pytest.skip(str(reason))
    if not shutil.which('pdftotext'):
        pytest.skip('no pdftotext')
    project = _alone(projects['mimo_random'])
    report = project[reports.generate(project, {'template': 'run'})]
    path = print_pdf(viewer_html(report, project, object_groups=project.object_groups),
                     tmp_path / 'page.pdf')
    text = subprocess.run(['pdftotext', '-layout', str(path), '-'], capture_output=True, text=True,
                          check=True).stdout
    said = re.sub(r'\s+', ' ', text)
    assert 'The run kept no time history.' in said and '[no ' not in said and '256 Hz' not in said
    assert 'Three is Gaussian' not in said and 'loop 0, record' not in said


@pytest.mark.parametrize('params', [{}, {'run': 'Run Record'}])
@pytest.mark.parametrize('kind', ('classical_shock', 'mimo_shock', 'srs', 'twr'))
def test_the_measured_response_is_of_the_pulses_and_plays(projects, kind, params):
    """The identification is recorded first, and is not what the test is a report of."""
    project = copy.deepcopy(projects[kind])
    fired = 'inputs play' if kind == 'twr' else 'inputs pulse'
    histories = [name for name, obj in project.items() if isinstance(obj, TimeHistory)]
    assert histories.index('inputs identification') < histories.index(fired)
    report = project[reports.generate(project, {'template': 'run', **params})]
    measured = [block for block in report.blocks
                if block['kind'] == 'plot' and block['caption'].startswith('Measured')
                and isinstance(project[block['source']], TimeHistory)]
    assert measured and {block['source'] for block in measured} == {fired}
    assert "'inputs identification'" not in str(report.blocks)
    assert '{{inputs identification.' not in str(report.blocks)


@pytest.mark.parametrize('kind', KINDS)
def test_a_run_with_one_time_history_reports_that_one(projects, kind):
    """Stopped before a pulse or a play, or of a test that records without a break."""
    project = copy.deepcopy(projects[kind])
    histories = [name for name, obj in project.items() if isinstance(obj, TimeHistory)
                 and name != 'Specification']
    project.remove(*histories[1:])
    objects, _groups = only_the_run(project, 'Run Record', project.object_groups)
    assert list(objects) == list(project)


def test_a_replication_is_compared_at_the_play_it_was_judged_on(projects):
    """A play under full level is not the size of the target, so its error is not the run's."""
    project = copy.deepcopy(projects['twr'])
    measured, target = project['inputs play'], project['Specification']
    count = target.ordinate.shape[1]
    gains = {'play 1': 0.5, 'play 2': 0.9, 'play 3': 1.01}
    project['inputs play'] = TimeHistory(
        target.abscissa, np.array([gains[label] * target.ordinate[0] for label in measured.block]),
        response_dof=measured.response_dof, ordinate_dim=measured.ordinate_dim,
        ordinate_unit=measured.ordinate_unit, block=list(measured.block))
    assert project['inputs play'].ordinate.shape[1] == count
    report = project[reports.generate(project, {'template': 'run'})]
    named = {block['caption']: block.get('play') for block in report.blocks if 'play' in block}
    assert named == {'Play 3, the last at full level, against the target waveform': 'play 3',
                     'Waveform error by control channel': 'play 3'}
    bars = next(block for block in _drawn(report, project)
                if block.get('caption', '').startswith('Waveform error'))
    assert bars['values'] == [pytest.approx(1.0, abs=1e-6)]
    # and one that judged none at full level has nothing to compare
    for play in project['Run Record'].results['plays']['records']:
        play['level_db'] = -6
    report = project[reports.generate(project, {'template': 'run'})]
    assert 'against the target' not in str(report.blocks)
    assert not [block for block in report.blocks if block.get('mode') in ('overlay', 'waveform')]


def _drawn(report, project):
    html = render_html(report, project, object_groups=project.object_groups)
    data = html.split('<script id="data" type="application/json">')[1].split('</script>')[0]
    return json.loads(data.replace('<\\/', '</'))['blocks']


def test_a_replication_run_has_no_kurtosis_chart(projects):
    """Its plays sit well above three, as they should: the chart would call each outside its band."""
    project = copy.deepcopy(projects['twr'])
    report = project[reports.generate(project, {'template': 'run'})]
    assert 'kurtosis' not in str(report.blocks).lower() and 'Shape Of The Record' not in str(report.blocks)


def test_a_replication_says_what_the_high_pass_did_to_the_waveform(projects):
    """In the words the run's setup holds, beside the waveform it was given."""
    project = copy.deepcopy(projects['twr'])
    said = ("TWR's high-pass at 5 Hz is applied to the waveform before it is played: its peak goes "
            'from 1.2 g to 0.9 g and its rms from 0.4 g to 0.3 g.')
    setup = project['Run Record'].setup
    setup['derived'] = {**setup['derived'], 'highpass': {
        'corner_hz': 5, 'peak': [1.2, 0.9], 'rms': [0.4, 0.3], 'already_hz': None, 'message': said}}

    def printed():
        report = project[reports.generate(project, {'template': 'run'})]
        return render_html(report, project, object_groups=project.object_groups)

    page = printed()
    assert 'its peak goes from 1.2 g to 0.9 g and its rms from 0.4 g to 0.3 g' in page
    assert 'against the waveform as filtered' in page
    # a run recorded before its setup said so
    del setup['derived']['highpass']
    page = printed()
    assert 'as filtered' not in page and 'run_highpass' not in page


def test_a_run_above_its_test_spec_says_so_before_anything_else(projects):
    """With what it came to, and when it went there, or that it ended first."""
    project = copy.deepcopy(projects['random'])
    record = project['Run Record']

    def printed():
        report = project[reports.generate(project, {'template': 'run'})]
        return report.blocks[0]['text'], render_html(report, project, object_groups=project.object_groups)

    first, page = printed()
    assert 'Above Test Spec' not in first + page and 'run_above_spec' not in page
    record.setup['derived'] = {**record.setup['derived'], 'above_spec': {
        'db': 3, 'spec_grms_g': 6.06, 'grms_g': 8.56,
        'message': 'This run goes to 8.56 g RMS, 3 dB above the test spec of 6.06 g RMS.'}}
    first, page = printed()
    assert '**Above Test Spec:**' in first
    assert '3 dB above the test spec of 6.06 g RMS. It ended before it went above the spec.' in page
    for event in record.log:
        if (event.get('data') or {}).get('level_db') == 0:
            event['data']['level_db'] = 3
    assert re.search(r'It went above the spec at \+?3 dB from [\d.]+ s', printed()[1])


def test_a_scaled_test_spec_is_told_with_what_it_was(projects):
    project = copy.deepcopy(projects['random'])
    record = project['Run Record']

    def printed():
        report = project[reports.generate(project, {'template': 'run'})]
        return render_html(report, project, object_groups=project.object_groups)

    assert 'run_spec_scale' not in printed()
    record.setup['derived']['scale'] = {
        'by': 'g_rms', 'value': 2, 'db': 6.021, 'spec_grms_g': 6.06, 'grms_g': 12.12, 'rows': [],
        'message': 'Scaled 2x on g RMS (+6.02 dB): 12.12 g RMS, where the test spec is 6.06 g RMS.'}
    page = printed()
    assert 'Scaled 2x on g RMS (+6.02 dB): 12.12 g RMS' in page and 'Above Test Spec' not in page
    # A level under 0 dB of a spec scaled up is over the original.
    record.setup['derived']['above_spec'] = {
        'db': 6.021, 'spec_grms_g': 6.06, 'grms_g': 12.12,
        'message': 'This run goes to 12.12 g RMS, 6.02 dB above the test spec of 6.06 g RMS.'}
    assert re.search(r'It went above the spec at -?\d+ dB from [\d.]+ s', printed())


def test_a_sine_run_tells_its_scale_and_when_it_went_above_its_spec(projects):
    project = copy.deepcopy(projects['sine'])
    derived = project['Run Record'].setup['derived']
    derived['scale'] = {
        'by': 'peak_g', 'value': 2, 'db': 6.021, 'spec_peak_g': 1, 'peak_g': 2, 'rows': [],
        'message': 'Scaled 2x on peak g (+6.02 dB): 2 g peak, where the test spec is 1 g peak.'}
    derived['above_spec'] = {
        'db': 6.021, 'spec_peak_g': 1, 'peak_g': 2,
        'message': 'This run goes to 2 g peak, 6.02 dB above the test spec of 1 g peak.'}
    report = project[reports.generate(project, {'template': 'run'})]
    page = render_html(report, project, object_groups=project.object_groups)
    assert 'Scaled 2x on peak g (+6.02 dB): 2 g peak' in page
    assert re.search(r'above the test spec of 1 g peak. It went above the spec at -6 dB from [\d.]+ s', page)


@pytest.mark.parametrize('kind', ('classical_shock', 'srs'))
def test_a_shock_run_scaled_and_above_its_test_spec_is_told_alike(projects, kind):
    """In the words its service put in the run's setup, which are of its peak g."""
    project = copy.deepcopy(projects[kind])
    record = project['Run Record']
    scaled = 'Scaled 2x on peak g (+6.02 dB): 4 g peak, where the test spec is 2 g peak.'
    above = 'This run goes to 4 g peak, 6.02 dB above the test spec of 2 g peak.'
    record.setup['derived'] = {
        **(record.setup.get('derived') or {}),
        'scale': {'by': 'peak_g', 'value': 2, 'db': 6.021, 'spec_peak_g': 2, 'peak_g': 4, 'message': scaled},
        'above_spec': {'db': 6.021, 'spec_peak_g': 2, 'peak_g': 4, 'message': above}}
    report = project[reports.generate(project, {'template': 'run'})]
    page = render_html(report, project, object_groups=project.object_groups)
    assert scaled in page and above in page
    assert re.search(r'It went above the spec .*at 0 dB from [\d.]+ s', page)


def test_the_play_judged_has_one_number(projects):
    """Counted from 1 in the tolerance line, as the figure and the screen count it."""
    said = _said(projects['twr'], 'run_met')
    play = projects['twr']['Run Record'].end['outcome']['judged'][0]['worst'][0]['play']
    labels = projects['twr']['inputs play'].block
    assert f'worst play {play + 1} ' in said and f'play {play + 1}' == list(labels)[-1]
    # a report made before reads another field, which goes on saying what it said
    assert f'worst play {play} ' in _said(projects['twr'], 'met')
    # the log of MIMO TWR counts from 1 already
    assert 'in play 1 at' in _said(projects['mimo_twr'], 'run_alarms')


def test_a_sentence_about_an_empty_figure_goes_with_it(projects):
    """The golden replication records no force, and its target is longer than its plays."""
    project = copy.deepcopy(projects['twr'])
    report = project[reports.generate(project, {'template': 'run'})]
    text = str(report.blocks)
    for left in ('They are reported because', 'It is the only figure here', 'dim:force',
                 'One bar per channel'):
        assert left not in text, left
    page = ' '.join(block.get('html', '') for block in page_blocks(
        report, project, object_groups=project.object_groups))
    assert not re.findall(r'\[no (?:value|table)|\[no figure (?!starts "Test geometry)', page)


def test_a_run_with_levels_switched_off_says_which_and_what_stayed_on(projects):
    """A reader of the verdict learns that a band was not judged at some levels."""
    project = copy.deepcopy(projects['random'])
    record = project['Run Record']

    def printed():
        report = project[reports.generate(project, {'template': 'run'})]
        return report.blocks[0]['text'], render_html(report, project, object_groups=project.object_groups)

    first, page = printed()
    assert 'Switched Off' not in first + page and 'run_levels_off' not in page
    resolved = record.setup['resolved']
    resolved['schedule'] = {**resolved['schedule'], 'alarms_off_db': [-12], 'aborts_off_db': [-12, -9]}
    first, page = printed()
    assert '**Switched Off on the Control:**' in first
    assert 'Alarms at -12 dB; aborts at -12 dB and -9 dB. The drive limits' in page
