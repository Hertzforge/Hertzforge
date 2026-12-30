"""A value typed into a form that the request does not read is said to be unused: in the notes of
the answer and in the step's own note, once each."""

from __future__ import annotations

import re

import pytest

from hertzforge.service import projects
from hertzforge.service.unused_params import TAKES, unused

from .specify_projects import OPERATIONS, asked
from .specify_requests import request, words

#: a request where each of these params is not read, and a value for each
IDLE = {
    'derive_specification': ({'statistic': 'envelope'},
                             {'k': 3.5, 'sigma_db': 4.0, 'coverage': 0.9, 'confidence': 0.8}),
    'limit_shocks': ({'statistic': 'envelope'},
                     {'k': 3.5, 'sigma_db': 4.0, 'coverage': 0.9, 'confidence': 0.8}),
    'limit_sines': ({'statistic': 'envelope'},
                    {'k': 3.5, 'sigma_db': 4.0, 'coverage': 0.9, 'confidence': 0.8}),
    'combine_sources': ({'statistic': 'envelope'},
                        {'k': 3.5, 'above_db': 5.0, 'coverage': 0.9, 'confidence': 0.8}),
    'find_tones': ({'statistic': 'max'},
                   {'sigma_db': 4.0, 'coverage': 0.9, 'confidence': 0.8}),
    'lift_tones': ({'statistic': 'max'},
                   {'sigma_db': 4.0, 'coverage': 0.9, 'confidence': 0.8}),
    'apply_finding_action': ({'action': 'keep'},
                             {'corner_hz': 7.0, 'order': 2, 'longest': 2, 'widen': 3}),
    'reduce_data': ({'spectrum': 'density'},
                    {'stretch_s': 2.0, 'overlap': 60.0, 'q': 20.0, 'per_octave': '6',
                     'low_hz': 30.0, 'high_hz': 90.0}),
    'damage_test_margin': ({'preset': 'nasa_protoflight'}, {'decibels': 2.0}),
    'shape_profile': ({'shape': 'fewest'}, {'slopes': '-3, 0, 3'}),
    'condition_shocks': ({}, {'most_missing': 7.0}),
    'replicate_shock': ({}, {'highest': 300.0}),
    'replication_reference': ({}, {'scale_reason': 'As agreed', 'filter_order': 6}),
    'derive_reference_matrix': ({'more': ''}, {'events': 'Cruise', 'hold_db': 1.5}),
    'derive_limit_rebuild': ({'statistic': 'envelope'},
                             {'k': 3.5, 'sigma_db': 4.0, 'coverage': 0.9, 'confidence': 0.8}),
    'response_limits': ({'statistic': 'envelope'},
                        {'k': 3.5, 'sigma_db': 4.0, 'coverage': 0.9, 'confidence': 0.8}),
    'derive_table_reference': ({}, {'k': 3.5, 'sigma_db': 4.0, 'coverage': 0.9, 'confidence': 0.8,
                                    'events': 'Cruise', 'hold_db': 1.5}),
    'reference_from_levels': ({'cross': 'none'}, {
        'frfs': 'Lab FRFs', 'measured': 'Run 1', 'low_level': 'Run 1',
        'drive_levels': '1, 2', 'unmet': 'none',
        'coherence': 0.5, 'phase_deg': 30.0}),
    'make_component_map': ({'bands': 'rigid'}, {
        'basis': 'Judged', 'shapes_of': 'test', 'rule': 'factor', 'nearest': 4, 'factor': 2.0,
        'regularize': 0.01, 'check': 'Table', 'allowed_db': 3.0, 'inverse': 'truncated',
        'truncation': 0.02, 'weight': 0.01, 'records': 'Table', 'lab': 'Table'}),
    'expand_field': ({}, {'factor': 2.0, 'zone_record': 2}),
    'choose_gauges_and_controls': ({}, {'factor': 2.0}),
    'state_stood': ({'stood': 'nothing'}, {'stand_in_mass': 2.0}),
    'take_axis': ({}, {'point': 'Node 1'}),
    'derive_single_axis': ({}, {'point': 'Node 1'}),
    'preview_lab_test': ({'method': 'pseudo_inverse'}, {'weight': 0.5, 'iterations': 7}),
    'check_feasibility': ({'force': 0.0}, {'drive_limit': 5.0, 'shakers': '1Z+: drive 5 V',
                                           'force_is': 'rms',
                                           'profiles': '{spec}'}),
}


def kinds(project):
    return {name: projects.kind_of(obj) for name, obj in project.items()}


def words_of(op, name):
    return next(each for each in OPERATIONS[op].params if each.name == name).called


