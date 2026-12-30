"""Specifications from breakpoint tables with no measurement behind them:
an ASD (frequency, level, slopes) and an SRS (frequency, level, Q), and a
sine's amplitude (frequency, acceleration, velocity or displacement).

    spec = hertzforge.import_file('levels.csv', format='asd_table', dof='101Z+')
    spec = asd_from_text('Frequency (Hz), ASD (g²/Hz)\\n20, 0.01\\n80, 0.04', dof='1Z+')
    shock = srs_from_text(pasted, q=10, frequency_unit='Hz', level_unit='g')

A level handed down in a standard or an old test plan is a table and no
more. It becomes a `Specification` or a `ShockSpecification`, the objects a
derived one is, and its comment begins `INHERITED`, so a table is told
from an envelope of data wherever it is shown. `is_inherited` reads that
mark. Nothing says whether such a level was measured, so its `source` stays
unset.

The table is read as every breakpoint table is (`io.tables`): a heading row
or none, comma, tab or semicolon, comment lines starting with ``#``, and
headings under their common names. Three things differ, because this table
arrives alone:

**More headings name the frequency:** ``Frequency_Hz`` and ``Natural
Frequency`` too, which a table opened into a test does not take.

**Units are never assumed.** The frequency's and the level's unit come from
the headings (``ASD (g²/Hz)``, ``psd_g2_hz``), from comment lines
(``# y_unit: g²/Hz``) or from the caller, and a table with neither is
refused. A density's unit is a unit squared per hertz: ``g²/Hz``, ``g^2/Hz``,
``(m/s²)²/Hz``. ``m/s²/Hz`` is refused, since the square it ends in belongs to
the second.

**The Q of an SRS is never assumed** either: it comes from a ``Q`` column,
the same in every row, a comment line (``# Q: 10``) or the caller.

An ASD row gives a level, or a slope in dB per octave from the row before
it, which gives its level (`core.breakpoints`). A row with both keeps its
level, and a slope over 0.1 dB away from it is noted. The points are kept
as the table has them, read as straight lines on log axes. A tolerance
that is one band over the whole table comes in as the limits; one that
changes from row to row is left out, with a note, and a table with none
has no limits.

A sine amplitude becomes a `SineLevel`, held as peak. A heading or a line
``# Amplitude: rms`` says what the numbers are; a table that does not say is
held as written and its comment says so (`sine_environment.UNSTATED`).
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from typing import Any

import numpy as np

from ..core.wording import count_of
from . import delimited, tables
from .channel_records import say
from .notes import Routine
from .stated_units import unit_problem

#: what an inherited table's comments begin with
INHERITED = 'inherited table'

#: how far a slope and the level beside it may disagree before it is said
SLOPE_DB = 0.1

SUFFIXES = ('.csv', '.tsv', '.txt')

#: frequency headings this reader takes beyond a breakpoint table's own
_ALSO = {'Frequency_Hz': 'freq_hz', 'Natural Frequency': 'freq_hz',
         'Natural_Frequency_Hz': 'freq_hz'}

#: headings that state a unit by themselves, normalized
_HEADED = {'hz': 'Hz', 'freqhz': 'Hz', 'frequencyhz': 'Hz',
           'naturalfrequencyhz': 'Hz', 'psdg2hz': 'g²/Hz',
           'asdg2hz': 'g²/Hz', 'g2hz': 'g²/Hz', 'accelg': 'g', 'g': 'g', 'srsg': 'g'}
_SQUARED = re.compile(r'^(?:\((?P<inside>[^()]+)\)|(?P<bare>[^()/]+?))'
                      r'(?:\^2|\*\*2|²|2)/\(?Hz\)?$', re.IGNORECASE)


def is_inherited(spec: Any) -> bool:
    """Whether a specification was read from a table rather than derived:
    every record's comment begins `INHERITED`."""
    comments = list(getattr(spec, 'comment', None) or [])
    return bool(comments) and all(c.startswith(INHERITED) for c in comments)


def density_unit(unit: str) -> str:
    """The unit a density's unit squares: 'g' for 'g²/Hz'. Refuses text that
    is not a unit squared per hertz."""
    match = _SQUARED.match(re.sub(r'\s+', '', str(unit)))
    base = (match.group('inside') or match.group('bare')) if match else None
    if base is None or unit_problem(base) is not None:
        raise ValueError(f'{unit!r} is not a density unit this reads; write a unit squared '
                         'per hertz, such as g²/Hz or (m/s²)²/Hz')
    return base


