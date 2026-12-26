"""The fatigue damage a profile adds over its limit.

A profile over a limit is judged three ways: how far it stands over the
limit at its worst line, how much area it adds, and how much damage. The
first two are in `core.profile_shape`; this is the third.

Both curves are taken as base accelerations of the same resonators over
the same time, and each resonator's narrow-band damage is read from its
response moments (`core.fatigue`). The duration cancels in the ratio. The
ratio D / D_limit is given as the change of level that would make it,
(20 / b) log10(D / D_limit), so that 3 dB of added damage and 3 dB of
added level are the same amount. It is this project's own use of the
narrow-band method, with the natural frequencies equally spaced in log
frequency across the limit's band.

Both curves are taken from the limit's first line to its last and hold
nothing outside. The limit is read as its area is (`FieldSet.area_read`):
constant across each band, or straight on log-log axes between lines.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from .compliance import log_log_areas
from .fatigue import (
    CELLS,
    CHUNK,
    DENSITY,
    checked_b,
    checked_q,
    narrowband_damage,
    pseudo_gain,
)
from .field_limit import FieldLimit

#: natural frequencies to an octave, one to about half the half-power
#: band of a resonator at Q 10. This project's own
PER_OCTAVE = 24


def damage_refusal(limit: FieldLimit) -> str | None:
    """Why no damage is read for profiles over this limit, or None."""
    if limit.kind != 'psd' or limit.fieldset.dim != DENSITY:
        return 'damage is read for an acceleration density only'
    return None


def _limit_areas(limit: FieldLimit, cells: np.ndarray) -> np.ndarray:
    """The limit's area in each cell, on its own reading."""
    f = limit.frequencies
    edges = limit.fieldset.band_edges
    if edges is None:
        return log_log_areas(f, limit.levels, cells[:-1], cells[1:])
    edges = np.clip(edges, f[0], f[-1])
    below = np.concatenate(([0.0], np.cumsum(limit.levels * np.diff(edges))))
    return np.diff(np.interp(cells, edges, below))


def added_damage(limit: FieldLimit,
                 profiles: Sequence[tuple[np.ndarray, np.ndarray]], *,
                 b: float, q: float) -> tuple[np.ndarray, np.ndarray]:
    """The damage each profile adds over a limit, at each natural
    frequency.

    Parameters
    ----------
    limit : FieldLimit
        The limit, an acceleration density.
    profiles : sequence of (frequencies, levels)
        The breakpoints of each, straight on log-log axes between them,
        in the limit's units.
    b : float
        The fatigue exponent, on the rms.
    q : float
        The resonators' amplification.

    Returns
    -------
    (natural frequencies in Hz, dB of equal level)
        One row of the second a profile. Its mean over a row is the
        damage added, in one number.

    Raises
    ------
    ValueError
        For a limit no damage is read over (`damage_refusal`), or a b or
        Q out of range.
    """
    if refused := damage_refusal(limit):
        raise ValueError(refused)
    b, q = checked_b(b), checked_q(q)
    low, high = float(limit.frequencies[0]), float(limit.frequencies[-1])
    octaves = np.log2(high / low)
    natural = np.geomspace(low, high, max(int(np.ceil(octaves * PER_OCTAVE)), 1) + 1)
    # as many cells to a half-power band as `fatigue` integrates with
    count = int(np.ceil(np.log(high / low) / np.log1p(1.0 / (CELLS * q))))
    cells = np.geomspace(low, high, max(count, 1) + 1)
    cells[[0, -1]] = low, high
    areas = np.stack([_limit_areas(limit, cells),
                      *(log_log_areas(f, y, cells[:-1], cells[1:]) for f, y in profiles)])
    centers = 0.5 * (cells[:-1] + cells[1:])
    m0, m2 = (np.empty((len(areas), len(natural))) for _ in range(2))
    for start in range(0, len(natural), CHUNK):
        part = slice(start, start + CHUNK)
        gain = pseudo_gain(centers, natural[part, None], q)
        m0[:, part] = areas @ gain.T
        m2[:, part] = (areas * centers ** 2) @ gain.T
    damage = narrowband_damage(m0, m2, b, 1.0)
    return natural, 20.0 / b * np.log10(damage[1:] / damage[0])
