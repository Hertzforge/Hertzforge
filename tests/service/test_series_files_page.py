"""The page of the series file says of each field who writes it, and here every field is written
as a person and as an agent: the page names an agent where, and only where, one may."""

from __future__ import annotations

import json
import pathlib

import pytest

from hertzforge.core import test_series as ts
from hertzforge.service import agent_levels
from hertzforge.service import ops_specify_tailor as ops
from hertzforge.service.protocol import ProtocolError

from .test_specify_series_hold import connected, op
from .test_specify_tailor import project, series_of, sign  # noqa: F401 (a fixture)

ROOT = pathlib.Path(__file__).resolve().parents[2]
PAGE = (ROOT / 'docs' / 'series-files.md').read_text(encoding='utf-8')


def writers():
    """{field: (which table it is in, who the page says writes it)}."""
    out = {}
    for part, head in (('series', '| `format` | `hertzforge-test-series/2`'),
                       ('test', "| `name` | The test's name in this series")):
        rows = PAGE[PAGE.index(head):].split('\n\n')[0].splitlines()
        for row in rows:
            cells = [cell.strip() for cell in row.strip('|').split(' | ')]
            for field in cells[0].replace('`', '').split(', '):
                out[part, field] = cells[2]
    return out


EDIT = {'series': 'Series', 'test': 'Spec'}
#: what each term of a new series is where nobody chose it
STARTS = {param.name: param.default for each in ops.OPERATIONS
          if each.id == 'project.new_test_series' for param in each.params if param.name in ts.TERMS}
#: the request that writes each field somebody writes; one not here Specify works out
WRITES = {
    ('series', 'title'): ('new_test_series', {'environment': 'Life', 'title': 'T'}),
    ('series', 'notes'): ('new_test_series', {'environment': 'Life', 'notes': 'N'}),
    **{('series', term): ('set_series_terms', {
        'series': 'Series', term: next(value for value in values if value != default)})
       for term, values in ts.TERMS.items() for default in [STARTS[term]]},
    ('series', 'tests'): ('add_series_test', {
        'series': 'Series', 'specification': 'Spec', 'name': 'Again'}),
    ('series', 'policy'): ('build_series_envelope', {'series': 'Series', 'policy': 'Policy'}),
    ('series', 'signatures'): ('sign_test_series', {
        'series': 'Series', 'phase': 'before_measuring', 'by': 'A. Person', 'policy': 'Policy'}),
    ('test', 'name'): ('edit_series_test', {**EDIT, 'new_name': 'Up'}),
    ('test', 'axis'): ('edit_series_test', {**EDIT, 'axis': 'Z'}),
    ('test', 'control_law'): ('edit_series_test', {**EDIT, 'control_law': 'average'}),
    ('test', 'levels'): ('edit_series_test', {**EDIT, 'levels': '-6: 60, 0: 60'}),
    ('test', 'pass_conditions'): ('edit_series_test', {**EDIT, 'pass_conditions': 'No crack seen'}),
    ('test', 'note'): ('edit_series_test', {**EDIT, 'note': 'N'}),
    ('test', 'module'): ('edit_series_test', {**EDIT, 'module': 'mixed'}),
    ('test', 'start_mode'): ('edit_series_test', {**EDIT, 'start_mode': 'by hand'}),
    ('test', 'recipes'): ('edit_series_test', {**EDIT, 'recipes': 'specify.tailored_in_policy 1'}),
}


def held(project):  # noqa: F811
    """Every series, but for the list of who chose."""
    return {name: {key: value for key, value in project[name].as_dict().items()
                   if key != 'chosen'}
            for name in project if isinstance(project[name], ts.TestSeries)}


@pytest.fixture
def bench(project):  # noqa: F811
    series_of(project)
    return project


def may(bench, field, agent):
    """Whether this asker writes the field, by asking."""
    op_id, params = WRITES[field]
    before = json.dumps(held(bench), default=str)
    try:
        connected(bench, agent, op(f'project.{op_id}', **params))
    except ProtocolError as error:
        assert error.reason == 'person_only', (field, str(error))
        assert json.dumps(held(bench), default=str) == before
        return False
    assert json.dumps(held(bench), default=str) != before, field
    return True


def test_the_page_has_every_field_and_every_setting_that_writes_one():
    said = writers()
    assert {field for part, field in said if part == 'test'} == set(ts.KEYS)
    assert set(WRITES) <= set(said)
    given = {name for _op, params in WRITES.values() for name in params}
    settable = {param.name for each in ops.OPERATIONS for param in each.params
                if each.id in ('project.new_test_series', 'project.edit_series_test',
                               'project.set_series_terms')}
    # the place of a test is the order of `tests`, `latest` renews what Specify works out, and
    # `clear` leaves a field the others write with nothing
    assert settable - given == {'before', 'clear', 'latest'}


@pytest.mark.parametrize('field', WRITES, ids='.'.join)
def test_the_page_names_an_agent_where_one_may_write(bench, field):
    who = writers()[field]
    assert 'person' in who.lower()
    assert ('agent' in who) == may(bench, field, agent_levels.PLAN), who


@pytest.mark.parametrize('field', WRITES, ids='.'.join)
def test_a_person_writes_each(bench, field):
    assert may(bench, field, None)


def test_what_specify_works_out_names_nobody():
    for field, who in writers().items():
        if field not in WRITES and field not in (('test', 'specification'),
                                                 ('test', 'article_model'), ('series', 'envelope')):
            assert who.startswith('Specify') and 'agent' not in who, (field, who)


def test_an_agents_change_never_leaves_a_signature_not_standing(bench):
    sign(bench, 'before_measuring', policy='Policy')
    series = bench['Series']
    assert not series.changed_since('before_measuring')
    assert not may(bench, ('test', 'axis'), agent_levels.PLAN)
    assert not series.changed_since('before_measuring')