def settled(op, given):
    """The request with an enum's value there is, where the one written above stands for any that
    leaves the others unread."""
    out = {}
    for name, value in given.items():
        param = next(each for each in OPERATIONS[op].params if each.name == name)
        values = [each.value for each in param.options or ()]
        out[name] = value if value in values or not values else next(
            each for each in values if each not in ('tolerance', 'plateau', ''))
    return out


def note_of(project, op):
    """The note of the operation's last step, which may stand where it was first done."""
    return next(step['note'] for step in reversed(project['Record'].steps)
                if step['operation'] == f'project.{op}')


def test_every_param_with_a_rule_is_tried():
    ruled = {op.removeprefix('project.'): set(params) for op, params in TAKES.items()}
    tried = {op: set(given) for op, (_choice, given) in IDLE.items()}
    # a frame length is read by all but a shock, a highest frequency with a high-pass: below
    assert ruled == {**tried, 'reduce_data': tried['reduce_data'] | {'frame_s'},
                     'condition_shocks': tried['condition_shocks'] | {'highest'},
                     # a count of modes goes with a factor, the exponent with a limit: below
                     **{op: tried[op] | {'nearest'}
                        for op in ('expand_field', 'choose_gauges_and_controls')},
                     # the annex's cap is lifted for its average, and a sum has none: below
                     'derive_reference_matrix': tried['derive_reference_matrix'] | {'lift_cap'},
                     'derive_table_reference': tried['derive_table_reference'] | {
                         'exponent', 'service_seconds', 'test_seconds', 'margin_db', 'lift_cap'}}


@pytest.mark.parametrize('op', sorted(IDLE))
def test_a_value_typed_and_not_used_is_said_once(op):
    project, params = asked(op)
    choice, idle = IDLE[op]
    idle = {name: next(each for each in project if type(project[each]).__name__ == 'Specification')
            if value == '{spec}' else value for name, value in idle.items()}
    answer = request(project, op, **{**params, **settled(op, choice), **idle})
    assert answer.kind == 'ok', answer.said
    note = note_of(project, op) if 'derivation' in params else words(answer)
    for name in idle:
        said = '(?i)(?<!in the )' + re.escape(words_of(op, name)) + ' of [^|]{1,30}? was not used:'
        for text in (words(answer), note):
            assert len(re.findall(said, text)) == 1, (name, text)


@pytest.mark.parametrize('op', sorted(IDLE))
def test_nothing_is_said_of_a_value_left_at_its_default(op):
    project, params = asked(op)
    choice, idle = IDLE[op]
    defaults = {each.name: each.default for each in OPERATIONS[op].params if each.name in idle}
    answer = request(project, op, **{**params, **settled(op, choice), **defaults})
    assert answer.kind == 'ok', answer.said
    assert 'was not used' not in words(answer)


def test_a_setting_the_choice_does_read_is_not_said_to_be_unused():
    operation = OPERATIONS['derive_specification']
    project, params = asked('derive_specification')
    for statistic, name, value in (('mean_k', 'k', 3.0), ('mean_k', 'sigma_db', 3.0),
                                   ('tolerance', 'coverage', 0.9),
                                   ('distribution_free', 'confidence', 0.8)):
        sent = operation.resolve({**params, 'statistic': statistic, name: value}, objects=kinds(project))
        assert unused(operation, sent) == []


@pytest.mark.parametrize('op', ['derive_reference_matrix', 'derive_table_reference'])
def test_a_sum_has_no_cap_to_lift_and_the_average_no_hold(op):
    project, params = asked(op)
    operation = OPERATIONS[op]
    for by, read, idle in (('damage_weighted', 'hold_db', 'Go past'), ('annex', 'lift_cap', 'Hold at')):
        sent = operation.resolve({**params, 'combine_by': by, 'lift_cap': True, 'hold_db': 1.5},
                                 objects=kinds(project))
        said = ' '.join(unused(operation, sent))
        assert idle in said and words_of(op, read) not in said


def test_a_limit_of_table_levels_takes_no_exponent_and_says_so():
    project, params = asked('derive_table_reference')
    operation = OPERATIONS['derive_table_reference']
    sent = operation.resolve({**params, 'method': 'limit_rebuild', 'margin_db': 3.0, 'k': 3.0,
                              'statistic': 'mean_k', 'lift_cap': True}, objects=kinds(project))
    said = ' '.join(unused(operation, sent))
    for each in ('Fatigue exponent', 'Time in service', 'Time on test', 'Margin', 'Go past'):
        assert f'{each}' in said
    assert 'k of' not in said


