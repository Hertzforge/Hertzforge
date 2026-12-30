"""What stands on every printed page of a report: its marking, and how its derivations stand.

A sheet taken out of a printed report has only what its own page says. The marking a person typed
was printed on the first and the last page, and that a specification rests on simulated data or a
model's prediction was a line of one page. Both are put in the margins of the printed page, which
the print engine repeats, with room of their own."""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence
from typing import Any

from ..core.derivation import DerivationRecord, since_issue
from ..core.environment import Environment
from ..core.wording import day_said, unmarked, when_said
from .identity import MARGINS, _css_string


def standing_words(report: Any) -> str:
    """How the derivations a report holds stand, in a line: the revision, and what is in the
    specification that was not measured. Blank for a report of none."""
    held: list[Mapping[str, Any]] = []
    for block in getattr(report, 'blocks', ()):
        each = block.get('standing') if isinstance(block, Mapping) else None
        if isinstance(each, Mapping) and each not in held:
            held.append(each)
    if not held:
        return ''
    marks = dict.fromkeys(str(mark) for each in held for mark in each.get('marks', ()))
    if len(held) == 1:
        first = f'Revision {held[0]["revision"]}' if held[0].get('revision') else 'Draft'
    else:
        drafts = sum(not each.get('revision') for each in held)
        first = f'{len(held)} specifications' + (f', {drafts} of them drafts' if drafts else '')
    return '. '.join([first, *([('In it: ' if len(held) == 1 else 'In one or more of them: ')
                                + ', '.join(marks)] if marks else [])])


def superseded_by(record: DerivationRecord, objects: Mapping[str, Any]) -> tuple[str, str] | None:
    """The revision in force of what a record issued and when that was issued, where it is a later
    one; None for the one in force."""
    after = {(each.supersedes or {}).get('sha256'): each for each in objects.values()
             if isinstance(each, DerivationRecord) and each.frozen and each.supersedes}
    last, seen = record, {id(record)}
    while (later := after.get(last.sha256) or after.get(last.seal)) is not None \
            and id(later) not in seen:
        last = later
        seen.add(id(last))
    return None if last is record else (str(last.revision), str((last.issued or {}).get('at', '')))


def superseded_words(revision: str, at: str) -> str:
    """`superseded by revision C on 2026-12-25`: the day alone, in the time zone of the reader."""
    return f'superseded by revision {revision}' + (f' on {day_said(at)}' if at else '')


def since_words(changed: Sequence[str]) -> str:
    """What a report says of a specification whose inputs changed after it was issued."""
    return f'Not current: inputs changed since issue: {"; ".join(changed)}'


def now(report: Any, objects: Mapping[str, Any]) -> list[str]:
    """What has become of the specifications a report is of since it was made: each that a later
    revision has replaced or whose inputs changed, in words. A report keeps what it said when it
    was made, and whoever is handed it has to be told. One of several revisions that says itself
    which of them are superseded is told only of what came after it."""
    held = {}
    for block in getattr(report, 'blocks', ()):
        each = block.get('standing') if isinstance(block, Mapping) else None
        if isinstance(each, Mapping) and each.get('revision'):
            held[each.get('record') or (each.get('of'), each['revision'])] = each
    issued = [each for each in objects.values()
              if isinstance(each, DerivationRecord) and each.frozen] if held else []
    out = []
    for key, each in held.items():
        # one made by an earlier version names no record, but what it is of and the revision
        record = _record_of(key, issued)
        if record is None:
            continue
        last = superseded_by(record, objects)
        if last is not None:
            if len(held) > 1 and each.get('superseded_by') == last[0]:
                continue
            said = superseded_words(*last)
        elif since_issue(record, objects):
            said = 'not current: inputs changed since issue'
        else:
            continue
        out.append(said[0].upper() + said[1:] if len(held) == 1
                   else f'{each.get("of")}, revision {each["revision"]}: {said}')
    return out


def _record_of(key: Any, issued: Sequence[DerivationRecord]) -> DerivationRecord | None:
    return next((one for one in issued if one.sha256 == key or (
        isinstance(key, tuple) and one.revision == key[1] and one.specification is not None
        and key[0] in (one.specification['name'], one.aliases.get(
            one.specification['name'])))), None)


def issued_in(report: Any, objects: Mapping[str, Any]) -> list[dict[str, str]]:
    """Every issued specification a report is of, once each: its `specification` and `revision`, and
    `by` whom and `when` it was issued, as its derivation in the project records it. None for a
    report of a run, or of a specification nobody issued."""
    held = [each for block in getattr(report, 'blocks', ()) if isinstance(block, Mapping)
            and isinstance(each := block.get('standing'), Mapping) and each.get('revision')]
    issued = [each for each in objects.values()
              if isinstance(each, DerivationRecord) and each.frozen] if held else []
    out: list[dict[str, str]] = []
    for each in held:
        record = _record_of(each.get('record') or (each.get('of'), each['revision']), issued)
        if record is None or record.issued is None:
            continue
        said = {'specification': unmarked(str(each.get('of'))), 'revision': str(each['revision']),
                'by': str(record.issued['by']), 'when': when_said(record.issued['at'])}
        if said not in out:
            out.append(said)
    return out