#: motion units as a heading writes them that the units module does not
_WRITTEN = {'m/s2': 'm/s^2', 'm/sec2': 'm/s^2', 'm/sec^2': 'm/s^2', 'ips': 'in/s', 'gs': 'g',
            'inches': 'in', 'inch': 'in', 'g\'s': 'g'}
#: a heading's word for what an amplitude is, as `sine_environment.TO_PEAK` names it
_AMPLITUDE = {'peak to peak': 'peak to peak', 'peak-to-peak': 'peak to peak',
              'pk-pk': 'peak to peak', 'pk to pk': 'peak to peak', 'pkpk': 'peak to peak',
              'p-p': 'peak to peak', 'double amplitude': 'peak to peak', '0-pk': 'peak',
              '0-peak': 'peak', 'zero to peak': 'peak', 'peak': 'peak', 'pk': 'peak',
              'rms': 'rms'}
_AMPLITUDE_WORD = re.compile(
    r'(?<![a-z0-9])(' + '|'.join(re.escape(w) for w in _AMPLITUDE) + r')(?![a-z0-9])',
    re.IGNORECASE)
_MOTION = {'acceleration': 'acceleration', 'accel': 'acceleration', 'velocity': 'velocity',
           'displacement': 'length', 'disp': 'length'}


def _amplitude_column(heading: Any) -> tuple[str, str, str | None] | None:
    """(the dimension, the unit or '', 'peak', 'rms', 'peak to peak' or
    None) a heading of a sine amplitude states; None for a heading that is
    not one. A dimension comes from the unit, and from a word where there is
    no unit."""
    from ..units import dimension_of

    text = str(heading or '')
    if re.search(r'srs|psd|asd|phase|/\s*hz|response spectrum', text, re.IGNORECASE):
        return None
    said = _AMPLITUDE_WORD.search(text)
    held = _AMPLITUDE[said[1].lower()] if said else None
    text = _AMPLITUDE_WORD.sub(' ', text)
    word = next((dim for name, dim in _MOTION.items()
                 if re.match(rf'\W*{name}(?![a-z])', text, re.IGNORECASE)), None)
    unit = (tables._unit_in(text) or '').strip(' ,;')
    if not unit and word:
        # 'Accel g' and 'Acceleration_g': what follows the word
        rest = re.sub(r'[()\[\]]', ' ', re.sub(r'^\W*[A-Za-z]+[\s_]*', '', text)).strip(' ,;_')
        unit = rest
    unit = _WRITTEN.get(unit.lower(), unit)
    if unit:
        try:
            found = dimension_of(unit)
        except ValueError:
            found = None
        if found in _MOTION.values():
            return found, unit, held
        return None if word is None else (word, '', held)
    return None if word is None else (word, '', held)


def _kind_of(headings: Sequence[Any]) -> str | None:
    """Which table a heading row belongs to, 'asd', 'srs' or 'sine', by a
    first column of frequency and a second whose unit or name can only be
    one. An amplitude of a motion against frequency is a sine's: an SRS is
    headed as one."""
    cells = [str(h or '') for h in headings]
    if len(cells) < 2 or not tables._Matcher((tables.FREQUENCY,), _ALSO).match(cells[0]):
        return None
    unit = tables._unit_in(cells[1]) or _HEADED.get(tables.normalize(cells[1]), '')
    try:
        density_unit(unit)
        return 'asd'
    except ValueError:
        pass
    if tables.normalize(cells[1]).startswith('srs'):
        return 'srs'
    return 'sine' if _amplitude_column(cells[1]) else None


def _sniffed(path: str | os.PathLike) -> str | None:
    if not str(path).lower().endswith(SUFFIXES):
        return None
    try:
        with open(path, 'rb') as f:
            head = tables._decoded(f.read(8192))
        grid = tables._text_rows(head, '', 'csv')
    except (OSError, ValueError):
        return None
    kind = _kind_of(grid.rows[0][1]) if grid.rows else None
    return None if kind is None or _states_its_sampling(path) else kind


