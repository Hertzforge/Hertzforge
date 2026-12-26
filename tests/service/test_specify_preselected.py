"""Whose choice a value of a form is: the program's where its form filled the value in and nobody
touched it, and which numbers a form may leave blank."""

from __future__ import annotations

import dataclasses

import pytest

from hertzforge.service.descriptors import REQUIRED
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

from . import test_specify_random as rnd
from .specify_clients import Client

SPECIFY = [op for op in OPERATIONS if op.workspace == 'specify']
NUMBERS = [(op, param) for op in SPECIFY for param in op.params
           if param.type in ('number', 'integer')]
COMBINE = 'project.combine_sources'
GIVEN = {'source': 'Flight 1', 'more': 'Flight 2', 'keep': True, 'derivation': 'Record',
         'statistic': 'tolerance', 'coverage': 0.95, 'confidence': 0.5}


def ask(client, params, **beside):
    return client.ask('op.run', op=COMBINE, params=params, **beside)


def test_a_value_the_form_filled_in_is_the_programs_choice():
    p = rnd.project.__wrapped__()
    answer = ask(Client(p), GIVEN, preselected=['statistic', 'coverage'])
    assert answer.ok, answer.said
    chosen = p['Record'].steps[-1]['chosen']
    assert {name: chosen[name]['by'] for name in ('statistic', 'coverage', 'confidence')} == {
        'statistic': 'default', 'coverage': 'default', 'confidence': 'person'}
    # nothing is left of it for the next request
    assert ask(Client(p), GIVEN).ok
    assert p['Record'].steps[-1]['chosen']['coverage']['by'] == 'person'


def test_what_an_agent_sends_is_its_own_choice_whatever_it_says_of_it():
    p = rnd.project.__wrapped__()
    answer = ask(Client(p, 'Helper'), GIVEN, preselected=['statistic', 'coverage'])
    assert answer.ok, answer.said
    assert p['Record'].steps[-1]['chosen']['coverage']['by'] == 'agent'


@pytest.mark.parametrize('named', ['coverage', ['k'], [1]])
def test_a_list_that_is_none_or_names_what_was_not_sent_is_refused(named):
    p = rnd.project.__wrapped__()
    answer = ask(Client(p), GIVEN, preselected=named)
    assert not answer.ok and 'preselected' in answer.said and not p['Record'].steps


def test_a_request_with_every_member_is_one_the_schema_takes(validate):
    validate({'op': COMBINE, 'params': GIVEN, 'preview': False, 'preselected': ['coverage'],
              'derivation': {'built_for': 'Record', 'open': 'Record'}}, 'opRunParams')


@pytest.mark.parametrize(('op', 'param'), NUMBERS,
                         ids=[f'{op.id}-{param.name}' for op, param in NUMBERS])
def test_each_number_says_whether_it_may_be_blank(op, param, validate):
    """One with no default in its descriptor is needed or may be blank, and the operation takes a
    request without it only where its descriptor says it may."""
    said = param.to_json()
    validate(said, 'param')
    alone = dataclasses.replace(op, params=(param,))
    if param.default is REQUIRED:
        assert 'blank_ok' not in said and 'default' not in said
        with pytest.raises(ProtocolError, match='needs'):
            alone.resolve({})
    elif 'default' in said:
        assert 'blank_ok' not in said and alone.resolve({})[param.name] == param.default
    else:
        assert said['blank_ok'] is True and alone.resolve({}) == {param.name: None}
