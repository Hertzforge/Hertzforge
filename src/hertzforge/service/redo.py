"""A step done again takes the place of the step it does again.

Running an operation a second time on what it read before is another try at the same work: its
product takes the name the first had, the first step goes to the record's history, and what was
made from the old product is stale until it is done again too. Without this every try left a copy
numbered (2), (3) in the project, and a finding of the first try stayed open beside the second's.

What an issued revision or another derivation rests on is never written over: the new product is
then another object, and only this record's step is replaced."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from hertzforge.core.derivation import (
    MARKING,
    SET_DURATION,
    DerivationRecord,
    _agent_s,
    _is_limit,
    _left_as_read,
    _same_work,
    marks_replaced,
    nothing_left,
    resting,
    sources_left,
    what_stands,
)
from hertzforge.core.environment import content_hash

from . import acting

#: params that say which thing an operation makes, and not how: a run with another value of one
#: makes something beside what the first run made
WHICH = frozenset({
    'records', 'more_records', 'record', 'dof', 'dofs', 'event', 'events', 'name', 'spectrum',
    'quantity', 'channel', 'channels', 'zone', 'test_record', 'geometry', 'form', 'spectra',
    'article_model', 'preset', 'states', 'axis'})
#: the operations whose `preset` or `form` is a setting of the one thing they make
_SETTINGS = {'preset': ('project.add_margin', 'project.damage_test_margin', SET_DURATION)}
SCREEN = 'project.screen_data'
#: an action on a finding is a step of its own, and Screen says which one it does again
_BY_THEMSELVES = ('project.apply_finding_action',)
#: the step being done again, where whoever runs the operation says which
_WHICH_STEP: ContextVar[int | None] = ContextVar('which_step', default=None)


#: whether whoever asked for an operation is asked first where it would replace a step
_ASKED_FIRST: ContextVar[bool] = ContextVar('asked_first', default=False)


def asking_first(asks: bool, call: Callable[..., Any], *args: Any) -> Any:
    """`call(*args)`, refused with the reason `replaces_step` before anything is done where
    `asks` and it would do a step of a derivation again."""
    token = _ASKED_FIRST.set(asks)
    try:
        return call(*args)
    finally:
        _ASKED_FIRST.reset(token)


def asks_first() -> bool:
    """Whether to ask before a step is replaced. Not where the request said which step it does
    again."""
    return _ASKED_FIRST.get() and _WHICH_STEP.get() is None


@contextmanager
def doing_again(number: int | None) -> Iterator[None]:
    """Have the step made inside take the place of this one, from 0; None, of none."""
    token = _WHICH_STEP.set(number)
    try:
        yield
    finally:
        _WHICH_STEP.reset(token)


def asked_again() -> int | None:
    """The step, from 0, that whoever runs the operation said it does again; None where nobody
    said."""
    return _WHICH_STEP.get()


@contextmanager
def in_place_of(project: Any, names: Iterable[str], alone: bool = False,
                was: Callable[[str], str] | None = None) -> Iterator[None]:
    """Let what is added under one of these names take the place of what has it, as a step's own
    work and no edit by hand; `alone`, the first object added takes the one name, but where `was`
    makes that name of the one the program gives now: it was named after its values then, and is
    named after the new ones."""
    before = project._remade, project._remade_alone, project._remade_was
    project._remade, project._remade_alone, project._remade_was = frozenset(names), alone, was
    try:
        yield
    finally:
        project._remade, project._remade_alone, project._remade_was = before


def named_with(old: Mapping[str, Any], new: Mapping[str, Any]) -> Callable[[str], str]:
    """What gives the name a step of the params `old` would have given its product, of the name it
    has with the params `new`: each number that changed, as it was."""
    changed = [(old[key], new[key]) for key in old if key in new and old[key] != new[key]
               and all(isinstance(each, (int, float)) and not isinstance(each, bool)
                       for each in (old[key], new[key]))]

    def was(name: str) -> str:
        for before, now in changed:
            for form in ('+g', 'g'):
                said, again = format(now, form), format(before, form)
                name, count = re.subn(rf'(?<![\w.+-]){re.escape(said)}(?![\w.])', again, name)
                if count:
                    break
        return name
    return was


def _current(steps: Sequence[Mapping[str, Any]], k: int) -> bool:
    """Whether what a step read is what the steps before it left."""
    last = {entry['name']: entry['sha256'] for step in steps[:k] for entry in step['produced']}
    return all(last.get(entry['name'], entry['sha256']) == entry['sha256']
               for entry in steps[k]['reads'])


def _same_thing(op_id: str, one: Mapping[str, Any], two: Mapping[str, Any]) -> bool:
    return all(one[key] == two[key] for key in WHICH
               if key in one and key in two and op_id not in _SETTINGS.get(key, ()))


def _states_anew(step: Mapping[str, Any], reads: Sequence[Mapping[str, Any]]) -> bool:
    """Whether a second run is another try at an edit in place and not one more on top of it: the
    first left all it read as it was, and only stated a value, or the second reads what it read."""
    def held(entries: Iterable[Mapping[str, Any]]) -> set[tuple[str, str]]:
        return {(entry['name'], entry['sha256']) for entry in entries}

    return all(_left_as_read(step, entry) for entry in step['produced']) or \
        held(reads) == held(step['reads'])


def step_done_again(project: Any, record: DerivationRecord, op_id: str, stage: str,
                    params: Mapping[str, Any], reads: Sequence[Mapping[str, Any]]) -> int | None:
    """The step, from 0, that a run of an operation does again; None for new work. An agent does
    its own steps again and leaves a person's standing beside its own."""
    steps = record.steps
    asked = _WHICH_STEP.get()
    if asked is not None and asked < len(steps) and steps[asked]['operation'] == op_id:
        return asked
    if op_id == SCREEN and reads:
        named = {entry['name'] for entry in reads}
        for k, step in enumerate(steps):
            if step['operation'] != SCREEN or step.get('by_hand'):
                continue
            left = sources_left(project, record, step)
            theirs = {record.aliases.get(each['name'], each['name']) for each in step['reads']
                      if each['name'] not in left}
            if theirs and theirs <= named:
                return k
        return _of_what_left(project, record, op_id, stage, params)
    if not reads or op_id in _BY_THEMSELVES:
        return None
    this = {'stage': stage, 'operation': op_id, 'reads': reads, 'produced': []}
    key = _same_work([*steps, this])
    wanted, names = key(this), {entry['name'] for entry in reads}
    # one whose marks a later step replaced keeps its place: this run is after that one
    marked = marks_replaced(steps) if op_id in MARKING else {}
    for k in reversed(range(len(steps))):
        step = steps[k]
        if step.get('by_hand') or step['operation'] != op_id or step['stage'] != stage \
                or k in marked:
            continue
        if acting.agent() is not None and not _agent_s(step):
            continue
        theirs = key(step)
        alike = theirs == wanted or _is_limit(this) and bool(set(theirs[-1]) & set(wanted[-1]))
        if not alike or not _same_thing(op_id, step['params'], params):
            continue
        in_place = names & {entry['name'] for entry in step['produced']}
        if in_place and _current(steps, k) and not _states_anew(step, reads):
            continue                    # a second edit in place goes on from the first
        return k
    stale = _stale_on(project, record, this, params, wanted)
    return stale if stale is not None else _of_what_left(project, record, op_id, stage, params)


