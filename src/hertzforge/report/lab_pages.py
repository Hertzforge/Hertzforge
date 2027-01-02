"""What a laboratory is handed to run a test from: the sheet of a specification no derivation has
issued, and the page of test requirements that goes with any specification.

Both are worked out when the page is drawn, from the specification as the project holds it then, so
neither can stand beside levels it does not describe. A block of theirs is a text block with the
part it draws under `lab_page`, the specification under `source` and, for the requirements, what a
person entered under `entries`.

An issued specification has a sheet of its own (`derivation.sheet_blocks`), which says who issued it
and what became of its findings. The one here says that nobody has.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Mapping
from typing import Any

import numpy as np

from ..core import project_details
from ..core.data import Psd, Specification, autospectrum
from ..core.derivation import DerivationRecord
from ..core.environment import content_hash
from ..core.ranges import figures, lasting_whole
from ..core.shaker import ShakerRating
from ..core.specify_check import check_station
from ..core.wording import count_of
from ..units import UnitSystem, from_si
from . import derivation, derivation_body, shown
from . import derivation_kinds as kinds

#: the entries a person makes, by the heading they stand under: the name in `entries`, what the
#: page calls it and what belongs there
ENTRIES: dict[str, tuple[tuple[str, str, str], ...]] = {
    'Test Article and Mounting': (
        ('article', 'Article', 'the article under test, its part number and its weight'),
        ('mounting', 'Mounting', 'how the article is held on the fixture'),
        ('axis', 'Test axis', 'the direction of the test on the article'),
        ('fixture', 'Fixture', 'the fixture, and what is known of its resonances'),
        ('powered', 'Powered during test', 'whether the article runs, and in which state')),
    'Control and Measurement': (
        ('control_points', 'Control points', 'how many control accelerometers, and where'),
        ('control_method', 'Control method', 'single, average, maximum or minimum'),
        ('response_points', 'Response points', 'what else is measured, and where'),
        ('response_limit', 'Response limit', 'a level a response may not pass, and what is done')),
    'Settings': (
        ('overall_tolerance', 'Overall tolerance', 'the tolerance on the overall level'),
        ('time_tolerance', 'Time tolerance', 'the tolerance on the time at level'),
        ('line_spacing', 'Line spacing', 'the widest line spacing allowed'),
        ('averaging', 'Averaging', 'the averages or the degrees of freedom of the control'),
        ('peak_clipping', 'Peak clipping', 'the drive clipping allowed, as a number of sigma')),
    'Run Sequence': (
        ('survey', 'Low-level survey', 'the survey before and after, and its level'),
        ('step_up', 'Step up', 'the levels below full level, and what is checked at each')),
    'Acceptance': (
        ('functional_check', 'Functional check', 'what is checked of the article, and when'),
        ('pass_criteria', 'Pass criteria', 'what the article has to do to pass')),
}
#: every entry that is words, and the two that are numbers, in SI
WORDS = tuple(name for rows in ENTRIES.values() for name, _title, _what in rows)
NUMBERS = ('moving_mass', 'time_on_test')

NOT_SPECIFIED = 'NOT SPECIFIED'
ENTERED, CALCULATED = 'Entered', 'Calculated'
#: who set the article where nobody entered one and the project's details name it
PROJECTS = 'The project\'s details'
#: how a peak of a random test is given: this project's own choice, the usual one of a data sheet
SIGMA = 3.0
#: the significant figures both pages give a number to: what a controller holds and a shaker's data
#: sheet states, this project's own choice
SIGNIFICANT = 3


class _Rounded(shown.Figures):
    """A frequency or an amplitude, as a cell of the breakpoints holds it."""

    def __str__(self) -> str:
        return f'{float(figures(self, SIGNIFICANT)):g}' if math.isfinite(self) else ''


class _Density(shown.Figures):
    """A spectral density, in powers of ten whatever its size, so that a column of them reads
    down its exponents."""

    def __str__(self) -> str:
        return f'{float(self):.{SIGNIFICANT - 1}E}' if math.isfinite(self) else ''


def entries_of(given: Mapping[str, Any]) -> dict[str, Any]:
    """The entries as a report keeps them: no blank ones, the words as one line each and the
    numbers above zero.

    Raises
    ------
    ValueError
        For an entry the page has no place for, and a number that is not finite and above zero.
    """
    out: dict[str, Any] = {}
    for name, value in given.items():
        if name in WORDS:
            if said := ' '.join(str(value or '').split()):
                out[name] = said
        elif name in NUMBERS:
            if value is None:
                continue
            number = float(value)
            if not (math.isfinite(number) and number > 0.0):
                raise ValueError(f'the {name.replace("_", " ")} has to be above zero and finite, '
                                 f'not {number:g}')
            out[name] = number
        else:
            raise ValueError(f'the test requirements have no entry {name!r}: they take '
                             f'{", ".join((*WORDS, *NUMBERS))}')
    return out


def requirements_block(name: str, entries: Mapping[str, Any]) -> dict[str, Any]:
    """The page of test requirements of the specification `name`, as a report's block."""
    return {'kind': 'text', 'text': '', 'lab_page': 'requirements', 'source': name,
            'entries': entries_of(entries), 'tables': True, 'tight': True, 'exact': True,
            'new_page': True}


