"""Identity and issue: which report, which revision, where it ends, and
no silent reissue (report feature `report_identity`).

A page that cannot say which report and which revision it belongs to,
or where the report ends, cannot be told apart from a page of another
report, and a reader cannot tell a complete copy from a partial one.
With the feature on, every printed page carries the laboratory, the
report number and revision, the title and page n of N, and the first
page carries the identification block: the laboratory's address, where
the work was done, the customer and contact, the dates of receipt, test
and issue, the people authorizing the report with a blank line for each
signature, and the statement that the report is not reproduced except
in full. The report closes with "End of report." (or "End of
amendment.").

Every field is entered by the author (`identify`). The program never
writes a report number, a revision, a date or a name of its own: a
field not yet entered shows as not entered, and the report cannot be
issued until each one the identification needs is there (`missing`).

A report is a draft until it is issued. Issuing it (`report.issue`)
records the revision issued, with the SHA-256 of the issued document
and of its content. From then on the report is not changed under that
identity: an export whose content differs from what was issued is
refused (`guard`), whatever changed, a block, a number or the data
under a figure. How a build of the program draws it is not its content,
nor is the last digit of a computed number (`content_hash`).
A change after issue is an amendment (`amend`): its own revision, the
report it amends by number, revision and date, and a table of what
changed (where, what it said, what it now says, and why), which is then
issued in turn. The original's record is kept.

The paginated issued form is a PDF printed from the same page
(`report.print`); the page numbers are the print engine's own page
counters, so page n of N is what the PDF holds.
"""

from __future__ import annotations

import hashlib
import html
import json
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any

import numpy as np

from ..core import acts

#: the feature's key in `report.features`
FEATURE = 'report_identity'

#: the statement on the first page while `full_only` is on (the default)
FULL_ONLY = ('This report shall not be reproduced except in full without '
             'the written approval of the laboratory.')

#: what a field not yet entered shows, on the page and in a refusal
NOT_ENTERED = 'not entered'

#: the last line of an amendment
END_AMENDMENT = 'End of amendment.'

#: the printed page's margins in inches, (top and bottom, sides): room
#: for the identity line above and the page number below
MARGINS = (0.75, 0.6)


@dataclass(frozen=True)
class Field:
    """One identification field the author enters.

    `required` fields must be entered before the report is issued.
    """

    key: str
    label: str
    required: bool = True


#: the fields, in the order the identification block lists them
FIELDS: tuple[Field, ...] = (
    Field('number', 'Report number'),
    Field('revision', 'Revision'),
    Field('laboratory', 'Laboratory'),
    Field('address', 'Laboratory address'),
    Field('location', 'Location of the work'),
    Field('customer', 'Customer'),
    Field('contact', 'Customer contact'),
    Field('received', 'Date of receipt of the item'),
    Field('tested', 'Date of test'),
    Field('issued', 'Date of issue'),
    Field('authorized', 'Authorized by'),
    Field('distribution', 'Distribution', required=False),
)

#: the fields by key
BY_KEY: dict[str, Field] = {field.key: field for field in FIELDS}

#: the fields a report template carries: the laboratory's, which are
#: the same on every report it writes. A number, a revision, a status
#: or an issue record never passes from one report to the next.
TEMPLATE_FIELDS = ('laboratory', 'address', 'full_only')

#: what changes only by issuing (`record_issue`) and amending (`amend`)
_CONTROLLED = ('status', 'amends', 'changes', 'record')

#: the parts of one change in an amendment's table, and which must be
#: given (the reason where appropriate: a corrected typing error needs none)
CHANGE_PARTS = ('where', 'was', 'now', 'reason')
_CHANGE_REQUIRED = ('where', 'was', 'now')


def _identity(report: Any) -> dict[str, Any]:
    return dict(getattr(report, 'identity', None) or {})


def value(report: Any, key: str) -> Any:
    """What the author entered for field `key` ('' or [] when nothing),
    or the report's `status` ('draft' until issued) or `full_only`
    (True until turned off)."""
    held = _identity(report)
    if key == 'status':
        return held.get('status', 'draft')
    if key == 'full_only':
        return bool(held.get('full_only', True))
    if key == 'authorized':
        return list(held.get('authorized', []))
    return str(held.get(key, ''))


def record(report: Any) -> list[dict[str, Any]]:
    """The issue record: one entry per revision issued, oldest first,
    each with its number, revision, status, date of issue, the SHA-256
    of the issued PDF and of its content, the file written, and for an
    amendment the changes it made."""
    return [dict(entry) for entry in _identity(report).get('record', [])]


def _people(given: Any) -> list[str]:
    if isinstance(given, str):
        lines = given.splitlines()
    elif isinstance(given, Iterable):
        lines = list(given)
    else:
        raise TypeError(f'authorized is a list of names, not '
                        f'{type(given).__name__}')
    out = []
    for line in lines:
        if not isinstance(line, str):
            raise TypeError(f'authorized: each name is a str, not '
                            f'{type(line).__name__}')
        if line.strip():
            out.append(line.strip())
    return out


