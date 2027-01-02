"""A refusal that asks for something says which field: `detail.param` names it for the form, and a
field needed only in some case says the case (`required_when`)."""

from __future__ import annotations

import ast
import copy
import re
from pathlib import Path

import pytest

from hertzforge.service import server

from .specify_clients import Client
from .specify_projects import OPERATIONS, asked


def left_blank(op, params):
    """The request with each param of the operation left out in turn, and typed as nothing."""
    for param in OPERATIONS[op].params:
        yield param.name, {key: each for key, each in params.items() if key != param.name}
        if param.type not in ('number', 'integer', 'boolean'):
            yield param.name, {**params, param.name: ''}


@pytest.mark.parametrize('op', sorted(OPERATIONS))
def test_a_field_left_blank_is_named_by_the_refusal(op, tmp_path):
    project, params = asked(op, tmp_path / 'spec.hforge')
    known = {param.name for param in OPERATIONS[op].params}
    bad = []
    for blank, given in left_blank(op, params):
        answer = Client(copy.deepcopy(project)).op(op, **given)
        if not answer.ok:
            detail = answer.error.get('detail') or {}
            if answer.error['code'] not in ('refused', 'bad_request') \
                    or detail.get('param') not in known \
                    or not set(detail.get('params', ())) <= known:
                bad.append((blank, answer.error))
    assert not bad


def test_a_shock_limit_of_several_channels_asks_for_the_dof_by_its_field(tmp_path):
    project, params = asked('shape_shock', tmp_path / 'spec.hforge')
    answer = Client(project).op('shape_shock', **{**params, 'dof': ''})
    assert not answer.ok and 'the DOF the specification is written at' in answer.said
    assert answer.error['detail']['param'] == 'dof'
    dof = next(each for each in OPERATIONS['shape_shock'].params if each.name == 'dof')
    assert dof.to_json()['required_when'] == 'the limit is of more than one channel'


def test_a_matrix_that_cannot_be_read_with_the_others_is_asked_for_by_its_field(tmp_path):
    project, params = asked('response_limits', tmp_path / 'spec.hforge')
    data = project['Run 2']
    data.response_dof, data.reference_dof = ([str(dof).replace('1', '9', 1) if str(dof)[0] == '1' else dof
                                              for dof in dofs]
                                             for dofs in (data.response_dof, data.reference_dof))
    answer = Client(project).op('response_limits', **params)
    assert not answer.ok and 'not all at the same points' in answer.said
    assert answer.error['detail']['params'] == ['source', 'more']
    # and a matrix of one line has no spectrum to take an axis from
    project, params = asked('take_axis', tmp_path / 'spec.hforge')
    data = project[params['source']]
    data.abscissa, data.ordinate = data.abscissa[-1:], data.ordinate[:, -1:]
    answer = Client(project).op('take_axis', **params)
    assert not answer.ok and 'a spectrum needs two' in answer.said
    assert answer.error['detail']['param'] == 'source'


@pytest.mark.parametrize(('op', 'given', 'param'), [
    ('expand_field', {'rule': 'factor', 'factor': 0.0}, 'factor'),
    ('replication_reference', {'scale': 2.0}, 'scale_reason'),
    ('set_test_duration', {'preset': 'free', 'test_duration': 0.0}, 'test_duration'),
    ('notch_sine', {'how': 'response', 'center_hz': 0.0, 'width_hz': 0.0, 'depth_db': 0.0},
     'function'),
    ('new_tailoring_policy', {'widest_octaves': None}, 'widest_octaves'),
    ('pretest_exposure', {'q': None}, 'q')])
def test_a_field_needed_in_one_case_says_so_and_is_named_there(op, given, param, tmp_path):
    project, params = asked(op, tmp_path / 'spec.hforge')
    answer = Client(project).op(op, **{**params, **given})
    assert not answer.ok
    assert answer.error['detail']['param'] == param
    assert next(each for each in OPERATIONS[op].params if each.name == param).required_when


#: a sentence that asks for something: "name the ...", "choose ...", "... needs its reason"
_ASKS = re.compile(r'(?:^|[;:,.(] ?|\b(?:or|and|to) )(?:then )?(?:name|choose|type|say|give|state|'
                   r'pick|number) (?!of\b)|\bneeds?\b|there is no default', re.IGNORECASE)
#: those that ask for no field of the form
_NO_FIELD = (
    'it needs two breakpoints or more',
    'keep fewer modes', 'was accepted by', 'name it as it was', 'takes a unit for each',
    'an open project')


def _said(node):
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else ''
    return '' if isinstance(node, ast.FormattedValue) else ''.join(
        map(_said, ast.iter_child_nodes(node)))


def test_every_sentence_that_asks_for_a_field_is_raised_with_its_name():
    unnamed = []
    folder = Path(server.__file__).parent
    for path in (*sorted(folder.glob('ops_specify*.py')), folder / 'ops_environment.py'):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if not (isinstance(node, ast.Call) and node.args
                    and getattr(node.func, 'id', '') in ('refused', 'bad_request', 'ValueError')):
                continue
            said = _said(node.args[0])
            named = any(isinstance(each, ast.Name) and each.id == 'of_param'
                        for each in ast.walk(node))
            if _ASKS.search(said) and not named and not any(each in said for each in _NO_FIELD):
                unnamed.append((path.name, node.lineno, said))
    assert not unnamed
