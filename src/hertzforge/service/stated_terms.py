"""What an event states of its sources, a weight and an uncertainty adder, held to one rule by
every operation that combines sources or reads one for a test:

- it is applied by a rule the operation states, and the step's quality says what was applied to
  each object read (`applied`), which is what a report prints and what ends it: an object made
  from it carries none (`core.derivation.carried_sources`);
- or the operation refuses to run, says what it cannot apply, and names what a person accepts to
  go on without it.

An adder in decibels raises every level of its source: a density by 10^(dB/10), an amplitude by
10^(dB/20). A weight is a ratio between sources read together, so equal weights, and the weight
of a source read alone, change nothing.

A margin below zero is held the same way (`accepted_only`), and so is anything else that only a
person's acceptance lets through."""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from hertzforge.core.canonical import digest
from hertzforge.core.derivation import (
    DerivationRecord,
    acceptance_of,
    being_replayed,
    carried_sources,
)
from hertzforge.core.environment import content_hash
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.core.wording import unmarked

from .protocol import refused


def accepted_only(project: Any, params: Mapping[str, Any], found: SpecifyFinding, why: str
                  ) -> SpecifyFinding:
    """A finding a person has accepted by its name in the derivation `params` names, with who
    did; a refusal that says `why` and names it for one nobody has. No parameter accepts it. A
    replay computes what a record already holds, and asks for none."""
    inside = params.get('derivation') or ''
    held = acceptance_of(project[inside] if inside else None, found.name, project)
    if held is None and being_replayed() is not None:
        return found
    if held is None and not inside:
        raise refused(f'{why}, and is taken only as a step of a derivation, where a person '
                      'accepts it')
    if held is None:
        raise refused(f'{why}. A person accepts "{unmarked(found.name)}" with Accept a Finding '
                      f'first')
    found.details['accepted_by'] = held['by']
    return found


def margin_finding(project: Any, names: Sequence[str], decibels: float) -> SpecifyFinding | None:
    """The finding of a margin that lowers these objects; None for one that does not."""
    if decibels >= 0.0:
        return None
    return SpecifyFinding.of('margin_below_zero', record_name=marked(project, names),
                             measured=float(decibels), unit='dB', measure='of margin', limit=0.0,
                             effect='The test is under the environment it is for.')


def below_zero(project: Any, params: Mapping[str, Any], names: Sequence[str],
               decibels: float) -> SpecifyFinding | None:
    """The finding of a margin under zero that a person has accepted, None for one that is not
    under zero, and a refusal for one nobody has accepted. Every operation that adds a margin
    asks here. The name holds the values lowered: what is accepted is this margin on these
    levels and no other."""
    found = margin_finding(project, names, decibels)
    return None if found is None else accepted_only(
        project, params, found,
        f'a margin of {decibels:g} dB lowers the test under its environment')


def marked(project: Any, names: Sequence[str]) -> str:
    """Objects by name with a digest of what they hold, so that what is accepted of them is
    accepted of these values and of no other."""
    return (f'{", ".join(names)} '
            f'[{digest([content_hash(project[name]) for name in names])[:8]}]')


def stated_for(project: Any, record: DerivationRecord, event: str) -> dict[str, dict[str, Any]]:
    """What an event of the record's environment says of the objects worked on in every
    derivation of it, by name: a life's test reads spectra other derivations made. The record's
    own word is first."""
    called = record.aliases.get(record.environment, record.environment)
    life = project.get(called)
    if life is None:
        return {}
    said = life.event(event)
    beside = [each for each in project.values() if isinstance(each, DerivationRecord)
              and each is not record and each.event_now(each.event) == event
              and each.aliases.get(each.environment, each.environment) == called]
    # one that made an object knows more of it than one that only finds it listed
    out: dict[str, dict[str, Any]] = {}
    for each in (record, *beside):
        for name, words in carried_sources(project, each, said).items():
            out.setdefault(name, words)
    return out


def unequal(weights: Mapping[str, float]) -> bool:
    """Whether sources read together are weighed at all."""
    return len(set(weights.values())) > 1


