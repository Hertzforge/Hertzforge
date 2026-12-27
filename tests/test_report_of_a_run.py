"""The recorded run's test, reported in a project that holds several runs: the report is of the run
chosen and of nothing another run recorded, and with none chosen the refusal says what to choose."""

from __future__ import annotations

import os
import re
import shutil

import pytest

from hertzforge import Project
from hertzforge.core.run_record import RunRecord
from hertzforge.io import run_convert
from hertzforge.report.run_records import field_value
from hertzforge.service import reports
from hertzforge.service.protocol import ProtocolError

GOLDEN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      'schema', 'golden', 'runs')


@pytest.fixture(scope='module')
def path(tmp_path_factory):
    """Three runs of two tests in one project, the MIMO Random one last."""
    root = tmp_path_factory.mktemp('runs')
    project = Project('Three runs')
    for k, name in enumerate(('mimo_sine', 'mimo_sine', 'mimo_random')):
        folder = str(root / f'{name}_{k}')
        shutil.copytree(os.path.join(GOLDEN, name), folder)
        project.import_file(run_convert.convert(folder).path)
    path = str(root / 'three.hforge')
    project.save(path)
    return path


@pytest.fixture
def project(path):
    return Project.open(path)


def _records(project):
    return [name for name, obj in project.items() if isinstance(obj, RunRecord)]


def _records_of(project, chosen):
    return next(group['members'] for group in project.object_groups if chosen in group['members'])


def _of_other_runs(project, chosen):
    groups = [set(group['members']) for group in project.object_groups
              if any(record in group['members'] for record in _records(project))]
    own = next(group for group in groups if chosen in group)
    return set().union(*groups) - own


@pytest.mark.parametrize('at, title', [(0, 'MIMO Sine Run Report'),
                                       (1, 'MIMO Sine Run Report'),
                                       (2, 'MIMO Random Vibration Test Report')])
def test_the_report_is_of_the_run_chosen(project, at, title):
    chosen = _records(project)[at]
    made = project[reports.generate(project, {'template': 'run', 'run': chosen})]
    assert made.title == title
    said = '\n'.join(str(value) for block in made.blocks for value in block.values())
    assert f'{{{{{chosen}.' in said
    # nothing waits to be resolved against whichever run comes first, and nothing is another run's
    assert '@basis:RunRecord' not in said and '@basis:TimeHistory' not in said
    named = {value for block in made.blocks for value in block.values() if isinstance(value, str)}
    named |= {each.rpartition('.')[0] for each in re.findall(r'\{\{([^{}]+)\}\}', said)}
    assert not named & _of_other_runs(project, chosen)
    # its first words name the run, and the template it was made from where it is one written for it
    first = made.blocks[0]['text']
    assert f'{{{{{chosen}.title}}}}' in first
    assert ('MIMO random template' in first) == (at == 2)
    if at == 2:     # its streams are numbered after the others', and are still found by what they are
        assert {'control_spectra', 'control_sdm', 'drive_spectra'} <= named
        assert 'Channel Table (3)' in _records_of(project, chosen)


def test_runs_of_two_tests_are_refused_until_one_is_chosen(project):
    with pytest.raises(ProtocolError, match='choose the run'):
        reports.generate(project, {'template': 'run'})
    with pytest.raises(ProtocolError, match='no run named'):
        reports.generate(project, {'template': 'run', 'run': 'control_spectra'})
    with pytest.raises(ProtocolError, match='"run"'):
        reports.generate(project, {'template': 'modal', 'run': _records(project)[0]})


def test_the_runs_there_are_to_choose_from_are_listed(project):
    listed = reports.templates(project, {})['runs']
    assert [each['name'] for each in listed] == _records(project)
    assert listed[0]['label'].startswith('MIMO Sine') and listed[2]['label'].startswith('MIMO Random')
    assert len({each['label'] for each in listed}) == 3
    assert reports.templates(Project(), {})['runs'] == []


def test_the_list_offers_no_template_as_a_multiple_input_runs_that_does_not_report_it():
    labels = dict(reports.TEMPLATE_LABELS)
    assert not [key for key in ('sine', 'transient', 'mixed_mode') if 'MIMO' in labels[key]]


def _started(project, *seconds):
    """The project's runs, started so many seconds after one another; None does not say when."""
    for name, after in zip(_records(project), seconds, strict=True):
        manifest = project[name].manifest
        start = dict(manifest['start'])
        start['unix'] = None if after is None else start['unix'] + after
        manifest['start'] = start


@pytest.mark.parametrize('seconds, at', [((60, 0, 90), 0), ((0, 60, 90), 1), ((0, 0, 0), 1),
                                         ((0, None, 0), 0), ((None, None, 0), 1)])
def test_with_none_chosen_the_report_is_of_the_most_recent_run_and_lists_the_others(
        project, seconds, at):
    _started(project, *seconds)
    records = _records(project)
    made = project[reports.generate(project, {'template': 'sine'})]
    said = made.blocks[0]['text']
    assert f'{{{{{records[at]}.title}}}}' in said
    others = [line for line in said.split('\n') if line.startswith('- ')]
    # by the name the Report module's list of runs has for it
    called = {each['name']: each['label'] for each in reports.templates(project, {})['runs']}
    assert len(others) == 1 and others[0].startswith(f'- {called[records[1 - at]]}: ')
    assert field_value(project[records[1 - at]], 'run_start') in others[0]
    started = field_value(project[records[at]], 'run_start')
    assert ('none of which says when it started' in said if seconds[at] is None
            else f'the most recent of 2 runs, started {started}' in said)
    label = dict(reports.TEMPLATE_LABELS)['run']
    assert f'choose {label} under Template and that run under Run, then Generate Report' in said
    # and what it lists is no part of it
    assert f'{{{{{records[1 - at]}.' not in '\n'.join(str(block) for block in made.blocks)


def test_a_template_of_its_own_names_the_most_recent_run_too(project, path):
    """Two runs of a test with a template written for it: the first block names one, and lists the
    other; a chosen run, or a single one, lists none."""
    single = project[reports.generate(project, {'template': 'mimo'})]
    assert 'Other runs' not in str(single.blocks)
    chosen = project[reports.generate(project, {'template': 'run', 'run': _records(project)[0]})]
    assert 'Other runs' not in str(chosen.blocks)
    project.import_file(path)
    records = [name for name in _records(project) if project[name].test == 'mimo_random']
    assert len(records) == 2
    project[records[0]].manifest['start'] = {
        **project[records[0]].manifest['start'], 'unix': 1900000000.0}
    said = project[reports.generate(project, {'template': 'mimo'})].blocks[0]['text']
    assert said.startswith(f'**Run:** {{{{{records[0]}.title}}}}')
    assert 'the most recent of 2 runs' in said and '\n- MIMO Random, ' in said


def test_the_run_offered_first_is_the_most_recent(project):
    _started(project, 60, 0, 30)
    records = _records(project)
    assert [each['name'] for each in reports.templates(project, {})['runs']] == [
        records[1], records[2], records[0]]


@pytest.mark.parametrize('template', ['mimo', 'mimo_shock', 'sysid', 'random', 'mixed_mode'])
def test_a_template_calls_the_test_article_no_plant(template):
    from hertzforge.core.report import TEMPLATE_BUILDERS

    assert not re.search(r'\bplants?\b', str(TEMPLATE_BUILDERS[template]({}).blocks),
                         re.IGNORECASE)
