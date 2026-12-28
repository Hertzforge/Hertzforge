"""Shocks marked in place on a record an environment lists as a source, or on one a derivation made.

A mark says where in a record an event is; what was measured stays as it was. The source is named
again as it is with its marks (`Environment.take_changed_source`), so that marking an event does not
hold up the derivation it is marked for. A step that read the record with the marks it had is still
to be done again, and what an issued revision rests on is left to say that it changed.

A record a derivation made, such as the copy Propose Shocks marked, stays the one its later steps
read when a person corrects its marks: the step says what they were and what they are."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

import numpy as np

from hertzforge.core.derivation import DerivationRecord, being_replayed, resting
from hertzforge.core.environment import Environment, content_hash
from hertzforge.core.ranges import digits
from hertzforge.core.wording import count_of

from . import acting
from .hand_edits import made_in

#: what each operation that marks a record in place is called in a step
WINDOW, REMOVED, DETECTED = TITLES = ('Mark Shock', 'Unmark Shock', 'Detect Shocks')


@contextmanager
def _named_again(project: Any, name: str) -> Iterator[list[tuple[str, str]]]:
    """Whatever changes the marks of this record in the body, the events that listed it as it was
    before list it as it is after, but for one an issue rests on, which is left as changed; gives
    (environment, event) of each, once the body is done. One left so is still the event's record
    when it is marked again: the last step of its marks read it as it is. One that changed other
    than by its marks is given too, where a step holds marks of it, and is left as changed."""
    lives = [(held, life) for held, life in project.items() if isinstance(life, Environment)]
    was = content_hash(project[name]) if lives else None
    held_by_an_issue = name in resting(project)
    marked = {(record.aliases.get(record.environment, record.environment), record.event):
              each['sha256'] for record in project.values() if isinstance(record, DerivationRecord)
              and not record.frozen for step in record.steps if marks_of(step) is not None
              for each in step['reads'] if record.aliases.get(each['name'], each['name']) == name}
    listed = [((held, event['name']), each['sha256']) for held, life in lives
              for event in life.events for each in event['sources'] if each['object'] == name]
    of = [at for at, sha256 in listed if sha256 == was or marked.get(at) == was]
    others = [at for at, _sha256 in listed if at in marked and at not in of]
    done: list[tuple[str, str]] = []
    yield done
    if not (of or others) or content_hash(project[name]) == was:
        return
    agent = acting.agent()
    by = 'person' if agent is None else {'by': 'agent', 'name': agent}
    for held, event in () if held_by_an_issue else of:
        project.take_changed_source(held, event, name, by)
    done += [*of, *others]


@contextmanager
def marking(project: Any, name: str, title: str, params: Mapping[str, Any]) -> Iterator[None]:
    """`_named_again`, and the open derivations of those events, and those that made the record,
    have the marks as a step: `title` names the operation, and `params` are what was stated for
    it."""
    before, was = _spans(project[name]), content_hash(project[name])
    made = made_in(project, name)
    with _named_again(project, name) as of:
        yield
    if made and (content_hash(project[name]) == was or being_replayed() is not None):
        made = {}
    for owner, record in list(project.items()):
        if not isinstance(record, DerivationRecord) or record.frozen:
            continue
        if owner in made:
            _step(project, owner, name, title, params, before, (made[owner], was))
        elif (record.aliases.get(record.environment, record.environment), record.event) in of:
            _step(project, owner, name, title, params, before)


def windows_said(history: Any) -> str:
    """The shocks marked on a record in words, by the record's clock: '2 shocks, 0 to 0.03 s and
    1.2 to 1.25 s'."""
    return _said(history, _spans(history))


def _said(history: Any, marks: Sequence[Sequence[float]]) -> str:
    origin = float(np.asarray(history.abscissa)[0])
    spans = [f'{digits(origin + start)} to {digits(origin + start + lasts)} s'
             for start, lasts in marks]
    more = f' and {len(spans) - 6} more' if len(spans) > 6 else ''
    return f'{count_of(len(spans), "shock")}, ' + _listed(spans[:6]) + more


def _listed(said: Sequence[str]) -> str:
    return ' and '.join(filter(None, [', '.join(said[:-1]), said[-1]]))


def _spans(history: Any) -> list[list[float]]:
    return [[each.start, each.duration] for each in history.shocks or ()]


def marks_of(step: Mapping[str, Any]) -> dict[str, Any] | None:
    """What a step of marks made by hand says of them: the `record`, and its `marks`, each a start
    and a duration; None for any other step, and one recorded before a step said them."""
    return next((each for each in step.get('quality') or () if 'marks' in each), None) \
        if step.get('by_hand') and step['operation'] in TITLES else None