def _states_its_sampling(path: str | os.PathLike) -> bool:
    """Whether a file has a time column or states a sample rate, so that
    delimited text reads it as channels against time with nothing given."""
    try:
        layout = delimited.text_layout(path)
    except (OSError, ValueError):
        return False
    return layout.time_column is not None or layout.sample_rate is not None


def sniff_asd(path: str | os.PathLike) -> bool:
    """Whether a text file's heading row is an ASD table's: a frequency,
    then a level in a unit squared per hertz. A file that states its
    sampling is a time history's, whatever its columns are."""
    return _sniffed(path) == 'asd'


def sniff_srs(path: str | os.PathLike) -> bool:
    """Whether a text file's heading row is an SRS table's: a frequency,
    then a column named for an SRS. A file that states its sampling is a
    time history's, whatever its columns are."""
    return _sniffed(path) == 'srs'


def sniff_sine(path: str | os.PathLike) -> bool:
    """Whether a text file's heading row is a sine amplitude table's: a
    frequency, then an acceleration, a velocity or a displacement. A file
    that states its sampling is a time history's, whatever its columns
    are."""
    return _sniffed(path) == 'sine'


def _read(grid: Any, name: str, table_kind: str, column: str,
          frequency_unit: str | None, level_unit: str | None
          ) -> tuple[tables.Table, str, str]:
    """(table, frequency unit, level unit), refused where a unit is stated
    nowhere, or twice and differently."""
    table = tables._from_grid(grid, name, table_kind, ('', ''), _ALSO)
    matcher = tables._Matcher(tables.BREAKPOINT_KINDS[table_kind].columns, _ALSO)
    headings = grid.rows[0][1]

    def settled(key: str, found: str | None, given: str | None, what: str,
                argument: str) -> str:
        if not found:
            heading = next((h for h in headings if key in matcher.match(h)), None)
            found = _HEADED.get(tables.normalize(str(heading or '')))
        if given and found and tables.normalize(given) != tables.normalize(found):
            raise ValueError(f'the {what} is stated in {given!r} and headed in {found!r}; '
                             'leave one out')
        unit = given or found
        if not unit:
            raise ValueError(f'the {what} has no unit; head its column with one, as in '
                             f'"{what.capitalize()} ({"Hz" if key == "freq_hz" else "g"}'
                             f'{"²/Hz" if column == "psd_g2_hz" and key == column else ""})", '
                             f'or give {argument}')
        return unit

    x = settled('freq_hz', table.x_unit, frequency_unit, 'frequency', 'frequency_unit')
    y = settled(column, table.y_unit, level_unit, 'level', 'level_unit')
    return table, x, y


def _frequencies(table: tables.Table, unit: str) -> np.ndarray:
    from ..units import dimension_of, si_factor

    if dimension_of(unit) != 'frequency':
        raise ValueError(f'the frequency is in {unit!r}, which is not a unit of frequency')
    column = table.columns.index('freq_hz')
    given = [row[column] for row in table.rows]
    if len(given) < 2:
        raise ValueError(f'the table has {len(given)} breakpoint'
                         f'{"s" * (len(given) != 1)}; a specification needs two')
    if any(f is None for f in given):
        raise ValueError(f'breakpoint {given.index(None) + 1} has no frequency')
    out = np.asarray(given, dtype=float) * si_factor(unit, 'frequency')
    if not out[0] > 0 or not np.all(np.diff(out) > 0):
        k = int(np.flatnonzero(np.r_[out[0] <= 0, np.diff(out) <= 0])[0])
        raise ValueError(f'breakpoint {k + 1} is at {given[k]:g} {unit}'
                         + (f', after one at {given[k - 1]:g} {unit}' if k else '')
                         + '; the frequencies must be positive and increasing. '
                         + ('Put the rows in order, the lowest frequency first, each once'
                            if out[k] > 0 else 'Take the row out, or correct its frequency'))
    return out


def _columns(table: tables.Table, name: str) -> list[float | None]:
    if name not in table.columns:
        return [None] * len(table.rows)
    k = table.columns.index(name)
    return [row[k] for row in table.rows]