def alone(weights: Mapping[str, float]) -> list[str]:
    """What is said of weights that are stated and change nothing."""
    held = [name for name, value in weights.items() if value != 1.0]
    if not held or unequal(weights):
        return []
    why = ('has nothing read with it to be weighed against' if len(weights) == 1 else
           'is the weight of every source read')
    return [f'The weight stated for {", ".join(held)} {why}, and changes nothing.']


def cannot_apply(project: Any, params: Mapping[str, Any], term: str, held: Mapping[str, float],
                 by: str, what: str, why: str) -> SpecifyFinding:
    """The finding that the `term` the event states of these objects, 'weight' or
    'uncertainty_db', by name, is not applied by the operation `by`, called `what`, for the reason
    `why`: refused until a person accepts it."""
    said = ', '.join(f'{name} weight {value:g}' if term == 'weight' else
                     f'{name} {value:g} dB of uncertainty' for name, value in held.items())
    found = SpecifyFinding.of(
        'terms_not_applied', record_name=marked(project, list(held)),
        channel_name=f'{what}: {said}',
        facts={'channels': [], 'by': by, term: [[name, value] for name, value in held.items()]},
        effect=f'{why}. What the event states of its sources is not in the result.')
    return accepted_only(project, params, found, (
        f'{what} cannot apply what the event states ({said}): {why}. State it otherwise in the '
        'event, or go on without it'))


def unspent(project: Any, params: Mapping[str, Any], names: Sequence[str]) -> dict[str, float]:
    """The adder still to be applied to each of these objects, for an operation with no parameter
    for it: what the derivation's event states, or in a replay, which has no event to ask, what
    the step says it applied."""
    replaying = being_replayed()
    if replaying is not None:
        record, k = replaying
        return {entry['record']: entry['applied']['uncertainty_db']
                for entry in record.steps[k].get('quality', ())
                if entry['record'] in names and entry.get('applied', {}).get('uncertainty_db')}
    listed = listed_of(project, params)
    return {name: float(listed[name]['uncertainty_db']) for name in names
            if name in listed and listed[name]['uncertainty_db']}


def listed_of(project: Any, params: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """What the event of the derivation `params` names says of the objects worked on."""
    inside = params.get('derivation') or ''
    if not inside:
        return {}
    record = project[inside]
    return stated_for(project, record, record.event) if record.event else {}


def weighed_apart(project: Any, params: Mapping[str, Any], names: Sequence[str]
                  ) -> dict[str, float]:
    """The weights of the sources these objects were made of together, where they are unequal and
    no step applied them."""
    listed, out = listed_of(project, params), {}
    for name in names:
        held = {each: float(weight) for each, (weight, _adder)
                in listed.get(name, {}).get('apart', {}).items()}
        if unequal(held):
            out |= held
    return out


def left_as_measured(project: Any, params: Mapping[str, Any], name: str) -> list[SpecifyFinding]:
    """What a reference played as it was measured says of an adder stated of its record: refused
    until a person accepts that it is left out."""
    held = {} if being_replayed() is not None else unspent(project, params, [name])
    return [cannot_apply(
        project, params, 'uncertainty_db', held, 'replication',
        'A replication', 'its reference is the record as it was measured')] if held else []


def applied(weight: float = 1.0, uncertainty_db: float = 0.0, **more: Any) -> dict[str, Any]:
    """What a step did with what was stated of an object it read, as its quality keeps it."""
    return {'weight': float(weight), 'uncertainty_db': float(uncertainty_db), **more}


def raised(data: Any, decibels: float) -> Any:
    """`data` with an uncertainty adder on every level: a stand-in, the object itself as it was.
    Every record is raised alike, so the coherence and the phase between them are kept. The
    stand-in says by how much (`adder_db`)."""
    if not decibels:
        return data
    out = copy.copy(data)
    density = '**2/frequency' in ' '.join(str(each) for each in data.ordinate_dim)
    out.ordinate = np.asarray(data.ordinate) * 10.0 ** (decibels / (10.0 if density else 20.0))
    out.adder_db = decibels
    return out
