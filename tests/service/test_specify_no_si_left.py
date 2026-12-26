"""A person who reads in g and inches is told of no quantity in SI: in a title, a name on a plot, a
cell, a sentence or a refusal, of any operation of a derivation."""

from __future__ import annotations

import re

import pytest

from hertzforge import Project
from hertzforge.core.sine_profile import SineProfile, acceleration, displacement
from hertzforge.service.server import Connection

from . import specify_states as st
from .specify_requests import request

INCHES = 'in-slinch-lbf-s (g)'
#: a unit of SI that this system has another for, after a number, in brackets or named alone
SI = re.compile(r'm/s²|m/s\^2|m/s\*\*2|(?<![\w/])m/s(?![\w²^*])|\d (?:m|mm|N|kg)(?![\w²^*/·])|'
                r'\[(?:m|N|kg)\]')

#: a value said as it was typed, with the SI it was understood as in brackets after it
UNDERSTOOD = re.compile(r'\d \S+ \([^()]* (?:m/s²|m/s|m|N|kg)\)')


def in_si(answer):
    said = texts(answer.views) if answer.views else [('refusal', answer.said)]
    return '\n'.join(dict.fromkeys(f'{where}: {text[:300]}' for where, text in said
                                   if SI.search(UNDERSTOOD.sub('', text))))


def texts(value, where=''):
    """Every text a person reads of an answer, and where it stands."""
    if isinstance(value, str):
        yield where, value
    elif isinstance(value, dict):
        for key, each in value.items():
            yield from texts(each, f'{where}.{key}')
    elif isinstance(value, (list, tuple)) and len(value) < 400:
        for each in value:
            yield from texts(each, where)


@pytest.fixture
def in_inches(monkeypatch):
    """The requests of `specify_states` sent by a connection that reads in g and inches."""
    held = Connection.__setattr__

    def put(self, name, value):
        held(self, name, INCHES if name == 'units' else value)
    monkeypatch.setattr(Connection, '__setattr__', put)


@pytest.mark.parametrize('op', sorted(st.REQUESTS))
def test_no_text_of_an_answer_is_in_si(op, in_inches, tmp_path):
    st_name, params = st.REQUESTS[op]
    project, names = st.state(st_name)
    given = {key: each.format(path=tmp_path / 'file', **names) if isinstance(each, str) else each
             for key, each in params.items()}
    answer = st.ask(project, op, **given)
    assert answer.kind != 'crash', answer.said
    assert not in_si(answer), in_si(answer)


def test_a_sine_profile_is_said_in_the_units_chosen(in_inches):
    project = Project('Sine')
    project.add('Profile', SineProfile([
        displacement(0.20, 'in', 'peak to peak', start=5.0, end=14.0),
        acceleration(2.0, 'g', start=14.0, end=500.0)]).specification(['1Z+'], 2.0))
    answer = request(project, 'sine_profile', specification='Profile')
    assert answer.kind == 'ok', answer.said
    assert '2 g' in str(answer.views)
    assert not in_si(answer), in_si(answer)
