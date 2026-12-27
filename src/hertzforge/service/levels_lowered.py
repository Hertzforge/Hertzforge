"""Levels a person lowered by a step of their own, and an agent's step that raises them again.

A notch or a limit a person set is a person's to loosen, and an agent is refused
(`ops_specify_tailor.keeps_notches`). A level a person lowered by an edit, a scale or a margin may
have been lowered for a reason nothing here knows, so an agent's step that raises it goes through
and leaves a finding, which only a person accepts and which blocks the issue until one does.

A person's step keeps where it moved the levels of a specification, since an edit in place leaves
nothing else to tell it by (`levels_moved`, among what the step says of what it read)."""

from __future__ import annotations

import copy
import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

import numpy as np

from hertzforge.core import tailoring as tl
from hertzforge.core.compliance import log_interpolate
from hertzforge.core.data import Psd, ShockSpecification, Specification
from hertzforge.core.derivation import DerivationRecord, being_replayed
from hertzforge.core.environment import content_hash
from hertzforge.core.ranges import hertz
from hertzforge.core.sine import SineLevel, SineSweepSpecification
from hertzforge.core.sine_environment import POWERS, QUANTITIES, convert, curves_of
from hertzforge.core.specify_findings import SpecifyFinding, first_few

from . import acting

#: where a step keeps the bands a person moved: {'lowered': [[low, high], ...], 'raised': ...}
MOVED = 'levels_moved'
#: the stages at which the levels of a specification are worked on, and not those of a record
STAGES = ('shape', 'margin_duration', 'check_issue')
#: a notching is a person's own act with a rule of its own (`keeps_notches`)
_NOTCHINGS = ('project.tailor_notches', 'project.notch_sine')
_KINDS = (Specification, ShockSpecification, SineLevel, SineSweepSpecification)

Bands = list[list[float]]
#: levels by tone and channel: (frequencies, levels)
Rows = dict[tuple[str, str], tuple[np.ndarray, np.ndarray]]
_log = logging.getLogger(__name__)


class _NotCompared(ValueError):
    """Two specifications whose levels cannot be put side by side, and why."""


def _family(spec: Any) -> str:
    return ('density' if isinstance(spec, Psd) else 'shock' if isinstance(spec, ShockSpecification)
            else 'sine')


def _tone_rows(spec: SineSweepSpecification) -> Rows:
    """Each tone at each channel, whether it plays alone or with others."""
    out: Rows = {}
    what = QUANTITIES.get(str(spec.ordinate_dim), str(spec.ordinate_dim))
    if spec.tones and what not in POWERS:
        raise _NotCompared(f'one of them is in {what or "no unit"}')
    alone = len(spec.tones) == 1
    for tone in spec.tones:
        f = np.asarray(tone.frequency, dtype=float)
        for k, dof in enumerate(spec.response_dof):
            row = np.asarray(tone.amplitude, dtype=float)[:, k]
            there = np.isfinite(row) & (row > 0.0) & (f > 0.0)
            # an up and down sweep passes a frequency twice: the most of the two
            lines, where = np.unique(f[there], return_inverse=True)
            most = np.zeros(lines.size)
            np.maximum.at(most, where, convert(row[there], f[there], what, 'acceleration'))
            # a name says which of several a tone is, and nothing where there is one
            out['' if alone else tone.name, str(dof)] = lines, most
    return out


def _rows(spec: Any) -> Rows:
    """The levels of a swept sine or a shock specification by tone and channel: (frequencies,
    levels)."""
    if isinstance(spec, ShockSpecification):
        return {('', str(dof)): (np.asarray(spec.abscissa, dtype=float), np.abs(spec.ordinate[k]))
                for k, dof in enumerate(spec.response_dof)}
    if isinstance(spec, SineSweepSpecification):
        return _tone_rows(spec)
    try:
        return {('', each.dof): (each.frequency, each.level) for each in curves_of(spec, 'one of them')}
    except ValueError as error:
        raise _NotCompared(str(error)) from error


def _rise(was: Rows, now: Rows, lines: np.ndarray) -> np.ndarray:
    """How far each tone and channel both have went up, in dB."""
    if was and now and set(now) - set(was) and set(was) - set(now):
        raise _NotCompared('they do not have the same tones and channels')
    out = [20.0 * np.log10(log_interpolate(lines, *now[key]) / log_interpolate(lines, *was[key]))
           for key in was if key in now]
    if any(len(was[key][0]) and len(now[key][0]) and not np.any(np.isfinite(up))
           for key, up in zip([key for key in was if key in now], out, strict=True)):
        raise _NotCompared('one of their tones or channels has no frequency in common')
    return np.array(out) if out else np.empty((0, len(lines)))


