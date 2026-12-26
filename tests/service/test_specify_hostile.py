"""What is typed wrongly into a Specify operation is refused in words, and changes nothing."""

from __future__ import annotations

import tracemalloc

import numpy as np
import pytest

from .specify_projects import OPERATIONS, asked
from .specify_requests import LINES, flat, lived, request, spectrum, state, words


def test_records_typed_as_a_huge_run_are_refused_before_they_are_built():
    project = lived(flat(1.0, 1.1, 1.2))
    tracemalloc.start()
    try:
        answer = request(project, 'derive_specification', source='S1', records='0-9999999999',
                         derivation='R')
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert answer.kind == 'refused'
    assert 'run from 1 to 3' in answer.said
    assert peak < 30e6


#: every parameter in decibels an operation of these takes, of its own and not only by the unit it
#: states: the ones typed by record are texts
DECIBELS = [(op, param.name) for op, each in sorted(OPERATIONS.items()) for param in each.params
            if param.unit == 'dB' and param.type == 'number']
BY_RECORD = [(op, param.name) for op, each in sorted(OPERATIONS.items()) for param in each.params
             if param.name == 'adders']


def test_the_decibels_typed_are_found():
    assert ('margin_shock', 'margin_db') in DECIBELS
    assert ('derive_specification', 'margin_db') in DECIBELS
    assert ('combine_sources', 'adders') in BY_RECORD


@pytest.mark.parametrize(('op', 'name'), DECIBELS + BY_RECORD)
@pytest.mark.parametrize('typed', [1e300, -1e300])
def test_decibels_past_any_number_are_refused_in_words(op, name, typed):
    project, params = asked(op)
    if name == 'adders':
        typed = f'{typed:g}'
    answer = request(project, op, **{**params, name: typed})
    if answer.kind == 'ok':
        # a width or a limit of decibels that nothing reaches is a number like another
        assert name not in ('margin_db', 'above_db', 'decibels', 'adders', 'sigma_db')
        for added in answer.added:
            values = getattr(project[added], 'ordinate', None)
            assert values is None or np.all(np.isfinite(values))
    else:
        assert answer.kind == 'refused', answer.said


def test_a_spectrum_in_decibels_is_not_called_a_dead_channel():
    answer = request(lived(flat(-20.0)), 'combine_sources', source='S1', statistic='envelope',
                     derivation='R', keep=True)
    assert answer.kind == 'refused'
    assert 'zero at every line' not in answer.said
    assert 'decibels' in answer.said


def test_an_infinite_level_is_not_called_missing():
    levels = np.ones(LINES.size)
    levels[20] = np.inf
    answer = request(lived(spectrum(levels)), 'combine_sources', source='S1',
                     statistic='envelope', derivation='R', keep=True)
    assert answer.kind == 'refused'
    assert 'NaN' not in answer.said
    assert 'infinite' in answer.said


@pytest.mark.parametrize('op', sorted(op for op, each in OPERATIONS.items()
                                      if any(param.name == 'k' for param in each.params)))
def test_a_limit_below_the_mean_is_refused(op):
    project, params = asked(op)
    answer = request(project, op, **{**params, 'statistic': 'mean_k', 'k': -3.0})
    assert answer.kind == 'refused'
    assert '0' in answer.said


@pytest.mark.parametrize('op', ['derive_specification', 'combine_sources', 'shape_profile'])
def test_two_levels_at_one_frequency_are_refused_in_words(op):
    f = np.array([20.0, 45.0, 45.0, 200.0, 2000.0])
    project = lived(spectrum([1.0, 2.0, 9.0, 1.0, 1.0], f))
    params = ({'limit': 'S1', 'keep': True, 'max_breakpoints': 12} if op == 'shape_profile' else
              {'source': 'S1', 'statistic': 'envelope'})
    answer = request(project, op, derivation='R', **params)
    assert answer.kind == 'refused', answer.said
    assert 'one frequency, 45 Hz' in answer.said


@pytest.mark.parametrize('op', sorted(op for op, each in OPERATIONS.items()
                                      if any(param.name == 'dof' for param in each.params)))
