"""Coherence with bands, and the coherence of a CPSD.

A coherence computed from an octave-banded CPSD — |<S_pq>|² over
<S_pp><S_qq>, each band's averages — is a band's value, and needs the
bands the CPSD has. The band-average paper found `Coherence` had none:
`build_plots` stopped at `bin_bounds` (2026-09-26). The bins are now one
implementation shared with `Psd` (`data._Bands`), and `Psd.coherence`
computes the ordinary coherence of every cross term, banded or not.
"""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.data import Coherence

F = np.linspace(0.0, 2000.0, 2001)


def test_a_coherence_takes_bands_and_refuses_the_wrong_shape():
    ok = Coherence(F[:3], np.ones((1, 3)), response_dof=['1X+'],
                   reference_dof=['2X+'], bandwidth=[1.0, 2.0, 3.0])
    left, right = ok.bin_bounds()
    assert np.allclose(right - left, [1.0, 2.0, 3.0])
    with pytest.raises(ValueError, match='bandwidth has shape'):
        Coherence(F[:3], np.ones((1, 3)), response_dof=['1X+'],
                  reference_dof=['2X+'], bandwidth=[1.0, 2.0])


def _drive_point():
    """A force and an accelerometer at 1Z+ and an accelerometer at 2Z+,
    each response a different filter of the force (complex, so a wrong
    conjugation would show) plus noise of its own."""
    from scipy.signal import lfilter

    from hertzforge.core.averaging import Averaging
    from hertzforge.core.data import TimeHistory

    rng = np.random.default_rng(4)
    rate, samples = 1024.0, 16384
    force = rng.standard_normal(samples)
    near = lfilter([1.0, 0.4], [1.0, -0.6, 0.3], force)
    far = lfilter([0.2, 0.0, 0.7], [1.0, 0.5], force)
    near = near + 0.5 * rng.standard_normal(samples)
    far = far + 1.5 * rng.standard_normal(samples)
    history = TimeHistory(np.arange(samples) / rate,
                          np.array([force, near, far]),
                          response_dof=['1Z+', '1Z+', '2Z+'],
                          ordinate_dim=['force', 'acceleration',
                                        'acceleration'])
    history.averaging = Averaging(frame_length=1024, frames=31,
                                  overlap=0.5, window='hann')
    return history, rate, (force, near, far)


def test_a_drive_points_coherences_divide_by_their_own_channels():
    """The autospectra are found by DOF and quantity: at a drive point
    the force and the acceleration are two channels, and the coherence
    of each pair is scipy's, worked out from the signals alone."""
    from scipy.signal import coherence

    history, rate, signals = _drive_point()
    found = history.compute_cpsds().coherence()
    names = ['force', 'near', 'far']
    pairs = [(2, 0), (2, 1), (1, 0)]
    # every cross term, the drive point's force against its acceleration
    # included, in the CPSD's order
    order = [(r, c) for r in range(3) for c in range(3) if r != c]
    assert found.num_records == len(order)
    at = order.index((1, 0))
    assert (found.response_dof[at], found.reference_dof[at]) == ('1Z+', '1Z+')
    for response, reference in pairs:
        _f, truth = coherence(signals[response], signals[reference],
                              fs=rate, window='hann', nperseg=1024,
                              noverlap=512, detrend=False)
        got = found.ordinate[order.index((response, reference))]
        assert np.allclose(got, truth, atol=1e-9), (names[response],
                                                    names[reference])