def _change(before: Any, after: Any, lines: np.ndarray) -> np.ndarray:
    """How far each channel both have went up, in dB, channels by lines: none for two that are
    not of one kind, as the floor of a mixed specification and its sines are not."""
    if _family(before) != _family(after) or not len(lines):
        return np.empty((0, len(lines)))
    with np.errstate(invalid='ignore', divide='ignore'):
        if isinstance(before, Psd):
            out = -10.0 * np.log10(tl.depth_ratio(before, after, lines))
        else:
            out = _rise(_rows(before), _rows(after), lines)
    return np.where(np.isfinite(out), out, 0.0)


def _lines(*specs: Any) -> np.ndarray:
    held = []
    for spec in specs:
        if _family(spec) == 'sine':
            rows = [lines for lines, _level in _rows(spec).values() if len(lines)]
            held += rows
            if len(getattr(spec, 'tones', ())) > 1:
                # just outside each tone, so that a band of one does not run to the next
                held += [np.array([lines[0] * 0.999, lines[-1] * 1.001]) for lines in rows]
        else:
            held.append(np.asarray(spec.abscissa, dtype=float))
    lines = np.unique(np.concatenate(held)) if held else np.empty(0)
    return lines[np.isfinite(lines) & (lines > 0.0)]


def _bands(there: np.ndarray, lines: np.ndarray) -> Bands:
    """The bands over which a change is `there`: it runs from the last line on one side that has
    none of it to the first on the other, as the levels do between two breakpoints."""
    at = np.flatnonzero(there)
    if not len(at):
        return []
    return [[float(lines[max(int(run[0]) - 1, 0)]), float(lines[min(int(run[-1]) + 1, len(lines) - 1)])]
            for run in np.split(at, np.flatnonzero(np.diff(at) > 1) + 1)]


def _moved(before: Any, after: Any) -> dict[str, Bands]:
    if _family(before) != _family(after):
        return {}
    lines = _lines(before, after)
    change = _change(before, after, lines)
    if not len(change):
        return {}
    found = {'lowered': _bands(np.min(change, axis=0) < -tl.SAME_DB, lines),
             'raised': _bands(np.max(change, axis=0) > tl.SAME_DB, lines)}
    return {key: bands for key, bands in found.items() if bands}


def _inside(lines: np.ndarray, bands: Iterable[Sequence[float]]) -> np.ndarray:
    """Which lines are inside any of the bands."""
    out = np.zeros(len(lines), dtype=bool)
    for low, high in bands:
        out |= (lines > low) & (lines < high)
    return out


def _by_persons(project: Any, sha256: str) -> list[tuple[str, int, Mapping[str, Any], dict]]:
    """The steps in which a person moved the levels the object of this content comes of, the last
    first: (the derivation, the number of the step in it, the step, where it moved them)."""
    steps = [(name, k + 1, step) for name, record in project.items()
             if isinstance(record, DerivationRecord) for k, step in enumerate(record.steps)]
    of, found, seen, grew = {sha256}, [], set(), True
    while grew:
        grew = False
        for at, (name, number, step) in enumerate(steps):
            if at in seen or not of & {each['sha256'] for each in step['produced']}:
                continue
            seen.add(at)
            grew = True
            of |= {each['sha256'] for each in step['reads']}
            found += [(name, number, step, entry[MOVED]) for entry in step.get('quality', ())
                      if entry.get(MOVED)]
    return sorted(found, key=lambda each: each[2]['at'], reverse=True)


def _finding(project: Any, inside: str, name: str, before: Any, theirs: Sequence[tuple],
             after: Any) -> SpecifyFinding | None:
    """What an agent raised of `name` where a person's last step there had lowered it."""
    if _family(before) != _family(after):
        return None
    ends = [end for *_step, moved in theirs for bands in moved.values() for end in bands]
    lines = np.unique(np.concatenate([_lines(before, after), *(
        [low, np.sqrt(low * high), high] for low, high in ends)]))
    change = _change(before, after, lines)
    if not len(change):
        return None
    up = np.max(change, axis=0)
    lowered, lifted, whose = np.zeros(len(lines), dtype=bool), np.zeros(len(lines), dtype=bool), []
    for of, number, step, moved in theirs:
        mine = _inside(lines, moved.get('lowered', ())) & ~lifted & ~lowered & (up > tl.SAME_DB)
        if np.any(mine):
            whose.append((of, number, step))
            lowered |= mine
        lifted |= _inside(lines, moved.get('raised', ()))
    if not whose:
        return None
    from .ops_environment import _op_title

    said = [f'step {number}{"" if of == inside else f" of {of}"}, {_op_title(step["operation"])}'
            for of, number, step in whose]
    bands = tuple((low, high) for low, high in _bands(lowered, lines))
    return SpecifyFinding.of(
        'agent_raised', record_name=name, bands=bands, measured=float(np.max(up[lowered])),
        unit='dB', measure='at most', facts={'steps': [number for _of, number, _step in whose]},
        effect=f'Agent "{acting.agent()}" raised levels over '
               f'{first_few([hertz(*band) for band in bands], "bands")} that a person had lowered '
               f'in {" and in ".join(said)}. A person says whether they may be raised.')


