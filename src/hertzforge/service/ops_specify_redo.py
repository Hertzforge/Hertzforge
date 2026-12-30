"""Doing steps of a derivation again, and taking them out: Bring Up to Date runs every stale step
and what rests on it from their own recorded values, Remove Step takes one out, and Undo Last Step
takes back the last. Each is a person's act, and the record keeps what stood before it
(`DerivationRecord.history`)."""

from __future__ import annotations

import copy
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from hertzforge.core.derivation import (
    LEFT,
    MARKING,
    TAKEN_OUT,
    DerivationRecord,
    OpenFinding,
    Rest,
    being_replayed,
    content_hash,
    kept_as_recorded,
    made_before,
    made_from,
    marked_again,
    nothing_left,
    open_findings,
    resting,
    resting_on,
    same_step,
    sources_added,
    what_stands,
)
from hertzforge.core.environment import CHANGED, CLASSES, MISSING, Environment
from hertzforge.core.reference_matrix import hold_recorded
from hertzforge.core.specify_findings import first_few
from hertzforge.core.wording import count_of

from . import acting, marked_sources, projects
from . import views as v
from .by_rules import by_rules
from .descriptors import Operation, Param
from .op_progress import Passed, naming, running_with
from .ops_environment import (
    DERIVATION,
    _done_again_by,
    _edited,
    _op_title,
    _operation,
    _params_of,
    _steps,
    became,
    core_refusals,
    run_operation,
)
from .protocol import ProtocolError, refused
from .redo import doing_again, in_place_of
from .sources_left import with_these, without
from .stale_together import KIND, STALE, together
from .whole_steps import all_whole

BRING, REMOVE, UNDO = ('project.bring_up_to_date', 'project.remove_derivation_step',
                       'project.undo_last_step')
ADD_SOURCE = 'project.add_environment_source'
REMOVE_SOURCE = 'project.remove_environment_source'
SCREEN, APPLY = 'project.screen_data', 'project.apply_finding_action'
#: whether what runs now is part of what is undone as one, which holds what there was before it
_IN_ONE: ContextVar[bool] = ContextVar('in_one_act', default=False)
AGAIN = 'Run again with its own recorded values to bring the derivation up to date'


def _a_persons(what: str) -> None:
    agent = acting.agent()
    if agent is not None:
        raise refused(f'{what} is a person\'s alone; agent "{agent}" may not', 'person_only')


def _of(project: Any, name: str) -> tuple[DerivationRecord, Environment | None, Any]:
    """An open record, its service life and its event, None for what is not there."""
    record = project[name]
    if record.frozen:
        raise refused(f'{name} was issued as revision {record.revision} and does not change; '
                      'start the next revision from it')
    life = project.get(record.aliases.get(record.environment, record.environment))
    life = life if isinstance(life, Environment) else None
    event = None if life is None else next(
        (each for each in life.events if each['name'] == record.event), None)
    return record, life, event


def out_of_date(project: Any, record: DerivationRecord, found: Sequence[OpenFinding]
                ) -> list[int]:
    """The steps, from 0, that bringing a derivation up to date runs again, in the order it runs
    them: every stale one and every one that rests on it, by what is open (`found`), each after
    what it is to read. What Screen applied is applied again by screening. One whose input's step
    was taken out has nothing to be run from, and neither has what rests on it (`left_out`)."""
    if record.frozen:
        return []
    steps, stands = record.steps, what_stands(project, record)
    stale = {k for each in found if each.kind in STALE
             for k in (each.steps or (() if each.step is None else (each.step,)))}
    rests = set(resting_on(project, record, stale, stands)) - _without_input(project, record, stands)
    screened = {entry['name'] for k in rests if steps[k]['operation'] == SCREEN
                for entry in steps[k]['produced']}
    replaced = marked_again(steps)
    return _in_order(stands, [
        k for k in sorted(rests) if k not in replaced and not (
            steps[k]['operation'] == APPLY
            and any(entry['name'] in screened for entry in steps[k]['reads']))])


def _in_order(stands: Sequence[Sequence[Rest]], numbers: Sequence[int]) -> list[int]:
    """These steps, each after those of them that make what it is to read."""
    out: list[int] = []
    left = list(numbers)
    while left:
        ready = next((k for k in left if not any(
            each.by in left and each.by != k for each in stands[k])), left[0])
        out.append(ready)
        left.remove(ready)
    return out


def _without_input(project: Any, record: DerivationRecord, stands: Sequence[Sequence[Rest]]
                   ) -> set[int]:
    """The steps with an input whose step was taken out, and those that rest on them."""
    out = {k for k, rests in enumerate(stands) if any(each.state == TAKEN_OUT for each in rests)}
    return set(resting_on(project, record, out, stands)) if out else set()


def not_done(project: Any, record: DerivationRecord, found: Sequence[OpenFinding]) -> set[str]:
    """The stages with a step that is to be done again: a stale one, one that rests on it, or one
    whose input's step was taken out. None of them is done."""
    if record.frozen:
        return set()
    steps = record.steps
    return {steps[k]['stage'] for k in {
        *out_of_date(project, record, found),
        *_without_input(project, record, what_stands(project, record))}}


def left_out(project: Any, record: DerivationRecord) -> list[str]:
    """In words, each step that bringing up to date does not run since its input's step was taken
    out."""
    steps = record.steps
    return [f'step {k + 1}, {_op_title(steps[k]["operation"])}, rests on '
            + ' and '.join(dict.fromkeys(gone)) + ', whose step was taken out: do it again from '
            'something else, or take it out too'
            for k, rests in enumerate(what_stands(project, record))
            if (gone := [each.name for each in rests if each.state == TAKEN_OUT])]


def _called(step: Mapping[str, Any]) -> str:
    """The title of a step, and that its marks are kept where they were made by hand."""
    return _op_title(step['operation']) + (
        ', kept as made by hand' if marked_sources.marks_of(step) else '')


