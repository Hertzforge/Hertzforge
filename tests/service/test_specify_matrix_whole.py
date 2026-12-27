"""No Specify operation turns a matrix into separate autospectra without a word: it keeps the
cross terms, or it refuses."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.data import Psd, Specification
from hertzforge.service.server import OPERATIONS

from .specify_states import RECORD, ask, state

NAME = 'Cruise Reference Matrix'
TEST = {'test_duration': 300.0, 'exponent': 6.0, 'convention': 'rms_exponent', 'q': 10.0,
        'basis': 'stated', 'allowed_db': 20.0, 'per_octave': 3, 'steady_gaussian': True,
        'keep': True}
#: requests on the reference matrix, or on a source that is a matrix, and what comes of each:
#: 'whole' (what it makes or leaves has every cross term), 'phase' (whole, its coherence and phase
#: as they were), or words of the refusal
REQUESTS = [
    ('add_margin', {'specification': NAME, 'margin_db': 3.0, 'reason': 'ours'}, 'phase'),
    ('add_margin', {'specification': NAME, 'preset': 'nasa_qualification'}, 'phase'),
    ('scale_specification', {'specification': NAME, 'decibels': 2.0}, 'phase'),
    ('set_test_duration', {'specification': NAME, 'preset': 'free', 'test_duration': 60.0,
                           'reason': 'ours'}, 'phase'),
    ('set_tolerance', {'specification': NAME, 'alarm_db': 2.0, 'abort_db': 5.0}, 'phase'),
    ('set_band_edge', {'specification': NAME, 'kind': 'abort', 'side': 'upper', 'segments': '1',
                       'decibels': 5.0}, 'phase'),
    ('edit_specification', {'specification': NAME, 'warning': '-1, 1'}, 'phase'),
    ('edit_specification', {'specification': NAME, 'form': 'breakpoints'}, 'leave its autospectra'),
    ('set_breakpoint', {'specification': NAME, 'row': 3, 'column': '1X+', 'value': '0.5'}, 'whole'),
    ('set_breakpoint', {'specification': NAME, 'row': 3, 'column': 'frequency', 'value': '30.3'},
     'leave its autospectra'),
    ('add_breakpoint', {'specification': NAME, 'frequency': 30.3}, 'leave its autospectra'),
    ('remove_breakpoint', {'specification': NAME, 'frequency': 30.0}, 'whole'),
    ('workmanship_floor', {'specification': NAME, 'floor': 'free', 'unit': 'si', 'reason': 'x',
                           'levels': '20: 1e-9; 1000: 1e-9'}, 'has cross terms'),
    ('compress_test', {'source': NAME, **TEST}, 'Derive Reference Matrix'),
    ('compress_test', {'source': 'Run 1', **TEST}, 'Derive Reference Matrix'),
    ('damage_test_margin', {'source': NAME, 'preset': 'free', 'decibels': 3.0, 'keep': True},
     'Add Margin'),
    ('derive_specification', {'source': 'Run 1', 'more': 'Run 2'}, 'cross spectrum'),
    ('field_limit', {'source': 'Run 1'}, 'cross spectrum'),
    ('combine_sources', {'source': 'Run 1', 'more': 'Run 2', 'keep': True}, 'of one channel'),
    ('combine_sources', {'source': 'Run 1', 'more': 'Run 2', 'keep': True, 'pool_channels': True},
     'cross spectrum'),
    ('shape_profile', {'limit': 'Run 1', 'max_breakpoints': 5, 'keep': True}, 'not one limit'),
    ('tailor_notches', None, 'whole'),
    ('tailor_reference', None, 'whole'),
    ('octave_bands', {'spectrum': 'Run 1', 'per_octave': 3, 'keep': True}, 'whole'),
    ('mixed_specification', {'floor': NAME}, 'a floor alone'),
    ('margin_on_tones', {'floor': NAME, 'margin_db': 3.0}, 'nothing to raise'),
    ('add_expansion_allowance', {'specification': NAME, 'allowance': '3', 'basis': 'x', 'keep': True},
     'phase'),
    ('add_expansion_allowance', {'specification': NAME, 'allowance': '20-60: 3; 60-100: 6', 'basis': 'x',
                                 'keep': True}, 'whole'),
]
#: operations that take a density and give no density of it: they read it, name it or judge it, or
#: make a matrix of their own (`test_specify_mimo`), or run the ones tried here in a chain
READS = {
    'add_environment_source', 'state_stood', 'declare_region', 'make_component_map', 'check_component_map',
    'compare_component_routes', 'same_channels', 'issue_derivation', 'fatigue', 'drive_prediction',
    'notch_prediction', 'specification_areas', 'check_feasibility', 'attach_article_model',
    'tailor_controls', 'tailor_feasibility', 'tailor_response', 'tailor_levels',
    'add_series_test', 'check_series_envelope', 'write_reference_folder', 'preview_lab_test',
    'expand_field', 'map_to_component', 'derive_reference_matrix', 'derive_limit_rebuild', 'reference_from_levels',
    'response_limits', 'take_axis', 'compare_component_test', 'correct_mass_loading',
    'derive_table_reference', 'tailor_specification', 'compare_revisions'}


def crosses(spec):
    references = spec.reference_dof or list(spec.response_dof)
    return {(a, b): k for k, (a, b) in enumerate(zip(spec.response_dof, references, strict=True))
            if a != b}


def shape_of(spec):
    """{pair: (coherence, phase as a unit vector)} at every line."""
    references = spec.reference_dof or list(spec.response_dof)
    at = {pair: k for k, pair in enumerate(zip(spec.response_dof, references, strict=True))}
    out = {}
    for (a, b), k in crosses(spec).items():
        cross = spec.ordinate[k]
        level = np.real(spec.ordinate[at[a, a]]) * np.real(spec.ordinate[at[b, b]])
        out[a, b] = np.abs(cross) ** 2 / level, cross / np.abs(cross)
    return out


@pytest.mark.parametrize('op, given, comes', [
    pytest.param(*each, id=f'{each[0]}-{k}') for k, each in enumerate(REQUESTS)])
def test_a_matrix_stays_whole_or_is_refused(op, given, comes):
    if given is None:
        project, _ = state('two drives')
        given = {'cross': 'measured', 'policy': 'Policy', 'specification': 'Spec',
                 'article_model': 'Bracket'}
        if op == 'tailor_notches':
            assert ask(project, 'tailor_reference', **given).kind == 'ok'
            given = {'limits': '102Z+: 1.0', 'policy': 'Policy', 'article_model': 'Bracket',
                     'specification': 'Spec Reference'}
    else:
        project, names = state('reference')
        assert names['spec'] == NAME and len(crosses(project[NAME])) == 6
        given = {**given, **RECORD}
    before = dict(project)
    was = shape_of(project[NAME]) if NAME in project else None
    levels = np.array(project[NAME].ordinate) if NAME in project else None
    answer = ask(project, op, **given)
    if comes not in ('whole', 'phase'):
        assert answer.kind == 'refused' and comes in answer.said, answer
        assert set(project) == set(before)
        return
    assert answer.kind == 'ok', answer.said
    made = [name for name, obj in project.items()
            if isinstance(obj, (Psd, Specification)) and (name not in before or name == NAME)]
    assert made
    for name in made:
        spec = project[name]
        count = len({*spec.response_dof})
        assert len(crosses(spec)) == count * (count - 1) > 0, name
        if comes == 'phase':
            now = shape_of(spec)
            assert now.keys() == was.keys()
            for pair, (coherence, phase) in was.items():
                np.testing.assert_allclose(now[pair][0], coherence, rtol=1e-12)
                np.testing.assert_allclose(now[pair][1], phase, atol=1e-12)
    if op == 'add_margin':
        (new,) = (name for name in made if name != NAME)
        np.testing.assert_allclose(project[new].ordinate, levels * 10 ** 0.3, rtol=1e-12)
        assert np.array_equal(project[NAME].ordinate, levels)


def test_every_operation_that_takes_a_density_is_tried_or_reads_only():
    tried = {op for op, _given, _comes in REQUESTS}
    found = set()
    for op in OPERATIONS:
        kinds = {kind for param in op.params for kind in (param.kinds or ())}
        # an operation of the Specify workspace, or one recorded as a step of a derivation
        if kinds & {'psd', 'specification'} and (
                op.workspace == 'specify' or any(param.name == 'derivation' for param in op.params)):
            found.add(op.id.removeprefix('project.'))
    assert found - tried - READS == set()


def test_a_matrix_raised_as_one_of_its_own_is_refreshed_from_its_source():
    project, _ = state('reference')
    added = project.scale_levels(NAME, 6.0, into='Raised')
    was = np.array(project[added].ordinate)
    project[NAME].ordinate = 2.0 * project[NAME].ordinate
    project.refresh(added)
    np.testing.assert_allclose(project[added].ordinate, 2.0 * was, rtol=1e-12)
