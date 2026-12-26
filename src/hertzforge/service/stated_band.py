"""The lowest frequency of interest a person stated at Screen, where a limit is taken.

Under the band its recorder holds, a record is that recorder's own fall-off and noise, and a limit
over three records multiplies what they scatter by there: one of 3 records at P99/90 stood 50 dB
over the data. A limit is therefore not made under the frequency stated, unless a person types a
lower one, and then a finding names the lines."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np

from hertzforge.core.derivation import being_replayed
from hertzforge.core.ranges import digits, hertz
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.core.wording import count_of

from .descriptors import Resolved

SCREEN = 'project.screen_data'


def highest_stated(project: Any, derivation: str) -> float:
    """The lowest of the highest frequencies of a shock the last Screen of each record was given,
    Hz; 0 where none was."""
    if not derivation or derivation not in project or being_replayed() is not None:
        return 0.0
    of: dict[str, float] = {}
    for step in project[derivation].steps:
        if step['operation'] == SCREEN:
            high = float(step['params'].get('highest_hz') or 0.0)
            of.update({each['name']: high for each in step['reads']})
    return min((each for each in of.values() if each > 0.0), default=0.0)


def lowest_stated(project: Any, derivation: str) -> tuple[float, int] | None:
    """(the highest of the lowest frequencies the last Screen of each record was given, Hz, and
    the step that gave it, from 1); None where none was. A step run again says its own."""
    if not derivation or derivation not in project or being_replayed() is not None:
        return None
    of: dict[str, tuple[float, int]] = {}
    for number, step in enumerate(project[derivation].steps, 1):
        if step['operation'] == SCREEN:
            low = float(step['params'].get('lowest_hz') or 0.0)
            of.update({each['name']: (low, number) for each in step['reads']})
    stated = max(of.values(), default=(0.0, 0))
    return stated if stated[0] > 0.0 else None


def filled_in(project: Any, params: Resolved, names: Sequence[str], low: str = 'low'
              ) -> tuple[Resolved, list[str]]:
    """The params with the band from the frequency stated where none is typed and these spectra
    share lines under it, and what to say of that."""
    stated = lowest_stated(project, params.get('derivation') or '')
    if stated is None or params[low]:
        return params, []
    lines = [np.asarray(project[name].abscissa, dtype=float) for name in names]
    first = max(float(each[each > 0.0][0]) for each in lines)
    if not first < stated[0] < min(float(each[-1]) for each in lines):
        return params, []
    return params.unsent(low, stated[0]), [taken_from(stated)]


def taken_from(stated: tuple[float, int]) -> str:
    """What to say of a limit taken from the frequency stated (`lowest_stated`)."""
    return (f'Taken from {hertz(stated[0])}, the lowest frequency of interest stated at step '
            f'{stated[1]}. Type a lower one to have the lines under it')


def under_it(project: Any, derivation: str, name: str, frequencies: Any, records: int,
             levels: Any = None, per_decade: float = 10.0) -> list[SpecifyFinding]:
    """That a limit has lines under the frequency stated, which they are, over how many records
    and, with its `levels`, how it stands there against the rest of it."""
    stated = lowest_stated(project, derivation)
    lines = np.asarray(frequencies, dtype=float)
    under = (lines > 0.0) & (lines < stated[0] * (1.0 - 1e-9)) if stated is not None else None
    if stated is None or not under.any():
        return []
    band = (float(lines[under][0]), float(lines[under][-1]))
    count, over = int(under.sum()), None
    if levels is not None and (~under & (lines > 0.0)).any():
        most = [float(np.nanmax(np.asarray(levels, dtype=float)[each], initial=0.0))
                for each in (under, ~under & (lines > 0.0))]
        over = per_decade * float(np.log10(most[0] / most[1])) if min(most) > 0.0 else None
    beside = '' if over is None or over <= 0.0 else (
        f' The limit there reaches {digits(over)} dB over the most it is above it.')
    return [SpecifyFinding.of(
        'under_stated_lowest', record_name=name, bands=(band,), measured=band[0], unit='Hz',
        measure='the first line of the limit', limit=stated[0],
        effect=f'{count_of(count, "line")} from {hertz(*band)} '
               f'{"is" if count == 1 else "are"} under the {hertz(stated[0])} stated at Screen as '
               f'the lowest frequency of interest. Only {count_of(records, "record")} '
               f'{"speaks" if records == 1 else "speak"} there, and what they hold may be the '
               f'recorder\'s own noise.{beside}',
        facts={'lines': count, 'records': records})]