def to_run(project: Any, record: DerivationRecord, found: Sequence[OpenFinding]
           ) -> list[list[str]]:
    """A row for each step `out_of_date` gives: its number, its title, and why it cannot be run
    by itself, blank where it can."""
    steps, runs = record.steps, out_of_date(project, record, found)
    missing = {**_not_there(project, record, runs), **{
        k: f'{why[0].upper()}{why[1:]}. {todo[0].upper()}{todo[1:]}'
        for k, (why, todo, _remove) in _not_by_rule(project, record, runs).items()}}
    return [[str(k + 1), _called(steps[k]), missing.get(k) or (
        '' if marked_sources.marks_of(steps[k]) else _done_again_by(project, steps[k])[1])]
        for k in runs]


def _not_by_rule(project: Any, record: DerivationRecord, runs: Sequence[int]
                 ) -> dict[int, tuple[str, str, bool]]:
    """{step: (why, what the person does, whether that is to remove it)} of each of these that no
    rule can run on the sources the event has now: all it read left the event, a person did it by
    hand on one that did, or what is left is too few for what a person chose."""
    if not runs:
        return {}
    out, stands, steps = {}, what_stands(project, record), record.steps
    event = _of_event(project, record)
    sources = [] if event is None else [each['object'] for each in event['sources']]
    lost = [k for k in runs if nothing_left(steps[k], stands[k])]
    # where nothing goes on without them, the steps are done again on something else, and kept
    other = any(k not in lost and steps[k]['produced'] for k in runs)
    # what the others of a chain are made from
    first = [k for k in lost if not any(each.by in lost and each.by != k for each in stands[k])]
    begin = f'do step{"s" * (len(first) > 1)} {" and ".join(str(k + 1) for k in first)} again from '
    for k in runs:
        of = list(dict.fromkeys(name for each in stands[k] for name in each.of))
        if not of:
            continue
        said, one = first_few(of, 'sources'), len(of) == 1
        if k in lost and not sources:
            out[k] = (f'{said}, all it read, left the event, which has no source now',
                      f'add a source to the event, and {begin}it', False)
        elif k in lost and not other:
            out[k] = (f'{said}, all it read, left the event',
                      f'{begin}a source the event has', False)
        elif k in lost:
            out[k] = (f'{said}, all it read, left the event', f'remove step {k + 1}', True)
        elif not marked_sources.marks_of(steps[k]) and _done_again_by(project, steps[k])[1]:
            out[k] = (f'it was recorded by hand on {said}, which left the event',
                      (f'remove step {k + 1}, and record it again without '
                       f'{"it" if one else "them"} if it is still so'), True)
        elif _no_scatter(steps[k], stands[k]):
            out[k] = ((f'{said} left the event, and the one record left has no scatter for the '
                       'tolerance limit that was chosen'),
                      (f'do step {k + 1} again with a standard deviation stated, or with another '
                       'statistic'), False)
    return out


def _of_event(project: Any, record: DerivationRecord) -> Mapping[str, Any] | None:
    life = project.get(record.aliases.get(record.environment, record.environment))
    return next((each for each in life.events if each['name'] == record.event), None) \
        if isinstance(life, Environment) else None


def _no_scatter(step: Mapping[str, Any], rests: Sequence[Rest]) -> bool:
    """Whether a tolerance limit a person chose has one record left, and no scatter stated."""
    from .ops_specify_random import COMBINE

    params = step['params']
    if step['operation'] != COMBINE or params.get('statistic') != 'tolerance' \
            or params.get('sigma_db') or step['chosen'].get('statistic', {}).get('by') == 'default':
        return False
    held, _of = _without_left(step, rests)
    return not held.get('more') and len(str(held.get('records', '')).split(',')) == 1 \
        and '-' not in str(held.get('records', ''))


def _without_left(step: Mapping[str, Any], rests: Sequence[Rest]) -> tuple[dict[str, Any], list[str]]:
    """The params of a step without what left the event, and the sources that did."""
    gone = [each for each in rests if each.state == LEFT]
    return without(step['params'], [each.name for each in gone]), \
        list(dict.fromkeys(name for each in gone for name in each.of))


def _to_read_too(project: Any, record: DerivationRecord, k: int) -> dict[str, Mapping[str, Any]]:
    """{object: what the event says of its source} of what step `k` is to read beside what it read:
    each source added to the event since it ran, as the steps before it leave that, where its
    operation takes one and no other step of the same operation has it."""
    from .ops_specify_flow import _measured  # it reads this module

    step = record.steps[k]
    added = sources_added(project, record, _of_event(project, record)).get(k, ())
    name = next((name for name, obj in project.items() if obj is record), '')
    if not added or not name:
        return {}
    elsewhere = {entry['name'] for j, other in enumerate(record.steps) if j != k
                 and (other['stage'], other['operation']) == (step['stage'], step['operation'])
                 for entry in other['reads']}
    held = [each for each in became(project, name) if each[1]['object'] in added]
    kinds = _params_of(step['operation'])['source'].kinds
    said = {name: source for made, source, _step in held for name in (source['object'], made)}
    return {each: said[each] for each in _measured(
        project, name, kinds, step['operation'], held, CLASSES) if each not in elsewhere}


def listed_findings(project: Any, record: DerivationRecord, found: Sequence[OpenFinding]
                    ) -> tuple[list[OpenFinding], list[OpenFinding]]:
    """The open findings as a person is shown them, everywhere they are: the stale ones as one
    (`together`), which says to bring them up to date only where that can be done, and what to do
    first where it cannot."""
    shown, held = together(found, out_of_date(project, record, found))
    if record.frozen or not any(each.kind == KIND or each.kind in STALE for each in shown):
        return shown, held
    waits = _not_by_rule(project, record, out_of_date(project, record, found))
    if not waits:
        return shown, held
    action = _said_of(waits) + ', then bring everything up to date'
    return [each._replace(action=action) if each.kind == KIND or each.kind in STALE
            and each.step in waits else each for each in shown], held


