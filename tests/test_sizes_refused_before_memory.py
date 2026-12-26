"""A size typed or sent is refused in words before an array of it is made. No test here asks for
the size it is about: the arrays that would hold it cannot be made."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import replication_condition, shock_synthesis
from hertzforge.core.data import ShockSpecification, Specification, TimeHistory
from hertzforge.io import reference_convert
from hertzforge.io import setup_convert as sc
from hertzforge.service.descriptors import MOST_OF_A_SIZE, Param
from hertzforge.service.protocol import ProtocolError


def never(*_args, **_named):
    raise AssertionError('an array of the size was about to be made')


def requirement():
    f = np.geomspace(100.0, 2000.0, 14)
    return ShockSpecification(f, np.full((1, f.size), 50.0), response_dof=['1Z+'],
                              ordinate_dim=['acceleration'], q=10.0)


@pytest.mark.parametrize('asked', [
    {'sample_rate': 1e12}, {'sample_rate': 1e12, 'duration': 0.01},
    {'sample_rate': 20480.0, 'duration': 1e9}])
def test_a_pulse_of_more_samples_than_memory_holds_is_refused(asked, monkeypatch):
    monkeypatch.setattr(shock_synthesis, '_layout', never)
    with pytest.raises(ValueError, match='of memory, over the'):
        shock_synthesis.synthesize(requirement(), **asked)


def test_a_record_taken_to_a_rate_memory_does_not_hold_is_refused(monkeypatch):
    import scipy.signal

    monkeypatch.setattr(scipy.signal, 'resample_poly', never)
    t = np.arange(4096) / 1024.0
    history = TimeHistory(t, np.sin(t)[None], response_dof=['1Z+'], ordinate_dim=['acceleration'])
    with pytest.raises(ValueError, match='of memory, over the'):
        replication_condition.condition(history, resample_to=1024.0 * 2**40)


def test_a_reference_of_more_lines_than_a_frame_has_is_refused(monkeypatch):
    monkeypatch.setattr(reference_convert, 'build', never)
    f = 1000.0 + np.arange(40) * 1e-6
    level = np.ones(f.size, dtype=complex)
    spec = Specification(
        abscissa=f, ordinate=np.array([level, level, 0.1 * level]),
        response_dof=['1Z+', '2Z+', '1Z+'], reference_dof=['1Z+', '2Z+', '2Z+'],
        ordinate_dim=['acceleration**2/frequency'] * 2 + ['acceleration*acceleration/frequency'])
    with pytest.raises(sc.ConversionRefused, match='every line from 0 Hz'):
        sc.mimo_reference(spec)


@pytest.mark.parametrize('unit', ['s', 'Hz', 'samples'])
def test_a_time_a_rate_or_a_count_with_no_limit_of_its_own_has_one(unit):
    size = Param('sample_rate', 'Size', 'number', default=0.0, unit=unit, min=0.0)
    assert size.check(MOST_OF_A_SIZE, None) == MOST_OF_A_SIZE
    with pytest.raises(ProtocolError, match='the most it takes is'):
        size.check(1e300, None)
