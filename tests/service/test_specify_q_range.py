"""One range of Q across the Specify operations: the one a damage or a shock is read at in one is
taken by every other, and outside it every one refuses in words."""

from __future__ import annotations

import pytest

from hertzforge.core.fatigue import Q_RANGE
from hertzforge.service.server import OPERATIONS

from .specify_projects import REQUESTS, asked
from .specify_requests import request

#: the params that are the Q of a resonator a damage or a shock is read at
OF_Q = {(op.id.removeprefix('project.'), param.name): param for op in OPERATIONS
        for param in op.params if param.name in ('q', 'damage_q')
        and (op.workspace == 'specify' or any(each.name == 'derivation' for each in op.params))}


def test_there_is_one_range():
    assert len(OF_Q) > 8
    assert {(param.min, param.max) for param in OF_Q.values()} == {Q_RANGE}


@pytest.mark.parametrize('typed', [0.5, 500.5, 1000.0, 1e300])
@pytest.mark.parametrize('op, name', sorted(OF_Q.keys() & {
    (op, name) for op in REQUESTS for name in ('q', 'damage_q')}))
def test_a_q_outside_it_is_refused_in_words(op, name, typed):
    project, params = asked(op)
    answer = request(project, op, **{**params, name: typed})
    assert answer.kind == 'refused', answer
    assert OF_Q[op, name].label.partition(',')[0] in answer.said
    assert any(f'{end:g}' in answer.said for end in Q_RANGE), answer.said