def _said_of(waits: Mapping[int, tuple[str, str, bool]]) -> str:
    """What the person does of the steps no rule can run (`_not_by_rule`), and why, each thing
    once."""
    said = '; '.join(f'{todo}, since {why}' for why, todo in dict.fromkeys(
        (why, todo) for why, todo, _remove in waits.values()))
    return said[0].upper() + said[1:]


def removals(project: Any, name: str, record: DerivationRecord, found: Sequence[OpenFinding],
             each: OpenFinding) -> list[dict[str, Any]]:
    """What a screen offers, as `offers_of` does, beside a finding of steps no rule can run on the
    sources left: to remove each that has nothing left to be of. The last goes first, so the
    numbers said of the others hold."""
    if record.frozen or each.kind != KIND and each.kind not in STALE:
        return []
    of = set(each.steps or (() if each.step is None else (each.step,)))
    return [{'label': f'Remove step {k + 1}, {_op_title(record.steps[k]["operation"])}',
             'operation': REMOVE, 'params': {'derivation': name, 'step': k + 1}}
            for k, (_why, _todo, remove) in sorted(_not_by_rule(
                project, record, out_of_date(project, record, found)).items(), reverse=True)
            if remove and k in of]


def adds_source(project: Any, record: DerivationRecord, each: OpenFinding) -> list[dict[str, Any]]:
    """The form that adds a source, as `opens_of` gives it, beside a finding of steps whose every
    source left an event that has none now; beside a source that is not in the project, the one
    that takes it out of the event."""
    event = _of_event(project, record)
    if each.kind == 'source_missing' and event is not None and not record.frozen:
        return [{'label': _op_title(REMOVE_SOURCE), 'operation': REMOVE_SOURCE,
                 'stage': 'sources', 'params': {'environment': record.aliases.get(record.environment,
                                                              record.environment),
                            'event': record.event, 'name': each.about}}]
    if record.frozen or event is None or event['sources'] or each.kind != KIND \
            and each.kind not in STALE:
        return []
    return [{'label': _op_title(ADD_SOURCE), 'operation': ADD_SOURCE, 'stage': 'sources',
             'params': {'environment': record.aliases.get(record.environment, record.environment),
                        'event': record.event}}]


def _not_there(project: Any, record: DerivationRecord, runs: Sequence[int]) -> dict[int, str]:
    """{step: why it cannot be run, in words}, of each of these that reads what is not in the
    project any more and what none of the others makes again."""
    if not runs:
        return {}
    out, stands = {}, what_stands(project, record)
    for k in runs:
        for each in stands[k]:
            if each.state == LEFT:
                continue                        # it is run again without it
            read = each.name if each.now is None else each.now[0]
            called = record.aliases.get(read, read)
            if called not in project and each.by is not None and each.by not in runs:
                out[k] = (f'It reads {called}, which is not in the project any more: do step '
                          f'{each.by + 1} again, which made it')
    return out


def accepting(project: Any, record: DerivationRecord, found: Sequence[OpenFinding],
              each: OpenFinding) -> tuple[bool, str]:
    """Whether a screen offers to accept a finding by name, and why not in words. Steps that rest on
    what changed are brought up to date by one press where the program can run each of them, so
    accepting that they stay as they are is offered only where it cannot."""
    if each.kind == KIND and each.accepts and all(
            not by_hand for _number, _title, by_hand in to_run(project, record, found)):
        return False, ('Accept is not offered: Bring Up to Date runs these steps again, which settles '
                       'it.')
    return each.accepts, each.why_not


def _sources_as_they_are(project: Any, record: DerivationRecord, life: Environment) -> list[str]:
    """Take each source of the event that changed as it is now, all said of it kept, but for one a
    person kept as it was recorded."""
    of = record.aliases.get(record.environment, record.environment)
    states = {name: state for (_event, name), state
              in life.source_states(project, record.event).items()}
    gone = [name for name, state in states.items() if state == MISSING]
    if gone:
        raise refused(f'{" and ".join(gone)}, a source of {record.event}, is not in the project: '
                      'import it again under that name, or take it out with Remove Source')
    changed = [name for name, state in states.items() if state == CHANGED
               and not kept_as_recorded(project, record, name)]
    for name in changed:
        project.take_changed_source(of, record.event, name)
    return changed


