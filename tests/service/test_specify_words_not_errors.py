"""No request is answered by an error inside the service where a value typed is at fault, and no
name of an object is taken for a path."""

from __future__ import annotations

import copy

import pytest

from hertzforge import Project
from hertzforge.service import agent_paths, projects
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

from . import specify_states as st
from .specify_clients import Client
from .test_hand_edits_issued import _issued  # noqa: F401  the fixture

#: params that hold text, where a wrong object or a count of what it has not may be typed
COUNTED = ('records', 'more_records', 'object_records', 'channels', 'modes', 'ids', 'columns')


@pytest.fixture(scope='module')
def everything(_issued):  # noqa: F811
    """A project with one object of every kind the test states have, by names of their own."""
    out = Project('Everything')
    for project in [_issued, *(st.state(name)[0] for name in st.STATES)]:
        for obj in project.values():
            if (name := f'The {projects.kind_of(obj)}') not in out:
                out.add(name, copy.deepcopy(obj))
    return out


def test_every_operation_answers_a_wrong_value_in_words(everything, tmp_path, monkeypatch):
    """Each operation on every kind it takes, with each param that is a list typed as a number,
    and as the name of an object of every kind."""
    # an operation may write into the service's data folder, which is not the test's to use
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path / 'data'))
    found = {}
    for op in OPERATIONS:
        paths = {param.name: str(tmp_path / param.name) for param in op.params
                 if param.path}
        texts = {param.name: ['1'] if param.name in COUNTED else
                 ['1', '\n'.join(everything), *everything]
                 for param in op.params if param.type == 'string' and param.name not in paths
                 and (param.name in COUNTED or param.name == 'more')}
        over = next((param for param in op.params if param.kinds), None)
        firsts = [{}] if over is None else [
            {over.name: name} for name in everything
            if projects.kind_of(everything[name]) in over.kinds]
        dofs = {'dofs': '1Z+'} if any(param.name == 'dofs' for param in op.params) else {}
        for first in firsts:
            for given in ({}, *({key: text} for key, held in texts.items() for text in held)):
                answer = Client(copy.deepcopy(everything)).ask(
                    'op.run', op=op.id, params={**paths, **dofs, **first, **given})
                if not answer.ok and answer.error['code'] == 'internal':
                    found[op.id, answer.said] = {**first, **given}
    assert not found


@pytest.mark.parametrize('op', [op for op in OPERATIONS
                                if any(param.path or param.name in agent_paths.PATH_KEYS
                                       for param in op.params)],
                         ids=lambda op: op.id)
def test_a_param_is_a_path_where_it_is_declared_one(op):
    for param in op.params:
        def asked(value, name=param.name):
            agent_paths.check('op.run', {'op': op.id, 'params': {name: value}})
        if not param.path:
            asked('Run 1')
        else:
            with pytest.raises(ProtocolError, match='only inside'):
                asked('Run 1')
            with pytest.raises(ProtocolError, match='only inside'):
                asked('/elsewhere/file')
