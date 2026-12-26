"""Whether a reference for several shakers asks for levels no loop can hold beside its own highest.

A reference made from a measured record has, outside the band that was excited, the record's noise
for a level. A several-shaker random test holds every line of its reference in decibels, so a line
at the noise counts as much as one at the peak: read against the test's own noise it is tens of
decibels high whatever the drives do, and a few such lines are enough to end the run."""

from __future__ import annotations

from typing import Any

import numpy as np

from .data import autospectrum
from .ranges import hertz
from .specify_findings import SpecifyFinding
from .wording import few_said

#: how far under a control's highest level a line may be before no loop is expected to hold it, dB.
#: This project's own: on the simulator lines 55 dB under ran, and lines 63 to 80 dB under read 13
#: to 39 dB high and ended the run
RANGE_DB = 60.0


def _runs(at: np.ndarray, lines: np.ndarray) -> list[tuple[float, float]]:
    """The bands of the lines marked, each from its first line to its last."""
    marked = np.flatnonzero(lines)
    parts = np.split(marked, np.flatnonzero(np.diff(marked) > 1) + 1) if marked.size else []
    return [(float(at[part[0]]), float(at[part[-1]])) for part in parts]


def under_the_range(spec: Any, name: str = '') -> list[SpecifyFinding]:
    """The finding that a density for several controls has lines more than `RANGE_DB` under the
    highest of their own control; none for one control. A line at zero asks for nothing."""
    own = [k for k in range(spec.num_records) if autospectrum(spec, k)]
    if len(own) < 2:
        return []
    at, low, held, depth = np.asarray(spec.abscissa, dtype=float), None, [], 0.0
    for k in own:
        level = np.real(np.asarray(spec.ordinate[k]))
        level = np.where(np.isfinite(level) & (level > 0.0), level, np.nan)
        if np.isnan(level).all():
            continue
        under = -10.0 * np.log10(level / np.nanmax(level))
        lines = under > RANGE_DB            # false where there is no level
        if lines.any():
            held.append(str(spec.response_dof[k]))
            depth = max(depth, float(np.nanmax(under)))
            low = lines if low is None else low | lines
    if low is None:
        return []
    bands = _runs(at, low)
    where = few_said([hertz(*band) if band[0] < band[1] else hertz(band[0]) for band in bands], 3)
    return [SpecifyFinding.of(
        'levels_at_noise', record_name=name, channel_name=', '.join(held), measured=depth,
        unit='dB', measure='under the highest level', limit=RANGE_DB, bands=tuple(bands),
        facts={'channels': held},
        effect=f'At {where} the reference is so far under its own highest level that it is likely '
               'the noise of the record. A several-shaker random test holds each line in dB, so '
               'these read far over the reference whatever the drives do, and the test can end '
               'on them though its prediction is right.')]


__all__ = ['RANGE_DB', 'under_the_range']