class _Before:
    """What the steps of a derivation had made, and what its event said of its sources, before it
    was brought up to date: kept while the project is open, and until a step is recorded, so that
    it is undone as the one act it was."""

    #: whether this is of bringing it up to date, or of one press of another operation
    brought: bool = True
    #: the title of the step taken out, where it is of Remove Step
    removed: str = ''

    def __init__(self, project: Any, record: DerivationRecord, life: Environment | None) -> None:
        self.objects: dict[str, Any] = {
            entry['name']: project[entry['name']] for step in record.steps
            for entry in step['produced'] if entry['name'] in project}
        self.was: dict[str, str] = {
            name: content_hash(obj) for name, obj in self.objects.items()}
        self.sources: dict[str, Any] = {} if life is None else {
            each['object']: copy.deepcopy(each) for each in next(
                (event['sources'] for event in life.events if event['name'] == record.event), ())}
        #: how each was made and what it is linked to, as `_restored` puts an object back
        self.provenance: dict[str, Any] = {name: copy.deepcopy(project.provenance[name])
                                           for name in self.objects if name in project.provenance}
        self.made_from: dict[str, Any] = {name: copy.deepcopy(project.made_from[name])
                                          for name in self.objects if name in project.made_from}
        self.taken: list[str] = []
        self.after: tuple[int, int] = (0, 0)
        self.left: dict[str, str] = {}
        #: {source: the marks made on it by hand} that went with a step taken out
        self.marks: dict[str, Any] = {}

    def hold(self, project: Any, names: Sequence[str]) -> None:
        """Hold a copy of each of these sources too, whose marks are to be put on it again."""
        for name in names:
            if name in project:
                self.objects[name] = copy.deepcopy(project[name])
                self.was[name] = content_hash(self.objects[name])
                for mine, theirs in ((self.provenance, project.provenance),
                                     (self.made_from, project.made_from)):
                    if name in theirs:
                        mine[name] = copy.deepcopy(theirs[name])

    def keep(self, project: Any, name: str, record: DerivationRecord, taken: list[str]) -> None:
        self.taken, self.after = taken, (len(record.steps), len(_of_steps(record)))
        self.left = {entry['name']: content_hash(project[entry['name']]) for step in record.steps
                     for entry in step['produced'] if entry['name'] in project}
        self.objects = {held: obj for held, obj in self.objects.items()
                        if project.get(held) is not obj}
        project._before_brought = {**project._before_brought, name: self}

    def __getitem__(self, name: str) -> Any:
        return self.objects[name]

    def object_group_of(self, name: str) -> tuple[str, ...]:
        """None: the links of an object that is put back are the project's own."""
        return ()

    def renamed(self, old: str, new: str) -> _Before:
        """The same with an object of the project renamed (`Project.rename`); this one is left as
        it is, for a rename that is refused."""
        def follow(held: Mapping[str, Any]) -> dict[str, Any]:
            return {new if name == old else name: each for name, each in held.items()}

        out = copy.copy(self)
        out.objects, out.was, out.left, out.provenance, out.made_from = map(follow, (
            self.objects, self.was, self.left, self.provenance, self.made_from))
        out.sources = {name: {**each, 'object': name} for name, each in follow(self.sources).items()}
        out.marks = follow(self.marks)
        out.taken = [new if name == old else name for name in self.taken]
        return out

    @property
    def _called(self) -> str:
        return 'bringing the derivation up to date' if self.brought else 'what was done last'

    def is_last(self, record: DerivationRecord) -> bool:
        return self.after == (len(record.steps), len(_of_steps(record)))

    def restore(self, project: Any, record: DerivationRecord, gone: Sequence[Mapping[str, Any]]
                ) -> None:
        """Put every object and source back, or refuse where one was changed since."""
        for held, digits in self.left.items():
            if held not in project:
                raise refused(f'{held} is not in the project any more, and '
                              f'{self._called} made it, so that is not undone. Nothing was changed')
            if content_hash(project[held]) != digits:
                raise refused(f'{held} was changed after {self._called}, so that is not undone. '
                              'Nothing was changed')
        for held, obj in self.objects.items():
            if content_hash(obj) != self.was[held]:
                raise refused(f'{held} as it was before is not held any more, so '
                              f'{self._called} is not undone. Nothing was changed')
            with in_place_of(project, [held]), project.journal_as(
                    f'# {held!r} as it was before {self._called} is not replayable'):
                project[held] = obj
            for mine, theirs in ((self.provenance, project.provenance),
                                 (self.made_from, project.made_from)):
                if held in mine:
                    theirs[held] = copy.deepcopy(mine[held])
        _products_gone(project, record, gone)
        of = record.aliases.get(record.environment, record.environment)
        for source in self.taken:
            _edited(project, of, 'put_back_source', record.event, self.sources[source])


def _of_steps(record: DerivationRecord) -> list[dict[str, Any]]:
    """What the history holds of steps, and not of acceptances."""
    return [each for each in record.history if 'step' in each]


@contextmanager
def one_act(project: Any, name: str) -> Iterator[None]:
    """Have what one press does to a derivation, however many steps it makes or makes again, be
    undone as one, from what the steps had made before, which is held while the project is open."""
    if not name or being_replayed() is not None or _IN_ONE.get() or project[name].frozen:
        yield
        return
    record, life, _event = _of(project, name)
    held, start, steps = _Before(project, record, life), len(record.history), len(record.steps)
    held.brought = False
    token = _IN_ONE.set(True)
    try:
        yield
    finally:
        _IN_ONE.reset(token)
    if len(record.history) - start + len(record.steps) - steps > 1:
        _edited(project, name, 'as_one_act', start, one_press=True)
    held.keep(project, name, record, [])


