"""Levels a person lowered by a step of their own, and an agent's step that raises them again.

A notch or a limit a person set is a person's to loosen, and an agent is refused
(`ops_specify_tailor.keeps_notches`). A level a person lowered by an edit, a scale or a margin may
have been lowered for a reason nothing here knows, so an agent's step that raises it goes through
and leaves a finding, which only a person accepts and which blocks the issue until one does.

A person's step keeps where it moved the levels of a specification, since an edit in place leaves
nothing else to tell it by (`levels_moved`, among what the step says of what it read)."""

from __future__ import annotations

import copy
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
from hertzforge.core.sine_environment import curves_of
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


def _rows(spec: Any) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Each channel of a swept sine or a shock specification: (frequencies, levels)."""
    if isinstance(spec, ShockSpecification):
        return {str(dof): (np.asarray(spec.abscissa, dtype=float), np.abs(spec.ordinate[k]))
                for k, dof in enumerate(spec.response_dof)}
    try:
        return {each.dof: (each.frequency, each.level) for each in curves_of(spec, 'It')}
    except ValueError:                                  # several tones, which are not one curve
        return {}


def _change(before: Any, after: Any, lines: np.ndarray) -> np.ndarray:
    """How far each channel both have went up, in dB, channels by lines."""
    if isinstance(before, Psd) != isinstance(after, Psd):
        return np.empty((0, len(lines)))
    with np.errstate(invalid='ignore', divide='ignore'):
        if isinstance(before, Psd):
            out = -10.0 * np.log10(tl.depth_ratio(before, after, lines))
        else:
            was, now = _rows(before), _rows(after)
            out = np.array([20.0 * np.log10(log_interpolate(lines, *now[dof])
                                            / log_interpolate(lines, *was[dof]))
                            for dof in was if dof in now]).reshape(-1, len(lines))
    return np.where(np.isfinite(out), out, 0.0)


def _lines(*specs: Any) -> np.ndarray:
    held = []
    for spec in specs:
        if isinstance(spec, (SineLevel, SineSweepSpecification)):
            held += [each[0] for each in _rows(spec).values()]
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
            if agent is None or theirs:
                # as it stands now: an edit in place writes over it
                held.append((name, copy.deepcopy(spec), theirs))

    def made(products: Sequence[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for name, before, theirs in held:
            for after in (project.get(each) for each in products):
                if not isinstance(after, _KINDS):
                    continue
                if agent is None:
                    if moved := _moved(before, after):
                        out.append({'record': name, MOVED: moved})
                elif found := _finding(project, inside, name, before, theirs, after):
                    out.append({'record': name, 'notes': [found.describe()],
                                'findings': [found.as_dict()]})
        return out
    return made


def changed_by_hand(project: Any, stage: str, names: Iterable[str], were: Callable[[str], Any]
                    ) -> list[dict[str, Any]]:
    """The same for what a person changed in place outside its derivation: `were` gives an object
    as it was."""
    if acting.agent() is not None or stage not in STAGES:
        return []
    return [{'record': name, MOVED: moved} for name in names
            if isinstance(project[name], _KINDS) and (moved := _moved(were(name), project[name]))]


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
