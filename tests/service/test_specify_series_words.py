"""What a tailoring and a test series ask and say: a policy that allows nothing until told, a
signature that is never left not standing unasked, and results that say where they stand."""

from __future__ import annotations

import copy
import functools
import importlib.util
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from hertzforge.core import article_model as am
from hertzforge.core.tailored import KEYS, tailoring_of
from hertzforge.service import agent_levels, signatures
from hertzforge.service.server import OPERATIONS, Service

from . import specify_states as st
from . import test_specify_tailor as tailor
from .specify_clients import Client
from .test_refused_changes_nothing import held

EXAMPLES = Path(__file__).resolve().parents[2] / 'examples' / 'specify_barc'
OPS = {op.id: op for op in OPERATIONS}
SIGNED = {'by': 'A. Person', 'basis': 'As agreed', 'two_people': 'required'}
#: a policy narrower than what the tailoring here does
NARROW = {**SIGNED, 'name': 'Narrow', 'notches': 'without_person', 'deepest_db': 0.5,
          'widest_octaves': 0.05, 'most': 1}


@functools.cache
def _signed():
    return tailor.agreed(tailor.issued())


@pytest.fixture
def signed():
    """The specification issued, and a series of it a person signed under a policy."""
    return Client(copy.deepcopy(_signed()))


def rows(views, title=''):
    """Each row of the readings, the first of a label where several have it."""
    return {row['label']: str(row['value']) for view in reversed(views)
            if view['view'] == 'reading' and title in view['title'] for row in view['rows']}


def table(views, title):
    return next(view for view in views if view['view'] == 'table' and title in view['title'])


def outside(person):
    """The specification tailored under a policy it goes outside, accepted, issued, and taken into
    a series signed before measuring under that policy; the derivation and its specification."""
    person.do('new_tailoring_policy', **NARROW)
    answer = person.do('tailor_specification', derivation='Record', article_model='Bracket',
                       policy='Narrow', limits=tailor.LIMITS)
    name, made = answer.added[:2]
    return name, made, answer.result['views']


# ---- a policy -------------------------------------------------------------------------------


def test_a_policy_allows_nothing_until_a_person_chooses():
    person = Client(tailor.issued())
    params = {each.name: each for each in OPS['project.new_tailoring_policy'].params}
    for each in ('feasibility', 'notches', 'reference', 'reshape'):
        assert params[each].default == 'not_allowed'
    person.do('new_tailoring_policy', **SIGNED, name='Closed')
    assert {each['state'] for each in person.project['Closed'].classes.values()} == {'not_allowed'}
    assert not person.op('new_tailoring_policy', by='A. Person', two_people='required', name='X').ok
    blank = person.op('new_tailoring_policy', by='A. Person', two_people='required', basis='  ',
                      name='X')
    assert not blank.ok and 'What the limits rest on' in blank.said
    bound = person.op('new_tailoring_policy', **SIGNED, deepest_db=6.0, name='X')
    assert not bound.ok and 'Notches and Response Limits is Not allowed' in bound.said


def test_a_policy_is_shown_whole_before_it_is_signed():
    person = Client(tailor.issued())
    given = {**SIGNED, 'name': 'Bands', 'notches': 'without_person',
             'notch_bands': '300-600; 20; 1; ; A. Owner\n0-; 0; 0; ; A. Owner'}
    shown = person.op('new_tailoring_policy', preview=True, **given)
    assert shown.ok, shown.said
    assert 'Bands' not in person.project
    assert 'up to 20 dB deep, up to 1 octave wide, owner A. Owner' in shown.said
    assert 'elsewhere: no notch' in shown.said


@pytest.mark.parametrize('op', [op for op in OPERATIONS if any(p.columns for p in op.params)],
                         ids=lambda op: op.id)
def test_a_line_of_values_says_what_each_is(op):
    for param in op.params:
        if param.columns:
            assert param.multiline and param.structured is None
            assert all(each['label'] for each in param.to_json()['columns'])


def test_a_pick_list_is_in_the_summary(signed):
    objects = signed.do('test_series', series='Series').result['project']['objects']
    entry = next(each for each in objects if each['name'] == 'Series')
    found = 0
    for op in OPERATIONS:
        names = {param.name for param in op.params}
        for param in op.params:
            if param.picks:
                of, _, key = param.picks.partition('.')
                assert of in names, (op.id, param.name)
                if of == 'series':
                    assert entry[key], (op.id, param.name)
                    found += 1
                else:                                   # what a record or a spectrum lists
                    assert key == 'dofs' and any(each.get(key) for each in objects), param.name
    assert found and entry['tests'] == ['Spec']


# ---- a signature is not left not standing unasked --------------------------------------------


