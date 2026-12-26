"""The band a limit is taken over, stated where a limit is made of records in one step."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.data import HARDWARE, Psd
from hertzforge.service.protocol import ProtocolError

from .specify_requests import made_since
from .test_environment_ops import OPS, run

FIELD, DERIVE = 'project.field_limit', 'project.derive_specification'
ONE = {'statistic': 'envelope'}


@pytest.fixture
def rolled():
    """Two records flat to 1000 Hz and 60 dB down past it, where a filter took them away."""
    f = np.arange(20.0, 2001.0, 5.0)
    level = np.where(f <= 1000.0, 1.0, 1.0e-6)
    psd = Psd(f, [level, 1.2 * level], response_dof=['1Z+'] * 2,
              ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')
    psd.source = HARDWARE
    p = Project('Band')
    p.add('Survey', psd)
    run(p, 'project.new_environment', name='Life')
    run(p, 'project.add_environment_event', event='Cruise', kind='random', duration_s=60.0)
    run(p, 'project.add_environment_source', event='Cruise', source='Survey', source_class='field')
    run(p, 'project.start_derivation', event='Cruise', name='Record')
    return p


@pytest.mark.parametrize('op_id', [FIELD, DERIVE])
def test_a_limit_is_taken_over_the_band_stated(rolled, op_id):
    before = dict(rolled)
    run(rolled, op_id, source='Survey', low=100.0, high=900.0, keep=True, derivation='Record',
        max_breakpoints=4, **ONE)
    made = [rolled[name] for name in made_since(rolled, before)]
    assert made
    for each in made:
        assert each.abscissa[0] >= 99.9 and each.abscissa[-1] <= 900.1
    step = rolled['Record'].steps[-1]
    assert (step['params']['low'], step['params']['high']) == (100.0, 900.0)


@pytest.mark.parametrize('op_id', [FIELD, DERIVE])
def test_a_band_that_goes_down_is_refused(rolled, op_id):
    with pytest.raises(ProtocolError, match='it goes up'):
        run(rolled, op_id, source='Survey', low=900.0, high=100.0, **ONE)


def test_a_profile_far_over_a_roll_off_names_the_band_fields(rolled):
    def said(**given):
        return str(run(rolled, FIELD, source='Survey', max_breakpoints=2, **ONE, **given))

    assert 'state the band the limit is for under "From" and "To"' in said()
    assert 'state the band' not in said(low=20.0, high=1000.0)


@pytest.mark.parametrize('op_id', [FIELD, DERIVE])
def test_the_rms_choices_say_what_exceeds_what(op_id):
    rms = next(each for each in OPS[op_id].params if each.name == 'rms')
    assert 'profile' in rms.label and 'limit' in rms.label
    assert {each.value: each.label for each in rms.options} == {
        'exceed': 'Exceeds it: the profile is nowhere under the limit',
        'conserve': 'Is the same: the profile is under the limit in places'}


def test_the_limit_of_one_control_of_several_is_named_for_it(rolled):
    two = Psd(rolled['Survey'].abscissa, np.repeat(np.asarray(rolled['Survey'].ordinate), 2, axis=0),
              response_dof=['1Z+', '2Z+', '1Z+', '2Z+'], ordinate_dim='acceleration**2/frequency',
              ordinate_unit='(m/s**2)**2/Hz')
    two.ordinate = np.asarray(two.ordinate) * np.array([[1.0], [1.1], [1.2], [1.3]])
    two.source = HARDWARE
    rolled.add('Climb', two)
    run(rolled, 'project.add_environment_source', event='Cruise', source='Climb',
        source_class='field')

    def applied(records):
        before = dict(rolled)
        run(rolled, FIELD, source='Climb', records=records, keep=True, max_breakpoints=4,
            derivation='Record', **ONE)
        return made_since(rolled, before)

    with pytest.raises(ProtocolError) as refusal:
        applied('')
    assert 'records 1, 3 are 1Z+' in str(refusal.value)
    assert 'records 2, 4 are 2Z+' in str(refusal.value) and '"Records"' in str(refusal.value)
    assert not rolled['Record'].steps
    assert [*applied('1, 3'), *applied('2, 4')] == ['Climb 1Z+ Limit', 'Climb 2Z+ Limit']
