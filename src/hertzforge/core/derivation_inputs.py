"""What a derivation reads that another derivation made.

A specification for several events reads the matrices that each event's own derivation reduced and
mapped. What is open there is open in it too: `from_inputs` says so once for each derivation read,
and `chain_of` lists them all, back to the field records, for a report and a data sheet.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, NamedTuple

from . import derivation as dv
from .brought_in import waits
from .derivation import DerivationRecord, OpenFinding
from .specify_findings import FindingName, key_of
from .wording import count_of, few_said

#: the records whose findings are being asked for, so two that read each other are asked once
_ASKED: ContextVar[tuple[int, ...]] = ContextVar('derivations_asked', default=())


class Read(NamedTuple):
    """A product of another derivation that a step read: the reading `step`, its `name` there, the
    derivation that made it as the project calls it, its `record`, and what it `made`."""

    step: int
    name: str
    derivation: str
    record: DerivationRecord
    made: str


def _family(objects: Mapping[str, Any], record: DerivationRecord) -> set[int]:
    """The record itself and those it revises, whose steps it goes on from."""
    out, sought = {id(record)}, record.supersedes
    while sought is not None:
        held = next((each for each in objects.values() if isinstance(each, DerivationRecord)
                     and id(each) not in out and each.seal == sought.get('sha256')), None)
        if held is None:
            break
        out.add(id(held))
        sought = held.supersedes
    return out


def read_from(objects: Mapping[str, Any], record: DerivationRecord,
              specification: str | None) -> list[Read]:
    """Every product of another derivation that what `specification` rests on read, or that any
    step did where none is named. The one of the same content whose maker still calls it so."""
    steps = record._steps
    rests = dv._rests_on(steps, specification) if specification is not None else range(len(steps))
    own = _family(objects, record)
    makers: dict[str, list[tuple[str, DerivationRecord, str]]] = {}
    for called, each in objects.items():
        if isinstance(each, DerivationRecord) and id(each) not in own:
            for step in each._steps:
                for made in step['produced']:
                    makers.setdefault(made['sha256'], []).append((called, each, made['name']))
    if not makers:
        return []
    here = dv._makers(steps)
    out = []
    for k in sorted(rests):
        for entry in steps[k]['reads']:
            found = makers.get(entry['sha256'], ())
            if not found or dv._last_maker(steps, here, k, entry['name']) is not None:
                continue
            now = record.aliases.get(entry['name'], entry['name'])
            called, held, made = next((each for each in found if each[1].aliases.get(
                each[2], each[2]) == now), found[0])
            out.append(Read(k, entry['name'], called, held, made))
    return out


def _reads(objects: Mapping[str, Any], record: DerivationRecord, specification: str | None
           ) -> Iterator[tuple[str, Read]]:
    """Each product of another derivation that `specification` rests on, through every derivation
    between, the nearest first, with the name of the derivation that reads it: '' for the record's
    own reads."""
    waiting: list[tuple[str, DerivationRecord, str | None]] = [('', record, specification)]
    seen: set[tuple[int, str | None]] = set()
    while waiting:
        reader, held, name = waiting.pop(0)
        if (id(held), name) in seen:
            continue
        seen.add((id(held), name))
        for each in read_from(objects, held, name):
            if each.record is not record:
                yield reader, each
                waiting.append((each.derivation, each.record, each.made))


class Chosen(NamedTuple):
    """What an agent chose in another `derivation` and nobody approved: the (step, param) of its
    `record`, and of the `event` of its `environment`, the (source or event, value)."""

    derivation: str
    record: DerivationRecord
    steps: list[tuple[int, str]]
    environment: Any
    event: str
    values: list[tuple[str, str]]

    def approve(self, by: str) -> None:
        """Record that the person `by` approves all of it, there."""
        if self.steps:
            self.record.approve(by)
        if self.values:
            self.environment.approve(self.event, by)


def agent_waiting(objects: Mapping[str, Any], record: DerivationRecord, specification: str | None
                  ) -> list[Chosen]:
    """What an agent chose and nobody approved in each derivation that `specification` rests on
    beside its own. Such a derivation may have nothing of its own to issue, as the one that holds a
    component's maps, so who issues what rests on it approves it there. One that came in with a file,
    and waits to be confirmed, is not among them: an approval of it does not count yet."""
    out, held = [], set()
    events = {(record.aliases.get(record.environment, record.environment), record.event)}
    for _reader, each in _reads(objects, record, specification):
        there = each.record
        if id(there) in held:
            continue
        held.add(id(there))
        if _not_confirmed(objects, there):
            continue
        name = there.aliases.get(there.environment, there.environment)
        life = objects.get(name)
        values = []
        if (name, there.event) not in events and any(
                one['name'] == there.event for one in getattr(life, 'events', ())):
            events.add((name, there.event))
            values = life.unapproved(there.event)
        steps = [] if there.frozen else there.unapproved()
        if steps or values:
            out.append(Chosen(each.derivation, there, steps, life, there.event, values))
    return out


@contextmanager
def _asking(record: DerivationRecord) -> Iterator[bool]:
    """Whether this record's findings are not being asked for already, further out."""
    held = _ASKED.get()
    token = _ASKED.set((*held, id(record)))
    try:
        yield id(record) not in held
    finally:
        _ASKED.reset(token)


