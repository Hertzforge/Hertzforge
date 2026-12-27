"""What an object is called can be read, on one line, wherever its name came from."""

from __future__ import annotations

import os

import pytest

from hertzforge import Project
from hertzforge.service.exports import named_in

from .specify_clients import Client
from .specify_states import STATES, flat, life_of, state

NAMES = {'Run\n1': 'Run 1', 'Run\t1': 'Run 1', '\u202eRun 1': 'Run 1', 'Run\u200b 1': 'Run 1',
         '\u200b\n': '', 'Run\u2028one': 'Run one', ' Run 1 ': 'Run 1', 'Run\u00a01': 'Run 1',
         'Prüfung № 1': 'Prüfung № 1', 'نمی\u200cخواهم': 'نمی\u200cخواهم'}


@pytest.mark.parametrize('given', NAMES)
def test_a_name_is_as_it_can_be_shown(given):
    from hertzforge.core.shown_name import shown_name

    assert shown_name(given) == NAMES[given]
    project = Project('Names')
    assert project.add(given, flat(1.0)) == (NAMES[given] or 'Unnamed')
    project.add('Other', flat(2.0))
    if NAMES[given]:
        assert project.rename(project.name_of(project['Other']), f'New {given}') in project
        assert list(project)[1] == shown_name(f'New {given}')
    else:
        with pytest.raises(ValueError, match='cannot be empty'):
            project.rename('Other', given)


@pytest.mark.parametrize('suffix', ['.unv', '.hforge'])
def test_a_files_name_and_the_names_in_it_are_shown_safely(tmp_path, monkeypatch, suffix):
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path))
    from hertzforge.io import export_file

    source = next(project for name in STATES for project in (state(name)[0],)
                  if 'Flight 1' in project)
    # Windows has no file with a line break in its name; the marks nobody sees it takes
    between = ' ' if os.name == 'nt' else '\n'
    path = tmp_path / f'Run{between}1\u202e\u200b{suffix}'
    if suffix == '.unv':
        export_file(source['Flight 1'], str(path))
    else:
        held = Project('One')
        dict.__setitem__(held, 'Flight\n1', source['Flight 1'])
        held.save(path)
    client = Client(Project('Into'))
    for _ in range(2):
        assert client.ask('project.import', path=str(path)).ok
    names = list(client.project)
    assert len(names) == 2 and all(name.isprintable() for name in names), names
    assert all(group['name'].isprintable() for group in client.project.object_groups
               if group.get('name'))


def test_a_line_break_in_a_name_does_not_make_it_two(tmp_path):
    """A field that takes one name a line would read the object as two others."""
    project = life_of(flat(1.0))
    dict.__setitem__(project, 'S1\nS2', flat(4.0))
    project.append_step('Record', 'combine', 'project.combine_sources', {'statistic': 'limit'},
                        {'statistic': 'person'}, ['S1\nS2'], ['S1\nS2'])
    project.save(tmp_path / 'a.hforge')
    for there in (Project.open(tmp_path / 'a.hforge'), Project('Into')):
        if not there:
            there.import_file(tmp_path / 'a.hforge')
        assert 'S1\nS2' not in there and 'S1 S2' in there
        assert named_in(there, {'records': 'S1 S2'}) == ['S1 S2']
        # what named the object names it still
        assert [each['name'] for each in there['Record'].steps[-1]['produced']] == ['S1 S2']
