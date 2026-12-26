"""What a test series that is not signed holds, and an agent does not take out of it.

A series lists tests of the events of a service life. Until a person signs it before measuring,
an agent changes no specification of those events by tailoring (`ops_specify_tailor`). A series
that an agent could take a test out of, remove, or go round with a copy would hold nothing, so

- whatever an agent asks is held to leaving every such series its tests, its service life and the
  derivations of its events (`kept`, asked of every request that changes a project);
- an agent tailors a specification only where a series a person signed holds it (`not_held`), by
  its content: so a copy, a new life or another project gives an agent nothing to tailor;
- a tailoring policy a signature rests on stays in the project, under its name and as it was
  signed, whatever an agent asks (`policies`, `policies_kept`);
- an agent writes none of a life, a derivation, a specification under test or a tailoring policy
  to a file of its own (`written`), where the series would not go with it.

A person may do each of these, and what a person does is recorded as theirs."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from typing import Any

from hertzforge.core.brought_in import WAITS, waits
from hertzforge.core.derivation import DerivationRecord, being_replayed
from hertzforge.core.environment import Environment
from hertzforge.core.tailoring_policy import SIGN_AGAIN, TailoringPolicy
from hertzforge.core.test_series import PHASES, TestSeries

from . import acting
from .protocol import refused


def unsigned_first(project: Mapping[str, Any], series: TestSeries) -> str:
    """Why the first signature of a series does not stand, in words; '' where it does."""
    if series.signed('before_measuring') is None:
        if waits(series) and any(each['phase'] == 'before_measuring'
                                 for each in series.signatures):
            return f'its signature was {WAITS}'
        earlier = series.signed_earlier('before_measuring') is not None
        return f'it was {SIGN_AGAIN}' if earlier else 'it was never signed'
    return ', '.join(series.not_standing(project))


def unsigned(project: Mapping[str, Any]) -> dict[str, TestSeries]:
    """The series of a project that hold an agent: each with a test, and no first signature that
    stands."""
    return {name: each for name, each in project.items()
            if isinstance(each, TestSeries) and each.tests
            and unsigned_first(project, each)}


def life_of(record: DerivationRecord) -> str:
    """The service life of a derivation, by the name it has now."""
    return record.aliases.get(record.environment, record.environment)


class Held:
    """What the unsigned series of a project hold, to compare with what they hold after a
    request. An object is followed by what it is and not by its name, so one renamed is held
    still, and another put in its place is not it."""

    def __init__(self, project: Mapping[str, Any]) -> None:
        self.series: list[tuple[str, Any, Any, Counter[str],
                                list[tuple[str, DerivationRecord]]]] = []
        for name, each in unsigned(project).items():
            life = project.get(each.environment)
            events = Counter(test['event'] for test in each.tests)
            self.series.append((name, each, life, events, [
                (held, record) for held, record in project.items()
                if isinstance(record, DerivationRecord) and life_of(record) == each.environment
                and record.event in events]))

    def lost(self, project: Mapping[str, Any]) -> str:
        """What is no longer held, in words; '' where everything is."""
        there = {id(each): name for name, each in project.items()}
        for was, series, life, events, records in self.series:
            if id(series) not in there:
                return f'takes the series {was} out of the project'
            gone = events - Counter(test['event'] for test in series.tests)
            if gone:
                return f'takes the test of {next(iter(gone))} out of the series {was}'
            if life is None:
                continue
            if project.get(series.environment) is not life:
                return f'takes the service life of the series {was} from it'
            left = {event['name'] for event in life.events}
            missing = [event for event in events if event not in left]
            if missing:
                return f'takes the event {missing[0]}, which the series {was} tests, away'
            for held, record in records:
                if id(record) not in there or life_of(record) != series.environment \
                        or record.event not in events:
                    return f'takes the derivation {held} out of the series {was}'
        return ''


def before(project: Any) -> Held | None:
    """What to hold a request to: None for a person, for a replay, which changes nothing, and
    where no series holds anything."""
    if project is None or acting.agent() is None or being_replayed() is not None:
        return None
    held = Held(project)
    return held if held.series else None


def kept(held: Held | None, project: Any) -> None:
    """Refuse an agent a request that left an unsigned series less than it held. The project is
    put back by who asks (`hand_edits.running`)."""
    lost = '' if held is None else held.lost(project)
    if lost:
        raise _a_persons(lost)


def policies(project: Any) -> dict[str, str]:
    """The tailoring policies a signature rests on, by name, each with its hash: those a person
    signed, and those a signed series names. None for a person, who may change them."""
    if project is None or acting.agent() is None or being_replayed() is not None:
        return {}
    named = {each.policy['name'] for each in project.values()
             if isinstance(each, TestSeries) and each.policy
             and any(each.signed(phase) for phase in PHASES)}
    return {name: each.sha256 for name, each in project.items()
            if isinstance(each, TailoringPolicy) and (name in named or not each.not_standing)}


def policies_kept(before: Mapping[str, str], project: Any) -> None:
    """Refuse an agent a request after which one of `policies` is gone, or is another."""
    for name, sha256 in before.items():
        policy = project.get(name)
        if not isinstance(policy, TailoringPolicy) or policy.sha256 != sha256:
            raise refused(f'a signature rests on the tailoring policy {name}, so to remove, replace '
                          f'or rename it is a person\'s act; agent "{acting.agent()}" may not. Tell '
                          'the person: what you would do with it and why, and that they do it in the '
                          'project', 'person_only')


def _a_persons(what: str) -> Exception:
    return refused(f'this {what} before a person has signed it, which is a person\'s act; agent '
                   f'"{acting.agent()}" may not. Tell the person: what you would change and why, and '
                   'that they do it, or sign the series with Sign Test Series', 'person_only')


def person_takes_out(project: Mapping[str, Any], name: str, test: str) -> None:
    """Refuse an agent that takes a test out of a series not signed."""
    if before(project) is not None and name in unsigned(project):
        raise _a_persons(f'takes the test {test} out of the series {name}')


def not_held(project: Mapping[str, Any], sha256: str, base_of: Callable[[str], str]
             ) -> tuple[str, list[tuple[str, str | None]]]:
    """Why an agent does not tailor the specification with this content, in words; '' where a
    series a person signed holds it. Then each such series, with the hash of the policy it was
    signed with, or None for none.

    A series holds what its tests run, what a person signed of them, and what each of their
    derivations gave before it was tailored (`base_of` a derivation, by its name): by content, so
    in whatever project and under whatever name."""
    drafts, signed = [], []
    for name, series in project.items():
        if not isinstance(series, TestSeries) or not series.tests:
            continue
        why = unsigned_first(project, series)
        signature = series.signed('before_measuring') or {'tests': []}
        for test in series.tests:
            held = {test['specification']['sha256'], *(
                each['specification'] for each in signature['tests']
                if each['name'] == test['name'])}
            derived = {test['derivation']['sha256']}
            if sha256 in held or any(
                    isinstance(each, DerivationRecord) and each.sha256 in derived
                    and base_of(called) == sha256 for called, each in project.items()):
                if not why:
                    signed.append((name, signature['policy']))
                    break
                drafts.append(f'{name}, test {test["name"]}, has it and is not signed before '
                              f'measuring: {why}')
    return '' if signed else 'no signed test series holds this specification' + (
        f'. {"; ".join(drafts)}' if drafts else ''), signed


def written(project: Mapping[str, Any], names: Iterable[str]) -> None:
    """Refuse an agent that writes what an unsigned series holds, or a policy to tailor it under,
    to a file of its own, from which it would come back without the series."""
    if before(project) is None:
        return
    drafts = unsigned(project)
    tested: Collection[str] = {test['specification']['object'] for each in drafts.values()
                               for test in each.tests}
    for name in names:
        if name in tested or isinstance(project.get(name), (
                Environment, DerivationRecord, TailoringPolicy)):
            raise _a_persons(f'takes {name} to a file without the series {next(iter(drafts))},')
