"""A refused operation changes nothing, and what an accepted one leaves can be saved: every
operation of Specify, with every text, number and choice it takes made hostile in turn."""

from __future__ import annotations

import pytest

from hertzforge.core.shapes import ShapeSet
from hertzforge.project import Project

from .specify_projects import OPERATIONS, asked
from .specify_states import REQUESTS, ask, done, flat, held, life_of, request

#: texts no file can hold, and those one can
UNWRITABLE = ('a\0b', 'a\ud800b')
TEXTS = (*UNWRITABLE, 'a\x07b', 'a\nb', 'x' * 5000, '../a/b', ' a ', 'nope', '1-', '20-2000; 6',
         '1e9', '-10', 'nan', ': 5', '1e400', '{"a": NaN}', '[1]')
NUMBERS = (0, -1, 1e300, float('nan'), float('inf'), 10 ** 400)


def hostile(op):
    """(param, value) of everything hostile an operation is asked with."""
    for param in OPERATIONS[op].params:
        if param.type == 'string' and param.name not in ('path', 'folder'):
            yield from ((param.name, each) for each in TEXTS)
        elif param.type in ('number', 'integer'):
            yield from ((param.name, each) for each in NUMBERS)
        elif param.type == 'enum':
            yield from ((param.name, each) for each in ('nope', 'a\ud800b'))


def reopened(project, path):
    project.save(path)
    return held(Project.open(path))


@pytest.mark.parametrize('op', sorted(OPERATIONS))
def test_a_refused_one_changes_nothing_and_an_accepted_one_can_be_saved(op, tmp_path):
    project, params = asked(op, tmp_path / 'out')
    before, wrong = held(project), []
    for name, value in hostile(op):
        said = ask(project, op, **{**params, name: value})
        after = held(project)
        if said.kind == 'crash':
            wrong.append((name, repr(value)[:40], said.said[:200]))
        if said.kind != 'ok' and after != before:
            wrong.append((name, repr(value)[:40], 'refused, and changed the project'))
        if after == before:
            continue
        if said.kind == 'ok':
            try:
                same = reopened(project, tmp_path / 'p.hforge') == after
            except Exception as error:  # noqa: BLE001 (what the test looks for)
                same = f'{type(error).__name__}: {error}'
            if same is not True:
                wrong.append((name, repr(value)[:40], f'saved and opened again: {same}'))
        project, params = asked(op, tmp_path / 'out')
        before = held(project)
    assert not wrong, '\n'.join(map(str, wrong))


@pytest.mark.parametrize('op', sorted(REQUESTS))
def test_each_request_the_others_are_made_from_is_taken(op, tmp_path):
    project, params = request(op, tmp_path / 'out')
    said = ask(project, op, **params)
    assert said.kind == 'ok', said.said


@pytest.mark.parametrize('value', UNWRITABLE)
@pytest.mark.parametrize(('op', 'param'), [
    ('new_environment', 'name'), ('new_environment', 'title'), ('new_environment', 'notes'),
    ('start_derivation', 'name'), ('new_test_series', 'name'), ('new_tailoring_policy', 'name'),
    ('add_environment_event', 'event'), ('add_environment_source', 'unit'),
    ('accept_derivation_finding', 'text'), ('issue_derivation', 'by'),
    ('add_margin', 'reason'), ('compress_test', 'name')])
def test_a_text_no_file_holds_is_refused_by_its_character(op, param, value):
    project, params = request(op)
    said = ask(project, op, **{**params, param: value})
    assert said.kind == 'refused' and 'character 2' in said.said, said.said


def test_a_name_is_refused_by_the_project_itself():
    project = life_of(flat(1.0))
    for name in UNWRITABLE:
        with pytest.raises(ValueError, match='character 2'):
            project.add(name, flat(1.0))
        with pytest.raises(ValueError, match='character 2'):
            project.rename('S1', name)
    assert 'S1' in project


def test_names_that_differ_in_case_or_in_spaces_stay_apart(tmp_path):
    project = life_of(flat(1.0))
    for name in ('life', ' Life', 'a/b', '../a', 'A/B', 'x' * 5000):
        done(project, 'new_environment', name=name)
    assert reopened(project, tmp_path / 'p.hforge') == held(project)


def test_a_step_refused_part_way_leaves_what_the_first_parts_made_out(monkeypatch):
    """A tailoring that fails at its last part takes the ones before it back."""
    project, params = request('tailor_specification')
    from hertzforge.service import ops_specify_tailor as tailor

    ran, before = tailor._ran, held(project)

    def fails(project, op_id, given):
        if op_id == tailor.RESPONSE:
            raise tailor.refused('no more')
        return ran(project, op_id, given)

    monkeypatch.setattr(tailor, '_ran', fails)
    assert ask(project, 'tailor_specification', **params).kind == 'refused'
    assert held(project) == before
    assert project.journal == request('tailor_specification')[0].journal



def test_a_step_begins_while_a_shape_set_is_read_ahead(monkeypatch):
    """The reader thread keeps what it parsed on a set (`projects.read_ahead`), which here comes in
    the middle of noting what the set holds."""
    from hertzforge.core.correlate import partial_nodes
    from hertzforge.service import whole_steps

    shapes = ShapeSet([10.0], [0.01], ['1X+', '1Y+'], [[1.0, 2.0]])
    fields, copied = set(vars(shapes)), whole_steps._copied

    def read_meanwhile(value):
        partial_nodes(shapes)
        return copied(value)

    monkeypatch.setattr(whole_steps, '_copied', read_meanwhile)
    noted = whole_steps.AsItWas(Project('P'), also=[shapes])
    assert set(vars(shapes)) > fields, 'nothing was kept on it meanwhile'
    assert set(noted.held[id(shapes)][1]) == fields