def _open_there(objects: Mapping[str, Any], held: DerivationRecord, made: str
                ) -> list[OpenFinding]:
    life = objects.get(held.aliases.get(held.environment, held.environment))
    event = next((each for each in getattr(life, 'events', ()) if each['name'] == held.event), None)
    found = dv.open_findings(objects, held, life, event, made)
    if not held.frozen:
        return found
    # an issued one keeps all it was issued with open: only what `made` rests on is about it
    was = {now: then for then, now in held.aliases.items()}.get(made, made)
    steps = held._steps
    rests = dv._rests_on(steps, was)
    if not rests:
        return found
    read = {was, *(each['name'] for k in rests for each in steps[k]['reads'])}
    rests |= {k for k, step in enumerate(steps) if not step['produced']
              and any(each['name'] in read for each in step['reads'])}
    return [each for each in found
            if not (own := {*each.steps, each.step} - {None}) or own & rests]


def _not_confirmed(objects: Mapping[str, Any], held: DerivationRecord) -> bool:
    """Whether a derivation or its environment came in with a file and waits to be confirmed."""
    return waits(held) or waits(objects.get(held.aliases.get(held.environment, held.environment)))


def _from(called: str, finding: str) -> FindingName:
    """The name here of a finding of the derivation `called`, with a key where it has one."""
    key = getattr(finding, 'key', '')
    return FindingName(f'{called}: {finding}', key_of('of', called, key) if key else '')


def from_inputs(objects: Mapping[str, Any], record: DerivationRecord, specification: str | None,
                told: Sequence[OpenFinding]) -> tuple[list[OpenFinding], set[str]]:
    """What is open in the derivations this one reads, as findings of its own: one that blocks and
    names it for each that is blocked, and what needs a look in the others, each with where it is
    from. With them the words of those `told` already that a blocked one's covers. What an agent
    chose there (`agent_waiting`) does not block that derivation here: it is a finding of its own,
    settled as what an agent chose here is, by the person who issues this one."""
    with _asking(record) as first:
        if not first:
            return [], set()
        read: dict[str, list[Read]] = {}
        for each in read_from(objects, record, specification):
            read.setdefault(each.derivation, []).append(each)
        out: list[OpenFinding] = []
        covered: set[str] = set()
        already = {each.finding for each in told}
        from ..service.stale_together import STALE

        rested = dv._own_and_below(objects, record)[1:]
        below = {called for called, each in objects.items() if isinstance(each, DerivationRecord)
                 and each.aliases.get(each.environment, each.environment) in rested}
        for called, uses in read.items():
            if id(uses[0].record) in _ASKED.get()[:-1]:
                continue
            # a check is of what is run, and what this one reads is worked on first
            found = {each.finding: each for made in dict.fromkeys(use.made for use in uses)
                     for each in _open_there(objects, uses[0].record, made)
                     if each.kind not in ('no_check', 'check_time')
                     and (each.kind != 'agent_chose' or _not_confirmed(objects, uses[0].record))}
            if called in below:
                # that a step there is out of date is told of what was mapped from it, and an adder
                # or a weight goes with each source to the event here, which asks for it itself
                found = {name: each for name, each in found.items()
                         if each.kind not in (*STALE, 'source_changed', 'terms_unspent')}
            blocks = [each for each in found.values() if each.severity == 'blocks']
            steps = tuple(dict.fromkeys(use.step for use in uses))
            stage = record._steps[steps[0]]['stage']
            if blocks:
                covered |= set(found) & already
                names = list(dict.fromkeys(use.name for use in uses))
                out.append(OpenFinding(
                    stage, FindingName(
                        f'{called}, which made {_listed(names)}, is itself blocked by '
                        f'{count_of(len(blocks), "finding")}',
                        key_of('input_blocked', called, names, len(blocks))),
                    f'Settle them in {called}', False, step=steps[0], steps=steps,
                    effect='What it made is used here as if it were settled. The first: '
                           f'{(blocks[0].said or blocks[0].finding).rstrip(".")}.',
                    kind='input_blocked'))
                continue
            out += [each._replace(
                stage=stage, finding=_from(called, each.finding), step=steps[0], steps=steps,
                said=f'{called}: {each.said or each.finding}', cleared_at='',
                accepts=each.accepts or bool(each.issued_as), issued_as='', sheet='',
                action=(f'Look at it: revision {each.issued_as} of {called} was issued with it open'
                        if each.issued_as else
                        f'In {called}, {each.action[:1].lower()}{each.action[1:]}'))
                for each in found.values() if each.finding not in already]
        for chosen in agent_waiting(objects, record, specification):
            said = dv.agent_chose_said(chosen.record._steps, chosen.steps, chosen.values)
            out.append(OpenFinding(
                'check_issue', FindingName(f'{chosen.derivation}: {said}', key_of(
                    'agent_chose', 'of', chosen.derivation, [(param, k + 1) for k, param in chosen.steps],
                    chosen.values)),
                f'Look at each in {chosen.derivation}, and approve them to issue', False,
                kind='agent_chose'))
        return out, covered


