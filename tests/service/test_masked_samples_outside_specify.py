"""An operation outside Specify uses a screened record as it was measured, and its answer says so:
every one that takes a time history, but for those listed with why they use no sample."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.service.screened_samples import LEAVE_OUT, READ_NO_SAMPLE
from hertzforge.service.server import OPERATIONS

from .test_specify_masked_samples import leave_out, project_of, run
from .test_specify_random import words

OPS = {op.id: op for op in OPERATIONS}
LEFT = 'Screen Data left out 5 % of its time of Run Screened, and this '
SAID = LEFT + 'reads them as they were'

#: one of each module's, and what it is asked
ASKED = {
    'time_statistics': {'history': 'Run Screened'},
    'kurtosis': {'history': 'Run Screened'},
    'amplitude_spectrum': {'history': 'Run Screened'},
    'compute_psds': {'history': 'Run Screened'},
    'compute_srs': {'source': 'Run Screened'},
    'integrate': {'source': 'Run Screened'},
    'detect_shocks': {'source': 'Run Screened'},
    'pulse_check': {'history': 'Run Screened'},
    'resample': {'source': 'Run Screened', 'rate': 1024.0},
    'waterfall': {'data': 'Run Screened'},
}


def test_every_operation_that_takes_a_time_history_says_what_was_masked():
    takes = {op.id: op for op in OPERATIONS if op.workspace != 'specify' and any(
        param.verb or 'time_history' in param.kinds for param in op.params)}
    assert set(READ_NO_SAMPLE) <= set(takes)
    for op_id, op in takes.items():
        says = getattr(op.run, 'says_what_was_masked', False)
        assert says != (op_id in READ_NO_SAMPLE), op_id
        assert not says or 'reading' in op.outputs


@pytest.mark.parametrize('op_id', sorted(ASKED))
def test_it_is_said_where_there_is_something_masked_and_not_elsewhere(op_id):
    p = project_of('random', 0.0)
    p['Run'].ordinate = np.nan_to_num(p['Run'].ordinate)
    given = ASKED[op_id]
    assert (LEFT + 'leaves it out too' if f'project.{op_id}' in LEAVE_OUT else SAID) in words(
        run(p, op_id, **given))
    plain = {key: 'Run' if value == 'Run Screened' else value for key, value in given.items()}
    assert 'Screen Data left out' not in words(run(p, op_id, **plain))


@pytest.mark.parametrize('op_id', ['time_statistics', 'kurtosis'])
def test_a_statistic_of_the_samples_leaves_out_what_was_masked(op_id):
    assert f'project.{op_id}' in LEAVE_OUT
    given = {'history': 'Run Screened'}
    read = [run(project_of('random', fill), op_id, **given) for fill in (0.0, 1e6)]
    assert words(read[0]) == words(read[1])
    # the channel with nothing masked, and a record nobody screened, are read as they were
    p = project_of('random', 0.0)
    p['Run'].ordinate = np.nan_to_num(p['Run'].ordinate)
    whole = run(p, op_id, history='Run')
    assert not any(view.get('title') == 'Screened Record' for view in whole)
    if op_id == 'kurtosis':
        assert whole[0]['rows'][1] == read[0][0]['rows'][1]
        assert whole[0]['rows'][0] != read[0][0]['rows'][0]


def test_a_channel_screen_data_left_out_is_still_read_and_said():
    p = project_of('random', 0.0)
    leave_out(p)
    said = words(run(p, 'kurtosis', history='Run Screened'))
    assert '1Z+' in said and 'reads them as they were measured' in said
