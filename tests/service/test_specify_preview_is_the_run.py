"""A preview takes and refuses what the run does, in the same words, and changes nothing: every
operation of Specify that previews, as it is asked and with each choice of its form in turn."""

from __future__ import annotations

import copy

import pytest

from .specify_projects import OPERATIONS, asked
from .specify_states import ask, held

PREVIEWS = sorted(op for op, held_op in OPERATIONS.items() if held_op.previews)


def variants(op, params):
    """The request as it is, without each param that has a default (None), and with each other
    choice, switch and lowest number of the form."""
    yield {}
    yield from ({param.name: None} for param in OPERATIONS[op].params
                if param.name in params and param.default is not None)
    for param in OPERATIONS[op].params:
        now = params.get(param.name, param.default)
        if param.type == 'enum' and param.options:
            yield from ({param.name: each.value} for each in param.options if each.value != now)
        elif param.type == 'boolean':
            yield {param.name: not now}
        elif param.type in ('number', 'integer') and param.min is not None and param.min != now:
            yield {param.name: param.min}


@pytest.mark.parametrize('op', PREVIEWS)
def test_a_preview_takes_and_refuses_what_the_run_does(op, tmp_path):
    project, params = asked(op, tmp_path / 'out')
    before, wrong = held(project), []
    for change in variants(op, params):
        sent = {key: value for key, value in {**params, **change}.items() if value is not None}
        seen = ask(project, op, preview=True, **sent)
        if held(project) != before:
            wrong.append((change, 'the preview changed the project'))
            project, params = asked(op, tmp_path / 'out')
        ran = ask(copy.deepcopy(project), op, **sent)
        if seen.kind != ran.kind or seen.kind != 'ok' and seen.said != ran.said:
            wrong.append((change, seen.kind, seen.said[:200], ran.kind, ran.said[:200]))
    assert not wrong, '\n'.join(map(str, wrong))
