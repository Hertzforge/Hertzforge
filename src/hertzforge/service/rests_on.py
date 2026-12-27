"""What rests on objects a person is about to delete, in words, to be asked first."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from hertzforge.core.derivation import DerivationRecord, issues_resting
from hertzforge.core.environment import Environment

from .protocol import bad_request, core_refusals, not_found


def of(project: Any, names: list[str]) -> dict[str, list[str]]:
    """{name: what rests on it}, for the names something not deleted with them rests on."""
    issued, out = issues_resting(project), {}
    for name in names:
        said = list(issued.get(name, ()))
        for held, obj in project.items():
            if held in names:
                continue
            if isinstance(obj, Environment):
                events = [event['name'] for event in obj.events
                          if any(source['object'] == name for source in event['sources'])]
                said += [f'a source of {event} in {held}' for event in events]
            elif isinstance(obj, DerivationRecord):
                steps = [str(k) for k, step in enumerate(obj.steps, 1)
                         if any(entry['name'] == name for entry in step['reads'])]
                if steps:
                    said.append(f'read by step{"s" * (len(steps) != 1)} {", ".join(steps)} '
                                f'of {held}')
                if name in (obj.environment, obj.aliases.get(obj.environment)):
                    said.append(f'the environment of {held}')
            elif (project.provenance.get(held) or {}).get('source') == name:
                said.append(f'{held} was made from it')
        if said:
            out[name] = said
    return out


def answer(state: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.rests_on`: refused, in the same words, where the names cannot be removed."""
    names = params.get('names') if isinstance(params, Mapping) else None
    if not isinstance(names, list) or not names or set(params) != {'names'} \
            or not all(isinstance(name, str) for name in names):
        raise bad_request('project.rests_on needs "names", a list of object names')
    missing = [name for name in names if state is None or name not in state.project]
    if missing:
        raise not_found(f'the project has no {", ".join(missing)}')
    # what `project.remove` would refuse is refused here, before anyone is asked whether to go on
    with core_refusals():
        state.project.check_no_issue_parted(names)
    held = of(state.project, names)
    said = '. '.join(f'{name}: {"; ".join(on)}' for name, on in held.items())
    return {'rests': [{'name': name, 'on': on} for name, on in held.items()],
            'said': said and f'Other work rests on {", ".join(held)}. {said}'}
