"""One rule decides which errors a user reads as a refusal: a ValueError is
refused with its own message and an OSError in the operating system's words
with its path; anything else passes on and the server answers it as failed
inside the service (`protocol.core_refusals`)."""

from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest

from hertzforge.project import Project
from hertzforge.service import (
    ops_compare,
    ops_generate,
    ops_report,
    ops_solids,
    ops_stages,
    protocol,
)
from hertzforge.service.ops_solids import OPERATIONS as SOLIDS
from hertzforge.service.protocol import ProtocolError, core_refusals, refusing

SERVICE = Path(protocol.__file__).parent

#: the handlers that turn an error into a refusal some other way, by module and
#: function: the file requests map a missing file to `not_found` or a bad table
#: to `bad_request`; the Run Log's write says the log could not be written; `show`
#: re-codes a ProtocolError; the projection overlay keeps the cause chained
OWN_WAY = {('drive_files.py', 'request'), ('table_files.py', 'request'),
           ('run_logs.py', 'write'), ('show.py', 'show'),
           ('ops_modal_plan.py', 'projection_overlay'), ('projects.py', 'seed'),
           ('protocol.py', 'core_refusals')}


def test_a_value_error_is_refused_in_its_own_words():
    with pytest.raises(ProtocolError) as caught, core_refusals():
        raise ValueError('the span holds no line')
    assert (caught.value.code, caught.value.message) == ('refused', 'the span holds no line')


@pytest.mark.parametrize('error, words', [
    (FileNotFoundError(2, 'No such file or directory', '/x/report.md'),
     (f'There is no folder {os.path.abspath("/x")}: make it first, or choose another '
      '(No such file or directory)')),
    (PermissionError(13, 'Permission denied', '/x'), 'Permission denied: /x'),
    (FileNotFoundError('no run log at /x/a.hflog'), 'no run log at /x/a.hflog')])
def test_a_file_that_cannot_be_read_or_written_is_refused_in_words(error, words):
    with pytest.raises(ProtocolError) as caught, core_refusals():
        raise error
    assert (caught.value.code, caught.value.message) == ('refused', words)


@pytest.mark.parametrize('error', [TypeError('bad'), KeyError('no solid 4'),
                                   RuntimeError('broke')])
def test_any_other_error_passes_on_to_the_server(error):
    with pytest.raises(type(error)), core_refusals():
        raise error


def test_a_name_the_core_does_not_hold_is_refused_in_its_words():
    """`NotFound` is a KeyError to a script and a refusal to the service, its
    message without the quotes a KeyError adds."""
    project = Project()
    with pytest.raises(KeyError, match='no object named'):
        project.rename('Gone', 'Here')
    with pytest.raises(ProtocolError) as caught, core_refusals():
        project.rename('Gone', 'Here')
    assert caught.value.message == "no object named 'Gone'"


def test_refusing_calls_under_the_same_rule():
    def core(text, *, kind):
        raise kind(text)

    with pytest.raises(ProtocolError, match='^no line$'):
        refusing(core, 'no line', kind=ValueError)
    with pytest.raises(TypeError, match='^no line$'):
        refusing(core, 'no line', kind=TypeError)


@pytest.mark.parametrize('module', [ops_compare, ops_generate, ops_report, ops_solids,
                                    ops_stages])
def test_the_modules_that_had_their_own_wrapper_call_the_one_rule(module):
    assert module.refusing is protocol.refusing
    for gone in ('_refusing', '_core', '_call'):
        assert not hasattr(module, gone), f'{module.__name__}.{gone} is back'


@pytest.mark.parametrize('kind, refused', [(ValueError, True), (OSError, True),
                                           (TypeError, False), (KeyError, False)])
def test_an_operation_refuses_a_value_error_and_an_os_error_alone(monkeypatch, kind, refused):
    """ops_solids' wrapper also refused a plain KeyError, ops_generate's and
    ops_report's a TypeError, and only ops_report's an OSError: each now reads
    the one way."""
    def new_geometry(self, name, unit='m'):
        raise kind('the core said so')

    monkeypatch.setattr(Project, 'new_geometry', new_geometry)
    op = next(op for op in SOLIDS if op.id == 'project.new_geometry')
    project = Project()
    values = op.resolve({'name': 'G', 'unit': 'm'}, objects={})
    if refused:
        with pytest.raises(ProtocolError, match='the core said so'):
            op.run(project, values)
    else:
        with pytest.raises(kind):
            op.run(project, values)


def _copies(path: Path) -> list[tuple[str, int]]:
    """Every handler in `path` that refuses with the error's own words, by the
    function it is in and its line."""
    found = []

    def visit(node: ast.AST, function: str) -> None:
        for child in ast.iter_child_nodes(node):
            inside = (child.name if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef)
                      else function)
            if isinstance(child, ast.ExceptHandler) and child.name:
                for statement in child.body:
                    call = statement.exc if isinstance(statement, ast.Raise) else None
                    if (isinstance(call, ast.Call) and getattr(call.func, 'id', '') == 'refused'
                            and call.args and isinstance(call.args[0], ast.Call)
                            and getattr(call.args[0].func, 'id', '') == 'str'
                            and getattr(call.args[0].args[0], 'id', '') == child.name):
                        found.append((inside, child.lineno))
            visit(child, inside)

    visit(ast.parse(path.read_text(encoding='utf-8')), '')
    return found


def test_no_module_writes_its_own_copy_of_the_rule():
    copies = [f'{path.name}:{line} in {function}' for path in sorted(SERVICE.glob('*.py'))
              for function, line in _copies(path) if (path.name, function) not in OWN_WAY]
    assert copies == []
