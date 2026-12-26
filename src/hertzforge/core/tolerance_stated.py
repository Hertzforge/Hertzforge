"""Who chose the alarm and the abort of a specification a derivation made.

A profile is written with the bands a new sheet has, ±3 dB and ±6 dB, and a laboratory reads them as
part of the specification. Where no step stated them they are the project's own default, which is
said before the specification is issued and on its sheet.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from .derivation import made_from

#: the two bands, by the start of the names of their limits, and what a reader calls each
BANDS = {'warning': 'Alarm', 'abort': 'Abort'}
#: the params by which a step states a band, by operation: one name for both, or one for each
_STATED = {
    'project.shape_shock': {'warning': 'tolerance', 'abort': 'tolerance'},
    'project.sweep_sine': {'warning': 'alarm_db', 'abort': 'abort_db'},
    'project.mixed_specification': {'warning': 'tolerance_db', 'abort': ''},
    'project.edit_specification': {'warning': 'warning', 'abort': 'abort'},
    'project.set_tolerance': {'warning': 'alarm_db', 'abort': 'abort_db'},
    'project.set_band_edge': {'warning': 'decibels', 'abort': 'decibels'},
}


@dataclass(frozen=True)
class BandStated:
    """One band of a specification and who chose it.

    `below_db` and `above_db` are its ends about the level, each (least, most) over the lines, None
    where it has no such limit. `by` is 'default', a project's own; 'source', what a source it was
    made from states; or who chose it as a step records them, 'person' or 'agent', with the agent's
    `name` and the `step` from 0.
    """

    band: str
    below_db: tuple[float, float] | None
    above_db: tuple[float, float] | None
    by: str
    name: str = ''
    step: int | None = None


def bands_stated(objects: Mapping[str, Any], steps: Sequence[Mapping[str, Any]], name: str
                 ) -> list[BandStated]:
    """The alarm and the abort of the specification `name`, a density or a shock spectrum with its
    limits or a set of tones, that `steps` made of the project's `objects`; [] for one with none."""
    out = []
    for band, said in BANDS.items():
        ends = [_ends(objects[name], f'{band}_{side}') for side in ('lower', 'upper')]
        if any(ends):
            by, who, step = _chosen(objects, steps, name, band)
            out.append(BandStated(said, *ends, by=by, name=who, step=step))
    return out


def _ends(spec: Any, limit: str) -> tuple[float, float] | None:
    """A limit in decibels from the level, the least and the most over every line and channel."""
    if hasattr(spec, 'tones'):
        pairs = [(tone.limits.get(limit), tone.amplitude, 20.0) for tone in spec.tones]
    else:
        held = getattr(spec, 'limits', {}).get(limit)
        if held is None:
            return None
        at = [k for k in range(spec.num_records) if getattr(spec, 'reference_dof', None) is None
              or str(spec.response_dof[k]) == str(spec.reference_dof[k])]
        scale = 10.0 if 'frequency' in str(spec.ordinate_dim[0]) else 20.0
        pairs = [(np.abs(held[at]), np.abs(np.asarray(spec.ordinate)[at]), scale)]
    off: list[float] = []
    for held, level, scale in pairs:
        if held is not None:
            with np.errstate(divide='ignore', invalid='ignore'):
                each = scale * np.log10(np.asarray(held, float) / np.asarray(level, float))
            off += each[np.isfinite(each)].tolist()
    return (min(off), max(off)) if off else None


def _chosen(objects: Mapping[str, Any], steps: Sequence[Mapping[str, Any]], name: str, band: str
            ) -> tuple[str, str, int | None]:
    """(who, an agent's name, the step) of the last statement of a band on the way to `name`."""
    behind, made = {name}, set()
    for k in range(len(steps) - 1, -1, -1):
        step = steps[k]
        mine = [i for i, each in enumerate(step['produced']) if each['name'] in behind]
        if not mine:
            continue
        made |= {step['produced'][i]['name'] for i in mine}
        param = _STATED.get(step['operation'], {}).get(band, '')
        value = step['params'].get(param) if param else None
        edge = step['params'].get('kind') if step['operation'].endswith('set_band_edge') else band
        if value not in (None, '', 0, 0.0) and edge == band:
            who = step['chosen'].get(param) or {'by': 'default'}
            if who['by'] != 'default':
                return who['by'], who.get('name') or '', k
        for i in mine:
            behind.update(made_from(step, i))
    source = any(getattr(objects.get(each), 'limits', None) for each in behind - made)
    return ('source' if source else 'default'), '', None