def _asd(grid: Any, name: str, dof: str | Sequence[str], frequency_unit: str | None,
         level_unit: str | None) -> Any:
    from ..core.breakpoints import level_at_slope
    from ..core.data import Specification
    from ..units import dimension_of, si_factor

    table, x_unit, y_unit = _read(grid, name, 'random_profile', 'psd_g2_hz',
                                  frequency_unit, level_unit)
    base = density_unit(y_unit)
    quantity = dimension_of(base)
    f = _frequencies(table, x_unit)
    notes = list(table.warnings)
    levels: list[float] = []
    for k, (level, slope) in enumerate(zip(_columns(table, 'psd_g2_hz'),
                                           _columns(table, 'slope_db_oct'), strict=True)):
        reached = (level_at_slope(f[k - 1], levels[-1], f[k], slope)
                   if k and slope is not None else None)
        if level is None and reached is None:
            raise ValueError(f'breakpoint {k + 1} at {f[k]:g} Hz has '
                             + ('no level, and a slope needs a level before it' if not k
                                else 'neither a level nor a slope'))
        if level is not None and not level > 0:
            raise ValueError(f'breakpoint {k + 1} at {f[k]:g} Hz has a level of {level:g}; '
                             'a level is positive')
        if level is not None and reached is not None:
            off = 10.0 * np.log10(level / reached)
            if abs(off) > SLOPE_DB:
                notes.append(f'breakpoint {k + 1} at {f[k]:g} Hz gives a level {off:+.2f} dB '
                             'from the one its slope reaches; the level was kept')
        levels.append(float(level if level is not None else reached))
    dofs = [dof] if isinstance(dof, str) else list(dof)
    rows = np.tile(np.asarray(levels) * si_factor(base, quantity) ** 2, (len(dofs), 1))
    limits = {}
    for word, limit in (('alarm', 'warning'), ('abort', 'abort')):
        for side, edge, sign in (('below', 'lower', -1.0), ('above', 'upper', 1.0)):
            # a row's band runs from it to the next, so the last row's is of
            # no segment
            band = _columns(table, f'{word}_{side}_db')[:-1]
            if all(b is None for b in band):
                continue
            if None in band or max(band) != min(band):
                notes.append(f'the {word} band {side} the level changes from row to row and '
                             'was left out; draw it on the specification')
                continue
            limits[f'{limit}_{edge}'] = rows * 10.0 ** (sign * abs(band[0]) / 10.0)
    spec = Specification(f, rows, response_dof=dofs, reference_dof=dofs,
                         ordinate_dim=f'{quantity}**2/frequency',
                         ordinate_unit=base, comment=f'{INHERITED}: ASD from {name}', **limits)
    say(name, notes + _unplaced(dofs))
    return spec


def _unplaced(dofs: Sequence[str]) -> list[str]:
    said = ('the table names no point it applies to: state the DOF it is written at, such as '
            '101Z+, where it is used')
    return [] if all(dofs) else [said]


def _stated_q(grid: Any, q: float | None) -> float:
    """The Q the caller, a comment line and a column state, which must be
    one number."""
    said: dict[str, float] = {}
    if q is not None:
        said['the q given'] = q
    if 'q' in grid.said:
        said['its comment line'] = grid.said['q']
    headings = grid.rows[0][1] if grid.rows else []
    for k, heading in enumerate(headings):
        if tables.normalize(str(heading or '')) == 'q':
            for line, cells in grid.rows[1:]:
                if k < len(cells) and str(cells[k]).strip():
                    said[f'line {line}'] = cells[k]
    numbers = {}
    for where, value in said.items():
        number = tables._number(value)
        if number is None or not np.isfinite(number) or number <= 0:
            raise ValueError(f'the Q in {where} is {value!r}; a Q is a positive number')
        numbers[where] = number
    if not numbers:
        raise ValueError('the SRS states no Q, and a level means nothing without the one it '
                         'was computed at; add a Q column, a line "# Q: 10", or give q')
    if len(set(numbers.values())) > 1:
        (a, first), (b, other) = next(
            (one, two) for one in numbers.items() for two in numbers.items()
            if one[1] != two[1])
        raise ValueError(f'the table states two Qs, {first:g} in {a} and {other:g} in {b}; '
                         'a specification is at one')
    return float(next(iter(numbers.values())))