def identify(report: Any, by: Any = None, **fields: Any) -> None:
    """Enter identification fields on `report`. `by` is who does
    (`core.acts.who`), kept for each person named in `authorized`.

    Each keyword is a key of `FIELDS`, a string ('' clears it), except
    `authorized`, the people authorizing the report, one per entry or
    one per line ("name, role"), and `full_only`, whether the first
    page says the report is not reproduced except in full (True by
    default).

    Refused before anything changes: an unknown field; the status, the
    amendment and the issue record, which change only by issuing and
    amending; a value of the wrong type; and the number or revision of
    a report that has been issued, which change only by an amendment.

    Raises
    ------
    ValueError
        For a refusal; the message names the field and the reason.
    TypeError
        When a value is of the wrong type.
    """
    held = _identity(report)
    issued = bool(held.get('record'))
    changes: dict[str, Any] = {}
    for key, given in fields.items():
        if key in _CONTROLLED:
            raise ValueError(f'{key} is not entered: it changes only by '
                             'Issue and Amend')
        if key == 'full_only':
            if not isinstance(given, bool):
                raise TypeError(f'full_only is True or False, not '
                                f'{type(given).__name__}')
            changes[key] = given
            continue
        if key not in BY_KEY:
            raise ValueError(f'unknown identification field {key!r}; the '
                             f'fields are: {", ".join([*BY_KEY, "full_only"])}')
        if key == 'authorized':
            changes[key] = _people(given)
            continue
        if not isinstance(given, str):
            raise TypeError(f'{BY_KEY[key].label} is a str, not '
                            f'{type(given).__name__}')
        if issued and key in ('number', 'revision') \
                and given.strip() != str(held.get(key, '')):
            raise ValueError(
                f'{BY_KEY[key].label} cannot change: the report was issued '
                f'as {_name(held)}, and a change after issue is an '
                'amendment: Amend, then Issue')
        changes[key] = given.strip()
    for key, given in changes.items():
        # a blank field, and the statement left on (its default), are
        # not stored, so a report with nothing entered stores nothing
        if given is True or (given in ('', []) and key != 'full_only'):
            held.pop(key, None)
        else:
            held[key] = given
    if 'authorized' in changes:
        _keep(held, 'named', acts.standing(held.get('named'), _named(held), by))
    report.identity = held


def _keep(held: dict[str, Any], key: str, value: list) -> None:
    """`value` under `key`, or nothing under it for none."""
    if value:
        held[key] = value
    else:
        held.pop(key, None)


def _named(held: Mapping[str, Any]) -> list[tuple[str, str]]:
    return [(f'{person} named', person) for person in held.get('authorized', [])]


def _by_whom(held: Mapping[str, Any]) -> list[dict[str, Any] | None]:
    """Who named each person authorizing the report, None where it is not recorded."""
    done = {each['act']: each for each in acts.checked(held.get('named'))}
    return [done.get(what) for what, _person in _named(held)]


def named_by(report: Any) -> list[tuple[str, dict[str, Any] | None]]:
    """(each person named to authorize `report`, who named them; None where not recorded)."""
    held = _identity(report)
    return list(zip(held.get('authorized', []), _by_whom(held), strict=True))


def named(report: Any) -> list[str]:
    """Who named each person authorizing `report`, a line each."""
    held = _identity(report)
    return [acts.line(what, each) if each is not None
            else f'{person}, not recorded who named them'
            for (what, person), each in zip(_named(held), _by_whom(held), strict=True)]


def amended_by(report: Any) -> str:
    """Who made `report` the amendment it is, in words; '' for one that is not an
    amendment, and that it is not recorded where nothing says."""
    held = _identity(report)
    if not held.get('amends'):
        return ''
    done = acts.checked(held['amends'].get('acts'))
    return acts.line(done[-1]['act'], done[-1]) if done else 'Not recorded: who made the amendment'


def not_recorded(report: Any) -> str:
    """What the identification holds that nobody is on record for, in one line; '' for
    nothing."""
    held = _identity(report)
    said = [f'who named {person} to authorize the report'
            for person, each in zip(held.get('authorized', []), _by_whom(held), strict=True)
            if each is None]
    if held.get('amends') and not held['amends'].get('acts'):
        said.append('who made the amendment')
    return f'Not recorded: {"; ".join(said)}.' if said else ''


def record_edit(report: Any, done: str, words: Any, by: Any) -> str:
    """Keep with `report` that `by` did `done` in the report editor, and return it in
    words. The same thing done again by the same one is one act, at its last time."""
    held, act = _identity(report), acts.act(done, by, words)

    def same(other: Mapping[str, Any]) -> bool:
        return all(other.get(key) == act.get(key) for key in ('act', 'by', 'name', 'level'))

    held['edits'] = [*(each for each in acts.checked(held.get('edits')) if not same(each)), act]
    report.identity = held
    return acts.line(done, act)


def edits(report: Any) -> list[str]:
    """Who last did each thing in the report editor, a line each."""
    return [acts.line(each['act'], each) for each in acts.checked(_identity(report).get('edits'))]


#: where a report issued keeps whether it drew on a derivation
OF_A_DERIVATION = 'of_a_derivation'
#: what the project said of its article and its operator when the report was issued, so that a word
#: changed there since is no change of the issued report
PROJECT_DETAILS = 'project_details'

#: where a report keeps who turned off a feature that held entries, each act by its key
TURNED_OFF = 'turned_off'