@pytest.mark.parametrize('op', [op.id for op in OPERATIONS])
def test_an_operation_that_would_void_a_signature_asks_first(signed, monkeypatch, op):
    """Whichever operation it is: refused to a person who did not say so and to an agent whatever
    it says, and first in the result of a person who did."""
    served, project = Service.operation, signed.project

    def edit(changing, _values):
        changing['Series'].edit('Spec', axis='Another axis')
        return []

    monkeypatch.setattr(Service, 'operation', lambda self, params: replace(
        served(self, params), run=edit, edits_when=None,
        params=tuple(each for each in served(self, params).params if each.name == 'units')))
    before = held(project)
    asked = signed.ask('op.run', op=op, params={})
    assert not asked.ok and asked.error.get('reason') == signatures.CODE
    assert 'Series, signed on' in asked.said and 'A. Person' in asked.said
    for level in agent_levels.NAMES:
        agent = Client(project, 'helper', level)
        assert not agent.ask('op.run', op=op, params={}, void_signatures=True).ok
    assert held(project) == before
    done = signed.ask('op.run', op=op, params={}, void_signatures=True)
    assert done.ok, done.said
    assert done.result['views'][0]['title'] == signatures.TITLE


def test_a_request_that_voids_a_signature_asks_first(signed):
    asked = signed.ask('project.remove', names=['Series'])
    assert not asked.ok and asked.error.get('reason') == signatures.CODE, asked.said
    assert 'taken out of the project' in asked.said and 'Series' in signed.project
    assert not signed.ask('project.remove', names=['Series'], void_signatures='yes').ok
    assert signed.ask('project.remove', names=['Series'], void_signatures=True).ok


def test_a_change_that_leaves_a_signature_standing_asks_nothing(signed):
    assert signed.op('test_series', series='Series').ok
    assert signed.ask('project.rename', name='Series', to='Tests').ok
    assert 'Tests' in signed.project


# ---- what a tailoring says -------------------------------------------------------------------


def test_a_tailoring_outside_its_policy_says_so_everywhere(signed):
    name, made, views = outside(signed)
    said = rows(views)
    assert 'outside' in said['Policy'].lower() and 'Narrow' in said['Policy']
    assert f'A person issues {name}' in said['Next'] or f'a person issues {name}' in said['Next']
    record, project = signed.project[name], signed.project
    found = signed.ask('project.derivation_status', derivation=name)
    assert found.ok
    waiting = next(each for each in signed.do('open_findings', derivation=name).result['views']
                   if each['view'] == 'table')
    names = [row[2] for row in waiting['rows'] if 'outside' in ' '.join(map(str, row)).lower()]
    assert names and any('inside the policy' in ' '.join(map(str, row)) for row in waiting['rows'])
    for finding in names:
        signed.do('accept_derivation_finding', derivation=name, finding=finding, by='B. Person',
                  text='Agreed')
    signed.do('issue_derivation', derivation=name, specification=made, by='A. Person',
              with_open=True)
    kept = tailoring_of(project, record)
    assert set(KEYS) <= set(kept) and kept == record.issued['tailoring']
    assert kept['inside'] is False and kept['article']['object'] == 'Bracket'
    assert kept['policies'][0]['signed_by'] == 'A. Person'
    assert 'under Narrow, signed by A. Person' in kept['says']
    assert kept['series'][0]['signed'][0]['by'] == 'A. Person'
    assert {each['accepted_by'] for each in kept['outside']} == {'B. Person'}


#: records which model is tailored to, and changes nothing a policy holds
NOT_JUDGED = 'project.attach_article_model'


@pytest.mark.parametrize('op', [
    op.id for op in OPERATIONS if op.id != NOT_JUDGED
    and {'article_model', 'policy'} <= {param.name for param in op.params}])
def test_every_tailoring_says_where_it_stands_to_a_policy(op):
    project, params = st.request(op.removeprefix('project.'))
    answer = Client(project).ask('op.run', op=op, params=params)
    assert answer.ok, answer.said
    assert 'Policy' in rows(answer.result['views'])


def test_a_step_says_whether_it_is_inside_the_policy(signed):
    given = {'specification': 'Spec', 'article_model': 'Bracket'}
    for op, more in (('tailor_notches', {'limits': tailor.LIMITS}), ('tailor_feasibility', {}),
                     ('tailor_response', {})):
        inside = rows(signed.do(op, **given, **more, policy='Policy').result['views'])
        assert inside['Policy'] == 'Inside Policy, signed by A. Person', op
        none = rows(signed.do(op, **given, **more).result['views'])
        assert none['Policy'].startswith('None named'), op


