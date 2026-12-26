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
