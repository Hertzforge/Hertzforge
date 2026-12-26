"""A typed number of decibels as a ratio: one conversion, which refuses in words."""

from __future__ import annotations

import math

import numpy as np
import pytest

from hertzforge.core import field_limit as fl
from hertzforge.core import mission as ms
from hertzforge.core.data import Psd
from hertzforge.core.decibels import MOST_DB, checked_db, db_ratio

PAST = (1e300, -1e300, 1e9, MOST_DB * 1.001, math.inf, math.nan, np.float64(1e300))


def psd(*levels):
    f = np.array([20.0, 200.0, 2000.0])
    return Psd(f, np.outer(levels, np.ones(3)), response_dof=['1Z+'] * len(levels),
               ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')


def test_the_ratio_is_the_power_of_ten():
    assert db_ratio(3.0) == pytest.approx(10 ** 0.3)
    assert db_ratio(-6.0, 20.0) == pytest.approx(10 ** -0.3)
    assert db_ratio(0.0) == 1.0
    assert 0.0 < db_ratio(-MOST_DB) and math.isfinite(db_ratio(MOST_DB) ** 2)


@pytest.mark.parametrize('decibels', PAST)
def test_decibels_past_any_number_are_refused_in_words(decibels):
    for asked in (checked_db, db_ratio):
        with pytest.raises(ValueError, match='a margin'):
            asked(decibels, what='a margin')


@pytest.mark.parametrize('decibels', PAST)
def test_what_moves_a_level_by_decibels_refuses_them_too(decibels):
    fitted = fl.fit_envelope(fl.field_limit(fl.gather(psd(1.0, 2.0)), 'envelope'), 0.0,
                             max_breakpoints=3)
    for move in (lambda: fitted.margined(decibels), lambda: ms.raised(psd(1.0), decibels),
                 lambda: ms.margin(decibels),
                 lambda: ms.compress(600.0, exponent=6.0, convention='rms_exponent', level_db=decibels),
                 lambda: fl.field_limit(fl.gather(psd(1.0, 2.0)), 'mean_k', k=1.0,
                                        sigma_db=abs(decibels))):
        with pytest.raises(ValueError, match='decibels|dB'):
            move()