def bring_up_to_date(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.bring_up_to_date`: the steps out of date run in order, each once; without `keep`,
    which they are."""
    _a_persons('bringing a derivation up to date')
    name = params['derivation']
    record, life, event = _of(project, name)

    def found() -> list[OpenFinding]:
        return open_findings(project, record, life, event)

    if not params.get('keep', True):
        return _foreseen(project, name, record, found())
    first = out_of_date(project, record, found())
    if waits := _not_by_rule(project, record, first):
        raise refused(f'{_said_of(waits)}, then bring everything up to date. Nothing was changed')
    gone = {k: _without_left(record.steps[k], rests)[1]
            for k, rests in enumerate(what_stands(project, record)) if k in first}
    came = sources_added(project, record, event)
    held = _Before(project, record, life)
    taken = [] if life is None or event is None else _sources_as_they_are(project, record, life)
    if not first and not taken:
        out = left_out(project, record)
        if out:
            raise refused(f'nothing of {name} is run again by itself: {"; ".join(out)}')
        raise refused(f'every step of {name} is up to date; there is nothing to run')
    start = len(record.history)
    before, ran = record.steps, []
    # what it says it will run, once each: what is stale after that is said, and not run again
    runs = first or out_of_date(project, record, found())
    # marks a person made on a source itself come first: every other step reads it with them
    sources = [k for k in runs if marked_sources.marks_of(before[k]) and not before[k]['produced']]
    held.hold(project, [record.aliases.get(each['name'], each['name'])
                        for k in sources for each in before[k]['reads']])
    runs = sources + [k for k in runs if k not in sources]
    bar, token = Passed(len(runs)), _IN_ONE.set(True)
    try:
        for number, k in enumerate(runs):
            with naming(f'Step {k + 1}, {_op_title(before[k]["operation"])}'):
                bar.at(number)
                made = running_with(bar.within, _brought, project, name, record, before[k], k)
            if made is not None:
                ran.append((k, before[k], made))
        bar.at(len(runs))
    finally:
        _IN_ONE.reset(token)
    numbers = out_of_date(project, record, found())
    if len(record.history) > start:
        _edited(project, name, 'as_one_act', start)
    held.keep(project, name, record, taken)
    said = [v.row('Sources taken as they are now', ', '.join(taken), None, 'info')] if taken else []
    if left := list(dict.fromkeys(name for names in gone.values() for name in names)):
        without_it = [str(k + 1) for k, names in gone.items() if names]
        said.append(v.row('Sources left out', f'{" and ".join(left)} left the event: '
                          f'step{"s" * (len(without_it) > 1)} {", ".join(sorted(without_it, key=int))} '
                          f'ran again without {"it" if len(left) == 1 else "them"}', None, 'info'))
    if came:
        # what no step could take is still said by its own finding
        steps_of = {source: [str(k + 1) for k, _was, made in ran if source in _behind(record, made)]
                    for source in dict.fromkeys(each for names in came.values() for each in names)}
        said += [v.row('Sources read now', f'{source} was added to the event: step'
                       f'{"s" * (len(of) > 1)} {", ".join(of)} ran again with it', None, 'info')
                 for source, of in steps_of.items() if of]
    not_run = left_out(project, record)
    steps = record.steps
    if numbers:
        why = '; '.join(each.words for each in found() if each.kind in STALE)
        many = len(numbers) > 1
        not_run.append(' and '.join(f'step {k + 1}, {_op_title(steps[k]["operation"])},'
                                    for k in numbers)
                       + f' still {"rest" if many else "rests"} on what has changed, and '
                       f'{"each" if many else "it"} is run once at most: {why}. Do '
                       f'{"them" if many else "it"} again, or take {"them" if many else "it"} out')
    rows = _as_they_stand(steps, ran)
    said += [v.row('Not brought up to date', each, None, 'warn') for each in not_run]
    return [v.reading(name, [v.row('Steps run again', str(len(rows)), None, 'info'), *said]),
            v.table('Run again', ('Step', 'Operation', 'Made'), rows), _steps(name, record)]


def _behind(record: DerivationRecord, step: Mapping[str, Any]) -> set[str]:
    """What a step read, and what that was made of, by name."""
    came = {(entry['name'], entry['sha256']): [
        (read['name'], read['sha256']) for read in each['reads'] if read['name'] in made_from(each, i)]
        for each in record.steps for i, entry in enumerate(each['produced'])}
    out: set[tuple[str, str]] = set()
    waiting = [(entry['name'], entry['sha256']) for entry in step['reads']]
    while waiting:
        each = waiting.pop()
        if each not in out:
            out.add(each)
            waiting += came.get(each, ())
    return {name for name, _sha256 in out}


def _as_they_stand(steps: Sequence[Mapping[str, Any]],
                   ran: Sequence[tuple[int, Mapping[str, Any], Mapping[str, Any]]]
                   ) -> list[list[str]]:
    """A row for each step run again, by the number and the names the record has for it when all
    are done: a step may come to stand after others, and its product takes the name of what it was
    made from then. `ran` is where each stood, the step it was and the step it was made."""
    places = []
    for k, was, made in ran:
        kept = ('operation', 'at', 'produced')
        there = [j for j, step in enumerate(steps) if all(step[key] == made[key] for key in kept)]
        places.append((min(there, key=lambda j: abs(j - k)) if there else k, was, made))
    return [[str(k + 1), _called(was),
             ', '.join(entry['name'] for entry in made['produced'])]
            for k, was, made in sorted(places, key=lambda each: each[0])]


def _foreseen(project: Any, name: str, record: DerivationRecord, found: Sequence[OpenFinding]
              ) -> list[dict]:
    """What bringing a derivation up to date would run, before it runs."""
    rows = to_run(project, record, found)
    by_hand = [row for row in rows if row[2]]
    said = [v.row('Not brought up to date', each, None, 'warn')
            for each in left_out(project, record)]
    if by_hand:
        said.append(v.row('Stops it', '; '.join(f'step {k}, {title}: {why}'
                                                for k, title, why in by_hand), None, 'fail'))
    return [v.reading(name, [
        v.row('Steps to run again', str(len(rows)), None, 'info' if rows else 'pass'), *said]),
        v.table('What bringing it up to date runs', ('Step', 'Operation', 'Not by itself'), rows)]


def _preview_reads(project: Any, scratch: Any, params: dict[str, Any]) -> None:
    """A preview runs nothing, and says of the whole project what it would run."""
    params['keep'] = False
    for name, obj in project.items():
        if name not in scratch:
            scratch.add(name, obj)


def _brought(project: Any, name: str, record: DerivationRecord, step: Mapping[str, Any], k: int
             ) -> dict[str, Any] | None:
    """Run one step again, and the step as the record then has it; None where it is not in the
    record as it was: screening again took it out with what it was about, or what it reads was made
    again the same, which leaves it as it stands."""
    title = _op_title(step['operation'])
    marked = marked_sources.marks_of(step)
    op_id, why = _done_again_by(project, step)
    if marked is None and (why or step.get('by_hand')):
        raise refused(f'step {k + 1}, {title}, was recorded by hand and is not run by '
                      'itself: do it again, or remove it, and bring the rest up to date then. '
                      'Nothing was changed')
    now = next((j for j, each in enumerate(record.steps) if same_step(each, step)), None)
    if now is None:
        return None
    rests = what_stands(project, record)[now]
    left = _without_left(step, rests)[1]
    reads = [(each.name if each.now is None else each.now[0], each.by)
             for each in rests if each.state != LEFT]
    gone = [(record.aliases.get(each, each), made) for each, made in reads
            if record.aliases.get(each, each) not in project]
    if gone:
        called, made = gone[0]
        raise refused(f'step {k + 1}, {title}, reads {called}, which is not in the project '
                      'any more: ' + ('import it again under that name' if made is None else
                                      f'do step {made + 1} again, which made it')
                      + ', and bring the rest up to date then. Nothing was changed')
    if marked is not None:
        # what a person marked is not run again: it is put on the record as that is now
        try:
            marked_sources.keep_as_made(project, name, step, now)
        except ValueError as error:
            raise refused(f'step {k + 1}, {title}, was made by hand and cannot be kept as it is: '
                          f'{error}. Mark it again, or remove the step. Nothing was changed'
                          ) from error
        return next(each for each in reversed(record.steps) if marked_sources.marks_of(each)
                    and each['reads'][0]['name'] == record.aliases.get(
                        marked['record'], marked['record']))
    before_its_own(project, record, step, now, title)
    held = len(record.history)
    try:
        why = AGAIN if not left else f'{AGAIN}, without {" and ".join(left)}, which left the event'
        if new := [each['object'] for each in _to_read_too(project, record, now).values()]:
            why = f'{why}, with {" and ".join(dict.fromkeys(new))}, added to the event since'
        with doing_again(now), by_rules(why, step['chosen']):
            _run_again(project, name, record, op_id, step, now)
    except ProtocolError as error:
        raise refused(f'step {k + 1}, {title}, cannot be run again as it was recorded: '
                      f'{error}. Nothing was changed') from error
    # Screen puts its copy in place by itself, and may take out steps about the last one after it
    done = next((each for each in record.history[held:] if each['what'] == 'done_again'
                 and each['step']['operation'] == step['operation']), None)
    steps = record.steps
    return steps[min(now if done is None else done['place'] - 1, len(steps) - 1)]


def before_its_own(project: Any, record: DerivationRecord, step: Mapping[str, Any], k: int,
                    title: str) -> None:
    """Put what a step changes in place back as the step read it, where the project has it as the
    step or one after it left it: run on its own result, a step would do its work twice."""
    read = {entry['name']: entry['sha256'] for entry in step['reads']}
    since: dict[str, set[str]] = {}
    for each in record.steps[k:]:
        for entry in each['produced']:
            since.setdefault(entry['name'], set()).add(entry['sha256'])
    # what it is to read may be another object now, which it has not worked on yet
    now = {each.name: each.now for each in what_stands(project, record)[k] if each.now}
    own = []
    for entry in step['produced']:
        if entry['name'] in now and now[entry['name']][0] != entry['name']:
            continue
        there = project.get(record.aliases.get(entry['name'], entry['name']))
        if entry['name'] in read and there is not None and (
                digits := content_hash(there)) in since[entry['name']] and digits != read[entry['name']]:
            own.append(entry['name'])
    if not own:
        return
    try:
        _restored(project, _made_before(project, record, {
            name: digits if name in now and (digits := now[name][1]) not in since[name]
            else read[name]
            for name in own}, k))
    except ProtocolError as error:
        raise refused(f'step {k + 1}, {title}, changed {" and ".join(own)} in place, and run on '
                      f'its own result it would do so twice: {error}. Nothing was changed'
                      ) from error


def current_params(project: Any, record: DerivationRecord, step: Mapping[str, Any],
                   at: int | None = None) -> dict[str, Any]:
    """The params a step was run with, each object it read by the name of what stands for it now
    (`what_stands`), without what left the event: of step `at` of the record, or of one the
    history holds."""
    called, params = {}, step['params']
    if at is not None:
        rests = what_stands(project, record)[at]
        stands = {each.name: each.now for each in rests if each.state != LEFT}
        params = _without_left(step, rests)[0]
    else:
        stands = {entry['name']: record.replaced(entry['name'], entry['sha256'])
                  for entry in step['reads']}
    for held, now in stands.items():
        name = held if now is None else now[0]
        called[held] = record.aliases.get(name, name)
    out = {}
    # a damage-weighted sum of before its hold was a figure keeps the 3 dB it was held at
    for key, value in {**params, **hold_recorded(params)}.items():
        if isinstance(value, str) and value:
            value = '\n'.join(called.get(line.strip(), line) for line in value.split('\n'))
        out[key] = value
    return out


def _run_again(project: Any, name: str, record: DerivationRecord, op_id: str,
               step: Mapping[str, Any], at: int | None = None) -> None:
    op = _operation(op_id)
    known = {param.name for param in op.params}
    given = {key: value for key, value in current_params(project, record, step, at).items()
             if key in known}
    new = {} if at is None else _to_read_too(project, record, at)
    if new:
        given = with_these(given, new)
    values = op.resolve({**given, 'derivation': name},
                        objects={each: projects.kind_of(obj) for each, obj in project.items()})
    # a hold its step was made with and does not name, nobody chose
    values = values.unsent_all(hold_recorded(step['params']).keys() - step['params'].keys())
    if at is not None and (new or any(each.state == LEFT for each in what_stands(project, record)[at])):
        # of other sources than it was, what nobody chose is worked out as it is the first time
        values = values.unsent_all([key for key, each in step['chosen'].items()
                                    if each.get('by') == 'default'])
    op.run(project, values)


def _products_gone(project: Any, record: DerivationRecord, gone: Sequence[Mapping[str, Any]]
                   ) -> list[str]:
    """Remove what only these steps, which the record has no more, made; but for what an issued
    revision or another derivation rests on, and what was changed since."""
    kept = set(resting(project)) | {
        name for other in project.values() if isinstance(other, DerivationRecord)
        and other is not record for name in other.rests_on()}
    kept |= {entry['name'] for step in record.steps
             for entry in step['produced']}
    # what they began from, and not what one of them made for the next
    started: set[str] = set()
    made: set[str] = set()
    for step in gone:
        started |= {entry['name'] for entry in step['reads']} - made
        made |= {entry['name'] for entry in step['produced']}
    names = [name for name, digits in dict.fromkeys(
        (entry['name'], entry['sha256']) for step in gone for entry in step['produced'])
        if name in project and name not in kept | started
        and content_hash(project[name]) == digits]
    if names:
        project.remove(*names)
    return names


def _number(record: DerivationRecord, number: int) -> int:
    if not 1 <= number <= len(record.steps):
        raise refused(f'the derivation has {len(record.steps)} '
                      f'step{"s" * (len(record.steps) != 1)}, and no step {number}')
    return number - 1


def _made_before(project: Any, record: DerivationRecord, wanted: Mapping[str, str], k: int
                 ) -> dict[str, Any]:
    """The arguments of `_restored` for each of these objects, {name: hash}, as they were before
    step `k`: found before anything is changed."""
    out = {}
    for name, digits in wanted.items():
        try:
            out |= made_before(project, record, [(name, digits)], run_operation)
        except ValueError as error:
            raise refused(f'{name} was changed by step {k + 1}, and what it was before '
                          f'cannot be made again from the record ({error}). Do the step again '
                          'with other values instead') from error
    return out


def _restored(project: Any, found: Mapping[str, tuple[Any, str]]) -> None:
    """Put objects back in the project as they were made again, with how each was made and what it
    is linked to."""
    for name, (holder, called) in found.items():
        if holder is project:
            continue
        with core_refusals(), in_place_of(project, [name]):
            project[name] = holder[called]
        if called in holder.provenance:
            project.provenance[name] = copy.deepcopy(holder.provenance[called])
        if called in holder.made_from:
            project.made_from[name] = copy.deepcopy(holder.made_from[called])
        there = [each for each in holder.object_group_of(called) or ()
                 if each != called and each in project]
        if there and not project.object_group_of(name):
            project.link(name, *there)


def _put_back(project: Any, record: DerivationRecord, k: int) -> None:
    """Each object step `k` changed in place, as it was when the step read it."""
    step = record.steps[k]
    read = {entry['name']: entry['sha256'] for entry in step['reads']}
    if step['operation'] in MARKING:
        # the marks it put in place of an earlier step's
        read |= {entry['name']: entry['sha256'] for each in record.steps[:k]
                 if each['operation'] in MARKING for entry in each['produced']}
    # a source that left the event and the project has nothing to be put back in
    gone = {each.name for each in what_stands(project, record)[k] if each.state == LEFT
            and record.aliases.get(each.name, each.name) not in project}
    _restored(project, _made_before(project, record, {
        entry['name']: read[entry['name']] for entry in step['produced']
        if entry['name'] in read and entry['name'] not in gone}, k))


def remove_step(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.remove_derivation_step`."""
    _a_persons('removing a step')
    name, by = params['derivation'], params['by'].strip()
    record, life, _event = _of(project, name)
    k = _number(record, params['step'])
    step, held = record.steps[k], _Before(project, record, life)
    held.brought, held.removed = False, _op_title(step['operation'])
    marked = None if step['produced'] else marked_sources.marks_of(step)
    if marked is not None:
        source = record.aliases.get(marked['record'], marked['record'])
        if source in project:
            held.marks[source] = [[each.start, each.duration]
                                  for each in project[source].shocks or ()]
    out = _taken_out(project, name, record, [k], by, 'taken_out')
    held.keep(project, name, record, [])
    return out


def _removal(project: Any, name: str) -> _Before | None:
    """What there was before a step was taken out, where that is the last thing done."""
    before = project._before_brought.get(name)
    return before if before is not None and before.removed and before.is_last(project[name]) \
        else None


def _removal_said(before: _Before) -> str:
    return f'{_op_title(REMOVE)}, {before.removed}'


def undoes(project: Any, name: str) -> dict[str, Any] | None:
    """What the next `undo_last` of a derivation takes back, in words before it is pressed, and how
    many steps that is; None where there is nothing, or it would be refused."""
    record, before = project[name], project._before_brought.get(name)
    if record.frozen:
        return None
    removal = _removal(project, name)
    if removal is not None:
        return {'label': _removal_said(removal), 'steps': 1}
    if not record.steps:
        return None
    try:
        k, _again, _left, act = record.before_last()
    except ValueError:
        return None
    if before is not None and before.is_last(record) and before.brought:
        count = _ran(record, act)
        return {'label': _op_title('project.bring_up_to_date')
                + (f' ({count_of(count, "step")})' if count else ''), 'steps': count}
    if act is not None and not record.history[act].get('one_press'):
        return None
    if act is not None:
        # the press is named by the operation it was of, which is the first it did again
        k = min(record.history[act].get('place', k + 1), len(record.steps)) - 1
    return {'label': _done(record, record.steps[k]), 'steps': 1 if act is None else len(
        {each['number'] for each in record.history[act:] if each['what'] == 'done_again'})}


def _done(record: DerivationRecord, step: Mapping[str, Any]) -> str:
    """A step as the Undo button names it: what was done, and to which record."""
    from .ops_specify_screen import ACTION_LABELS

    title = _op_title(step['operation'])
    if step['operation'] == APPLY:
        title = ACTION_LABELS.get(step['params']['action'], title)
    of = step['reads'] if step['stage'] == 'screen' else step['produced']
    names = list(dict.fromkeys(record.aliases.get(each['name'], each['name']) for each in of))
    return f'{title}, {first_few(names, "records")}' if names else title


def _ran(record: DerivationRecord, act: int | None) -> int:
    """How many steps the act that begins at an entry of the history did again."""
    return 0 if act is None else len(
        {each['place'] for each in record.history[act:] if 'place' in each})


def undo_last(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.undo_last_step`."""
    _a_persons('undoing a step')
    name = params['derivation']
    record, _life, _event = _of(project, name)
    by = params['by'].strip()
    removal = _removal(project, name)
    if removal is not None:
        return _put_in_again(project, name, record, removal, by)
    if not record.steps:
        raise refused(f'{name} has no step to undo')
    with core_refusals():
        k, again, left, act = record.before_last()
    before = project._before_brought.get(name)
    held = before is not None and before.is_last(record)
    if act is not None and not held and record.history[act].get('one_press'):
        # what it replaced went with the project that was closed: a step at a time, made again
        _edited(project, name, 'apart', act)
        with core_refusals():
            k, again, left, act = record.before_last()
    if act is not None or held and before.brought:
        return _brought_back(project, name, record, before, act, by)
    step = record.steps[k]
    was = None if again is None else record.history[again]['step']
    read = {entry['name']: entry['sha256'] for entry in step['reads']}
    made = {entry['name']: entry['sha256'] for entry in step['produced']}
    wanted = {}
    for each in dict.fromkeys((*made, *(entry['name'] for entry in (was or step)['produced']))):
        digits = left.get(each, read.get(each))
        there = content_hash(project[each]) if each in project else None
        if digits is None or there == digits or there is not None and each not in made:
            continue
        if there is not None and there != made[each]:
            raise refused(f'{each} was changed since step {k + 1} made it, and undoing the step '
                          'would lose that change. Rename it to keep it, or do the step again')
        wanted[each] = digits
    found = _made_before(project, record, {
        each: digits for each, digits in wanted.items()
        if not (held and before.was.get(each) == digits and each in before.objects)}, k)
    if held:                # held as they were, so nothing has to be made again
        found |= {each: (before, each) for each in wanted if each not in found}
    if was is None:
        return _taken_out(project, name, record, [k], by, 'undone', found)
    _restored(project, found)
    marked_sources.put_back(project, step, first=False)
    _edited(project, name, 'put_back', {'by': 'person', **({'name': by} if by else {})})
    gone = _products_gone(project, record, [step])
    title = _op_title(was['operation'])
    return [v.reading(name, [
        v.row('Undone', f'Step {k + 1}, {title}, is as it was before it was done again', None,
              'info'),
        *([v.row('No longer in the project', ', '.join(gone), None, 'info')] if gone else [])]),
            _steps(name, record)]


def _put_in_again(project: Any, name: str, record: DerivationRecord, before: _Before, by: str
                  ) -> list[dict]:
    """Undo taking a step out: the step stands where it stood, with what it had made."""
    _edited(project, name, 'put_in_again', {'by': 'person', **({'name': by} if by else {})})
    before.restore(project, record, [])
    for source, marks in before.marks.items():
        marked_sources.mark_as(project, source, marks)
    project._before_brought = {held: each for held, each in project._before_brought.items()
                               if held != name}
    return [v.reading(name, [v.row('Undone', _removal_said(before), None, 'info')]),
            _steps(name, record)]


def _brought_back(project: Any, name: str, record: DerivationRecord, before: _Before | None,
                  act: int | None, by: str) -> list[dict]:
    """Undo bringing a derivation up to date, as the one act it was; `act` is the first entry of
    the history it left (`BeforeLast`), None where it ran no step."""
    if before is None or not before.is_last(record):
        raise refused('the last thing done was bringing the derivation up to date, and what its '
                      'steps had made before is kept only until the project is closed. Do a step '
                      'again with other values, or remove it, instead. Nothing was changed')
    now, count = record.steps, 0
    label = None if before.brought else undoes(project, name)
    if act is not None:
        count = _ran(record, act)
        _edited(project, name, 'put_back', {'by': 'person', **({'name': by} if by else {})})
    before.restore(project, record, [
        step for step in now if not any(same_step(step, each) for each in record.steps)])
    project._before_brought = {held: each for held, each in project._before_brought.items()
                               if held != name}
    rows = [v.row('Undone', label['label'] if label else 'Bringing up to date' + (
        f', which ran {count_of(count, "step")} again' if count else ''), None, 'info')]
    if before.taken:
        rows.append(v.row('Sources that say they changed again', ', '.join(before.taken), None,
                          'info'))
    return [v.reading(name, rows), _steps(name, record)]


def _taken_out(project: Any, name: str, record: DerivationRecord, numbers: list[int], by: str,
               what: str, found: Mapping[str, tuple[Any, str]] | None = None) -> list[dict]:
    """Take steps out, and with them what only they made; `found`, what is put back for them where
    that is known already (`_made_before`)."""
    steps = record.steps
    gone = [steps[k] for k in numbers]
    after = [k for k in resting_on(project, record, set(numbers)) if k not in numbers]
    if found is not None:
        _restored(project, found)
    else:
        for k in reversed(numbers):
            _put_back(project, record, k)
    for step in reversed(gone):
        marked_sources.put_back(project, step, first=what != 'undone')
    _edited(project, name, 'take_out', numbers,
            {'by': 'person', **({'name': by} if by else {})}, what)
    removed = _products_gone(project, record, gone)
    k, title = numbers[0], _op_title(gone[0]['operation'])
    rows = [v.row('Undone' if what == 'undone' else 'Removed', f'Step {k + 1}, {title}', None,
                  'info')]
    if removed:
        rows.append(v.row('No longer in the project', ', '.join(removed), None, 'info'))
    if after:
        rows.append(v.row('Now stale', ', '.join(
            f'step {j + 1 - sum(n < j for n in numbers)}, {_op_title(steps[j]["operation"])}'
            for j in after), None, 'warn'))
    return [v.reading(name, rows), _steps(name, record)]


BY = Param('by', 'Your name', 'string', default='')

OPERATIONS = all_whole((
    Operation(
        id=BRING, title='Bring Up to Date', workspace='specify',
        summary='Run every step that rests on something changed since, and every step after it, '
                'again until none is out of date, each with its own recorded values, who chose '
                'each kept. A changed source is taken as it is now. If one step cannot be run, '
                'nothing is changed. A preview says how many steps it runs, and which.',
        params=(DERIVATION, Param('keep', 'Run and record', 'boolean', default=True)),
        outputs=('reading', 'table'), run=bring_up_to_date, edits=True,
        edits_when=lambda params: params['keep'], previews=True, previews_in_place=True,
        preview_reads=_preview_reads, commits='keep'),
    Operation(
        id=REMOVE, title='Remove Step', workspace='specify',
        summary='Take a step out of a derivation that is not issued. What it made leaves the '
                'project, what rests on it is stale, and the record keeps the step and who '
                'removed it.',
        params=(DERIVATION, Param('step', 'Step', 'integer', min=1, step=1), BY),
        outputs=('reading', 'table'), run=remove_step, edits=True),
    Operation(
        id=UNDO, title='Undo Last Step', workspace='specify',
        summary='Take back the last step of a derivation: the project is as it was before it, and '
                'the record keeps that it was undone, and by whom.',
        params=(DERIVATION, BY), outputs=('reading', 'table'), run=undo_last, edits=True),
))