def stands_said(record: DerivationRecord, objects: Mapping[str, Any]) -> str:
    """How an issued revision stands, as a table of several says it."""
    last = superseded_by(record, objects)
    return superseded_words(*last) if last else (
        'not current: inputs changed since issue' if since_issue(record, objects) else 'in force')


def _as_now(block: Any, objects: Mapping[str, Any], issued: Sequence[DerivationRecord]) -> Any:
    """A block of a report with how each revision in it stands said as it is now, so that a page
    does not say otherwise than its heading does."""
    if not isinstance(block, Mapping):
        return block
    text = str(block.get('text', ''))
    if rows := block.get('stands'):
        head, rule, *lines = text.split('\n')
        for k, key in enumerate(rows):
            if (record := _record_of(key, issued)) is not None and k < len(lines):
                lines[k] = f'{lines[k].rpartition(" | ")[0]} | {stands_said(record, objects)} |'
        return {**block, 'text': '\n'.join([head, rule, *lines])}
    each = block.get('standing')
    if not isinstance(each, Mapping) or not each.get('superseded_by'):
        return block
    record = _record_of(each.get('record') or (each.get('of'), each.get('revision')), issued)
    last = superseded_by(record, objects) if record is not None else None
    if last is None or last[0] == each['superseded_by']:
        return block
    was = re.escape(str(each['superseded_by']))
    text = re.sub(rf'superseded by revision {was} on \d{{4}}-\d\d-\d\d', superseded_words(*last), text)
    return {**block, 'text': re.sub(rf'Superseded by Revision {was}(?=\n|$)',
                                    f'Superseded by Revision {last[0]}', text)}


def of_object(objects: Mapping[str, Any], name: str) -> str:
    """How the issued revision an object is stands, in words for whoever is handed a file of it;
    '' for one in force that is current, and for an object no derivation issued."""
    for environment in objects.values():
        for revision in _revisions_of(environment, name):
            record = objects.get(revision['record'])
            if not isinstance(record, DerivationRecord):
                continue
            last = superseded_by(record, objects)
            said = superseded_words(*last) if last else (
                'not current: inputs changed since issue' if since_issue(record, objects) else '')
            return said and f'Revision {record.revision}, {said}'
    return ''


def _revisions_of(environment: Any, name: str) -> list[Mapping[str, Any]]:
    return [each for entry in environment.specifications for each in entry['revisions']
            if name in (each['specification'], (each.get('tones') or {}).get('name'))
            ] if isinstance(environment, Environment) else []


def marked(report: Any, objects: Mapping[str, Any]) -> Any:
    """The report with `now` in its marking, which is on every page; itself where nothing has
    become of it. What an issued report is held to is itself, and not this."""
    said = now(report, objects)
    if not said:
        return report
    out = copy.copy(report)
    issued = [each for each in objects.values() if isinstance(each, DerivationRecord) and each.frozen]
    out.blocks = [_as_now(block, objects, issued) for block in report.blocks]
    typed = str(getattr(report, 'marking', '')).strip()
    out.marking = '; '.join(filter(None, (*said, typed)))
    if not typed:
        out.marking_color = 'red'
    return out


def origin_banner(report: Any) -> str:
    """What the head and foot of every page say of where the data of a report's derivations is
    from: that some is simulated, or that nothing rules it out since an origin is not stated.
    Blank where every one is measured. It is not the marking, which a person types."""
    marks = {str(mark) for block in getattr(report, 'blocks', ()) if isinstance(block, Mapping)
             and isinstance(block.get('standing'), Mapping)
             for mark in block['standing'].get('marks', ())}
    return ('SIMULATED' if 'simulated data' in marks else
            'ORIGIN NOT STATED' if 'simulated data not ruled out' in marks else '')


def _titled(report: Any) -> bool:
    """Whether a report begins with its own title as a heading: a sheet handed on alone."""
    first = next(iter(getattr(report, 'blocks', ())), {})
    title = str(getattr(report, 'title', ''))
    line = str(first.get('text', '')).partition('\n')[0].replace('`', '')
    return bool(title) and line == f'## {title}'