def unissued_blocks(name: str, spec: Any, new_page: bool = False) -> list[dict[str, Any]]:
    """The sheet of a specification no derivation issued: what is known of it, its plot between its
    limits, and its breakpoints."""
    drawn = isinstance(spec, Psd)
    return [{'kind': 'text', 'text': '', 'lab_page': 'sheet', 'source': name, 'tables': True,
             'tight': True, 'exact': True, **({'new_page': True} if new_page else {})},
            {'kind': 'plot', 'source': name, 'mode': 'curves', 'caption': f'{name}, not issued',
             **({'limit_lines': True, 'log_frequency': True} if drawn else {}),
             **({'usual_limits': True}
                if isinstance(spec, Specification) and not spec.has_limits else {}),
             **({'short': True} if drawn and _controls(spec) == 1 else {})},
            {'kind': 'text', 'text': '', 'lab_page': 'points', 'source': name, 'tables': True,
             'tight': True, 'exact': True}]


def text_of(block: Mapping[str, Any], objects: Mapping[str, Any], us: UnitSystem) -> str:
    """The Markdown one of these blocks draws; '' where the project has no such specification."""
    name = str(block.get('source') or '')
    spec = objects.get(name)
    if spec is None:
        return ''
    if block['lab_page'] == 'points':
        return _points(spec, us)
    if block['lab_page'] == 'sheet':
        return _sheet(name, spec, objects, us)
    return _requirements(name, spec, dict(block.get('entries') or {}), objects, us)


def set_out(html: str, part: str) -> str:
    """A drawn page of requirements with its table across the page and each blank in a box, which a
    page printed in black shows as a screen does."""
    if part != 'requirements':
        return html
    boxed = f'<strong style="{_BOX}">{NOT_SPECIFIED}</strong>'
    return html.replace('<table>', '<table style="width: 100%">').replace(
        f'<strong>{NOT_SPECIFIED}</strong>', boxed)


_BOX = 'border: 1px solid currentColor; padding: 0 0.4em; white-space: nowrap'


def find(report: Any, name: str) -> int | None:
    """The block of a report with the test requirements of the specification `name`."""
    return next((k for k, block in enumerate(report.blocks)
                 if block.get('lab_page') == 'requirements' and block.get('source') == name), None)