def _stale_on(project: Any, record: DerivationRecord, this: Mapping[str, Any],
              params: Mapping[str, Any], wanted: tuple) -> int | None:
    """The stale check that a run is of: the last of the same operation whose data, by what each is
    called now that it was made again or replaced, is what this run reads. One that made something is
    told by that, and a later run of its work stands for it."""
    steps, key = record.steps, _same_work([*record.steps, this])
    for k, rests in reversed(list(enumerate(what_stands(project, record)))):
        step, now = steps[k], {each.name: each.now[0] for each in rests
                              if each.now is not None and each.now[0] != each.name}
        if not now or step['produced'] or step.get('by_hand') or step['operation'] != this['operation'] \
                or acting.agent() is not None and not _agent_s(step):
            continue
        reads = [{**entry, 'name': now.get(entry['name'], entry['name'])} for entry in step['reads']]
        held = {name: '\n'.join(now.get(each, each) for each in value.split('\n'))
                if isinstance(value, str) else value for name, value in step['params'].items()}
        if key({**step, 'reads': reads}) == wanted and _same_thing(this['operation'], held, params):
            return k
    return None


def _of_what_left(project: Any, record: DerivationRecord, op_id: str, stage: str,
                  params: Mapping[str, Any]) -> int | None:
    """The step of an operation all of whose data left the event, which a run on other data takes the
    place of; None where another step of the operation still has some, beside which it stands."""
    of = [k for k, step in enumerate(record.steps) if step['operation'] == op_id
          and step['stage'] == stage and not step.get('by_hand')
          and (acting.agent() is None or _agent_s(step))]
    if not of:
        return None
    stands = what_stands(project, record)
    if not all(nothing_left(record.steps[k], stands[k]) for k in of):
        return None
    return next((k for k in of if _same_thing(op_id, record.steps[k]['params'], params)), None)


