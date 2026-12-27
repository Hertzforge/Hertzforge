"""What a specification sheet lists after its one page, for a specification that has any of it: the
assumptions it rests on and the differences that are known, as they stood when it was issued.

A sheet with nothing to list stays one printed page. One that has a list carries it on the page
after, and the lines to sign are under the list, since the signature covers it."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from ..core import assumptions
from ..core.wording import count_of, few_said, when_said
from . import derivation_body as body
from . import shown
from .markdown import exactly
from .recorded import ASSUMPTIONS

HEADING = 'Assumptions and Known Differences'
#: the most records a line names; it counts the rest
NAMED = 2


def of(issued: Mapping[str, Any]) -> dict[str, Any]:
    """What the lists are made from, of a record's `issued`: `assumptions`, each sentence once."""
    return {'assumptions': assumptions.once(issued.get(ASSUMPTIONS) or ())}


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


def _added(each: Mapping[str, Any]) -> str:
    """That a line was added, by whom and when; '' for one a finding says."""
    said = '; '.join(dict.fromkeys(
        (f'an agent ({exactly(held["by"].get("name") or "not named")})'
         if held['by']['by'] == 'agent' else exactly(held['by']['name']))
        + f', {when_said(held["at"])}'
        + (f', for revision {held["carried_from"]}' if held.get('carried_from') else '')
        for held in each['added']))
    return f'Added by {said}' if said else ''


def _line(each: Mapping[str, Any], alike: bool) -> str:
    """One line of the list. That it is a known difference is said in words, ahead of it. `alike`
    is one beside another that says the same thing with the numbers of another record, so it names
    its own."""
    after = []
    if alike and len(each['records']) == 1:
        after.append(f'Of {exactly(each["records"][0])}')
    if len(each['records']) > 1:
        names = few_said(map(exactly, each['records']), NAMED)
        after.append(f'Of {count_of(len(each["records"]), "record")}: {names}')
    after += [_accepted(each), _added(each)]
    return ('- ' + ('**Known difference.** ' if each['known_difference'] else '')
            + ' '.join([_sentence(each['sheet']), *(
                part if part.endswith('.`') else f'{part}.' for part in after if part)]))


def fact(held: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The entry of the one page that says there is a list after it and that the signature covers
    it; none where there is none."""
    lines: Sequence[Mapping[str, Any]] = held['assumptions']
    if not lines:
        return []
    known = sum(each['known_difference'] for each in lines)
    said = f'{len(lines) - known} and {count_of(known, "known difference")}' if known \
        else str(len(lines))
    return [('Assumptions', f'{said}, on the page after, which the signature covers')]


def blocks(held: Mapping[str, Any], title: str) -> list[dict[str, Any]]:
    """The lists as a report's blocks, on a page after the sheet's own; none where there are none.
    `title` is the sheet's, which the page names again since it may be handed on alone."""
    lines = held['assumptions']
    if not lines:
        return []
    # what is known to differ is read first, and what somebody added after what was found
    lines = sorted(lines, key=lambda each: (bool(each['added']), not each['known_difference']))
    said_by = Counter(kind for each in lines for kind in each['kinds'])
    over = (f'{title}, continued. The signature covers this list, as it stood when the '
            'specification was issued.')
    text = '\n'.join([
        f'### {HEADING}', '', over, '',
        *(_line(each, any(said_by[kind] > 1 for kind in each['kinds'])) for each in lines)])
    return [{'kind': 'text', 'new_page': True, 'tables': True, 'exact': True,
             'text': shown.readings(text)}]


__all__ = ['HEADING', 'blocks', 'fact', 'of']
