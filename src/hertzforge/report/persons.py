"""What of a report is a person's to say, and what an agent wrote of it.

A report that draws on a derivation is evidence a specification is issued on, so approving or
closing a finding of it, and naming who authorizes it, are a person's. An agent may have written
them while the report drew on none. They stay as written, with who wrote them, and are no
person's: the page and the check say so, and the report is not ready to issue on them."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from ..core import acts
from ..core.canonical import digest
from ..core.derivation import DerivationRecord
from ..core.findings import FOURTH


def _names_in(held: Any) -> Iterator[str]:
    """Every text anywhere in a report's blocks, and what an open slot stands for."""
    if isinstance(held, str):
        yield held
    elif isinstance(held, Mapping):
        for each in held.values():
            yield from _names_in(each)
    elif isinstance(held, (list, tuple)):
        for each in held:
            yield from _names_in(each)


def drawn(report: Any, objects: Mapping[str, Any], runs: Sequence[str] = ()) -> set[str]:
    """The objects a report draws on, and `runs`, by name."""
    texts = {*_names_in(vars(report)), *runs}
    return {each for each, obj in objects.items()
            if each in texts or f'@any:{type(obj).__name__}' in texts}


def behind(report: Any, objects: Mapping[str, Any], runs: Sequence[str] = ()
           ) -> Iterator[tuple[str, set[str]]]:
    """(a derivation, what the report draws on of it: its record or anything it rests on)."""
    records = [(name, obj) for name, obj in objects.items() if isinstance(obj, DerivationRecord)]
    if not records:
        return
    on = drawn(report, objects, runs)
    for name, record in records:
        if shared := on & {name, *record.rests_on()}:
            yield name, shared


#: said after an entry nobody is on record for as it stands
UNRECORDED = ' (who wrote it is not recorded)'


def entries(report: Any) -> dict[tuple[str, ...], str]:
    """What stands in a report that an agent is not on record for writing, each with what it is
    called: what a person wrote, and what nobody is on record for in those words, which may be a
    person's (`UNRECORDED` after it)."""
    from . import findings, flash, identity, runs, skeleton

    out: dict[tuple[str, ...], str] = {}

    def add(key: tuple[str, ...], called: str, done: Mapping[str, Any] | None, words: str) -> None:
        if done is None or done['of'] != digest(words):
            out[key] = called + UNRECORDED
        elif done['by'] == 'person':
            out[key] = called

    for what, words, done in flash.typed_by(report):
        add(('flash', what, words),
            what.removesuffix(' entered').removesuffix(' said to be none'), done, words)
    for person, done in identity.named_by(report):
        add(('named', person), f'{person}, named to authorize the report', done, person)
    for entry in findings.register(report):
        for part, acts_of, called in (('fact', ('fact', 'accepted'), 'fact'),
                                      ('approval', ('approval',), FOURTH[entry['kind']].lower()),
                                      ('status', ('status',), 'status')):
            last = next((each for each in reversed(entry.get('acts', ()))
                         if each['act'] in acts_of), None)
            if entry[part]:
                add(('finding', entry['number'], part, entry[part]),
                    f'{entry["number"]}, its {called}', last, entry[part])
    words = skeleton.words(report, runs.SECTION)
    accepted = [each for index in skeleton.blocks_of(report, runs.SECTION)
                for each in acts.checked(report.blocks[index].get('acts'))]
    if words:
        add(('chronology', words), 'The chronology', accepted[-1] if accepted else None, words)
    return out


def a_person_acted(report: Any) -> bool:
    """Whether a person is on record anywhere in a report, for an entry written over or taken out
    since, an edit or an amendment too."""
    def within(held: Any) -> bool:
        if isinstance(held, Mapping):
            if {'act', 'by', 'at', 'of'} <= set(held):
                return held['by'] == 'person'
            return any(map(within, held.values()))
        return isinstance(held, (list, tuple)) and any(map(within, held))

    return within([report.identity, report.blocks])


def not_a_persons(report: Any, objects: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """What an agent wrote of a report that draws on a derivation and only a person may settle, a
    line each: who authorizes it, and the approvals and closings of its findings."""
    from . import findings, identity

    named = [f'Authorized by: {person} was named {acts.said(done)}, and no person has authorized '
             'the report. The person who does clears the name and enters it again'
             for person, done in identity.named_by(report)
             if done is not None and done['by'] == 'agent']
    settled = []
    for entry in findings.register(report):
        last = {each['act']: each for each in acts.latest(entry.get('acts', ()))}
        for part, done in (('approval', 'approved'), ('status', 'closed')):
            by = last.get(part)
            if by is None or by['by'] != 'agent' or not entry[part] \
                    or part == 'status' and entry[part] != 'closed':
                continue
            what = FOURTH[entry['kind']].lower() if part == 'approval' else 'closing'
            settled.append(f'{entry["number"]}: its {what} was written {acts.said(by)}, and no '
                           f'person has {done} it')
    if not named and not settled or next(behind(report, objects), None) is None:
        return [], []
    return named, settled


def unsettled(report: Any, objects: Mapping[str, Any]) -> list[str]:
    """Both of `not_a_persons`, in the order of the page."""
    named, settled = not_a_persons(report, objects)
    return [*named, *settled]


def on_the_page(report: Any, objects: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """`not_a_persons` where the page may say it: a page that was issued stays as it was issued,
    and the check says it of that one."""
    from .identity import value

    return ([], []) if value(report, 'status') != 'draft' else not_a_persons(report, objects)


def words(lines: Sequence[str]) -> str:
    """The lines as the page prints them; blank for none."""
    return ' '.join(f'{line}.' for line in lines)