def put(report: Any, name: str, given: Mapping[str, Any], objects: Mapping[str, Any],
        replace: bool = False) -> int:
    """Enter test requirements in a report's page of them, made after the specification's own
    blocks where it has none, and return its index. An entry not given stays as it is, and one
    given empty is taken out; `replace` keeps only what is given."""
    at = find(report, name)
    held = {} if at is None or replace else dict(report.blocks[at].get('entries') or {})
    kept = entries_of({**held, **given})
    refuse_two_times(name, kept, objects)
    if at is not None:
        report.blocks[at]['entries'] = kept
        return at
    own = [k for k, block in enumerate(report.blocks) if block.get('source') == name]
    at = own[-1] + 1 if own else len(report.blocks)
    # the tables and the lines to sign that go with the last plot of an issued sheet, and the page
    # of its lists, which begins a page and is signed there
    while own and at < len(report.blocks) and report.blocks[at].get('kind') == 'text' \
            and not report.blocks[at].get('source') \
            and (report.blocks[at].get('sign') or not report.blocks[at].get('new_page')):
        at += 1
    report.blocks.insert(at, requirements_block(name, kept))
    return at


def _controls(spec: Any) -> int:
    return sum(autospectrum(spec, k) for k in range(spec.num_records))


def _made_by(name: str, spec: Any, objects: Mapping[str, Any]) -> DerivationRecord | None:
    """The derivation, issued or open, whose step made the specification as it is now. One changed
    by hand since has none: what the steps say is of other levels."""
    now = content_hash(spec)
    for record in objects.values():
        if isinstance(record, DerivationRecord) and any(
                made['sha256'] == now and record.aliases.get(made['name'], made['name']) == name
                for step in record.steps for made in step['produced']):
            return record
    return None


def _held(record: DerivationRecord, name: str, spec: Any, objects: Mapping[str, Any]
          ) -> dict[str, Any]:
    """What a derivation says of a specification it made, issued or not. An open one is read
    through a copy with the two things only an issue gives it, neither of which is printed."""
    environment = objects.get(record.environment)
    if not record.frozen:
        record = copy.copy(record)
        own = next((old for old, new in record.aliases.items() if new == name), name)
        record.specification = {'name': own, 'sha256': content_hash(spec)}
        record.issued = {'by': '', 'at': ''}
        record._seal = ''
    held = derivation.content(record, environment, objects)
    return {**held, 'matrix': isinstance(spec, Psd) and _controls(spec) < spec.num_records}


def _is_issued(name: str, spec: Any, objects: Mapping[str, Any]) -> bool:
    record = _made_by(name, spec, objects)
    return record is not None and record.frozen and record.specification is not None \
        and record.specification['sha256'] == content_hash(spec)


def _sheet(name: str, spec: Any, objects: Mapping[str, Any], us: UnitSystem) -> str:
    record = _made_by(name, spec, objects)
    said = _besides(spec)
    facts = [('Status', '**Not issued.** No person has approved it for a test')]
    if isinstance(spec, Psd):
        band = f'{spec.abscissa[0]:g} to {spec.abscissa[-1]:g} Hz'
        many = count_of(_controls(spec), 'control channel')
        facts.append(('Specified as', f'a power spectral density, {band}, {many}'))
    facts += [tuple(each.split(': ', 1)) if ': ' in each else ('Also', each) for each in said]
    quality: dict[str, Any] = {'quality': (), 'title': {'kind': None}, 'stages': {}}
    if record is None:
        facts += kinds.kind_facts(quality, spec) if isinstance(spec, Psd) else []
        facts.append(('How it was made', 'not recorded for these levels'))
    else:
        held = _held(record, name, spec, objects)
        facts += [*kinds.kind_facts(held, spec), ('Statistic', derivation._statistic(held)),
                  ('Margin', derivation._margin(held)), ('Duration', derivation._duration(held)),
                  ('Sources', derivation._sources(held)),
                  ('Data in it', derivation._marks_said(held))]
    rows = [[heading, shown.in_units(shown.readings(line), us, SIGNIFICANT)] for heading, line in facts]
    return (f'## Specification Sheet: {derivation_body.prose(name)}, Not Issued\n\n'
            + derivation_body.pipes(['Item', 'As recorded'], rows))


