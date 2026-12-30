"""What a specification sheet lists after its one page, for a specification that has any of it: how a
component's came from data of the system (`system_lines`), the assumptions it rests on and the
differences that are known, as they stood when it was issued.

A sheet with nothing to list stays one printed page. One that has a list carries it on the page
after, and the lines to sign are under the list, since the signature covers it."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from ..core import assumptions
from ..core.single_axis import LEFT_OUT
from ..core.wording import count_of, few_said, when_said
from . import derivation_body as body
from . import shown, system_lines
from .markdown import exactly
from .recorded import ASSUMPTIONS, SYSTEM_DATA

HEADING = 'Assumptions and Known Differences'
#: the most records a line names; it counts the rest
NAMED = 2


def of(issued: Mapping[str, Any]) -> dict[str, Any]:
    """What the lists are made from, of a record's `issued`: `system`, what it came from the system
    by, `assumptions`, each sentence once, and `missed`, those of them that the row of the map's checks
    says instead (`_missed`)."""
    system = list(issued.get(SYSTEM_DATA) or ())
    lines = assumptions.once(issued.get(ASSUMPTIONS) or ())
    checked = any(each['checks'] for held in system for each in held['maps'])
    missed = [each for each in lines if checked and not each['settled'] and _MISSED.match(each['sheet'])]
    return {'system': system, 'missed': missed,
            'assumptions': [each for each in lines if each not in missed]}


#: the sentence of a map whose check missed what was allowed, whose size and point the row of the
#: checks has already
_MISSED = re.compile(r'In (?P<bands>.+) the map to the component differed from a lab test by ')


def _missed(lines: Sequence[Mapping[str, Any]]) -> str:
    """What the row of the map's checks says of the bands where it missed what was allowed."""
    return ''.join(f'; over what was allowed in {_MISSED.match(each["sheet"])["bands"]}'
                   + (f' ({said[:1].lower()}{said[1:]})' if (said := _accepted(each)) else '')
                   for each in lines)


def _sentence(text: str) -> str:
    said = body.prose(text)
    return said if said.endswith(('.', '?', '!')) else f'{said}.'


def _accepted(each: Mapping[str, Any]) -> str:
    """Who accepted a line and when, or '' for one that is open. A line several findings say is
    accepted only as far as each of them is."""
    if not each['accepted']:
        return ''
    said = '; '.join(
        f'{exactly(held["by"])}, {when_said(held["at"])}'
        + (f', for revision {held["carried_from"]}, of the same content'
           if held.get('carried_from') else '')
        + (f': {exactly(" ".join(held["text"].split()))}' if held.get('text') else '')
        for held in each['accepted'])
    return f'Accepted by {said}' + (
        f'; {each["open"]} of the findings that say it '
        f'{"is" if each["open"] == 1 else "are"} open' if each['open'] else '')


def _settled(each: Mapping[str, Any]) -> str:
    """Who settled a line with Apply Action, when and why; '' for one nobody did."""
    said = []
    for held in each.get('settled') or ():
        by = exactly(held['by']) if held['by'] else 'somebody not named'
        said.append(f'{"Kept" if held["action"] == "keep" else "Decided"} by '
                    + (f'an agent ({by})' if held['agent'] else by)
                    + (f', {when_said(held["at"])}' if held['at'] else '')
                    + (f': {exactly(" ".join(held["text"].split()))}' if held['text'] else ''))
    return '; '.join(dict.fromkeys(said))


def settled(held: Mapping[str, Any]) -> list[str]:
    """What a screen found and somebody settled with Apply Action, a line each, for the report."""
    return [_line(each, True).removeprefix('- ')
            for each in held['assumptions'] if each.get('settled')]


def _added(each: Mapping[str, Any]) -> str:
    """That a line was added, by whom and when; '' for one a finding says."""
    said = '; '.join(dict.fromkeys(
        (f'an agent ({exactly(held["by"].get("name") or "not named")})'
         if held['by']['by'] == 'agent' else exactly(held['by']['name']))
        + f', {when_said(held["at"])}'
        + (f', for revision {held["carried_from"]}' if held.get('carried_from') else '')
        for held in each['added']))
    return f'Added by {said}' if said else ''