def record_off(report: Any, off: Mapping[str, str], by: Any) -> None:
    """Keep that `by` turned off the features `off`, each {its key: its title}, and forget it
    of each one that is on again."""
    from .features import enabled

    held = _identity(report)
    kept = {key: act for key, act in {**held.get(TURNED_OFF, {}), **{
        key: acts.act(f'{title} turned off', by, title) for key, title in off.items()}}.items()
        if key not in enabled(report)}
    held.pop(TURNED_OFF, None)
    report.identity = {**held, TURNED_OFF: kept} if kept else held


def turned_off(report: Any) -> list[str]:
    """Who turned off each feature that held entries and is still off, a line each."""
    from .features import enabled

    return [acts.line(each['act'], each) for key, act in _identity(report).get(
        TURNED_OFF, {}).items() if key not in enabled(report) for each in acts.checked([act])]


def _name(held: Mapping[str, Any]) -> str:
    number = str(held.get('number', '')) or f'(number {NOT_ENTERED})'
    revision = str(held.get('revision', '')) or f'({NOT_ENTERED})'
    return f'Report {number}, Revision {revision}'


def name(report: Any) -> str:
    """'Report R-0037, Revision 1': the identity every page carries,
    with '(number not entered)' in place of what is missing."""
    return _name(_identity(report))


def missing(report: Any) -> list[str]:
    """The labels of the fields the identification needs that are not
    entered, in order; empty when it is complete."""
    held = _identity(report)
    return [field.label for field in FIELDS
            if field.required and not held.get(field.key)]


def amendment(report: Any) -> int:
    """Which amendment the report is (1 for the first), or 0 when it is
    not an amendment. Counted from the issue record, never entered: the
    amendments issued before it, and itself. One whose record is of the
    first form (`FORM`) was printed with the count one short, and says on
    its page what it said when it was issued."""
    held = _identity(report)
    if not held.get('amends'):
        return 0
    before = sum(1 for entry in held.get('record', [])
                 if entry.get('status') == 'amended'
                 and (entry.get('number'), entry.get('revision'))
                 != (held.get('number'), held.get('revision')))
    return before + (0 if needs_first_form(report) else 1)


def end_mark(report: Any) -> str:
    """The report's last line: 'End of amendment.' for an amendment,
    otherwise the skeleton's 'End of report.'."""
    from .skeleton import END

    return END_AMENDMENT if _identity(report).get('amends') else END


#: the key on a page block that says when it was checked rather than what
#: the report holds (`report.data_index`): the time of the last check, the
#: project file as it then stood. Reading the same report later or saving
#: it moves them, so they stay out of `content_hash`.
STAMP = 'stamp'
#: and the only words such a block is left out for, the index's two lines
_CHECK_WORDS = re.compile(r'<p class="index-(?:check|analysis)">[^<]*</p>')

#: the key on a page block that says who is not on record for what the report
#: holds. A reader takes it as part of the report, so it is in `content_hash`.
#: A page issued with a hash of the first form was drawn before these lines
#: were, so there, and only for a line that says no more than that, it is out.
UNRECORDED = 'unrecorded'
_UNRECORDED_WORDS = re.compile(r'<p class="[^"<]*">Not recorded: [^<]*</p>'
                               r'(?:<style>[^<]*</style>)?')


def outside(block: Mapping[str, Any], first_form: bool = False) -> bool:
    """Whether a page block is no part of what an issue's hash is of: the line of a
    check, or in the first form one of what is not recorded. A block with either key that says
    anything else is hashed as any other."""
    words = str(block.get('html', ''))
    return bool(block.get(STAMP) and _CHECK_WORDS.fullmatch(words)
                or first_form and block.get(UNRECORDED) and _UNRECORDED_WORDS.fullmatch(words))


#: the form of the hash an issue record holds, kept beside it: what the report says, its
#: figures' numbers as closely as a reader can tell them apart (`content_hash`). A record that
#: names none is of the first form, which was of the page as drawn, each number to its last
#: digit (`report.first_form`).
FORM = 2

#: how an issue record says its overlaid densities were drawn (`overlays`), one that says nothing
#: having joined their points (`joined_overlays`)
STEPPED = 'steps'

#: a computed number is hashed as its sign and the whole step its logarithm falls in, a step being
#: one part in a million of the number, wherever it stands on a logarithmic axis. The steps begin
#: off the round numbers an axis is made of, so that no last digit takes one across.
_STEPS = 1.0 / math.log10(1.0 + 1e-6)
_OFFSET = 0.1234567
#: and a value this far under the largest of its series is nothing: 90 dB in power, 180 dB in
#: amplitude, under which a computed zero is another number on another computer
_FLOOR = 1e-9

#: how a view or a page is drawn rather than what it says, out of `content_hash`: a line's dash
#: and marker, the side of a limit that is shaded, a plot's height, the legend of small plots, and
#: the block of the report a page block came from
_BLOCK_STYLE = ('block', 'index', 'short', 'panels')
_VIEW_STYLE = ('dash', 'dash_name', 'marker', 'limit_side')
#: and what the core's own page is told to draw with
_PAGE_STYLE = ('edit', 'fill', 'theme', 'viridis', 'marks_color', 'curve_width', 'curve_colors')
_CORE_DATA = '<script id="data" type="application/json">'

#: attributes of a text's markup that are only its styling; a cell's mark is not (`_MARK`)
_STYLING = ('class', 'style', 'id')
_MARK = 'mark-'


