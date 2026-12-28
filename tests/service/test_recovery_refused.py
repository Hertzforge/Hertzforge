"""The line of a recovery copy that Windows refuses for a moment, while another process replaces or
reads it, is asked for again."""

from __future__ import annotations

import json
import os

from test_atomic_saves import refusing

from hertzforge.io import atomic
from hertzforge.project import Project
from hertzforge.service import recovery

from .test_recovery import end, line_of
from .test_recovery import places as places  # noqa: PLC0414 - the fixture, by name
from .test_recovery import stopped as stopped  # noqa: PLC0414 - the fixture, by name


def test_a_copy_is_listed_while_another_program_has_its_line(stopped, monkeypatch):
    file, process = stopped()
    end(process)
    (copy,) = recovery.found(str(file))
    line = line_of(copy)
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 30.0)
    monkeypatch.setattr(recovery, 'open', refusing(open, 3, lambda each, *_: each == line),
                        raising=False)
    assert [each['id'] for each in recovery.found(str(file))] == [copy['id']]


def test_the_line_of_a_copy_is_written_while_another_program_reads_the_old_one(
        places, monkeypatch):
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 30.0)
    project = Project('Bracket')
    aside = recovery.Aside()
    aside.write(project)
    project.name = 'Bracket Again'
    monkeypatch.setattr(os, 'replace', refusing(
        os.replace, 3, lambda _part, line: str(line).endswith('.json')))
    aside.write(project)
    with open(aside._line(), encoding='utf-8') as held:
        assert json.load(held)['title'] == 'Bracket Again'
    aside.drop()
