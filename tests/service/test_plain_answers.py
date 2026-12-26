"""What the service says of a folder that is not there, of a report that cannot be issued yet, and
of a thing done, which is no check passed."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import hertzforge.service
from hertzforge import Project
from hertzforge.core.report import Report
from hertzforge.service import projects, report_editor
from hertzforge.service.protocol import ProtocolError

from .specify_requests import flat, request


def test_a_save_to_a_folder_that_is_not_there_names_the_folder(tmp_path):
    project = Project('Life')
    project.add('Level', flat(1.0))
    away = tmp_path / 'away'
    said = f'There is no folder {away}: make it first, or choose another'
    with pytest.raises(ProtocolError) as refused:
        projects.save(projects.OpenProject(project), {'path': str(away / 'life.hforge')})
    assert str(refused.value) == said
    answer = request(project, 'save_as', object='Level', format='hforge',
                     path=str(away / 'level.hforge'))
    assert answer.kind == 'refused' and said in answer.said


def test_a_report_says_why_it_cannot_be_issued_and_where_that_is_put_right():
    project = Project('Life')
    report = project[project.add('Report', Report('Report', []))]

    def why():
        return report_editor.editor(project, 'Report', None)['no_issue']

    assert why() == ('It has no identity to be issued under: turn on Identity and issue with '
                     'Report Features in the Report workspace')
    report.features = ['report_identity']
    assert 'not entered: enter them with Report Identity' in why()
    from hertzforge.report.identity import FIELDS
    project.report_identity('Report', **{field.key: '2026-03-04' if 'date' in field.key else 'X'
                                         for field in FIELDS if field.required})
    assert why() is None


#: labels of a thing done, or of what was found or set: none is a check
DONE = {'Added', 'Changed', 'Chosen', 'Confirmed by', 'Created', 'Deleted', 'Entered', 'File', 'Kept',
        'Number of shocks', 'Recomputed', 'Removed', 'Set', 'Specification', 'Steps run again',
        'Time on test', 'Withdrawn', 'Written'}


def test_only_a_check_carries_a_pass():
    wrong = []
    for path in sorted(Path(hertzforge.service.__file__).parent.glob('*.py')):
        for call in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if (isinstance(call, ast.Call) and getattr(call.func, 'attr', '') == 'row' and call.args
                    and getattr(call.args[0], 'value', None) in DONE
                    and any(getattr(each, 'value', None) == 'pass' for each in call.args[1:])):
                wrong.append(f'{path.name}:{call.lineno}')
    assert not wrong