@pytest.mark.parametrize('typed', ['1,5', '101Q+', '5W'])
def test_a_dof_that_is_none_is_refused_in_words(op, typed):
    project, params = asked(op)
    before = state(project)
    answer = request(project, op, **{**params, 'dof': typed})
    assert answer.kind == 'refused', answer.said
    # what was typed, for what, and what to type
    assert repr(typed) in answer.said
    assert params.get('source', params.get('limit')) in answer.said
    assert "'101Z+'" in answer.said
    assert state(project) == before


#: the two ends of a band or a stretch, by the names the parameters have
ENDS = (('low', 'high'), ('band_low', 'band_high'), ('low_hz', 'high_hz'),
        ('lowest_hz', 'highest_hz'), ('high_pass', 'low_pass'), ('quiet_from_s', 'quiet_to_s'),
        ('duration_low', 'duration_high'))
BANDS = [(op, *ends) for op, each in sorted(OPERATIONS.items()) for ends in ENDS
         if set(ends) <= {param.name for param in each.params}]
#: both ends in one text, with a stretch or a band that is there otherwise
SPANS = [(op, name) for op, each in sorted(OPERATIONS.items()) for name in
         ('band', 'leave_out', 'trim') if name in {param.name for param in each.params}]


def test_every_band_is_in_the_lists_above():
    """A pair of ends added to an operation is added to `ENDS`."""
    ends = {name for pair in ENDS for name in pair}
    for op, each in OPERATIONS.items():
        for param in each.params:
            named = param.name.split('_')
            if {'low', 'high', 'from', 'to', 'lowest', 'highest'} & set(named) \
                    and param.type == 'number' and (op, param.name) not in (
                        ('condition_shocks', 'high_pass'), ('condition_shocks', 'highest'),
                        ('replicate_shock', 'high_pass'), ('replicate_shock', 'highest')):
                assert param.name in ends, f'{op} {param.name}'


@pytest.mark.parametrize(('op', 'low', 'high'), BANDS)
@pytest.mark.parametrize('ends', [(100.0, 50.0), (60.0, 60.0)])
def test_a_band_that_runs_backwards_is_refused(op, low, high, ends):
    project, params = asked(op)
    if op == 'reduce_data':
        params['spectrum'] = 'shock'
    before = state(project)
    answer = request(project, op, **{**params, low: ends[0], high: ends[1]})
    assert answer.kind == 'refused', answer.said
    # both ends are said, so that the one mistyped is seen
    assert all(f'{end:g}' in answer.said for end in ends), answer.said
    assert state(project) == before


@pytest.mark.parametrize(('op', 'name'), SPANS)
@pytest.mark.parametrize('typed', ['9-2', '5-5', '7', '-', '2-9-11'])
def test_a_stretch_typed_as_a_text_that_runs_backwards_is_refused(op, name, typed):
    project, params = asked(op)
    answer = request(project, op, **{**params, name: typed})
    assert answer.kind == 'refused', answer.said
    assert typed in answer.said


@pytest.mark.parametrize(('ends', 'said'), [
    ({'quiet_from_s': 5.0}, 'Quiet to'), ({'quiet_from_s': 5.0, 'quiet_to_s': 0.0}, 'Quiet to'),
    ({'quiet_from_s': -1.0, 'quiet_to_s': 3.0}, 'runs from 0'),
    ({'quiet_from_s': 1.0, 'quiet_to_s': 4000.0}, 'runs from 0'),
    ({'quiet_to_s': -2.0}, 'after')])
def test_half_a_quiet_stretch_or_one_outside_the_record_is_refused(ends, said):
    project, params = asked('screen_data')
    before = state(project)
    answer = request(project, 'screen_data', **{**params, **ends})
    assert answer.kind == 'refused', words(answer)
    assert said in answer.said
    assert state(project) == before


def test_a_quiet_stretch_from_the_start_is_read():
    project, params = asked('screen_data')
    answer = request(project, 'screen_data', **{**params, 'quiet_to_s': 3.0})
    assert answer.kind == 'ok', answer.said
    assert 'no quiet stretch was named' not in words(answer)