def _of_all(lines: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """The records most of the lines hold for, to be said once over them; none where no two lines
    hold for the same several."""
    held = Counter(tuple(each['records']) for each in lines if len(each['records']) > 1)
    names, count = max(held.items(), key=lambda each: (each[1], len(each[0])), default=((), 0))
    return names if count > 1 else ()


def _head(records: Sequence[str]) -> list[str]:
    """What is said once over the lines that hold for all of `records`; nothing for none."""
    if not records:
        return []
    said = 'both' if len(records) == 2 else f'all {len(records)}'
    return [(f'Each line holds for {said} records, {few_said(map(exactly, records), system_lines.NAMED)}, '
             'unless it names others or says who added it.'), '']


def _line(each: Mapping[str, Any], alike: bool, over: Sequence[str] = ()) -> str:
    """One line of the list. That it is a known difference is said in words, ahead of it. `alike`
    is one beside another that says the same thing with the numbers of another record, so it names
    its own. The records said once `over` the lines are not said again, and any other is."""
    after = []
    if len(each['records']) == 1 and (alike or over) and each['records'][0] not in each['sheet']:
        after.append(f'Of {exactly(each["records"][0])}')
    if over and not each['records'] and not each['added']:
        after.append('Of the derivation as a whole')
    if len(each['records']) > 1 and set(each['records']) != set(over):
        names = few_said(map(exactly, each['records']), NAMED)
        after.append(f'Of {count_of(len(each["records"]), "record")}: {names}')
    after += [_accepted(each), _settled(each), _added(each)]
    return ('- ' + ('**Known difference.** ' if each['known_difference'] else '')
            + ' '.join([_sentence(each['sheet']), *(
                part if part.endswith('.`') else f'{part}.' for part in after if part)]))


def fact(held: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The entries of the one page that say what is after it and that the signature covers it; none
    where there is nothing."""
    out = [(system_lines.HEADING, 'Yes, as the page after says')] if held['system'] else []
    lines: Sequence[Mapping[str, Any]] = held['assumptions']
    if lines:
        others = sum(not each['known_difference'] for each in lines)
        known = len(lines) - others + len(system_lines.known(held['system']))
        said = f'{others} and {count_of(known, "known difference")}' if known else str(others)
        out.append(('Assumptions', f'{said}, on the page after, which the signature covers'))
    return out


def blocks(held: Mapping[str, Any], title: str) -> list[dict[str, Any]]:
    """The lists as a report's blocks, on a page after the sheet's own; none where there are none.
    `title` is the sheet's, which the page names again since it may be handed on alone."""
    if not held['system'] and not held['assumptions']:
        return []
    # what is known to differ is read first, and what somebody added after what was found
    lines = sorted(held['assumptions'],
                   key=lambda each: (bool(each['added']), not each['known_difference']))
    said_by = Counter(kind for each in lines for kind in each['kinds'])
    axis = system_lines.axis_said(held['system'])
    # said once, over the lines of each record that end in it
    known = [f' {each}.' for each in system_lines.known(held['system'])]
    of_axis, rest = [], []
    for each in lines:
        apart = bool(axis) and not each['added'] and set(each['kinds']) <= set(LEFT_OUT)
        for words in known if apart else ():
            each = {**each, 'sheet': each['sheet'].removesuffix(words)}
        (of_axis if apart else rest).append(each)

    def listed(some: Sequence[Mapping[str, Any]], before: Sequence[str] = ()) -> list[str]:
        records = _of_all(some)
        return [*before, *([''] if before and records else []), *_head(records), *(
            _line(each, any(said_by[kind] > 1 for kind in each['kinds']), records) for each in some)]

    sections = [(system_lines.HEADING, system_lines.text(held['system'], _missed(held.get('missed') or ()))),
                (system_lines.OF_AXIS, listed(of_axis, axis)), (HEADING, listed(rest))]
    sections = [each for each in sections if each[1]]
    over = (f'{title}, continued. The signature covers this '
            f'{"page" if held["system"] else "list"}, as it stood when the specification was issued.')
    said = []
    for k, (heading, each) in enumerate(sections):
        said += [f'### {heading}', '', *([] if k else [over, '']), *each, *([''] if each[-1] else [])]
    return [{'kind': 'text', 'new_page': True, 'tables': True, 'exact': True,
             'text': shown.readings('\n'.join(said).rstrip('\n'))}]


__all__ = ['HEADING', 'blocks', 'fact', 'of', 'settled']
