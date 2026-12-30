"""What a component's specification holds that is not in its data: cross terms the map set, and a notch
of the component's own that the shape filled.

A map gives no more independent motions than it is made of: six for a rigid body, the modes of a modal
band, the forces of a band by FRFs. A specification of more controls than that has the coherence and the
phase of the map among them, whatever the field did.

A component on its mount holds the mount still where the component resonates, so a level measured there
has a notch at each of the component's own resonances. A profile of a few straight lines goes over it. A
test that drives the mount to the profile then drives the component harder there than the field did.

Both are looks. `NOTCH_DB` and `PEAK` are this project's own, and decide only when one is said."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from . import component_map as cm
from .component_configuration import behind
from .derivation import DerivationRecord
from .map_check import runs, spans_said
from .specify_findings import SpecifyFinding, first_few
from .wording import Needs, count_of

#: the operation whose profile is held against its limit
SHAPES = 'project.shape_profile'
#: a profile over its limit by more than this at a resonance of the component is said to fill a notch
NOTCH_DB = 6.0
#: how far a response stands over the motion of the base at a resonance read from FRFs, and over the
#: lowest between it and any higher one
PEAK = 2.0
_HZ = re.compile(r'\s*(?:hz)?\s*', re.IGNORECASE)


# ---- the independent motions of a map -----------------------------------------------------------


def motions(band: Mapping[str, Any]) -> tuple[int, str] | None:
    """(how many independent motions a band of a map gives its targets, what they are of), or None for a
    band that takes levels alone or a gauge where it is. The nearest gauge gives as many as there are
    gauges taken: two targets that take one move as one."""
    route = band['route']
    if route in cm.BY_FRFS:
        held = band['conditions']
        forces = len(held['forces'])
        return cm.rank_of(held)[1], (count_of(forces, 'force') if forces else 'the run it is from')
    if route not in ('rigid', 'modal', 'nearest') or band.get('matrix') is None:
        return None
    rank = int(np.linalg.matrix_rank(np.asarray(band['matrix'], dtype=float)))
    if route == 'nearest':
        return rank, 'the nearest gauges, each as it is'
    return rank, 'one rigid body' if route == 'rigid' else count_of(band['conditions']['mode_count'], 'mode')


def maps_of(objects: Mapping[str, Any], name: str) -> list[str]:
    """The maps to a component that an object, or what it was made from, came through."""
    every, out = behind(objects, name), []
    for record in objects.values():
        if not isinstance(record, DerivationRecord):
            continue
        for step in record.steps:
            if any(record.aliases.get(each['name'], each['name']) in every for each in step['produced']):
                read = [record.aliases.get(each['name'], each['name']) for each in step['reads']
                        if each.get('param') == 'map']
                out += [each for each in read if isinstance(objects.get(each), cm.ComponentMap)]
    return list(dict.fromkeys(out))


def coherence(objects: Mapping[str, Any], names: Sequence[str], channels: Sequence[str], low: float,
              top: float) -> list[SpecifyFinding]:
    """A look for each map that gives fewer independent motions, somewhere from `low` to `top` Hz, than
    the channels of a specification made from the records `names` with their cross terms."""
    through: dict[str, list[str]] = {}
    for name in names:
        for each in maps_of(objects, name):
            through.setdefault(each, []).append(name)
    out = []
    for called, mine in through.items():
        short, said = [], []
        for band in objects[called].bands:
            ends = max(band['low'], low), min(math.inf if band['high'] is None else band['high'], top)
            held = motions(band) if ends[0] < ends[1] else None
            if held and held[0] < len(channels):
                here = {'low': ends[0], 'high': ends[1]}
                short.append(here)
                said.append(f'{count_of(held[0], "independent motion")} {spans_said([here])}, from {held[1]}')
        if not short:
            continue
        words = (f'The specification has {count_of(len(channels), "control")}, and the map {called} gives '
                 f'{first_few(said, "bands")}')
        out.append(SpecifyFinding.of(
            'coherence_from_map', record_name=mine[0], bands=tuple(runs(short)),
            facts={'map': called, 'records': mine, 'controls': list(channels), 'motions': said},
            effect=f'{called} gives fewer independent motions there than the {len(channels)} controls, so the '
                   'coherence and phase between some of them are the map\'s and were not measured. A test '
                   'can lose control where the setup cannot move them so.',
            details={'sheet': f'{words}. The coherence and phase between the controls there are set by the '
                              'map and not by the data.'}))
    return out


# ---- a notch the shape fills --------------------------------------------------------------------


def typed(text: str, param: str) -> list[float]:
    """The resonances typed, in Hz, one to a line or with commas."""
    out = []
    for each in filter(str.strip, re.split(r'[,;\n]', text)):
        number = re.match(r'\s*[-+.\deE]+', each)
        try:
            value = float(number[0]) if number and _HZ.fullmatch(each[number.end():]) else math.nan
        except ValueError:
            value = math.nan
        if not 0.0 < value < math.inf:
            raise Needs(f'{each.strip()!r} is no frequency in Hz: type each resonance as a number over zero, '
                        'with a comma or a line between them', param)
        out.append(value)
    return sorted(set(out))


def peaks(frequency: np.ndarray, gains: np.ndarray) -> list[float]:
    """The resonances of a component on a base that FRFs from the motion of the base show: where a
    response is `PEAK` times the base or more and stands as far over what is on either side of it.
    `gains` are the magnitudes, a row to a response."""
    from scipy.signal import find_peaks

    out: set[float] = set()
    for row in np.atleast_2d(gains):
        with np.errstate(divide='ignore'):
            level = 20.0 * np.log10(np.maximum(row, 1e-300))
        step = 20.0 * math.log10(PEAK)
        out |= {float(frequency[k]) for k in find_peaks(level, height=step, prominence=step)[0]}
    return sorted(out)


def notches(resonances: Sequence[float], frequency: np.ndarray, profile: np.ndarray, limit: np.ndarray
            ) -> list[tuple[float, float]]:
    """(resonance, dB of the profile over the limit there) of each that is over `NOTCH_DB`, the profile
    and the limit being densities on the lines `frequency`."""
    out = []
    held = (profile > 0.0) & (limit > 0.0)
    f = frequency[held]
    for each in resonances:
        if f.size and f[0] <= each <= f[-1]:
            over = float(np.interp(each, f, 10.0 * np.log10(profile[held] / limit[held])))
            if over > NOTCH_DB:
                out.append((float(each), over))
    return out


def filled(profile: Any, limit: Any, limit_name: str, resonances: Sequence[float], known: str
           ) -> list[SpecifyFinding]:
    """The look at a profile of one record over the limit of one it was shaped over, on its lines."""
    from .signals import _level_at

    f = np.asarray(limit.abscissa, dtype=float)
    return fills(notches(resonances, f, _level_at(profile, 0, f), _level_at(limit, 0, f)), limit_name,
                 limit_name, known)


def fills(found:Sequence[tuple[float, float]], record: str, limit: str, known: str
          ) -> list[SpecifyFinding]:
    """The look at the notches a profile fills; `known` says how the resonances are known."""
    if not found:
        return []
    at, over = max(found, key=lambda each: each[1])
    each_said = first_few([f'{f:.4g} Hz ({db:.1f} dB)' for f, db in found], 'resonances')
    return [SpecifyFinding.of(
        'shape_fills_notch', record_name=record, measured=over, unit='dB', measure='over the mapped level',
        limit=NOTCH_DB,
        facts={'limit': limit, 'resonances': [f for f, _db in found], 'known_from': known},
        effect=f'The component holds its mount still where it resonates, most here at {at:.4g} Hz, and the '
               'profile does not. The test drives the component harder there than the field did, unless its '
               'response is held.',
        details={'sheet': (f'The profile is over the mapped level at the mount at resonances of the component, '
                           f'{known}: {each_said}. No notch is in the profile there.')})]


def shaped_over(objects: Mapping[str, Any], name: str) -> tuple[str, str] | None:
    """(the profile behind a specification, the limit it was shaped over), both as the project has them."""
    every = behind(objects, name)
    for record in reversed(list(objects.values())):
        if not isinstance(record, DerivationRecord):
            continue
        for step in reversed(record.steps):
            if step['operation'] != SHAPES:
                continue
            made = [record.aliases.get(each['name'], each['name']) for each in step['produced']]
            read = [record.aliases.get(each['name'], each['name']) for each in step['reads']]
            if made and read and made[0] in every and made[0] in objects and read[0] in objects:
                return made[0], read[0]
    return None


__all__ = ['NOTCH_DB', 'PEAK', 'coherence', 'filled', 'fills', 'maps_of', 'motions', 'notches', 'peaks', 'shaped_over',
           'typed']