def _srs(grid: Any, name: str, dof: str | Sequence[str], q: float | None, kind: str,
         frequency_unit: str | None, level_unit: str | None) -> Any:
    from ..core.data import ShockSpecification
    from ..units import dimension_of, si_factor

    if kind not in ('maximax', 'positive', 'negative'):
        raise ValueError(f"kind is 'maximax', 'positive' or 'negative', not {kind!r}")
    table, x_unit, y_unit = _read(grid, name, 'srs_target', 'accel_g', frequency_unit,
                                  level_unit)
    if reason := unit_problem(y_unit):
        raise ValueError(f'the level is in {y_unit!r}, which {reason}')
    quantity = dimension_of(y_unit)
    f = _frequencies(table, x_unit)
    levels = _columns(table, 'accel_g')
    for k, level in enumerate(levels):
        if level is None or not level > 0:
            raise ValueError(f'breakpoint {k + 1} at {f[k]:g} Hz has '
                             + ('no level' if level is None else f'a level of {level:g}; a '
                                'level is positive'))
    q = _stated_q(grid, q)
    dofs = [dof] if isinstance(dof, str) else list(dof)
    rows = np.tile(np.asarray(levels, dtype=float) * si_factor(y_unit, quantity),
                   (len(dofs), 1))
    spec = ShockSpecification(f, rows, response_dof=dofs, ordinate_dim=quantity,
                              ordinate_unit=y_unit, q=q, kind=kind,
                              comment=f'{INHERITED}: {kind} SRS at Q={q:g} from {name}')
    # the Q column is read above, so its being no column of a target is not news
    say(name, [w for w in table.warnings if not w.startswith("Left out the column 'Q'")]
        + _unplaced(dofs))
    return spec


def _sine(grid: Any, name: str, dof: str | Sequence[str], amplitude: str | None,
          frequency_unit: str | None, level_unit: str | None) -> Any:
    from ..core.sine import SineLevel
    from ..core.sine_environment import TO_PEAK, UNSTATED
    from ..units import dimension_of, si_factor

    if amplitude is not None and amplitude not in TO_PEAK:
        raise ValueError(f'amplitude is one of {", ".join(TO_PEAK)}, not {amplitude!r}')
    headings = [str(h or '').strip() for h in grid.rows[0][1]]
    x_unit = tables._unit_in(headings[0]) or _HEADED.get(tables.normalize(headings[0]), '')
    if frequency_unit and x_unit and frequency_unit != x_unit:
        raise ValueError(f'the frequency is stated in {frequency_unit!r} and headed in '
                         f'{x_unit!r}; leave one out')
    x_unit = x_unit or frequency_unit or ''
    if not x_unit:
        raise ValueError('the frequency has no unit; head its column with one, as in '
                         '"Frequency (Hz)", or give frequency_unit')
    if dimension_of(x_unit) != 'frequency':
        raise ValueError(f'the frequency is in {x_unit!r}, which is not a unit of frequency')
    said = _AMPLITUDE_WORD.search(str(grid.said.get('amplitude', '')))
    stated = _AMPLITUDE[said[1].lower()] if said else amplitude
    found = [(k, heading, column) for k, heading in enumerate(headings[1:], 1)
             if (column := _amplitude_column(heading))]
    notes: list[str] = [Routine(f'read "{headings[0]}" as frequency in {x_unit}')]
    left = [heading for k, heading in enumerate(headings[1:], 1)
            if heading and k not in {each[0] for each in found}]
    rows = [(line, [tables._number(cell) for cell in cells]) for line, cells in grid.rows[1:]]
    f = [cells[0] if cells else None for _line, cells in rows]
    if None in f:
        raise ValueError(f'line {rows[f.index(None)][0]} has no frequency')
    x = np.asarray(f, dtype=float) * si_factor(x_unit, 'frequency')
    if x.size < 2:
        raise ValueError('the table has fewer than two frequencies')
    if not x[0] > 0 or not np.all(np.diff(x) > 0):
        k = int(np.flatnonzero(np.r_[x[0] <= 0, np.diff(x) <= 0])[0])
        raise ValueError(f'line {rows[k][0]} is at {f[k]:g} {x_unit}; the frequencies must be '
                         'positive and increasing')
    levels, dims, units, comments = [], [], [], []
    for k, heading, (dim, unit, held) in found:
        if level_unit and unit and level_unit != unit:
            raise ValueError(f'the level is stated in {level_unit!r} and "{heading}" in {unit!r}; '
                             'leave one out')
        unit = unit or level_unit or ''
        if not unit:
            raise ValueError(f'"{heading}" has no unit; head its column with one, as in '
                             '"Acceleration (g peak)", or give level_unit')
        if dimension_of(unit) != dim:
            raise ValueError(f'"{heading}" is in {unit!r}, which is not one of its units')
        if held and stated and held != stated:
            raise ValueError(f'"{heading}" is {held}, and {stated} was stated; leave one out')
        what = held or stated
        level = [cells[k] if k < len(cells) else None for _line, cells in rows]
        bad = next((n for n, each in enumerate(level) if each is None or not each > 0), None)
        if bad is not None:
            raise ValueError(f'line {rows[bad][0]} has '
                             + ('no level' if level[bad] is None else f'a level of {level[bad]:g}')
                             + f' under "{heading}"; a level is more than zero')
        factor = 1.0 if what is None else TO_PEAK[what]
        levels.append(np.asarray(level, dtype=float) * si_factor(unit, dim) * factor)
        quantity = 'displacement' if dim == 'length' else dim
        shown = {'rms': 'RMS'}.get(what or '', what)
        read = (f'"{heading}" read as {quantity} in {unit}, '
                + (UNSTATED if what is None else shown if what == 'peak' else
                   f'{shown}, and held as peak'))
        # one that does not say peak or RMS is read as one of them, which a person has to know
        notes.append(read if what is None else Routine(read))
        dims.append(dim)
        units.append(unit)
        comments.append(f'{INHERITED}: sine amplitude from {name}, {read}')
    if left:
        notes.append(f'left out {", ".join(repr(each) for each in left)}, which '
                     f'{"are" if len(left) > 1 else "is"} no amplitude')
    notes.append(Routine('taken as the amplitude of a sine against frequency; a shock response '
                         'spectrum has "SRS" in its heading'))
    dofs = [dof] * len(found) if isinstance(dof, str) else list(dof)
    if len(dofs) != len(found):
        raise ValueError(f'{len(dofs)} points were given for {len(found)} columns of amplitude')
    made = SineLevel(x, np.vstack(levels), response_dof=dofs, ordinate_dim=dims,
                     ordinate_unit=units, comment=comments)
    say(name, notes + _unplaced(dofs))
    return made


