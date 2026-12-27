"""A run's report agrees with itself and with its controller: what it cites is in it, it gives the
controller's verdict, and the spectra and pulses it draws are the ones that verdict was made on.
Read on every golden run (`schema/golden/runs/`)."""

from __future__ import annotations

import copy
import html
import os
import re
import shutil

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.report import BORROWED, TEST_TEMPLATES
from hertzforge.io import run_convert
from hertzforge.report import _report_payload
from hertzforge.report import run_records as rec
from hertzforge.report.run_judged import estimate
from hertzforge.report.run_readings import JUDGED
from hertzforge.service import reports
from hertzforge.service.protocol import ProtocolError
from hertzforge.units import SYSTEMS

GOLDEN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      'schema', 'golden', 'runs')
RUNS = sorted(name for name in os.listdir(GOLDEN)
              if os.path.isfile(os.path.join(GOLDEN, name, 'run.json'))
              and name in TEST_TEMPLATES)
IN_G = SYSTEMS['in-slinch-lbf-s (g)']


@pytest.fixture(scope='module')
def projects(tmp_path_factory):
    held = {}
    for name in RUNS:
        folder = str(tmp_path_factory.mktemp('runs') / name)
        shutil.copytree(os.path.join(GOLDEN, name), folder)
        held[name] = Project.open(run_convert.convert(folder).path)
    return held


def _page(project, template='run'):
    project = copy.deepcopy(project)
    report = project[reports.generate(project, {'template': template})]
    blocks = _report_payload(report, project, IN_G, object_groups=project.object_groups)['blocks']
    return report, blocks, re.sub(r'\s+', ' ', ' '.join(
        re.sub(r'<[^>]+>', '', block.get('html') or '') for block in blocks))


def _figure(blocks, caption):
    return next(b for b in blocks if str(b.get('caption', '')).startswith(caption))


@pytest.mark.parametrize('name', RUNS)
def test_a_run_report_gives_the_verdict_and_cites_only_what_it_has(projects, name):
    _report, blocks, text = _page(projects[name])
    assert not re.search(r'\[no (?:value|figure|table)', text)
    assert not [b for b in blocks if b['kind'] == 'unbound']
    # a program that had control of the station is not the operator
    assert 'Operator: Hertzforge' not in text
    record = projects[name]['Run Record']
    if record.test in JUDGED:
        verdict = rec.field_value(record, 'run_verdict')
        judgment = rec.field_value(record, 'run_judgment')
        assert f'Verdict of the controller: {verdict}' in text
        # one computation, given again and never made again
        if record.test in BORROWED:       # reported from its own record, a control at a time
            return
        concluded = text.rpartition('Conclusions')[2] if 'Conclusions' in text else text
        assert re.sub(r'\s+', ' ', judgment) in concluded


@pytest.mark.parametrize('name, stream, caption', [
    ('random', 'control_psd', 'Control against specification'),
    ('mixed', 'residual_psd', 'Floor with the tones taken out')])
def test_the_spectrum_judged_is_the_controllers_estimate(projects, name, stream, caption):
    """Its lines within the alarm limits are as many as the controller counted, where one loop's
    are not."""
    project = projects[name]
    record, spec = project['Run Record'], project['Specification']
    found = estimate(stream, project, project.object_groups)
    values = np.real(found.data.ordinate[0])
    axis = np.asarray(found.data.abscissa)
    from hertzforge.core.compliance import log_interpolate

    low, high = (log_interpolate(axis, np.asarray(spec.abscissa), np.real(spec.limits[side][0]))
                 for side in ('warning_lower', 'warning_upper'))
    read = np.isfinite(values) & np.isfinite(low) & np.isfinite(high)
    judged = record.outcome_summary['judged'][0]
    assert found.judged and int(read.sum()) == judged['judged']
    assert int(((values >= low) & (values <= high))[read].sum()) == judged['within']
    figure = _figure(_page(project)[1], caption)
    drawn = figure['channels'][0]['response']
    assert sum(value is not None for value in drawn) >= judged['judged']
    assert figure['channels'][0]['readouts'][0]['text'] == '0.0'


def test_a_run_that_judged_nothing_has_no_verdict(projects):
    project = copy.deepcopy(projects['random'])
    record = project['Run Record']
    for line in record.results['control_psd']['records']:
        line['why'], line['level_db'] = 'level', -6.0
    record.end['outcome']['judged'] = []
    _report, blocks, text = _page(project)
    assert 'This run has no verdict: nothing was judged' in text
    channel = _figure(blocks, 'Control against specification')['channels'][0]
    assert not {'readouts', 'over', 'under'} & set(channel)


def test_a_classical_shock_is_drawn_and_judged_in_time(projects):
    report, blocks, text = _page(projects['classical_shock'])
    assert report.title == 'Classical Shock Test Report'
    assert 'a half sine of 1 g peak for 11 ms' in text
    figure = _figure(blocks, 'Pulses against')
    curves = {curve['label']: curve for curve in figure['curves']}
    assert set(curves) == {'Required pulse', 'Tolerance, upper', 'Tolerance, lower', 'Pulse 2'}

    def peak(label):
        return max(v for v in curves[label]['y'] if v is not None)

    assert peak('Required pulse') == pytest.approx(1.0, abs=0.01)
    assert peak('Tolerance, upper') == pytest.approx(1.15, abs=0.01)
    assert peak('Pulse 2') == pytest.approx(1.0, abs=0.02)
    # the pulse fired at -6 dB has its row and is judged against its own level
    assert [row[1] for row in _figure(blocks, 'Every pulse')['rows']] == ['-6 dB', '0 dB']
    # the band its spectra are drawn in is on the figure
    assert _figure(blocks, 'Shock response spectra')['channels'][0]['zones']


