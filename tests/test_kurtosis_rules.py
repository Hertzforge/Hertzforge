"""Kurtosis at its smallest and of nothing, and the span it reads,
pinned where a mutation pass found them unguarded (2026-10-11)."""

from __future__ import annotations

import math

import numpy as np

from hertzforge.core.data import TimeHistory
from hertzforge.core.kurtosis import analyzed_span, kurtosis
from hertzforge.core.shocks import Shock


def test_two_samples_are_enough_and_a_constant_has_no_shape():
    """Plus and minus one about their mean: the fourth moment over the
    second squared is one, the flattest a distribution can be."""
    assert kurtosis([1.0, 3.0]) == 1.0
    assert math.isnan(kurtosis([2.0]))
    assert math.isnan(kurtosis([4.0, 4.0, 4.0]))


def test_the_shock_windows_are_the_samples_the_srs_reads():
    """At 100 samples a second, 0.57 s is sample 57 by rounding, where
    truncation read 56; and a window under a sample is the two samples
    the SRS reads, not passed over. The kurtosis and the SRS beside it
    read the same samples."""
    t = np.arange(100) / 100.0
    history = TimeHistory(t, np.zeros((1, 100)), response_dof=['1X+'])
    history.shocks = [Shock(0.2, 0.1), Shock(0.57, 0.1), Shock(0.801, 0.003)]
    spans, phrase = analyzed_span(history)
    assert phrase == 'over the shock windows'
    assert spans == [(20, 30), (57, 67), (80, 82)]
    assert spans == [w.bounds(100.0) for w in history.srs_windows()]