class _Words(HTMLParser):
    """What a text's markup says, without how it is styled."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.said: list[Any] = []
        self._in_style = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._in_style = tag == 'style'
        for key, given in attrs:
            if key == 'class':
                self.said += [[key, each] for each in (given or '').split()
                              if each.startswith(_MARK)]
            elif key not in _STYLING:
                self.said.append([key, given])

    def handle_endtag(self, tag: str) -> None:
        self._in_style = False

    def handle_data(self, data: str) -> None:
        if data.strip() and not self._in_style:
            self.said.append(data)


def words_of(markup: str) -> list[Any]:
    """What HTML says: its words, a run for each element that breaks them, and what it points to
    or marks (an image, a cell out of its limit). Not its elements, classes or styles."""
    read = _Words()
    read.feed(markup)
    read.close()
    return read.said


def _said(node: Any, style: Sequence[str]) -> Any:
    """A page's data without its styling, a text as its words."""
    if isinstance(node, Mapping):
        return {key: words_of(str(each)) if key == 'html' else _said(each, _VIEW_STYLE)
                for key, each in node.items() if key not in style}
    if isinstance(node, (list, tuple)):
        return [_said(each, _VIEW_STYLE) for each in node]
    return node


def stated(report: Any) -> dict[str, Any]:
    """What the margins of a report's printed pages say, as data rather than as a stylesheet:
    who issued it under which identity, its marking's color, and how its derivations stood."""
    held = _identity(report)
    return {'marking_color': str(getattr(report, 'marking_color', 'ink')),
            **{key: str(held.get(key, '')) for key in ('laboratory', 'number', 'revision')},
            'status': str(held.get('status', 'draft')),
            'standing': [block['standing'] for block in getattr(report, 'blocks', ())
                         if isinstance(block, Mapping) and block.get('standing')]}


def _held(page: str) -> dict[str, Any]:
    """The data a page is drawn from, the shell's or the core's own, without how it is told to
    draw it."""
    from .viewer import read_viewer

    if '<script id="report-data"' in page:
        held = read_viewer(page)
        return {key: held[key] for key in ('title', 'marking', 'stated', 'blocks')
                if key in held}
    if _CORE_DATA in page:
        start = page.index(_CORE_DATA) + len(_CORE_DATA)
        held = json.loads(page[start:page.index('</script>', start)])
        return {key: each for key, each in held.items() if key not in _PAGE_STYLE}
    raise ValueError('this page holds no report')


