"""An edit in place of what a derivation made, asked for outside that derivation.

A derivation says how its specification came about. An operation that names the derivation
records itself there, but the verbs that change an object where it stands (a unit defined, an
averaging set, breakpoints moved) can be asked for without naming one. What such a request does
to a derivation's product is then either refused, for an agent, whose choices are all recorded,
or written down in the derivation as done by hand, for a person. A step recorded by hand makes
nothing good again (`core.derivation`): the finding that the object was changed since its step
stays open until the step is done again.

What an issued revision rests on is held here too, whoever made it: its sources, the channel
tables and models beside them, what its steps made on the way. An agent changes none of it; a
person may, and `core.derivation.since_issue` then says what changed since the issue.

`Project.check_not_issued` is asked before every change in place, so it is what tells this module
of one (`core.derivation.edits_watched`). An operation that does not ask is found by what it left:
where an agent's changed one of those objects, the project is put back as it was and the request
is refused. What a test series not signed holds is kept the same way (`series_hold`), and so is what
a person's notch or limit rests on (`persons_hold`). A person's
change of what an issued revision rests on is a line of the journal that says it was a person's.

Whoever asked, and whatever refused it, a request that is refused changes nothing: every request
that may change a project is run by `running`, which puts it back (`core.as_it_was.AsItWas`)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from hertzforge.core.as_it_was import AsItWas
from hertzforge.core.data import TimeHistory
from hertzforge.core.derivation import DerivationRecord, being_replayed, edits_watched, resting
from hertzforge.core.environment import Environment, content_hash

from . import acting, levels_lowered, persons_hold, report_hold, series_hold, signatures
from .descriptors import Resolved
from .protocol import core_refusals, refused


def made_in(project: Any, name: str) -> dict[str, str]:
    """{derivation: stage} of each derivation of the project one of whose steps made the object
    of this name, with the stage of the last step that did."""
    out = {}
    for held, record in project.items():
        if not isinstance(record, DerivationRecord):
            continue
        for step in record.steps:
            if any(record.aliases.get(each['name'], each['name']) == name
                   for each in step['produced']):
                out[held] = step['stage']
    return out


def _governed(project: Any) -> dict[str, str]:
    """`resting`, but for a service life, whose events are held one by one
    (`ops_environment`): others of it are worked on after an issue."""
    return {name: of for name, of in resting(project).items()
            if name in project and not isinstance(project[name], Environment)}


def _a_persons(name: str, of: str, agent: str) -> Exception:
    return refused(f'{of}, rests on {name}, so changing it is a person\'s act; agent "{agent}" may '
                   'not: work on a copy. Tell the person: what you would change and why',
                   'person_only')


def _refusal(project: Any, name: str, owners: Mapping[str, str], agent: str) -> Exception:
    open_ones = [each for each in owners if not project[each].frozen]
    if not open_ones:
        first = next(iter(owners))
        return refused(f'{name} was made in {first}, which was issued as revision '
                       f'{project[first].revision} and takes no more steps: agent "{agent}" may '
                       'not change it; start the next revision, or work on a copy. Tell the '
                       'person: what you would change and why', 'person_only')
    return refused(f'{name} was made in {" and ".join(open_ones)}, so agent "{agent}" may not '
                   'change it outside that derivation: name the derivation in an operation that '
                   'takes one, or work on a copy', 'needs_derivation')


def running(title: str, params: Mapping[str, Any], call: Callable[..., Any], project: Any,
            *args: Any, edits: bool = True, also: tuple[Any, ...] = ()) -> Any:
    """`call(project, *args)`, with every edit it makes in place of a derivation's product held
    to the rule above, and the project as it was where it is refused. `title` names the work in
    the step written for a person, and `params` are what was sent for it; `params['derivation']`
    is the derivation the request names.

    An object no derivation made is left to the call, as is one whose derivation the call records
    itself in, and one of an issued derivation, which takes no step. `edits` is whether the call
    is one that changes objects, whose work for an agent is looked over when it is done. `also`
    are things beside the project that a refusal puts back with it."""
    from .exports import named_in  # it reads modules that read this one

    named = params.get('derivation') or ''
    agent = acting.agent()
    before: dict[str, tuple[str, dict[str, str]]] = {}
    governed = _governed(project)
    stopped: list[Exception] = []
    persons: dict[str, str] = {}

    def refuse(error: Exception) -> Exception:
        stopped.append(error)
        return error

    def watch(changing: Any, names: tuple[str, ...]) -> None:
        # a replay changes copies, which are nobody's product
        if changing is not project or being_replayed() is not None:
            return
        for name in names:
            if name in before or name not in project:
                continue
            if not isinstance(project[name], TimeHistory):
                # a history's values are made anew and never written into, and a long record's
                # would be its memory over again
                put_back.keep(name)
            owners = made_in(project, name)
            if owners and agent is not None and named not in owners:
                raise refuse(_refusal(project, name, owners, agent))
            if name in governed:
                if agent is not None:
                    raise refuse(_a_persons(name, governed[name], agent))
                persons.setdefault(name, content_hash(project[name]))
            if not owners:
                continue
            before[name] = content_hash(project[name]), owners

    # the steps themselves, since one done again stands in the place of another
    stood = {name: list(record._steps) for name, record in project.items()
             if isinstance(record, DerivationRecord)}
    put_back = AsItWas(project, also)
    was: dict[str, str] = {}
    if agent is not None and edits and governed:
        # an operation that says nothing beforehand may write into any of these, and into what it
        # was asked to work on
        for name in {*governed, *named_in(project, params)}:
            put_back.keep(name)
        was = {name: content_hash(project[name]) for name in governed}
    held, signed = series_hold.before(project), signatures.standing(project)
    policies, reports = series_hold.policies(project), report_hold.before(project)
    persons_own = persons_hold.before(project)
    try:
        with edits_watched(watch):
            out = call(project, *args)
        if stopped:                                     # refused, and the call went on without it
            raise stopped[0]
        moved = next((name for name, then in was.items() if name not in project
                      or content_hash(project[name]) != then), None)
        if moved is not None:
            raise _a_persons(moved, governed[moved], agent)
        series_hold.kept(held, project)
        series_hold.policies_kept(policies, project)
        report_hold.kept(reports, project)
        persons_hold.kept(persons_own, project)
        gone = signatures.ask(signed, project)
        _record_by_hand(project, title, params, before, stood, put_back.objects_then)
        if agent is None:
            _say_a_person_did(project, title, governed, persons, put_back.objects)
    except BaseException:                               # a request that is cancelled too
        put_back()
        raise
    return signatures.said_first(gone, out)


def _record_by_hand(project: Any, title: str, params: Mapping[str, Any],
                    before: Mapping[str, tuple[str, dict[str, str]]],
                    stood: Mapping[str, list[dict[str, Any]]],
                    were: Callable[[str], Any]) -> None:
    """A step done by hand in each derivation one of whose products a request changed: `before`
    is each product, its content then and the derivations that made it (`made_in`), and `stood`
    the steps each had, so that what a derivation recorded itself is not recorded twice."""
    # by derivation and stage, so one request is one step of each
    changed: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for name, (then, owners) in before.items():
        if name not in project or content_hash(project[name]) == then:
            continue
        for owner, stage in owners.items():
            if owner not in project or project[owner].frozen:
                continue
            record = project[owner]
            if any(record.aliases.get(each['name'], each['name']) == name
                   for step in record._steps
                   if not any(step is each for each in stood.get(owner, ()))
                   for each in step['produced']):
                continue                                # the call recorded it itself
            changed.setdefault((owner, stage), []).append((name, then))
    for (owner, stage), done in changed.items():
        _record(project, owner, stage, title, params, done, were)


def _say_a_person_did(project: Any, title: str, governed: Mapping[str, str],
                      changed: Mapping[str, str], were: Mapping[str, Any]) -> None:
    """A line of the journal for each object an issued revision rests on that a person changed or
    took out of the project: the revision says that it did not stay as it was, and this who."""
    there = {id(each) for each in project.values()}
    for name, of in governed.items():
        if name not in project and id(were[name]) not in there:
            done = 'took out'
        elif name in changed and name in project and content_hash(project[name]) != changed[name]:
            done = 'changed'
        else:
            continue
        line = f'# a person {done} {name!r} ({title}), which {of}, rests on'
        if project.journal[-1:] != [line]:
            project.journal.append(line)


def _record(project: Any, owner: str, stage: str, title: str, params: Mapping[str, Any],
            edits: list[tuple[str, str]], were: Callable[[str], Any]) -> None:
    from .ops_environment import chosen_by

    held = {key: value for key, value in params.items() if key != 'derivation'}
    given = params.given if isinstance(params, Resolved) else held
    names = [name for name, _was in edits]
    # named by its title and not its id, so nothing takes it for the operation's own step
    with core_refusals():
        project.append_step(
            owner, stage, title, held, chosen_by(held, given),
            [{'name': name, 'sha256': was, 'label': getattr(project[name], 'source', None)}
             for name, was in edits],
            names, f'{", ".join(names)}: changed in place, outside this derivation.',
            quality=levels_lowered.changed_by_hand(project, stage, names, were),
            by_hand=True, recorded_by=chosen_by(['it'], ['it'])['it'])