@pytest.mark.parametrize('op', ['expand_field', 'choose_gauges_and_controls'])
def test_a_count_of_modes_is_not_used_with_a_factor(op):
    project, params = asked(op)
    sent = OPERATIONS[op].resolve({**params, 'rule': 'factor', 'factor': 2.0},
                                  objects=kinds(project))
    (said,) = unused(OPERATIONS[op], sent)
    assert said.startswith('Modes of ') and 'was not used' in said


def test_sources_and_controls_typed_that_are_not_the_derivations_are_refused():
    project, params = asked('tailor_levels')
    answer = request(project, 'tailor_levels', **{**params, 'sources': 'Elsewhere'})
    assert answer.kind == 'refused' and 'leave Read from blank' in answer.said
    project, params = asked('tailor_reference')
    answer = request(project, 'tailor_reference', **{**params, 'controls': '999Z+'})
    assert answer.kind == 'refused' and '999Z+' in answer.said


def test_who_starts_a_revision_is_said_to_be_unused_where_none_is_started():
    project, params = asked('tailor_specification')
    answer = request(project, 'tailor_specification', **{**params, 'by': 'A. Person'})
    project, params = asked('tailor_specification')
    plain = request(project, 'tailor_specification', **params)
    frozen = project[params['derivation']].frozen
    assert answer.kind == 'ok' and 'Not used' not in words(plain)
    assert frozen or 'Not used' in words(answer)


def test_a_shock_takes_no_frames_and_says_so():
    project, params = asked('reduce_data')
    operation = OPERATIONS['reduce_data']
    sent = operation.resolve({**params, 'spectrum': 'shock', 'frame_s': 0.5, 'stretch_s': 2.0,
                              'q': 20.0}, objects=kinds(project))
    said = ' '.join(unused(operation, sent))
    assert 'Frame length of 0.5 s was not used' in said and 'Stretch' in said and 'Q' not in said


def test_what_only_the_run_can_tell_is_said_too():
    project, params = asked('mixed_specification')
    answer = request(project, 'mixed_specification', **{
        **params, 'sweep_seconds': 20.0, 'fixed_hz': 500.0})
    assert answer.kind == 'ok', answer.said
    assert 'One pass of 20 s was not used' in words(answer)
    assert 'One pass of 20 s was not used' in project['Record'].steps[-1]['note']
    project, params = asked('screen_data')
    answer = request(project, 'screen_data', **{**params, 'signal': 'random', 'highest_hz': 80.0})
    assert answer.kind == 'ok', answer.said
    assert 'Highest frequency of a shock of 80 Hz was not used' in words(answer)


@pytest.mark.parametrize(('end', 'typed'), [('high', 1e300), ('high', 20000.0), ('low', 1.0)])
@pytest.mark.parametrize('op', ['life_damage', 'damage_test', 'compress_test'])
def test_a_natural_frequency_far_past_the_spectra_is_refused(op, end, typed):
    project, params = asked(op)
    answer = request(project, op, **{**params, end: typed})
    assert answer.kind == 'refused'
    assert f'{typed:g} Hz' in answer.said and 'octave past' in answer.said


@pytest.mark.parametrize('weight', ['-1', '0'])
def test_a_weight_that_is_not_above_zero_is_refused_for_its_sign(weight):
    project, params = asked('combine_sources')
    answer = request(project, 'combine_sources', **{
        **params, 'weights': f'Flight 1: {weight}; Flight 2: 1'})
    assert answer.kind == 'refused'
    assert f'weight of Flight 1 is {weight}' in answer.said and 'positive' in answer.said


def test_a_range_typed_where_the_channel_table_states_every_one_is_said_to_be_unused():
    import types

    from hertzforge.service import ops_specify_shock as shocks

    project, _params = asked('screen_shocks')
    table = types.SimpleNamespace(full_scales=[100.0] * project['Drop A'].num_records)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(type(project), 'channel_table_for', lambda self, name: (name, None))
        patch.setattr('hertzforge.core.overload.table_full_scales', lambda *_args: table)
        ranges, (said,) = shocks._ranges(project, 'Drop A', 50.0)
    assert set(ranges.values()) == {100.0} and 'was not used' in said


@pytest.mark.parametrize(('op', 'given', 'said'), [
    ('shape_profile', {'hold_ends': True}, 'was not used: the band given has no end past them'),
    ('combine_sources', {'pool_channels': True}, 'was not used: the records are of one channel')])
def test_a_box_ticked_for_nothing_is_said_to_be_unused(op, given, said):
    project, params = asked(op)
    assert said not in words(request(project, op, **params))
    answer = request(project, op, **{**params, **given})
    assert answer.kind == 'ok', answer.said
    assert words(answer).count(said) == 1
    assert said in note_of(project, op)
