"""Which event of an environment an object is of, and each event's own current matrices, told by
what they were made from: across every derivation of the environment, and never by a name."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, NamedTuple

from .data import Psd
from .derivation import DerivationRecord, made_from, products, stale_in
from .environment import content_hash


def _records(objects: Mapping[str, Any], environment: str) -> list[tuple[str, DerivationRecord]]:
    return [(name, each) for name, each in objects.items() if isinstance(each, DerivationRecord)
            and each.aliases.get(each.environment, each.environment) == environment]


def _makers(objects: Mapping[str, Any], environment: str, name: str
            ) -> list[tuple[str, DerivationRecord, int, int]]:
    """Every step that left the object as it is now: the derivation's name, the derivation, the
    step and which of its products it is. One recorded by hand made nothing."""
    if name not in objects:
        return []
    now, out = content_hash(objects[name]), []
    for called, record in _records(objects, environment):
        for k, step in enumerate(record.steps):
            if step.get('by_hand'):
                continue
            out += [(called, record, k, j) for j, made in enumerate(step['produced'])
                    if record.aliases.get(made['name'], made['name']) == name
                    and made['sha256'] == now]
    return out


def events_of(objects: Mapping[str, Any], environment: str, name: str, own: str = '',
              passed: frozenset[str] = frozenset()) -> set[str]:
    """The events an object is of.

    What a step made is of the events of what the step read, whatever event's derivation the step
    is in and whichever event lists the result as a source; a recording is of the event that lists
    it. One that several events list is of `own`, the event of the derivation that reads it, where
    that is among them.

    Parameters
    ----------
    objects : mapping
        The project.
    environment : str
        The environment's name.
    name : str
        The object.
    own : str, optional
        The event of the derivation that reads it.
    passed : frozenset of str
        The objects already followed.

    Returns
    -------
    set of str
        One for an object of one event, several for a combination or a recording several events
        list, none where nothing says.
    """
    if name in passed:
        return set()
    passed = passed | {name}
    found: set[str] = set()
    for _called, record, k, j in _makers(objects, environment, name)[-1:]:
        step = record.steps[k]
        roles = {each['name'] for each in step['reads'] if each.get('role')}
        for each in made_from(step, j):
            if each not in roles:
                found |= events_of(objects, environment, record.aliases.get(each, each),
                                   record.event, passed)
        found = found or {record.event}
    if found:
        return found
    behind = (getattr(objects, 'provenance', {}).get(name) or {}).get('source')
    listing = {event['name'] for event in getattr(objects.get(environment), 'events', ())
               if any(source['object'] == name for source in event['sources'])}
    if not listing and behind and behind in objects:
        return events_of(objects, environment, behind, own, passed)
    return {own} if own in listing else listing


def field_events_of(objects: Mapping[str, Any], environment: str, name: str) -> list[str]:
    """The events that list as a field record, or as one mapped to a component, what an object is,
    or what it was made from.

    Parameters
    ----------
    objects : mapping
        The project.
    environment : str
        The environment's name.
    name : str
        The object.

    Returns
    -------
    list of str
        In the order of the environment; empty for an object no field record is behind.
    """
    waiting, behind = [name], set()
    while waiting:
        each = waiting.pop()
        if each in behind:
            continue
        behind.add(each)
        for _called, record, k, j in _makers(objects, environment, each)[-1:]:
            waiting += [record.aliases.get(read, read) for read in made_from(record.steps[k], j)]
    return [event['name'] for event in getattr(objects.get(environment), 'events', ())
            if any(source['object'] in behind and (source['class'] == 'field' or 'mapped' in source)
                   for source in event['sources'])]


class EventMatrix(NamedTuple):
    """A current matrix of an event: its name, and the derivation that made it ('' for one that
    was listed as it is)."""

    name: str
    derivation: str


def current_matrices(objects: Mapping[str, Any], environment: str, event: str
                     ) -> list[EventMatrix]:
    """The matrices of one event that its work has come to: every set of spectral densities with
    cross terms that is of this event alone (`events_of`), that no later step made another matrix
    of the event from, and that rests on nothing made again since, in the order made."""
    held = [name for name, each in objects.items() if type(each).__name__ == 'Psd'
            and each.reference_dof is not None
            and any(a != b for a, b in zip(each.response_dof, each.reference_dof, strict=True))
            and events_of(objects, environment, name, event) == {event}]
    out, went_on = [], set()
    for name in held:
        made = _makers(objects, environment, name)
        for _called, record, k, j in made[-1:]:
            went_on |= {record.aliases.get(each, each)
                        for each in made_from(record.steps[k], j)}
        out.append(EventMatrix(name, made[-1][0] if made else ''))
    for _called, record in _records(objects, environment):
        for end in products(objects, record, Psd):
            if any(later in held for later, _step in end.after):
                went_on.add(end.name)
    return [each for each in out if each.name not in went_on and not stale_in(objects, each.name)]


__all__ = ['EventMatrix', 'current_matrices', 'events_of']
