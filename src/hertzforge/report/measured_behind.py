"""What was measured behind a line that is not measured as the line is written: the spectra of the
events a shock limit was taken over, whose records are time histories, and the levels a swept sine
came from. They are read once, when a report is made, by the settings the step recorded, and kept in
its figure, so that the page draws them wherever it is opened."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np

from ..core.data import TimeHistory
from ..core.derivation import DerivationRecord
from ..core.sine import SineLevel, SineSweepSpecification
from .derivation_figures import MOST_RECORDS, least_and_most

#: the operations whose limits are taken over more than spectra the project holds
LIMIT_SHOCKS, LIMIT_SINES = 'project.limit_shocks', 'project.limit_sines'

#: what a step read of one place: what it is called, its frequencies and its levels, in SI
Curve = tuple[str, np.ndarray, np.ndarray]


def kept(x: np.ndarray, y: np.ndarray) -> list[list[float]]:
    """A curve as a report holds it, to more figures than a plot shows."""
    return [[float(f'{each:.6g}') for each in values] for values in (x, y)]


def drawn(curves: Sequence[Curve]) -> dict[str, Any]:
    """The curves as a figure's panel keeps them, those of a few one by one and of more the least
    and the most at each frequency."""
    held = [(np.asarray(x, float), np.asarray(y, float)) for _name, x, y in curves]
    if len(held) > MOST_RECORDS:
        return {'count': len(held), 'ends': True,
                'curves': [kept(*each) for each in least_and_most(held)]}
    return {'count': len(held), 'curves': [kept(*each) for each in held]}


def shock_spectra(objects: Any, record: DerivationRecord, step: Mapping[str, Any],
                  now: Callable[[str, str], str | None]) -> dict[str, list[Curve]]:
    """{control: the maximax spectra of the events used} of a shock limit, read again from its
    records as its step read them. Empty where a record is not in the project as it was read, or
    can no longer be read so: the figure then says its records are not drawn."""
    from ..service.ops_specify_shock import _events, _reading
    from ..service.protocol import ProtocolError

    done = record.steps[step['step'] - 1]
    called = {entry['name']: now(entry['name'], entry['sha256']) for entry in done['reads']}
    if None in called.values() or any(new != old for old, new in called.items()):
        return {}
    if not any(isinstance(objects[name], TimeHistory) for name in called):
        return {}
    used = {each for entry in done.get('quality', ()) for each in entry.get('used') or ()}
    try:
        reads, _notes = _events(objects, _reading(objects, done['params']))
    except (ProtocolError, ValueError, KeyError, AttributeError, TypeError):
        return {}
    out: dict[str, list[Curve]] = {}
    for each in reads:
        if not isinstance(objects[each.source], TimeHistory):
            continue                                            # a table, drawn as one
        spectrum = each.event.spectra['maximax']
        for k, dof in enumerate(map(str, spectrum.response_dof)):
            if not used or f'{each.event.name}, {dof}' in used:
                out.setdefault(dof, []).append((
                    each.event.name, np.asarray(spectrum.abscissa, float),
                    np.abs(np.asarray(spectrum.ordinate[k]))))
    return out


def sine_levels(objects: Any, name: str, amplitude: str = '') -> list[tuple[str, Curve]]:
    """(control, curve) of each level against frequency of one object, in m/s**2 peak, with what a
    person said its numbers are where it does not say itself; none of what is no such level."""
    from ..core.sine_environment import TO_PEAK, UNSTATED, curves_of

    data = objects[name]
    if not isinstance(data, (SineLevel, SineSweepSpecification)):
        return []
    unsaid = any(UNSTATED in str(each) for each in getattr(data, 'comment', None) or ())
    try:
        return [(str(each.dof or ''), (name, each.frequency, each.level)) for each in curves_of(
            data, name, TO_PEAK.get(amplitude, 1.0) if unsaid else 1.0)]
    except (TypeError, ValueError):
        return []
