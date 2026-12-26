"""What is typed into an operation of the record, of several shakers or of tailoring is used, or is
refused with what was wrong and what to type."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.environment import Environment
from hertzforge.service import typed_units
from hertzforge.service.protocol import ProtocolError

from .specify_states import OPS, RECORD, REQUESTS, ask, done, flat, held, life_of, request

SEVERAL = ('derive_reference_matrix', 'derive_limit_rebuild')


def refused(project, op, **params):
    """What a request is refused with; the project is as it was."""
    before = held(project)
    said = ask(project, op, **params)
    assert said.kind == 'refused', (said.kind, said.said[:300])
    assert held(project) == before
    return said.said


# ---- names of what is gone -------------------------------------------------------------------


def test_an_issue_without_its_environment_says_what_is_missing():
    project, params = request('issue_derivation')
    del project['Life']
    said = refused(project, 'issue_derivation', **params)
    assert "'Life'" in said and 'bring it back' in said


@pytest.mark.parametrize('op', sorted(REQUESTS))
def test_nothing_taken_out_of_the_project_is_an_internal_error(op, tmp_path):
    """Each object the request does not name taken out in turn: those are what an operation looks
    up by a name a record, a life or a series holds."""
    names = list(request(op, tmp_path / 'out')[0])
    wrong = []
    for name in names:
        project, params = request(op, tmp_path / 'out')
        if any(name in str(value).split('\n') for value in params.values()):
            continue
        try:
            project.remove(name)
        except ValueError:                  # part of an issue, which goes whole or stays
            continue
        said = ask(project, op, **params)
        if said.kind == 'crash':
            wrong.append((name, said.said[:200]))
    assert not wrong


# ---- numbers of each matrix ------------------------------------------------------------------


@pytest.mark.parametrize('op', [*SEVERAL, 'reference_from_levels', 'derive_table_reference'])
@pytest.mark.parametrize('value', ['-10', '-0.5'])
def test_an_uncertainty_below_zero_is_refused(op, value):
    project, params = request(op)
    adders = f'{value}, 0' if op in SEVERAL else value
    assert '0 or more' in refused(project, op, **{**params, 'adders': adders})


@pytest.mark.parametrize('key', ['weights', 'adders', 'averages'])
@pytest.mark.parametrize('typed', ['Run 1: 1; Run 2: 3', '1', '1, 2, 3', 'one, two'])
def test_numbers_of_the_matrices_say_what_to_type(key, typed):
    project, params = request('derive_reference_matrix')
    said = refused(project, 'derive_reference_matrix', **{**params, key: typed})
    assert 'one number for each of the 2 matrices' in said and 'such as "1, 2"' in said


# ---- a service life --------------------------------------------------------------------------


@pytest.mark.parametrize('weight', [0.0, -1.0])
def test_a_source_of_no_weight_is_refused_when_it_is_typed(weight):
    project = life_of(flat(1.0), flat(2.0))
    project.add('Third', flat(1.5))
    given = {'environment': 'Life', 'event': 'E', 'source': 'Third', 'source_class': 'field'}
    said = refused(project, 'add_environment_source', **given, weight=weight)
    if weight == 0.0:
        assert 'leave it out of the event' in said
    done(project, 'add_environment_source', **given, weight=0.5)
    done(project, 'combine_sources', source='S1', more='S2\nThird', keep=True,
         statistic='mean_k', k=2.0, **RECORD)


def test_a_life_that_was_kept_with_a_weight_of_zero_still_opens():
    life = Environment()
    life.add_event('E', 'random', 60.0, 1)
    life.add_source('E', 'S', flat(1.0), 'field', 1.0)
    life.event('E')['sources'][0]['weight'] = 0.0
    kept = Environment.from_dict(life.as_dict())
    assert kept.event('E')['sources'][0]['weight'] == 0.0


@pytest.mark.parametrize(('typed', 'label'), [
    ({'steps_kept': '1-2'}, 'Steps kept, 1-2'), ({'by': 'A. Person'}, 'Started by, A. Person'),
    ({'steps_kept': '1-2', 'by': 'A. Person'}, 'Steps kept, 1-2 and Started by')])
def test_what_is_of_a_next_revision_is_refused_where_none_is_named(typed, label):
    project = life_of(flat(1.0))
    said = refused(project, 'start_derivation', environment='Life', event='E', **typed)
    assert label in said and 'Next revision of' in said
    with pytest.raises(ValueError, match='no issued derivation is named'):
        project.start_derivation('Life', 'E', keep=2)


@pytest.mark.parametrize('typed', [
    {'duration_s': 0.0}, {'duration_s': -0.5}, {'occurrences': 0},
    {'location': 'Bay', 'clear_location': True}])
def test_a_change_of_an_event_is_made_or_refused(typed):
    project = life_of(flat(1.0))
    refused(project, 'edit_environment_event', environment='Life', event='E', new_name='Z',
            **typed)


def test_a_form_sent_as_it_opened_changes_only_what_was_typed():
    project = life_of(flat(1.0))
    form = {each.name: each.default for each in OPS['project.edit_environment_event'].params
            if each.name not in ('environment', 'event')}
    was = dict(project['Life'].event('E'))
    done(project, 'edit_environment_event', environment='Life', event='E',
         **{**form, 'new_name': 'Z'})
    now = project['Life'].event('Z')
    assert (now['duration_s'], now['occurrences']) == (was['duration_s'], was['occurrences'])


# ---- a policy --------------------------------------------------------------------------------


@pytest.mark.parametrize(('key', 'form', 'typed'), [
    ('change_bands', '100-500; 3; 6', ('20-2000; 6', '20-2000', '20-2000; 6; x', '-; 3; 6')),
    ('cross_bands', '20-2000; 0, 0.9; -90, 90', ('20-2000', '20-2000; 0.5', '20-; 0, 0.9',
                                               '20-2000; 0, 0.9; 90')),
    ('notch_bands', '250-400; 12; 0.5; 102Z+; owner; basis',
     ('250-400; 12', '250-400; ; 0.5; 102Z+; owner; basis', '250-400; 12; 0.5'))])
def test_a_band_half_typed_says_what_to_type(key, form, typed):
    project, params = request('new_tailoring_policy')
    for each in typed:
        said = refused(project, 'new_tailoring_policy', **{**params, key: each})
        assert form in said and repr(each) in said and 'could not convert' not in said


@pytest.mark.parametrize(('op', 'given'), [
    ('derive_limit_rebuild', {'adders': '1e9, 0'}), ('derive_reference_matrix', {'adders': '0, 1e9'}),
    ('reference_from_levels', {'adders': '1e9'}), ('derive_table_reference', {'adders': '1e9'})])
def test_decibels_past_any_level_are_refused_in_words(op, given):
    project, params = request(op)
    before = held(project)
    said = ask(project, op, **{**params, **given})
    assert said.kind == 'refused' and 'an uncertainty of 1e+09 dB is past any level' in said.said
    assert held(project) == before


def test_decibels_past_any_level_are_refused_by_the_core_too():
    from hertzforge.core.field_to_lab import gain_allowed

    with pytest.raises(ValueError, match='the error allowed of 1e\\+09 dB'):
        gain_allowed(1e9)


def test_a_limit_under_the_mean_is_not_taken():
    project, params = request('derive_limit_rebuild')
    said = ask(project, 'derive_limit_rebuild', **{**params, 'statistic': 'mean_k', 'k': -1.0})
    assert said.kind == 'refused' and 'k' in said.said


@pytest.mark.parametrize(('spoiled', 'words'), [
    (np.zeros_like, 'nowhere a number above zero'), (np.negative, 'nowhere a number above zero'),
    (lambda y: np.where(np.arange(y.shape[-1]) == 1, np.nan, y), 'nowhere a number above zero')])
def test_what_an_envelope_cannot_judge_is_not_inside_it(spoiled, words):
    project, params = request('check_series_envelope')
    assert 'Inside' in ask(project, 'check_series_envelope', **params).said
    project['Spec'].ordinate = spoiled(np.array(project['Spec'].ordinate))
    said = ask(project, 'check_series_envelope', **params)
    assert said.kind == 'ok' and words in said.said and 'Inside' not in said.said


def test_a_hole_in_a_level_is_not_judged_and_is_said():
    from hertzforge.core.data import Specification
    from hertzforge.core.series_envelope import outside

    f = np.linspace(20.0, 200.0, 10)
    level = np.ones((1, 10))
    held = {'frequency': [1.0, 1000.0], 'gauges': [
        {'dof': '1Z+', 'role': 'control', 'density': [2.0, 2.0]}]}
    given = {'response_dof': ['1Z+'], 'ordinate_dim': 'acceleration**2/frequency'}
    assert outside(held, Specification(f, level, **given)) == []
    level[0, 4] = np.nan
    spec = Specification(f, level, **given)
    spec.interpolation = 'bin'
    (said,) = outside(held, spec)
    assert 'not a number above zero at 1 of its points, the first at 100 Hz' in said


def test_lines_a_fill_of_cross_terms_leaves_out_are_said():
    project, params = request('tailor_reference')
    level = np.array(project['Spec'].ordinate)
    level[:, 1] = np.nan
    project['Spec'].ordinate = level
    said = ask(project, 'tailor_reference', **params)
    assert said.kind == 'ok' and 'have no level at some control' in said.said, said.said


@pytest.mark.parametrize('written', ['100m/s2', '100 m/s2', '100m/s^2', '100 m/s²', '100m/s**2'])
def test_a_unit_is_read_with_or_without_a_space_and_its_power_sign(written):
    assert typed_units.quantity(written, 'm/s²', 'Level') == 100.0
    assert typed_units.quantity(written, 'g', 'Level') == pytest.approx(100.0 / 9.80665)


@pytest.mark.parametrize('mark', [',', ' ', "'", '\u2019', '\u00a0', '\u2009', '\u202f'])
@pytest.mark.parametrize('unit', ['', ' m/s^2'])
def test_a_mark_between_thousands_is_refused_and_not_guessed(mark, unit):
    with pytest.raises(ProtocolError) as refusal:
        typed_units.quantity(f'1{mark}000{unit}', 'm/s²', 'Level')
    said = str(refusal.value)
    assert 'A comma is a decimal mark in half the world' in said and 'not guessed' in said
    assert 'write 1000 without a separator, or 1.0 if a decimal comma was meant' in said


def test_two_marks_are_no_decimal_comma_and_one_decimal_is_said_as_typed():
    with pytest.raises(ProtocolError, match='write 1000000 without a separator$'):
        typed_units.quantity('1,000,000', 'Hz', 'Level')
    with pytest.raises(ProtocolError, match='or 2.5 if a decimal comma was meant'):
        typed_units.quantity('2,5 g', 'g', 'Level')


@pytest.mark.parametrize('text', ['20: 0.01; 1,000: 0.01', '20: 1,000; 2000: 0.01',
                                  "20: 0.01\n1 000: 0.01", "20: 0.01; 1'000: 0.01"])
def test_a_mark_in_an_own_floor_is_said_as_one(text):
    with pytest.raises(ProtocolError, match='without a separator'):
        typed_units.entries(text, 'The floor', typed_units.FLOOR_FORM, by_number=True) and [
            typed_units.quantity(at, 'Hz', 'The floor') for at, _level in typed_units.entries(
                text, 'The floor', typed_units.FLOOR_FORM, by_number=True)]


@pytest.mark.parametrize('text', ['20: 0.01, 1000: 0.01', '20: 0.01, 1000: 0.01, 2000: 0.02',
                                  '20: 0.01 1000: 0.01', '20 0.01', '20, 0.01', '20: 0.01, 1000'])
def test_an_own_floor_of_another_form_is_told_the_form(text):
    with pytest.raises(ProtocolError) as refusal:
        typed_units.entries(text, 'The floor', typed_units.FLOOR_FORM, by_number=True)
    said = str(refusal.value)
    assert 'apart by semicolons, such as "20: 0.01; 2000: 0.01"' in said and 'unit' not in said


def test_a_list_apart_by_commas_is_still_one():
    assert typed_units.decibels('100,200', 'Levels') == '100,200'


def test_a_channel_typed_where_records_are_asked_for_is_told_its_number():
    project, params = request('derive_specification')
    dof = str(project[params['source']].response_dof[0])
    said = refused(project, 'derive_specification', **{**params, 'records': dof})
    assert f'{dof!r} looks like the name of a channel' in said and f'{dof} is records 1-3' in said
    assert 'A channel picked in the tree fills Records with its number' in said
    said = refused(project, 'derive_specification', **{**params, 'records': '913Z+'})
    assert 'looks like the name of a channel' in said and 'No record of' in said
