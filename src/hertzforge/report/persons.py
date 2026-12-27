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
from ..core.findings import FOURTH, KINDS, WRITTEN, withdraw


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

    def add(key: tuple[str, ...], called: str, done: Mapping[str, Any] | None, words: Any) -> None:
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
        for part in WRITTEN:
            last = next((each for each in reversed(entry.get('acts', ()))
                         if each['act'] in ((part, 'accepted') if part == 'fact' else (part,))), None)
            if entry[part]:
                called = FOURTH[entry['kind']].lower() if part == 'approval' else part
                add(('finding', entry['number'], part, str(entry[part])),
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
    return _by_a_person([report.identity, report.blocks])


def _by_a_person(held: Any) -> bool:
    """Whether any act anywhere in `held` is a person's."""
    if isinstance(held, Mapping):
        if {'act', 'by', 'at', 'of'} <= set(held):
            return held['by'] == 'person'
        return any(map(_by_a_person, held.values()))
    return isinstance(held, (list, tuple)) and any(map(_by_a_person, held))


#: the feature each kind of entry (`entries`) is drawn under
DRAWN_UNDER = {'flash': 'flash_report', 'named': 'report_identity', 'finding': 'findings',
               'chronology': 'skeleton_sections'}


def under(report: Any) -> dict[str, list[str]]:
    """What a report's features that are on hold that may be a person's, by the feature's key:
    their entries, and what a person last wrote or did there besides."""
    from . import findings, skeleton
    from .features import enabled

    out: dict[str, list[str]] = {}
    for (kind, *_rest), called in entries(report).items():
        out.setdefault(DRAWN_UNDER[kind], []).append(called)
    for block in report.blocks:
        if block.get('section') == findings.SECTION and 'findings' not in out and _by_a_person(
                {key: held for key, held in block.items() if key != WROTE}):
            out['findings'] = ['what a person did to its findings']
        if block.get('section') and block.get('text') and _by_a_person(block.get(WROTE)):
            out.setdefault('skeleton_sections', []).append(
                f'the words of {skeleton.section(block["section"]).heading}')
    return {key: held for key, held in out.items() if key in enabled(report)}


#: where a block keeps who last wrote its words, and its caption: with the block, whose number
#: in the report changes
WROTE = 'written'


def wrote(block: dict[str, Any], field: str, by: Any) -> None:
    """Keep with a block that `by` wrote its `field`, 'text' or 'caption', as it now stands.
    The words an agent sends again as they stood stay whose they were."""
    held, words = dict(block.get(WROTE, {})), block.get(field, '')
    done = acts.act(field, by, words)
    if done['by'] == 'agent' and field in held and held[field]['of'] == done['of']:
        return
    block[WROTE] = {**held, field: done}


def an_agents(block: Mapping[str, Any], field: str) -> str:
    """Who wrote a block's `field`, in words, where an agent did; '' for anybody else's."""
    done = block.get(WROTE, {}).get(field)
    return f'written {acts.line("", done).strip()}' if (
        done and done['by'] == 'agent' and str(block.get(field, '')).strip()) else ''


def marks(report: Any, objects: Mapping[str, Any]) -> bool:
    """Whether the page says which of its words an agent wrote, and which section a person turned
    off: where it draws on a derivation. One that was issued is as it was issued."""
    from .identity import OF_A_DERIVATION, value

    if value(report, 'status') != 'draft':
        return bool(report.identity.get(OF_A_DERIVATION))
    return next(behind(report, objects), None) is not None


def not_a_persons(report: Any, objects: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """What an agent wrote of a report that draws on a derivation and only a person may settle, a
    line each: who authorizes it, and the approvals and closings of its findings,
    and the words of the section they stand in."""
    from . import findings, identity, skeleton
    from .features import enabled

    named = [f'Authorized by: {person} was named {acts.said(done)}, and no person has authorized '
             'the report. The person who does clears the name and enters it again'
             for person, done in identity.named_by(report)
             if done is not None and done['by'] == 'agent']
    settled = []
    if skeleton.FEATURE in enabled(report):
        # section 9 is where an approval stands: words of an agent's there, but for there being
        # none, are no person's
        settled = [f'{skeleton.section(findings.SECTION).heading}: {by}, and no person has written it'
                   for index in skeleton.blocks_of(report, findings.SECTION)
                   if (by := an_agents(report.blocks[index], 'text'))
                   and withdraw(report.blocks[index]['text'], KINDS).strip()]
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