def _refusing(name: str, make: Any) -> Any:
    try:
        return make()
    except ValueError as error:
        said = str(error)
        raise ValueError(said if said.startswith(name) else f'{name}: {said}') from None


def _file_grid(path: str | os.PathLike) -> Any:
    form = tables.form_of(str(path))
    if form not in ('csv', 'tsv'):
        raise ValueError('a spectrum table is .csv, .tsv or .txt')
    return tables._delimited_rows(str(path), form)


#: a line of a table typed with spaces that holds values, `.5 1` as much as `20 1`
_VALUES = re.compile(r'\s*[+-]?\.?\d')

#: where one heading ends and the next begins in such a table, tried in order: at two spaces or
#: more, else at each space but one before a unit in brackets
_BETWEEN_HEADINGS = (r'\s{2,}', r'\s+(?![(\[])')


def _pasted(text: str) -> Any:
    # a spreadsheet copies as tabs, a document as commas; a table typed
    # with spaces has neither
    lines = text.splitlines()
    held = [i for i, line in enumerate(lines)
            if line.strip() and tables._comment(line) is None]
    if not any(re.search(r'[\t,;]', lines[i]) for i in held):
        rows = {i: lines[i].split() for i in held if _VALUES.match(lines[i])}
        if rows and held[0] not in rows:
            rows[held[0]] = _headings(lines[held[0]], rows)
        lines = ['\t'.join(rows[i]) if i in rows else line for i, line in enumerate(lines)]
    return tables._text_rows('\n'.join(lines), 'pasted text', 'tsv')


def _headings(line: str, rows: dict[int, list[str]]) -> list[str]:
    """The heading row of a table typed with spaces, as many headings as its `rows` have values.
    A row with fewer is refused: nothing says which of its columns is the blank one."""
    count = max(len(cells) for cells in rows.values())
    for at, cells in rows.items():
        if len(cells) < count:
            raise ValueError(f'line {at + 1} has {count_of(len(cells), "value")} where another has '
                             f'{count}, and spaces do not say which column is blank: separate the '
                             'columns with commas')
    for between in _BETWEEN_HEADINGS:
        headings = re.split(between, line.strip())
        if len(headings) == count:
            return headings
    raise ValueError(f'the heading {line.strip()!r} does not split at its spaces into the '
                     f'{count_of(count, "column")} below it: separate the columns with commas')