def _listed(names: Sequence[str], most: int = 3) -> str:
    """The first few names, and how many more."""
    return few_said(names, most)


def chain_of(objects: Mapping[str, Any], record: DerivationRecord, specification: str
             ) -> list[dict[str, Any]]:
    """Every derivation that `specification` rests on beside its own, the nearest first.

    Returns
    -------
    list of dict
        `derivation` (its name), `environment`, `event`, `duration_s` and `occurrences` of the
        event, `revision` where it was issued, `sha256` of the record, `read_by` (the
        derivations that read it), `products` (each read, with its `sha256`), `records` (what its
        steps read that no step of any derivation made: the field records), `steps` (each it
        used, with its `stage`, `operation`, `read`, `made` and `note`) and `open` (each finding
        open there: `finding`, `severity`, `effect`).
    """
    out: dict[str, dict[str, Any]] = {}
    for reader, each in _reads(objects, record, specification):
        entry = out.get(each.derivation)
        if entry is None:
            entry = out[each.derivation] = _entry(objects, each)
        if reader not in entry['read_by']:
            entry['read_by'].append(reader)
        _add_product(objects, entry, each)
    return list(out.values())


def _entry(objects: Mapping[str, Any], each: Read) -> dict[str, Any]:
    held = each.record
    life = objects.get(held.aliases.get(held.environment, held.environment))
    event = held.event_held or next(
        (one for one in getattr(life, 'events', ()) if one['name'] == held.event), None) or {}
    return {'derivation': each.derivation, 'environment': held.environment, 'event': held.event,
            'duration_s': event.get('duration_s'), 'occurrences': event.get('occurrences'),
            'revision': held.revision, 'sha256': held.sha256, 'read_by': [], 'products': [],
            'records': [], 'steps': [], 'open': []}


def _add_product(objects: Mapping[str, Any], entry: dict[str, Any], each: Read) -> None:
    """Add to a chain's entry what one product of it rests on."""
    if any(one['name'] == each.made for one in entry['products']):
        return
    held, steps = each.record, each.record._steps
    sha256 = next(made['sha256'] for step in reversed(steps) for made in step['produced']
                  if made['name'] == each.made)
    entry['products'].append({'name': each.made, 'sha256': sha256})
    makers = dv._makers(steps)
    elsewhere = {one.name for one in read_from(objects, held, each.made)}
    known = {one['step'] for one in entry['steps']}
    for k in sorted(dv._rests_on(steps, each.made)):
        step = steps[k]
        if k not in known:
            entry['steps'].append({
                'step': k, 'stage': step['stage'], 'operation': step['operation'],
                'read': [one['name'] for one in step['reads']],
                'made': [one['name'] for one in step['produced']], 'note': step['note']})
        for one in step['reads']:
            if one.get('role') or one['name'] in elsewhere or any(
                    one['name'] == had['name'] for had in entry['records']) \
                    or dv._last_maker(steps, makers, k, one['name']) is not None:
                continue
            entry['records'].append({'name': one['name'], 'sha256': one['sha256'],
                                     'label': one.get('label')})
    entry['steps'].sort(key=lambda one: one['step'])
    had = {one['finding'] for one in entry['open']}
    entry['open'] += [{'finding': one.said or one.finding, 'severity': one.severity,
                       'effect': one.effect}
                      for one in _open_there(objects, held, each.made)
                      if (one.said or one.finding) not in had]