def keep_as_made(project: Any, owner: str, step: Mapping[str, Any], k: int) -> None:
    """Put the marks step `k` of a derivation made by hand on its record as that is now, and have
    the step say it read that one: who marked it, what was stated and the marks stay as they were
    made. Refused where a mark is past the end of the record."""
    from hertzforge.core.shocks import Shock

    record, held = project[owner], marks_of(step)
    assert held is not None
    name = record.aliases.get(held['record'], held['record'])
    history = project[name]
    clock = np.asarray(history.abscissa)
    lasts = float(clock[-1] - clock[0])
    if any(start + duration > lasts * (1 + 1e-9) for start, duration in held['marks']):
        raise ValueError(f'{name} is {digits(lasts)} s long now, and a shock marked on it by hand '
                         f'ends after that ({_said(history, held["marks"])})')
    before, now = _spans(history), content_hash(history)
    with _named_again(project, name):
        history.shocks = tuple(Shock(*each) for each in held['marks'])
        project.record_setting(name, 'shocks', history.shocks)
    made = [entry['name'] for entry in step['produced']]
    said = f'{name}: {windows_said(history)}, ' + (
        'found by Detect Shocks' if step['operation'] == DETECTED else 'marked by hand')
    if made and before:
        said += f', in place of {_said(history, before)}'
    read: Any = {'name': name, 'label': getattr(history, 'source', None), 'sha256': now} \
        if made else name
    project.append_step(
        owner, step['stage'], step['operation'], dict(step['params']), dict(step['chosen']),
        [read], [name] if made else [], f'{said}. Kept as made where {name} changed.',
        by_hand=True, recorded_by=step['recorded_by'],
        quality=[{**held, 'record': name, 'marks_before': {'first': before, 'last': before}}])
    if k < len(record.steps) - 1:
        record.replace_step(k, step['recorded_by'])


def put_back(project: Any, step: Mapping[str, Any], first: bool) -> None:
    """The marks a record had before the step of them that is undone or, `first`, before the first
    of those it took the place of. Any other step, and a record marked again since, is left."""
    held = next((each for each in step.get('quality') or () if 'marks_before' in each), None)
    # what a derivation made is put back with its steps
    if held is None or step['produced'] or held['record'] not in project \
            or content_hash(project[held['record']]) != step['reads'][0]['sha256']:
        return
    mark_as(project, held['record'], held['marks_before']['first' if first else 'last'])


def mark_as(project: Any, name: str, marks: Sequence[Sequence[float]]) -> None:
    """Have a record marked with these, each a start and a duration, and no step say so."""
    from hertzforge.core.shocks import Shock

    with _named_again(project, name):
        project[name].shocks = tuple(Shock(*each) for each in marks)
        project.record_setting(name, 'shocks', project[name].shocks)


def _step(project: Any, owner: str, name: str, title: str, params: Mapping[str, Any],
          marks: list[list[float]], made: tuple[str, str] | None = None) -> None:
    """The marks of a record as they stand, as a step of a derivation recorded by hand, in place
    of the one that said it before: a record has one set of marks. `made` is, for a record the
    derivation itself made, the stage it was made at and its content before."""
    from .ops_environment import chosen_by

    record = project[owner]
    before = next((k for k, step in enumerate(record.steps) if step.get('by_hand')
                   and step['operation'] in TITLES and bool(step['produced']) == (made is not None)
                   and [record.aliases.get(each['name'], each['name']) for each in step['reads']]
                   == [name]), None)
    who = chosen_by(['it'], ['it'])['it']
    history = project[name]
    how = 'found by Detect Shocks' if title == DETECTED else 'marked by hand'
    old = None if before is None else record.steps[before]
    read: Any = name
    if made is not None:
        # corrected again, it is one step still, from what the first of them read
        if old is not None and old['produced'][0]['sha256'] != made[1]:
            old = None
        read = {'name': name, 'label': getattr(history, 'source', None),
                'sha256': made[1] if old is None else old['reads'][0]['sha256']}
    first = marks if old is None else next(
        (each['marks_before']['first'] for each in old.get('quality') or ()
         if 'marks_before' in each), marks)
    said = f'{name}: {windows_said(history)}, {how}' if history.shocks else \
        f'{name} has no shock marked on it now'
    if made is not None and first:
        said += f', in place of {_said(history, first)}'
    quality: dict[str, Any] = {'record': name, 'marks_before': {'first': first, 'last': marks},
                               'marks': _spans(history)}
    # named by its title and not its id: it says what was done to the record, and makes nothing
    project.append_step(
        owner, 'screen' if made is None else made[0], title, dict(params),
        chosen_by(params, params), [read], [] if made is None else [name], f'{said}.',
        by_hand=True, recorded_by=who, quality=[quality])
    if before is not None:
        record.replace_step(before, who)