def load_asd(path: str | os.PathLike, dof: str | Sequence[str] = '',
             frequency_unit: str | None = None, level_unit: str | None = None) -> Any:
    """An ASD breakpoint table in a text file, as a `Specification`.

    Parameters
    ----------
    path : str or os.PathLike
        A `.csv`, `.tsv` or `.txt`.
    dof : str or sequence of str, optional
        The point and direction it applies to, or several, each given the
        same levels.
    frequency_unit, level_unit : str, optional
        The units, where the table does not state them.

    Returns
    -------
    Specification
        In SI, marked as an inherited table.

    Raises
    ------
    ValueError
        For a unit stated nowhere or two ways, fewer than two breakpoints,
        frequencies out of order, and a row with no level and no slope.
    """
    name = os.path.basename(str(path))
    return _refusing(name, lambda: _asd(_file_grid(path), name, dof, frequency_unit,
                                        level_unit))


def asd_from_text(text: str, dof: str | Sequence[str] = '',
                  frequency_unit: str | None = None, level_unit: str | None = None) -> Any:
    """`load_asd` for a table pasted as text: from a spreadsheet (tabs), as
    comma-separated text, or as columns split by spaces, with a heading row or
    without."""
    return _refusing('pasted text', lambda: _asd(_pasted(text), 'pasted text', dof,
                                                 frequency_unit, level_unit))


def load_sine(path: str | os.PathLike, dof: str | Sequence[str] = '',
              amplitude: str | None = None, frequency_unit: str | None = None,
              level_unit: str | None = None) -> Any:
    """A table of sine amplitude against frequency in a text file, as a
    `SineLevel` with a record for each column of acceleration, velocity or
    displacement. What each column was taken to be is said and is in the
    record's comment.

    Parameters
    ----------
    path : str or os.PathLike
        A `.csv`, `.tsv` or `.txt`.
    dof : str or sequence of str, optional
        The point and direction it applies to, or one for each column.
    amplitude : str, optional
        'peak', 'rms' or 'peak to peak', where neither a heading nor a line
        "# Amplitude: rms" says.
    frequency_unit, level_unit : str, optional
        The units, where the table does not state them.

    Returns
    -------
    SineLevel
        In SI, peak. Where nothing says whether the numbers are peaks they
        are held as written, and the comment says that it is not stated.

    Raises
    ------
    ValueError
        For a unit or an amplitude stated two ways, a unit stated nowhere,
        fewer than two frequencies or frequencies out of order, and a level
        that is not positive.
    """
    name = os.path.basename(str(path))
    return _refusing(name, lambda: _sine(_file_grid(path), name, dof, amplitude, frequency_unit,
                                         level_unit))


def load_srs(path: str | os.PathLike, dof: str | Sequence[str] = '',
             q: float | None = None, kind: str = 'maximax',
             frequency_unit: str | None = None, level_unit: str | None = None) -> Any:
    """An SRS breakpoint table in a text file, as a `ShockSpecification`.

    Parameters
    ----------
    path : str or os.PathLike
        A `.csv`, `.tsv` or `.txt`.
    dof : str or sequence of str, optional
        The point and direction it applies to, or several.
    q : float, optional
        The amplification the levels are at, where the table does not say.
    kind : str, default 'maximax'
        'maximax', 'positive' or 'negative'.
    frequency_unit, level_unit : str, optional
        The units, where the table does not state them.

    Returns
    -------
    ShockSpecification
        In SI at the table's own points, marked as an inherited table.

    Raises
    ------
    ValueError
        As for `load_asd`, and for a Q stated nowhere or two ways.
    """
    name = os.path.basename(str(path))
    return _refusing(name, lambda: _srs(_file_grid(path), name, dof, q, kind,
                                        frequency_unit, level_unit))


def srs_from_text(text: str, dof: str | Sequence[str] = '', q: float | None = None,
                  kind: str = 'maximax', frequency_unit: str | None = None,
                  level_unit: str | None = None) -> Any:
    """`load_srs` for a table pasted as text, in the forms `asd_from_text`
    takes."""
    return _refusing('pasted text', lambda: _srs(_pasted(text), 'pasted text', dof, q, kind,
                                                 frequency_unit, level_unit))