def _besides(spec: Any) -> list[str]:
    """What a specification is besides its points, a line each, its quantities held in SI."""
    said = list(derivation._specified(spec, None, derivation.AS_SHOWN)['said'])
    if isinstance(spec, Psd) and said and said[0].count(', ') >= derivation.RMS_NAMED:
        said[0] = derivation._rms_ends(spec, None, derivation.AS_SHOWN, '')
    return said


def _slopes(spec: Any, rows: list[list[Any]]) -> list[float | None]:
    """The slope from each point to the next in decibels an octave, for a specification read as
    straight lines between its points; None at the last point of a channel."""
    if getattr(spec, 'interpolation', '') != 'log_log':
        return []
    out: list[float | None] = []
    for row, after in zip(rows, [*rows[1:], None], strict=True):
        steps = after is not None and after[0] == row[0] and after[1] > row[1] > 0.0 \
            and min(row[2], after[2]) > 0.0
        # rounded, so that a level that holds reads 0 and not the rounding of its two ends
        out.append(round(10.0 * math.log10(after[2] / row[2]) / math.log2(after[1] / row[1]), 1)
                   + 0.0 if steps else None)
    return out


def _points(spec: Any, us: UnitSystem) -> str:
    table = derivation._table(spec, us, derivation.SHEET_ROWS)
    if not table['rows']:
        count = len(derivation._table(spec, us, None)['rows'])
        said = f'It has {count} points, more than a page holds. The plot shows them.' if count \
            else derivation_body.prose(table['why'])
        return f'### Breakpoints\n\n{said}'
    columns, rows = list(table['columns']), [list(row) for row in table['rows']]
    slopes = _slopes(spec, rows)
    level: type[float] = _Density if isinstance(spec, Psd) else _Rounded
    for row in rows:
        row[1] = _Rounded(row[1])
        row[2:] = [level(each) if isinstance(each, (int, float)) else each for each in row[2:]]
    if slopes:
        columns.insert(4, 'Slope to next (dB/octave)')
        for row, slope in zip(rows, slopes, strict=True):
            row.insert(4, slope)
    note, heads, laid = derivation._in_columns(columns, rows, 1)
    end = '\n\nStraight lines between the points on logarithmic axes.' if slopes else ''
    return (f'### Breakpoints\n\n{note}\n\n' if note else '### Breakpoints\n\n') \
        + derivation._pipes(heads, laid) + end


def _time(name: str, spec: Any, entries: Mapping[str, Any], objects: Mapping[str, Any]
          ) -> tuple[float | None, str]:
    """The seconds on test and who says: a step of the derivation, or a person."""
    record = _made_by(name, spec, objects)
    if record is not None and (seconds := derivation.time_on_test(record, name)) is not None:
        return seconds, CALCULATED
    return entries.get('time_on_test'), ENTERED


def refuse_two_times(name: str, entries: Mapping[str, Any], objects: Mapping[str, Any]) -> None:
    """Refuse a time on test beside another that the derivation set: the level was made for that
    one."""
    seconds, by = _time(name, objects[name], {}, objects)
    typed = entries.get('time_on_test')
    if by == CALCULATED and typed is not None and seconds is not None \
            and not math.isclose(typed, seconds):
        raise ValueError(f'the derivation of {name!r} sets {seconds:g} s on test, and its level '
                         f'goes with that: change it there, and leave the time out here')