def test_the_second_signature_shows_the_tailored_setups_first(signed):
    name, made, _ = outside(signed)
    for row in signed.do('open_findings', derivation=name).result['views'][-1]['rows']:
        signed.op('accept_derivation_finding', derivation=name, finding=row[2], by='B. Person',
                  text='Agreed')
    signed.do('issue_derivation', derivation=name, specification=made, by='A. Person',
              with_open=True)
    signed.do('edit_series_test', series='Series', test='Spec', latest=True)
    shown = signed.do('test_series', series='Series').result['views']
    assert shown[0]['title'] == 'Tailored Setups'
    line = ' '.join(map(str, shown[0]['rows'][0]))
    # as the revision is called, which carries its letter
    called = signed.project[name].specification['name']
    assert called in line and 'accepted by B. Person' in line


# ---- a series ------------------------------------------------------------------------------


def draft():
    person = Client(tailor.issued())
    tailor.series_of(person.project)
    return person


def test_a_series_says_what_was_put_in_it_and_what_was_there_already():
    person = Client(tailor.issued())
    made = person.op('new_test_series', environment='Life', name='Series')
    assert '1 test, one for each specification issued from Life: Spec' in str(made.result['views'][-1])
    again = person.op('add_series_test', series='Series', specification='Spec')
    said = str(again.result['views'][-1])
    assert 'Spec (2) was put in, and Spec was in the series already, as Spec' in said
    assert 'Remove one if it is to run once' in said


def test_a_field_is_cleared_by_name_and_blank_leaves_it():
    person = draft()
    edit = {'series': 'Series', 'test': 'Spec'}
    person.do('edit_series_test', **edit, note='Mind the cable')
    person.do('edit_series_test', **edit, axis='Z')
    assert person.project['Series'].test('Spec')['note'] == 'Mind the cable'
    person.do('edit_series_test', **edit, clear='Note')
    assert person.project['Series'].test('Spec')['note'] == ''
    both = person.op('edit_series_test', **edit, clear='Note', note='x')
    assert not both.ok and 'do one of them' in both.said
    assert not person.op('edit_series_test', **edit, clear='Module').ok


def test_a_refused_signature_says_what_to_do():
    person = Client(tailor.issued())
    person.do('new_test_series', environment='Life', name='Empty')
    for test in list(person.project['Empty'].tests):
        person.do('remove_series_test', series='Empty', test=test['name'])
    said = person.op('sign_test_series', series='Empty', phase='before_measuring', by='A. Person')
    assert not said.ok and 'Add Test to Series' in said.said
    unnamed = draft().op('sign_test_series', series='Series', phase='before_measuring',
                         by='A. Person')
    assert not unnamed.ok and 'Sign Tailoring Policy' in unnamed.said


def test_the_words_given_are_shown_with_a_signature():
    person = draft()
    person.do('sign_test_series', series='Series', phase='before_measuring', by='A. Person',
              policy='Policy', said='For the first article only')
    assert 'For the first article only' in person.do('test_series', series='Series').said


def test_an_event_far_longer_than_its_test_draws_a_remark():
    person = draft()
    assert person.project['Series'].test('Spec')['required_s'] == 600.0
    levels = {'series': 'Series', 'test': 'Spec'}
    person.do('edit_series_test', **levels, levels='0: 60')
    assert 'lasts 10 min, and the test runs 60 s' in person.do('test_series', series='Series').said
    person.do('edit_series_test', **levels, levels='0: 600')
    assert 'lasts 10 min, and' not in person.do('test_series', series='Series').said


def test_an_envelope_is_checked_of_what_the_tests_run():
    person = draft()
    tailor.sign(person.project, 'before_measuring', policy='Policy')
    person.ask('op.run', op='project.build_series_envelope', params={'series': 'Series'},
               void_signatures=True)
    assert 'Inside' in person.do('check_series_envelope', series='Series').said
    predicted = person.do('tailor_response', specification='Spec', article_model='Bracket').added
    said = person.op('check_series_envelope', series='Series', specification=predicted[0])
    assert not said.ok and 'predicted response' in said.said


# ---- the example ---------------------------------------------------------------------------


def test_the_example_article_model_is_what_its_script_makes(monkeypatch):
    spec = importlib.util.spec_from_file_location('make_article_model',
                                                  EXAMPLES / 'make_article_model.py')
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    shipped = am.read(EXAMPLES / script.MODEL, EXAMPLES / script.CHECKS)
    made = script.model()
    assert shipped.gauges == made.gauges and shipped.drives == made.drives
    np.testing.assert_allclose(np.frombuffer(shipped.block[8:], '<f8'),
                               np.frombuffer(made.block[8:], '<f8'), rtol=1e-9, atol=1e-12)
    assert shipped.last_check.describe().startswith('current')
    monkeypatch.setattr(tailor, 'CONTROL', '{}{}'.format(*script.CONTROL))
    person = Client(tailor.issued())
    model = person.do('import_article_model', path=str(EXAMPLES / script.MODEL),
                      ledger_path=str(EXAMPLES / script.CHECKS)).added[0]
    assert person.do('tailor_response', specification='Spec', article_model=model).added