def _stepped(values: np.ndarray, floor: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """The sign and the step of each number (`_STEPS`), both 0 where it is zero, under `floor`
    or not finite."""
    size = np.abs(values)
    held = np.isfinite(values) & (size > 0) & (size >= floor)
    signs = np.zeros(values.shape, dtype=np.int64)
    steps = np.zeros(values.shape, dtype=np.int64)
    signs[held] = np.sign(values[held])
    steps[held] = np.floor(np.log10(size[held]) * _STEPS + _OFFSET)
    return signs, steps


def _in_steps(values: np.ndarray, missing: Sequence[int] = ()) -> dict[str, Any]:
    """A series by the step of each value, a complex one by its real and imaginary parts under the
    one floor. A value that is not finite is named by its place, and so is one of `missing`,
    where a list holds nothing."""
    values = values.astype(np.complex128 if values.dtype.kind == 'c' else np.float64)
    size = np.abs(values)
    scale = float(size[np.isfinite(size)].max(initial=0.0))
    parts = np.stack([values.real, values.imag]) if values.dtype.kind == 'c' else values
    signs, steps = _stepped(parts, _FLOOR * scale)
    names = {int(at): str(parts.flat[at]) for at in np.flatnonzero(~np.isfinite(parts))}
    names.update(dict.fromkeys(missing, 'none'))
    return {'kind': values.dtype.kind, 'signs': signs, 'steps': steps,
            'not_finite': [[at, names[at]] for at in sorted(names)]}


def _alone(number: float) -> dict[str, int] | str:
    """A number that is no part of a series by its step; one that is not finite by its name."""
    if not math.isfinite(number):
        return str(number)
    sign, step = _stepped(np.array([number]))
    return {'sign': int(sign[0]), 'step': int(step[0])}


def _as_read(node: Any) -> Any:
    """A page's data with its computed numbers reduced to what a reader can tell apart, since
    their last digits differ from one kind of processor to another: each to a part in a million
    of itself (`_STEPS`), in a series, which is an array or a list of nothing but numbers, down
    to `_FLOOR` of its largest. Whole numbers and text stay as they are, a number written in a
    text among them."""
    if isinstance(node, np.ndarray):
        return _in_steps(node) if node.dtype.kind in 'fc' else node
    if isinstance(node, Mapping):
        return {key: _as_read(each) for key, each in node.items()}
    if isinstance(node, (list, tuple)):
        kinds = set(map(type, node))
        if float in kinds and kinds <= {float, int, type(None)}:
            missing = [at for at, each in enumerate(node) if each is None]
            return _in_steps(np.array(node, dtype=np.float64), missing)
        return [_as_read(each) for each in node]
    return _alone(node) if isinstance(node, float) else node


def content_hash(page: str) -> str:
    """The SHA-256 (hex) of what a rendered page says: its title, marking,
    margins' words and blocks, each text by its words, each figure by its
    data as closely as a reader can tell it apart: each computed number to a
    part in a million of itself, and as nothing where it is under a
    billionth of the largest in its series (`_as_read`), so a report issued on one kind of computer is written again on another
    whose arithmetic ends in another last digit. Not how a build draws it (stylesheet, fonts, page rules, markup,
    a line's dash, the viewer), and not the lines on when it was checked
    (`outside`). This is what is compared to tell the issued content from a
    changed one. `page` is the shell's (`report.viewer.viewer_html`) or the
    core's own (`report.render_html`)."""
    from .first_form import digest

    held = _held(page)
    held['blocks'] = [_said(block, _BLOCK_STYLE) for block in held['blocks']
                      if not outside(block)]
    return digest(_as_read(held))


#: a block of either key in the core's own page, an unrecorded one with the
#: comma before it, since it follows a section's head. A quote inside a JSON
#: string is escaped, so no text the author types can match or hide in this.
_KEYED = re.compile(r'(?P<comma>, )?(?P<block>\{"kind": "text", "html": '
                    r'"[^"\\]*(?:\\.[^"\\]*)*", "(?P<key>'
                    f'{STAMP}|{UNRECORDED}'
                    r')": true\})')


def _without(found: re.Match[str]) -> str:
    if not outside(json.loads(found['block'].replace('<\\/', '</')), first_form=True):
        return found[0]
    return (found['comma'] or '') if found['key'] == STAMP else ''


def _first_form_hash(page: str) -> str | None:
    """What a record of the first form is compared with: the hash the shell's
    page carries for it (`report.first_form`), or that of the core's own page
    as text, without what is `outside` it and whatever fixed its theme."""
    from .viewer import read_viewer

    if '<script id="report-data"' in page:
        return read_viewer(page).get('first_form')
    held = _KEYED.sub(_without, page).replace('"theme": "light", "curve_width"',
                                          '"theme": null, "curve_width"', 1)
    return hashlib.sha256(held.encode('utf-8')).hexdigest()


def needs_first_form(report: Any) -> bool:
    """Whether the revision a report carries was issued with a hash of the first form."""
    entry = _issued_entry(_identity(report))
    return entry is not None and 'form' not in entry


def joined_overlays(report: Any) -> bool:
    """Whether the revision a report carries was issued with two overlaid densities each drawn
    as a line through its points, as every one was until they were drawn flat across their bins.
    It is drawn so again, since a copy of an issued report is the report as issued."""
    entry = _issued_entry(_identity(report))
    return entry is not None and entry.get('overlays') != STEPPED


def issued_index(report: Any) -> dict[str, Any] | None:
    """What the data index of the revision a report carries listed when it was issued
    (`data_index.as_printed`); None for a draft, and where the record does not hold it."""
    return (_issued_entry(_identity(report)) or {}).get('index')


def _issued_entry(held: Mapping[str, Any]) -> dict[str, Any] | None:
    """The record entry of the revision the report now carries, when it
    has been issued."""
    if held.get('status', 'draft') == 'draft':
        return None
    for entry in reversed(held.get('record', [])):
        if (entry.get('number') == held.get('number')
                and entry.get('revision') == held.get('revision')):
            return dict(entry)
    return None


def act_on_issued(report: Any, done: str, by: Any) -> None:
    """Keep that `by` did `done` on `report` after it was issued, which the issued
    page does not say; nothing for a draft, or where nobody says who."""
    from .features import enabled

    held = _identity(report)
    if by is None or FEATURE not in enabled(report) or _issued_entry(held) is None:
        return
    held['since_issue'] = [*acts.checked(held.get('since_issue')), acts.act(done, by, '')]
    report.identity = held


def since_issue(report: Any) -> str:
    """What was done on an issued report since, that what was issued stands, and how
    the page changes, in words; '' for a draft and for an issued report left alone."""
    held = _identity(report)
    entry, done = _issued_entry(held), acts.checked(held.get('since_issue'))
    if entry is None or not done:
        return ''
    return (f'{_name(held)} was issued on {entry.get("issued") or "its date"} and stands as '
            'issued. Recorded in the project since: '
            + '; '.join(acts.line(each['act'], each) for each in done)
            + '. The page changes only through an amendment: Amend, then Issue.')


#: said where a record of the first form does not agree, which cannot tell the two apart
_TO_THE_LAST_DIGIT = (
    'Its issue record was made by an earlier Hertzforge, to the last digit of its figures, and a '
    'different kind of computer can give another last digit without anything having changed. ')


def guard(report: Any, page: str) -> None:
    """Refuse to write `page` (the report rendered for export) when the
    report has been issued and the page differs from what was issued.

    A report that is a draft, or the feature switched off, passes: a
    draft says so on every page. An issued report whose content is
    unchanged passes too, since that is a copy of the issued document.

    Raises
    ------
    ValueError
        Naming the issued revision and how to make the change.
    """
    from .data_index import FEATURE as INDEX
    from .features import enabled

    if FEATURE not in enabled(report):
        return
    held = _identity(report)
    entry = _issued_entry(held)
    if entry is None:
        return
    form = entry.get('form')
    if form not in (None, FORM):
        raise ValueError(f'{_name(held)} was issued by a newer Hertzforge, which this one cannot '
                         'compare it with; update Hertzforge to write it again')
    if entry.get('content') != (_first_form_hash(page) if form is None else content_hash(page)):
        if since_issue(report):
            raise ValueError(since_issue(report))
        if form is None and INDEX in enabled(report):
            # one hash of the index and the rest, and an index that listed whatever the project
            # then held: which of them differs cannot be told (`report.first_index`)
            raise ValueError(
                f'{_name(held)} was issued on {entry.get("issued") or "its date"} by an earlier '
                'Hertzforge, and its data index cannot be verified against its issue record: '
                'the index listed what the project then held, which the record does not say. '
                'Whether the rest is as issued cannot be told either, so it is not written '
                f'again under its identity. {_TO_THE_LAST_DIGIT}To write it, Amend, then Issue.')
        raise ValueError(
            f'{_name(held)} was issued on {entry.get("issued") or "its date"} '
            'and has changed since; an issued report is not written again '
            f'under its identity. {_TO_THE_LAST_DIGIT if form is None else ""}'
            'A change after issue is an amendment: Amend, then Issue.')


def issue_ready(report: Any, objects: Mapping[str, Any] | None = None,
                object_groups: Sequence[Mapping[str, Any]] | None = None
                ) -> str:
    """Check that `report` can be issued now, and return the status it
    will carry once issued: 'issued', or 'amended' for an amendment.

    Refused: the feature not enabled; a report already issued (a change
    is an amendment); a field the identification needs not entered;
    and, with skeleton sections on and `objects` given, a section still
    owed (section 9 read off the findings register while that feature
    is on, as `Project.report_check` reads it). With the flash report
    on, what that page still owes (`report.flash.check`) is read in
    place of the skeleton's sections, which it does not draw.

    Raises
    ------
    ValueError
        For a refusal; the message names what stands in the way.
    """
    from .features import enabled

    title = getattr(report, 'title', '')
    if FEATURE not in enabled(report):
        raise ValueError(f'report {title!r} does not have Identity and issue '
                         'enabled, so it has no identity to issue under')
    held = _identity(report)
    if held.get('status', 'draft') != 'draft':
        raise ValueError(f'{_name(held)} is already issued; a change after '
                         'issue is an amendment: Amend, then Issue')
    gaps = missing(report)
    if gaps:
        raise ValueError(f'{_name(held)} cannot be issued: '
                         f'{", ".join(gaps)} {"is" if len(gaps) == 1 else "are"}'
                         f' {NOT_ENTERED}')
    if objects is not None:
        from .persons import unsettled

        if waiting := unsettled(report, objects):
            raise ValueError(f'{_name(held)} cannot be issued: {"; ".join(waiting)}')
    from .flash import FEATURE as FLASH
    from .skeleton import FEATURE as SKELETON

    if objects is not None and FLASH in enabled(report):
        # a flash report is its one page: what it owes is the page's,
        # not the skeleton's sections, which it does not draw
        from .flash import check as flash_check

        owed = flash_check(report, objects, object_groups)
        if owed:
            raise ValueError(f'{_name(held)} cannot be issued while the flash '
                             f'report owes {len(owed)} '
                             f'part{"s" * (len(owed) != 1)}: '
                             + '; '.join(owed))
    elif objects is not None and SKELETON in enabled(report):
        from .findings import check as register_check
        from .skeleton import check

        owed = register_check(report, check(report, objects, object_groups))
        if owed:
            raise ValueError(f'{_name(held)} cannot be issued while it owes '
                             f'{len(owed)} section{"s" * (len(owed) != 1)}: '
                             + '; '.join(map(str, owed)))
    return 'amended' if held.get('amends') else 'issued'


def settled(held: Mapping[str, Any]) -> dict[str, Any]:
    """An identity read from a file: a status of issued or amended with no
    record behind it, which an interrupted issue once left, is a draft
    again, so the report can be issued. The record's own entries are
    kept."""
    out = dict(held)
    if out.get('status', 'draft') != 'draft' and _issued_entry(out) is None:
        del out['status']
    return out


def mark_issued(report: Any, status: str,
                objects: Mapping[str, Any] | None = None,
                details: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Set the status `issue_ready` returned: around rendering the issued
    page (the page says it is issued), and when the issue is recorded.
    With the project's `objects`, whether the report draws on a derivation is
    kept with it, so the page says afterward what it was issued saying
    (`persons.marks`), and so are the project's details, `details` where the page was written
    with other ones than it has now. Returns the identity as it was, for `unmark`."""
    if status not in ('issued', 'amended'):
        raise ValueError(f'a report is issued as issued or amended, not '
                         f'{status!r}')
    before = _identity(report)
    held = dict(before)
    held['status'] = status
    if objects is not None:
        from .persons import marks

        held[OF_A_DERIVATION] = marks(report, objects)
        held.pop(PROJECT_DETAILS, None)
        said = getattr(objects, 'details', None) if details is None else details
        if said:
            held[PROJECT_DETAILS] = dict(said)
    report.identity = held
    return before


def details_for(report: Any, objects: Any) -> dict[str, Any]:
    """What the project says of its article and its operator (`Project.details`) as `report` is to
    give it: a draft as it is now, an issued one as it was then."""
    held = _identity(report)
    if held.get('status', 'draft') == 'draft':
        return dict(getattr(objects, 'details', None) or {})
    return dict(held.get(PROJECT_DETAILS) or {})


def unmark(report: Any, before: Mapping[str, Any]) -> None:
    """Put back the identity `mark_issued` returned."""
    report.identity = dict(before)


def record_issue(report: Any, page: str, pdf: bytes, file: str = '') -> dict:
    """Add the revision just issued to the issue record: its number,
    revision, status and date of issue as entered, the SHA-256 of the
    PDF and of what the page it was printed from says, with the form of
    that hash (`FORM`), how its overlaid densities are drawn (`overlays`),
    the file written, and what its data index listed (`index`), when it
    has one. Returns the entry."""
    from .data_index import FEATURE as INDEX
    from .data_index import as_printed
    from .features import enabled

    held = _identity(report)
    entry = {'number': held.get('number', ''),
             'revision': held.get('revision', ''),
             'status': held.get('status', 'draft'),
             'issued': held.get('issued', ''),
             'sha256': hashlib.sha256(pdf).hexdigest(),
             'content': content_hash(page),
             'form': FORM,
             'overlays': STEPPED,
             'file': str(file)}
    if INDEX in enabled(report):
        entry['index'] = as_printed(_held(page)['blocks'])
    if held.get('amends'):
        entry['amends'] = dict(held['amends'])
        entry['changes'] = [dict(change) for change in held.get('changes', [])]
    held['record'] = [*held.get('record', []), entry]
    report.identity = held
    return dict(entry)


def _changes(changes: Any) -> list[dict[str, str]]:
    if isinstance(changes, (Mapping, str)) \
            or not isinstance(changes, Iterable):
        raise TypeError('changes is a list of changes, each a mapping of '
                        f'{", ".join(CHANGE_PARTS)}')
    out = []
    for number, change in enumerate(changes, start=1):
        if not isinstance(change, Mapping):
            raise TypeError(f'change {number} is a mapping of '
                            f'{", ".join(CHANGE_PARTS)}, not '
                            f'{type(change).__name__}')
        unknown = sorted(set(change) - set(CHANGE_PARTS))
        if unknown:
            raise ValueError(f'change {number}: unknown part'
                             f'{"s" * (len(unknown) != 1)} '
                             f'{", ".join(map(repr, unknown))}; the parts '
                             f'are: {", ".join(CHANGE_PARTS)}')
        clean = {}
        for part in CHANGE_PARTS:
            given = change.get(part, '')
            if not isinstance(given, str):
                raise TypeError(f'change {number}: {part} is a str, not '
                                f'{type(given).__name__}')
            clean[part] = given.strip()
        blank = [part for part in _CHANGE_REQUIRED if not clean[part]]
        if blank:
            raise ValueError(f'change {number}: {", ".join(blank)} '
                             f'{"is" if len(blank) == 1 else "are"} '
                             f'{NOT_ENTERED}')
        out.append(clean)
    if not out:
        raise ValueError('an amendment records at least one change')
    return out


def amend(report: Any, changes: Any, *, revision: str,
          number: str | None = None, by: Any = None) -> None:
    """Make the issued `report` an amendment, to be issued in its turn.

    `changes` lists what the amendment changes, each a mapping of
    `where` (the page or section), `was` (what it said), `now` (what it
    says) and, where appropriate, `reason`. `revision` is the
    amendment's own revision, entered by the author; `number`, when
    given, its own report number (otherwise it keeps the original's).
    The amendment refers to the revision it amends by number, revision
    and date of issue, taken from the issue record. Its date of issue
    is cleared, for the author to enter when it is issued. `by` is who
    makes it (`core.acts.who`), kept with what it amends.

    Refused before anything changes: a report not issued (a draft is
    changed in place); a change missing its where, was or now; no
    changes; and a number and revision already issued.

    Raises
    ------
    ValueError
        For a refusal; the message names the reason.
    TypeError
        When a value is of the wrong type.
    """
    from .features import enabled

    held = _identity(report)
    title = getattr(report, 'title', '')
    if FEATURE not in enabled(report):
        raise ValueError(f'report {title!r} does not have Identity and issue '
                         'enabled, so it has nothing issued to amend')
    entry = _issued_entry(held)
    if entry is None:
        raise ValueError(f'{_name(held)} has not been issued; a draft is '
                         'changed in place and needs no amendment')
    clean = _changes(changes)
    if not isinstance(revision, str):
        raise TypeError(f'revision is a str, not {type(revision).__name__}')
    if number is not None and not isinstance(number, str):
        raise TypeError(f'number is a str, not {type(number).__name__}')
    revision = revision.strip()
    new_number = held.get('number', '') if number is None else number.strip()
    if not revision:
        raise ValueError(f'the amendment needs its own revision; the '
                         f'revision is {NOT_ENTERED}')
    if not new_number:
        raise ValueError(f'the amendment needs a report number; the number '
                         f'is {NOT_ENTERED}')
    taken = {(old.get('number'), old.get('revision'))
             for old in held.get('record', [])}
    if (new_number, revision) in taken:
        raise ValueError(f'Report {new_number}, Revision {revision} has '
                         'already been issued; an amendment carries an '
                         'identity of its own')
    held.update(number=new_number, revision=revision, status='draft',
                changes=clean,
                amends={'number': entry.get('number', ''),
                        'revision': entry.get('revision', ''),
                        'issued': entry.get('issued', ''),
                        **({} if by is None else
                           {'acts': [acts.act('Amendment made', by, clean)]})})
    held.pop('issued', None)
    held.pop('since_issue', None)             # the amendment is a draft, whose page says it
    report.identity = held


# ---- the page --------------------------------------------------------------


def _text(given: Any) -> str:
    """Escaped, or the caution 'not entered' when blank."""
    if given:
        return html.escape(str(given))
    return f'<span class="missing">{NOT_ENTERED}</span>'


def status_words(report: Any) -> str:
    """The status as the page says it: 'Draft', 'Draft amendment',
    'Issued' or 'Amendment 1'. A flash report (the report feature
    `flash_report`) is preliminary whatever its status, and says so
    first: 'Preliminary (draft)', 'Preliminary (issued)'."""
    from .features import enabled

    held = _identity(report)
    status = held.get('status', 'draft')
    if status == 'issued':
        words = 'Issued'
    elif status == 'amended':
        words = f'Amendment {amendment(report)}'
    else:
        words = 'Draft amendment' if held.get('amends') else 'Draft'
    if 'flash_report' in enabled(report):
        return f'Preliminary ({words.lower()})'
    return words


def block_html(report: Any) -> str:
    """The identification block for the first page, as HTML.

    The identity rows, then for an amendment the revision it amends and
    its table of changes, then each person authorizing the report with
    a blank line for the signature and the date, and the statement that
    the report is not reproduced except in full. Joined with no white
    space between tags, since the page keeps a text block's white
    space.
    """
    held = _identity(report)
    rows = [('Status', html.escape(status_words(report)))]
    for field in FIELDS:
        if field.key == 'authorized':
            continue
        given = held.get(field.key, '')
        if not field.required and not given:
            continue
        rows.append((field.label, _text(given)))
    parts = ['<div class="identity">',
             '<table class="identity"><tbody>']
    parts.extend(f'<tr><th>{html.escape(label)}</th><td>{cell}</td></tr>'
                 for label, cell in rows)
    parts.append('</tbody></table>')
    amends = held.get('amends')
    if amends:
        parts.append(
            f'<p class="amends">Amendment {amendment(report)} to Report '
            f'{_text(amends.get("number"))}, Revision '
            f'{_text(amends.get("revision"))}, issued '
            f'{_text(amends.get("issued"))}. The report it amends is not '
            'altered and is kept with this amendment.</p>')
        if amends.get('acts'):
            parts.append(f'<p class="amends">{html.escape(amended_by(report))}</p>')
        parts.append('<table class="changes"><thead><tr><th>Where</th>'
                     '<th>Was</th><th>Now</th><th>Reason</th></tr></thead>'
                     '<tbody>')
        for change in held.get('changes', []):
            parts.append('<tr>' + ''.join(
                f'<td>{html.escape(change.get(part, ""))}</td>'
                for part in CHANGE_PARTS) + '</tr>')
        parts.append('</tbody></table>')
    people = held.get('authorized', [])
    parts.append('<div class="authorized"><p class="label">Authorized by</p>')
    if people:
        for person, done in zip(people, _by_whom(held), strict=True):
            parts.append(f'<div class="signature"><span class="who">'
                         f'{html.escape(person)}</span><span class="line">'
                         'Signature</span><span class="line date">Date'
                         '</span></div>')
            if done is not None:
                parts.append(f'<p>{html.escape(acts.line("Named", done))}</p>')
    else:
        parts.append(f'<p>{_text("")}</p>')
    parts.append('</div>')
    if value(report, 'full_only'):
        parts.append(f'<p class="fullonly">{html.escape(FULL_ONLY)}</p>')
    parts.append('</div>')
    return ''.join(parts)


def _css_string(given: str) -> str:
    """`given` as a quoted CSS string: quotes, backslashes, line breaks
    and '<' (which could close the style element) escaped."""
    out = []
    for char in given:
        if char in '"\\':
            out.append('\\' + char)
        elif char == '<' or ord(char) < 0x20 or ord(char) == 0x7f:
            out.append(f'\\{ord(char):x} ')
        else:
            out.append(char)
    return '"' + ''.join(out) + '"'


def page_css(report: Any) -> str:
    """The printed page's margins for `report`: the laboratory and the
    report's number and revision at the top of every page, its title and
    page n of N at the foot. The numbers are the print engine's own page
    counters, so they are true of whatever it prints. A draft says so
    beside its number. The classification marking, when there is one,
    moves from the page's fixed strips into the margins, top and foot
    center, where it is on every page and over nothing."""
    held = _identity(report)
    laboratory = (str(held.get('laboratory', ''))
                  or f'(laboratory {NOT_ENTERED})')
    identity = _name(held)
    status = status_words(report)
    if status != 'Issued':
        identity += f', {status}'
    title = str(getattr(report, 'title', ''))
    small = 'font-size: 8pt; color: #1f2328;'
    rules = [f'  @top-left {{ content: {_css_string(laboratory)}; {small} }}',
             f'  @top-right {{ content: {_css_string(identity)}; {small} }}',
             f'  @bottom-left {{ content: {_css_string(title)}; {small} }}',
             ('  @bottom-right { content: "Page " counter(page) " of " '
              f'counter(pages); {small} }}')]
    marking = str(getattr(report, 'marking', '')).strip()
    if marking:
        color = ('#d02b2b' if getattr(report, 'marking_color', 'ink') == 'red'
                 else '#1f2328')
        mark = (f'content: {_css_string(marking)}; font-size: 10pt; '
                f'font-weight: 700; letter-spacing: .12em; color: {color};')
        rules += [f'  @top-center {{ {mark} }}',
                  f'  @bottom-center {{ {mark} }}']
    top, side = MARGINS
    return (f'\n@page {{ margin: {top}in {side}in;\n' + '\n'.join(rules)
            + ' }\n')