def _asked(spec: Any, mass: float | None, seconds: float | None, us: UnitSystem
           ) -> list[tuple[str, str | None]]:
    """What the test asks of the shaker, a line for each quantity, None where it cannot be told. A
    random test's peaks are at `SIGMA`, and every other kind's as `check_station` reads them."""
    try:
        read = check_station(spec, rating=ShakerRating(moving_mass=mass),
                             **({'duration': seconds} if seconds else {}))
    except (TypeError, ValueError):
        return [(quantity.capitalize(), None) for quantity in _QUANTITIES]
    out = []
    for quantity, label in _QUANTITIES.items():
        rows = [each for each in read.peaks if each['quantity'] == quantity]
        random = read.kind == 'random'
        sizes = [each['rms'] if random else each['peak'] for each in rows]
        known = [size for size in sizes if size is not None and np.isfinite(size)]
        if not known or len(known) < len(sizes):
            out.append((label, None))
            continue
        largest = max(known)

        def said(size: float, dimension: str = 'length' if quantity == 'displacement'
                 else quantity) -> str:
            return shown.in_units(shown.held(size, dimension, full=True), us, SIGNIFICANT)

        peak = largest * SIGMA if random else largest
        words = f'{said(2.0 * peak)} peak to peak' if quantity == 'displacement' else (
            f'{said(largest)} rms, {said(peak)}' if quantity == 'force' and random
            else f'{said(peak)}' + ('' if random else ' peak'))
        at = f' at {SIGMA:g} sigma' if random else ''
        many = ', the most of its controls' if len(known) > 1 else ''
        out.append((label, words + at + many))
    return out


def _mass_said(mass: float, us: UnitSystem) -> str:
    """A mass in kilograms or in pounds: what a laboratory adds up on a scale, and not the mass
    unit that makes a system of inches or feet coherent."""
    unit = 'kg' if us.label_text('mass') == 'kg' else 'lb'
    return f'{_Rounded(mass if unit == "kg" else from_si(mass, "lb", "mass"))} {unit}'


_QUANTITIES = {'force': 'Force', 'acceleration': 'Acceleration', 'velocity': 'Velocity',
               'displacement': 'Displacement'}


def _entry(key: str, entries: Mapping[str, Any]) -> tuple[str | None, str]:
    """What an entry that is words says, None where nothing does, and who set it: a person here, or
    the project's details for an article nobody entered."""
    if key not in entries and key == 'article':
        article = project_details.article_said(project_details.read())
        return (derivation_body.prose(article) if article else None), PROJECTS
    return (derivation_body.prose(entries[key]) if key in entries else None), ENTERED


def _requirements(name: str, spec: Any, entries: dict[str, Any], objects: Mapping[str, Any],
                  us: UnitSystem) -> str:
    seconds, timed_by = _time(name, spec, entries, objects)
    mass = entries.get('moving_mass')
    level = next((shown.in_units(each.removeprefix('Overall rms: '), us, SIGNIFICANT)
                  for each in _besides(spec) if each.startswith('Overall rms: ')), '')
    parts: list[tuple[str, list[tuple[str, str | None, str]]]] = []
    for heading, rows in ENTRIES.items():
        made = [(title, *_entry(key, entries)) for key, title, _what in rows]
        if heading == 'Run Sequence':
            if level:
                made.append(('Full level, overall rms', level, CALCULATED))
            made.append(('Time at full level', None if seconds is None else
                         lasting_whole(seconds), timed_by))
        if heading == 'Acceptance':
            parts.append(('What the Shaker Must Provide', [
                ('Moving mass', None if mass is None else _mass_said(mass, us), ENTERED),
                *((title, said, CALCULATED) for title, said in _asked(spec, mass, seconds, us))]))
        parts.append((heading, made))
    missing = sum(said is None for _heading, made in parts for _title, said, _by in made)
    lines = [row for heading, made in parts for row in (
        [f'**{heading}**', '', ''],
        *([title, f'**{NOT_SPECIFIED}**' if said is None else said, '' if said is None else by]
          for title, said, by in made))]
    issued = '' if _is_issued(name, spec, objects) else ', Not Issued'
    waiting = (f'**{missing} {"entry is" if missing == 1 else "entries are"} not specified.** '
               'Settle them before the test.' if missing else 'Every entry is specified.')
    return (f'## Test Requirements: {derivation_body.prose(name)}{issued}\n\n{waiting}\n\n'
            + derivation_body.pipes(['Item', 'Required', 'Set by'], lines))