def test_the_levels_of_a_run_start_with_the_first(projects):
    said = rec.field_value(projects['random']['Run Record'], 'run_level_times')
    assert said.startswith('-3 dB from ') and ', 0 dB from ' in said


def test_the_recording_drawn_in_depth_is_in_the_projects_units(projects):
    from hertzforge.report.views import page_blocks

    project = copy.deepcopy(projects['random'])
    report = project[reports.generate(project, {'template': 'run'})]
    drawn = str([b for b in page_blocks(report, project, IN_G, object_groups=project.object_groups)
                 if str(b.get('caption', '')).startswith('Measured')])
    assert 'm/s' not in drawn


def test_one_tests_run_is_not_reported_as_anothers(projects):
    for template in ('shock', 'random', 'mixed_mode', 'recorder'):
        with pytest.raises((ValueError, ProtocolError), match='runs it holds are of Sine'):
            _page(projects['sine'], template)
    # a recording made with no requirement is data for whichever analysis is wanted
    assert _page(projects['recorder'], 'random')[0].title == 'Random Vibration Test Report'
    assert reports.default_template(projects['sine'], 'signals') == 'run'


def test_a_run_converted_before_says_so_beside_its_figure(projects, tmp_path, monkeypatch):
    """Its recording is framed over its first frames; the verdict is the controller's as ever."""
    note = 'converted to this project by an earlier version'
    _report, blocks, now = _page(projects['random'])
    assert note not in now
    monkeypatch.setattr(run_convert, '_held_at_level', lambda *_args, **_more: None)
    folder = str(tmp_path / 'random')
    shutil.copytree(os.path.join(GOLDEN, 'random'), folder)
    before = Project.open(run_convert.convert(folder).path)
    _report, held, text = _page(before)
    count = next(obj for obj in before.values() if type(obj).__name__ == 'TimeHistory'
                 ).averaging.frames
    assert f'{note}, which set the spectra of its recording to the first {count} frames' in text
    assert 'convert the run again with hertzforge convert-run FOLDER from a terminal' in text
    assert 'replaces the project file made from the run, including any edits made in it' in text
    judgment = re.sub(r'\s+', ' ', rec.field_value(before['Run Record'], 'run_judgment'))
    assert judgment in text and judgment in now
    drawn, again = (_figure(each, 'Control against specification') for each in (held, blocks))
    assert drawn['channels'][0]['response'] == again['channels'][0]['response']


def test_a_mimo_random_run_marks_no_frames_as_its_controllers(projects):
    """Its control spectra are its controller's, whatever its recording is framed to."""
    from hertzforge.core.averaging import Averaging

    project = copy.deepcopy(projects['mimo_random'])
    for obj in project.values():
        if type(obj).__name__ == 'TimeHistory':
            obj.averaging = Averaging(16, frames=4)
    report, _blocks, text = _page(project)
    assert "The control spectra are the controller's own" in text and 'averaged over 4' not in text
    assert 'frames the spectra' not in text
    marked = [b for b in report.blocks if str(b.get('caption')).startswith('Measured time')]
    assert marked and all(b['averaging'] is False for b in marked)


@pytest.mark.parametrize('name', ['mixed', 'mimo_random'])
def test_the_other_random_reports_say_a_run_was_converted_before(projects, monkeypatch, name):
    """Said of a recording left at its first frames, and not of one framed at full level."""
    from hertzforge.core.averaging import Averaging
    from hertzforge.report import run_readings

    project = copy.deepcopy(projects[name])
    histories = [obj for obj in project.values() if type(obj).__name__ == 'TimeHistory']
    # the golden recordings are too short to reach full level, so all of one is taken as at it
    axis = histories[0].abscissa
    monkeypatch.setattr(run_readings, 'full_level_span',
                        lambda _record: (float(axis[0]), float(axis[-1])))
    for chosen in (False, True):
        for obj in histories:
            obj.averaging = Averaging(16, frames=4, start_set=chosen)
        text = _page(project)[2]
        assert ('hertzforge convert-run FOLDER' in text) is not chosen
        assert ('set the spectra of its recording to the first 4 frames' in text) is not chosen


@pytest.mark.parametrize('name', ['random', 'mimo_sine'])
@pytest.mark.parametrize('issue, mark', [
    ({'latest': 'B'}, 'Superseded'),
    ({'state': ['Changed since']}, 'Changed since issue'),
    ({'inputs_changed': ['Road Survey']}, 'Changed since issue'),
    (None, 'Not issued')])
def test_a_report_marks_the_specification_as_its_setup_did(projects, name, issue, mark):
    """The setup's sentence is a line of the run's notes; the report gives it, marked as plainly."""
    from hertzforge.io.seeds import SEEDED_FROM, standing_of

    project = copy.deepcopy(projects[name])
    issue = issue and {'name': 'Truck, "Life"', 'revision': 'A', 'latest': 'A', 'state': [],
                       'inputs_changed': [], **issue}
    words = standing_of(project, next(iter(project)), issue)['words']
    project['Run Record'].manifest['notes'] = f'{words}\nBolts torqued twice.'
    _report, blocks, text = _page(project)
    said = words.removeprefix(SEEDED_FROM)
    assert f'<strong>{mark}.</strong>' in blocks[0]['html']
    assert f'Set up from: {mark}. {said}' in html.unescape(text)
    project['Run Record'].manifest['notes'] = 'Bolts torqued twice.'
    assert 'Set up from' not in _page(project)[2]