def replaceable(project: Any, derivation: str, produced: Iterable[Mapping[str, Any]],
                read: Iterable[str]) -> dict[str, Any]:
    """{name: object} of these products of a derivation's steps that a step may write over: not
    what an issued revision or another derivation rests on, nor what the step reads."""
    kept = {name for held, other in project.items()
            if isinstance(other, DerivationRecord) and held != derivation
            for name in other.rests_on()} | set(resting(project)) | set(read)
    recorded = {(entry['name'], entry['sha256']) for step in project[derivation].steps
                for entry in step['produced']}
    return {entry['name']: project[entry['name']] for entry in produced
            if entry['name'] in project and entry['name'] not in kept
            # what somebody changed since is not a step's to write over
            and (entry['name'], content_hash(project[entry['name']])) in recorded}


class MadeAgain:
    """The products of a step being done again: while its operation runs they can be read, and
    what it adds under the name of one takes its place."""

    def __init__(self, project: Any, derivation: str, number: int,
                 reads: Sequence[Mapping[str, Any]], params: Mapping[str, Any]) -> None:
        self.project: Any = project
        steps = project[derivation].steps
        # the marks a later step put in place of its own are that step's
        since = {entry['name'] for k in set(marks_replaced(steps).get(number, {}).values())
                 for entry in steps[k]['produced']}
        self.held: dict[str, Any] = replaceable(
            project, derivation, (entry for entry in steps[number]['produced']
                                  if entry['name'] not in since),
            (entry['name'] for entry in reads))
        # a screened copy is named for its own record, so only another try at the same record has
        # the name the first had
        called = project[derivation].aliases
        first, now = ({called.get(entry['name'], entry['name']) for entry in each}
                      for each in (steps[number]['reads'], reads))
        self.alone: bool = len(steps[number]['produced']) == 1 and (
            steps[number]['operation'] != SCREEN or first == now)
        self.was: Callable[[str], str] = named_with(steps[number]['params'], params)

    def running(self) -> Any:
        """Free the names while the operation runs, and no longer."""
        return in_place_of(self.project, self.held, self.alone, self.was)

    def settle(self) -> None:
        """Remove what the operation made nothing in place of."""
        gone = [name for name, obj in self.held.items() if self.project.get(name) is obj]
        if gone:
            with self.project.journal_as(None):
                self.project.remove(*gone)
