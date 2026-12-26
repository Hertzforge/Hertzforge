"""The damage a profile adds over its limit (`core.profile_damage`)."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import profile_damage as pd
from hertzforge.core.data import Psd, Specification, Srs
from hertzforge.core.fatigue import psd_spectra
from hertzforge.core.field_limit import field_limit, gather

DENSITY = 'acceleration**2/frequency'


def limit_of(f, levels, dim=DENSITY):
    psd = Psd(np.asarray(f, float), np.asarray(levels, float)[None, :], '1Z+', ordinate_dim=dim)
    return field_limit(gather(psd), 'envelope')


def test_a_profile_raised_by_an_amount_adds_that_amount():
    f = np.geomspace(20.0, 2000.0, 60)
    limit = limit_of(f, 1.0 + np.sin(np.arange(60)) ** 2)
    _fn, db = pd.added_damage(limit, [(f, limit.levels), (f, limit.levels * 10 ** 0.3)],
                              b=7.5, q=10.0)
    assert db[0] == pytest.approx(0.0, abs=1e-9)
    assert db[1] == pytest.approx(3.0, abs=1e-9)


def test_it_agrees_with_the_package_s_own_damage_spectra():
    f = np.geomspace(20.0, 2000.0, 40)
    limit = limit_of(f, 1.0 + 5.0 * np.exp(-(np.log(f / 200.0) / 0.2) ** 2))
    profile = np.array([20.0, 2000.0]), np.array([6.0, 6.0])
    fn, db = pd.added_damage(limit, [profile], b=8.0, q=25.0)
    read = [psd_spectra(Specification(at, y[None, :], '1Z+', ordinate_dim=DENSITY), b=8.0,
                        duration=60.0, q=25.0, frequencies=fn).fds
            for at, y in ((f, limit.levels), profile)]
    assert db[0] == pytest.approx(20.0 / 8.0 * np.log10(read[1] / read[0]), abs=0.01)


def test_a_banded_limit_is_read_on_its_bands():
    """One high band among low ones: straight lines between the centers would give it slopes the
    bands do not have."""
    lines = np.arange(1.0, 2001.0)
    banded = Psd(lines, np.where(abs(lines - 200) < 12, 100.0, 1.0)[None, :], '1Z+',
                 ordinate_dim=DENSITY).to_octave(6)
    limit = field_limit(gather(banded), 'envelope')
    assert limit.fieldset.area_read == 'bands'
    cells = np.geomspace(limit.frequencies[0], limit.frequencies[-1], 2000)
    assert pd._limit_areas(limit, cells).sum() == pytest.approx(
        limit.fieldset.area(limit.levels), rel=1e-9)


def test_what_has_no_fatigue_damage_is_refused_in_words():
    f = np.geomspace(20.0, 2000.0, 9)
    force = limit_of(f, np.ones(9), 'force**2/frequency')
    with pytest.raises(ValueError, match='acceleration density only'):
        pd.added_damage(force, [(f, np.ones(9))], b=7.5, q=10.0)
    shock = field_limit(gather(Srs(f, np.ones((1, 9)), '1Z+', ordinate_dim='acceleration')),
                        'envelope')
    assert pd.damage_refusal(shock)
