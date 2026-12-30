"""What a step of a derivation leaves to know of a time history that was mapped to a component
(`core.map_history`), whichever operation read it: `ops_environment.step_of` asks it of every step, so the
shock, sine and replication operations read a mapped history as they read any other."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from hertzforge.core import component_environment as ce
from hertzforge.core import map_history as mh
from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.environment import Environment, by_a_map, how_mapped
from hertzforge.core.screen_record import screen_of
from hertzforge.core.specify_findings import SpecifyFinding


def is_pyroshock(project: Any, name: str) -> bool:
    """Whether a record was called a pyroshock: at Screen Data, or by a step that read it as one."""
    if (screen_of(project[name]) or {}).get('signal') == 'pyroshock':
        return True
    return any(step['params'].get('pyroshock') is True and name in {
        record.aliases.get(read['name'], read['name']) for read in step['reads']}
        for record in project.values() if isinstance(record, DerivationRecord)
        for step in record.steps)


def mapped_from(project: Any, name: str) -> str:
    """How a history that a map to a component gave is said beside one that was measured: 'mapped from
    Flight 1, reached by a rigid-body map 20 to 200 Hz'; '' for one that was not mapped."""
    behind = [name, *project.names_behind(name)]
    how = next((said for each in behind if by_a_map(said := how_mapped(project[each]))), '')
    if not how:
        return ''
    record = next((source['mapped'].get('of') or ce._system_record(source) for life in project.values() if isinstance(life, Environment)
                   for event in life.events for source in event['sources']
                   if source['object'] in behind and source.get('mapped')), '')
    return f'mapped{f" from {record}" if record else ""}, {how}'


def of_a_mapped(project: Any, params: Mapping[str, Any], read: Sequence[str], produced: Sequence[str]
                ) -> list[tuple[str, SpecifyFinding]]:
    """What a step that reads histories mapped to a component leaves to know of each: that it was
    read as a pyroshock, and the lines of a spectrum it made that are outside the mapped band."""
    out: list[tuple[str, SpecifyFinding]] = []
    for name in dict.fromkeys(read):
        history = project.get(name)
        if type(history).__name__ != 'TimeHistory' or not how_mapped(history):
            continue
        if params.get('pyroshock') is True or (screen_of(history) or {}).get('signal') == 'pyroshock':
            out.append((name, mh.on_a_pyroshock(name)))
        span = mh.held_by(history)
        for made in (project[each] for each in produced if each in project):
            lines = None if getattr(made, 'abscissa_dim', None) != 'frequency' \
                else np.asarray(made.abscissa, dtype=float)
            if span is None or lines is None or not lines.size:
                continue
            found = mh.outside(name, span, float(lines[lines > 0][0]), float(lines[-1]))
            if found is not None:
                out.append((name, found))
                break
    return out