def _not_compared(name: str, made: str, error: Exception, theirs: Sequence[tuple] = ()
                  ) -> dict[str, Any]:
    """What a step keeps where the levels it read and made could not be compared. The step stands:
    looking at it must not stop it."""
    if not isinstance(error, _NotCompared):
        _log.warning('the levels of %s and %s were not compared', name, made, exc_info=error)
    why = str(error) if isinstance(error, _NotCompared) else 'the comparison itself failed'
    agent = acting.agent()
    found = SpecifyFinding.of(
        'levels_not_compared', record_name=name, person_only=agent is not None,
        default_action='keep' if agent is None else 'review', actions=() if agent is None else ('keep',),
        facts={'made': made, 'why': why, 'steps': [number for _of, number, *_step in theirs]},
        effect=f'The levels of {made} could not be compared with those of {name}: {why}. ' + (
            f'A person had lowered levels of {name}, and agent "{agent}" may have raised them.'
            if agent is not None else
            'Where a level was lowered here, an agent that raises it again is not found.'))
    return {'record': name, 'notes': [found.describe()], 'findings': [found.as_dict()]}


def _entry(project: Any, inside: str, name: str, before: Any, theirs: Sequence[tuple], made: str
           ) -> dict[str, Any] | None:
    """What a step that made `made` of `name` keeps of it, if anything."""
    after = project[made]
    try:
        if acting.agent() is None:
            moved = _moved(before, after)
            return {'record': name, MOVED: moved} if moved else None
        found = _finding(project, inside, name, before, theirs, after)
    except Exception as error:  # noqa: BLE001 - the work itself must not stop for a look at it
        return _not_compared(name, made, error, theirs)
    return found and {'record': name, 'notes': [found.describe()], 'findings': [found.as_dict()]}


def watched(project: Any, inside: str, op_id: str, stage: str, names: Iterable[str]
            ) -> Callable[[Sequence[str]], list[dict[str, Any]]]:
    """Asked before a step that reads the objects `names`: what to call with the names of what it
    made, which gives what the step keeps of it: where a person moved the levels, or the finding
    of an agent that raised what one had lowered."""
    agent = acting.agent()
    if being_replayed() is not None or stage not in STAGES or op_id in _NOTCHINGS:
        return lambda _made: []
    held = []
    for name in dict.fromkeys(names):
        if isinstance(spec := project.get(name), _KINDS):
            theirs = [] if agent is None else _by_persons(project, content_hash(spec))
            if agent is None or any(moved.get('lowered') for *_step, moved in theirs):
                # as it stands now: an edit in place writes over it
                held.append((name, copy.deepcopy(spec), theirs))

    def made(products: Sequence[str]) -> list[dict[str, Any]]:
        return [entry for name, before, theirs in held for each in products
                if isinstance(project.get(each), _KINDS)
                and (entry := _entry(project, inside, name, before, theirs, each))]
    return made


def changed_by_hand(project: Any, stage: str, names: Iterable[str], were: Callable[[str], Any]
                    ) -> list[dict[str, Any]]:
    """The same for what a person changed in place outside its derivation: `were` gives an object
    as it was."""
    if acting.agent() is not None or stage not in STAGES:
        return []
    return [entry for name in names if isinstance(project[name], _KINDS)
            and (entry := _entry(project, '', name, were(name), (), name))]


def put(quality: list[dict[str, Any]], entries: Iterable[dict[str, Any]]) -> None:
    """Put the entries among what a step says of what it read: where a person moved the levels
    beside what is said of that object already."""
    for entry in entries:
        there = next((each for each in reversed(quality) if each.get('record') == entry['record']),
                     None) if MOVED in entry else None
        if there is None:
            quality.append(entry)
        else:
            there[MOVED] = entry[MOVED]