#: how a report of derivations runs over pages. The page of any report keeps each block whole, which
#: is right for a figure and leaves half a page blank before a long table; here a table runs on, with
#: its heading row on each page and no row cut in two, a heading stays with what it heads, a name
#: with nowhere to break is broken at the edge, and a number is not
_LONG = '''@page { @bottom-right { content: "Page " counter(page) " of " counter(pages);
  font-size: 8pt; color: #1f2328; } }
@media print {
  .block.text, section { break-inside: auto !important; }
  .block.plot, .block.panels, section:has(canvas), section:has(svg) { break-inside: avoid !important; }
  .block.text .tablewrap, section .tablewrap { overflow: visible !important; }
  .block.text tr, .block.text li, section tr, section li { break-inside: avoid; }
  .block.text thead, section thead { display: table-header-group; }
  .block.text :is(h2, h3, h4, h5), section :is(h2, h3, h4, h5) { break-after: avoid; }
  .block:has(.heads), section:has(.heads), .heads { break-after: avoid !important; }
  /* the last rows of a table and the last lines of a list are not a page of their own, and what
     is said under a table stays with it */
  tbody tr:nth-last-child(-n + 3):not(:first-child), li:nth-last-child(-n + 3):not(:first-child),
  .tablewrap + p { break-before: avoid; }
  p:has(+ .tablewrap), tbody tr:nth-child(-n + 2):not(:last-child) { break-after: avoid; }
  .block.text p, section p, .block.text li, section li { orphans: 3; widows: 3; }
  /* and a section of a few lines, or the short table of a revision, is all on one page */
  .block.text:not(:has(table, [data-contents], li:nth-child(7), p:nth-of-type(4))),
  section:has(> .text):not(:has(table, [data-contents], li:nth-child(7), p:nth-of-type(4))),
  .block.text:has(.tight), section:has(.tight) { break-inside: avoid !important; }
}
/* one plot alone has the room of a figure, unless it is set as one of two beside each other */
.panels[style*="--columns: 1"]:not(:has(.cell + .cell)) .panel { height: 262px !important; }
.reads th { text-align: left; }
.reads th, .reads td { padding: .1rem 1rem .1rem 0; vertical-align: top; }
/* a name has room for a word of it: it is broken between its words, not in one */
.reads td:nth-child(-n + 2):has(code) { min-width: 9em; }
.reads th[style*="right"] { text-align: right; }
.block.text code, section code, .block.text h2, section h2 { overflow-wrap: anywhere; }
.block.text td[style*="right"], section td[style*="right"] { white-space: nowrap; }
'''


def number_css(report: Any) -> str:
    """The page number of a run's report on each printed page (its first block asks, `numbered`): one
    of several pages, passed on, is not whole without it. Empty for a report that numbers its own."""
    if standing_words(report) or not any(
            block.get('numbered') for block in getattr(report, 'blocks', ())):
        return ''
    return ('\n@page { @bottom-right { content: "Page " counter(page) " of " counter(pages); '
            'font-size: 8pt; color: #1f2328; } }\n')


def margin_css(report: Any) -> str:
    """The stylesheet that puts the report's marking and `standing_words` in the margins of every
    printed page, in place of the strips the page draws them in on a screen. Empty for a report
    with neither. It goes after the report identity's own (`identity.page_css`), which has the
    corners, and says the same of the marking."""
    marking = str(getattr(report, 'marking', '')).strip()
    banner = origin_banner(report)
    # one that a person typed as the marking is said once
    lines = [each for each in dict.fromkeys((marking, banner)) if each]
    marked = ' "\\A" '.join(map(_css_string, lines))
    standing = standing_words(report)
    if not marking and not standing:
        return ''
    color = '#d02b2b' if getattr(report, 'marking_color', 'ink') == 'red' else '#1f2328'
    heavy = f'font-size: 10pt; font-weight: 700; letter-spacing: .12em; color: {color};'
    top, side = MARGINS
    rules = []
    if lines:
        rules.append(f'  @top-center {{ content: {marked}; white-space: pre-line; {heavy} }}')
    if standing:
        # one box has one font: under a marking the line is set as the marking is, but smaller
        foot = f'{marked} "\\A" ' if lines else ''
        style = (f'font-size: 8pt; font-weight: 700; color: {color};' if lines
                 else 'font-size: 8pt; color: #1f2328;')
        rules.append(f'  @bottom-center {{ content: {foot}{_css_string(standing)}; '
                     f'white-space: pre-line; {style} }}')
    else:
        rules.append(f'  @bottom-center {{ content: {_css_string(marking)}; {heavy} }}')
    return (f'\n@page {{ margin: {top}in {side}in;\n' + '\n'.join(rules) + ' }\n'
            '@media print {\n'
            '  .marking.top, .marking.bottom, [data-testid^="report-marking"] '
            '{ display: none !important; }\n'
            # what a pointer works on a screen
            '  .controls { display: none; }\n'
            '  body, body.marked { display: block; padding: 0; }\n}\n'
            + (_LONG if standing else '')
            + ('h1.title, #report > h1 { display: none; }\n' if _titled(report) else ''))
