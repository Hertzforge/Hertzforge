"""Time histories from delimited text: CSV, TSV and the column exports
of controllers, recorders and spreadsheets.

    history = hertzforge.import_file('run.csv')
    history = hertzforge.import_file('run.txt', sample_rate=5120,
                                         units='g')

The commonest way a recorded test leaves the machine that recorded it is
a text file with one column per channel. The file is laid out the way
its program chose, so the reader finds the layout first
(`text_layout`) and anything it finds can be stated instead:

- **The delimiter**: tab, semicolon, comma, pipe or a run of spaces,
  whichever splits the data rows into the same number of numeric fields.
  A semicolon file whose numbers carry a decimal comma (``0,25``) is read
  with the comma as the decimal point.
- **The header**: the line of column names directly above the data, and
  a line of units under it when every field of that line reads as a
  unit. A unit can also ride in the name, as ``Accel (g)`` or
  ``Accel [g]``. Lines above the header (a preamble) are read only for a
  sample rate: ``Sample Rate: 5120``, ``fs = 5120 Hz`` or a step such as
  ``dt, 1.953125e-4``.
- **The time column**: a column named for time (``Time``, ``t``,
  ``Seconds``, ``X_Value``, with or without a unit). In a file with no
  header, a first column that rises in an even step is taken as time,
  and the import says so.
- **The sample rate**: from the time column's step, the preamble, or
  `sample_rate`. When two of them are given and disagree the import is
  refused: one of them is wrong, and the reader cannot tell which.

A time column without a unit is read as seconds, and the import says
so with the sample rate it gives. A time column written to a fixed
number of decimal places steps unevenly by up to a unit of its last
digit (1/5120 s written to six places alternates between 0.000195 and
0.000196), each time being half a unit from its true value; when an even
step lies within that rounding of every time, the even step is taken and
the import says so. A time column that is uneven beyond its rounding, or
out of order, is refused with the reason `TimeHistory`'s own spectra
would give, and so is one whose steps are all alike but for one or two
whole multiples of them, which reads as dropped rows. With
``uneven='missing'`` the rows that are not there are missing samples of
every channel, kept as NaN like an empty cell: the record keeps its true
length on an even step, and a note says how much is missing and where.
That is how the app reads a file. It needs every time to lie on one even
step, to the rounding above, once the rows not there are counted; any
other uneven column is refused as before. With ``uneven='keep'`` an
uneven column, dropped rows included, is kept as it stands: the
history's `abscissa` is the file's own times, gaps and all, nothing is
resampled, and a note says where the widest step is.

A column that reads as time and is not taken as the time column
(``time_column=False``) says so in a note, with the jump in it that no
gap was kept for. A file read with no time column always notes that rows
missing from it cannot be seen.

**Channels.** Every column but the time column is a channel, or the
ones `columns` names. A channel's name is its header, or ``column 3``
counted from 1 as a spreadsheet counts. A name that is a DOF
(``101X+``) becomes the record's response DOF; any other name
(``Current``) is the record's DOF as it stands, which tells the channel
from the others and matches no node, until a node and a direction are
set in the channel table. `names` renames the channels.

**Units.** A unit from the header is declared when it reads as a
quantity a channel measures, converting the values to SI; one that does
not (``counts``, ``Gs``, which reads as gigaseconds) leaves the channel
undeclared, holding the file's numbers, and the import says why. A unit
stated in `units` that cannot be declared is refused. `quantities`
claims what each channel measures without giving its unit, which labels
it and narrows the units offered; a unit that contradicts a claimed
quantity is refused. Values are never scaled by a guess.

**Missing samples and dead channels.** An empty cell, ``NaN`` or
``N/A`` is a missing sample, kept as NaN, and the import names each
channel that has one and where the first falls; with
``missing='refuse'`` the first one refuses the file. An infinite sample
(``inf``) is not a missing one: it is kept as it is written, counted and
placed in a note of its own, and refused by ``missing='refuse'``. A row shorter than
the header is padded as missing and noted, where a delimiter marks each
cell; split by spaces, a short row cannot be placed and is refused. A channel whose every
sample is one value is noted as dead (`core.channel_health`). Neither
drops the channel: what the file holds is imported, and the notes say
what is wrong with it.

**Refusals** say what was found and where: a cell that is not a number
(by line, as an editor numbers it, and column name), a quote in a data
row that does not open or close a whole field, a row longer than
the header, a file with neither a time column nor a sample rate, two
sample rates that disagree, a preamble rate in a unit that is not a
frequency, a time column that is not even, two columns named for time
with neither chosen, a column named that is not there or a name two
columns share, and a stated unit that contradicts the header's.

Every note is an `ImportNote` warning, which the window shows after the
import and a script sees as a warning. `save` writes a time history
back out as a CSV with one column per record and its unit in the
header, which this reader takes back in.
"""

from __future__ import annotations

import csv
import os
import re
import warnings
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

import numpy as np

from ..core.ranges import digits
from .channel_records import (
    RATE_TOLERANCE,
    agreed_rate,
    by_name,
    declare,
    gapped,
    kept_clock,
    plain_rate,
    renamed,
    rising,
    settle,
    start_of,
)
from .notes import Routine, noted
from .refusals import DamagedFile
from .sniffing import text_head

if TYPE_CHECKING:                                    # pragma: no cover
    from ..core.time_mask import TimeGrid

#: the suffixes `sniff` looks inside; any other file is not delimited
#: text to this reader, whatever it holds (`format='delimited'` reads it)
SUFFIXES = ('.csv', '.tsv', '.txt', '.tab', '.asc', '.prn')

#: the delimiters tried, in order. A semicolon is tried before the comma
#: because a semicolon file is the one that uses a decimal comma, and a
#: comma split of it would also come out even. ' ' is a run of spaces.
DELIMITERS = ('\t', ';', ',', '|', ' ')

#: what each delimiter is called where a person reads it
DELIMITER_NAMES = {'\t': 'tab', ';': 'semicolon', ',': 'comma', '|': 'pipe',
                   ' ': 'spaces'}

#: cell text read as a missing sample, compared lower-cased
MISSING = frozenset({'', 'nan', '+nan', '-nan', 'na', 'n/a', '#n/a', 'null'})

#: column names read as the time column, compared lower-cased with the
#: unit removed. 'x_value' is the abscissa column of a common
#: instrument-software text export.
TIME_NAMES = frozenset({'time', 't', 'times', 'sec', 'secs', 'second',
                        'seconds', 'elapsed', 'elapsed time', 'x_value',
                        'time stamp', 'relative time', 'time_s', 'time_sec'})

#: words after a preamble's rate that mean samples per second, compared
#: lower-cased; any other word must read as a frequency
PER_SECOND = frozenset({'s/s', 'sa/s', 'sps', 'samples/s', 'samples/sec',
                        'samples/second', 'samp/s'})

#: words after a preamble's step that mean seconds per sample
PER_SAMPLE = frozenset({'s/sample', 'sec/sample', 'seconds/sample',
                        's/sa', 's/pt'})

#: the lines `text_layout` reads to find the layout
HEAD_LINES = 400

#: preamble keys (lower-cased, letters only) naming a sample rate, and
#: those naming a step
_RATE_KEYS = frozenset({'samplerate', 'samplingrate', 'samplingfrequency',
                        'samplefrequency', 'samplespersecond', 'fs', 'sps',
                        'rate', 'scanrate'})
_STEP_KEYS = frozenset({'dt', 'deltat', 'deltax', 'timestep', 'sampleinterval',
                        'samplinginterval', 'increment', 'timeincrement',
                        'sampleperiod', 'samplingperiod'})

_NUMBER = re.compile(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?')
_DECIMAL_COMMA = re.compile(r'^\s*[-+]?\d+,\d+(?:[eE][-+]?\d+)?\s*$')
_UNIT_IN_NAME = re.compile(r'^(.*?)\s*[\(\[]\s*([^\)\]]*?)\s*[\)\]]\s*$')
_DATE = re.compile(r'\d{1,4}[-/:]\d{1,2}[-/:]\d{1,4}')
_KEY_VALUE = re.compile(
    r'^\W*([A-Za-z][A-Za-z _\-.]*?)\s*(?:\(\s*([^)]*)\)|\[\s*([^\]]*)\])?\s*'
    r'[:=,;\t|]?\s*(' + _NUMBER.pattern + r')\s*([A-Za-z/µ]*)')


@dataclass(frozen=True)
class TextLayout:
    """How a delimited text file is laid out, found by `text_layout`.

    Line numbers count from 1, as an editor numbers them; 0 means the
    file has no such line.

    Attributes
    ----------
    delimiter : str
        What separates the fields: ``'\\t'``, ``';'``, ``','``, ``'|'``,
        or ``' '`` for a run of spaces.
    decimal : str
        The decimal point, ``'.'`` or ``','``.
    names_line : int
        The line of column names.
    units_line : int
        The line of units under the names.
    data_line : int
        The first line of data.
    columns : tuple of str
        Every column's name, the time column included: the header's,
        or ``column N`` counted from 1.
    units : tuple of str or None
        Each column's unit as the file wrote it, or None.
    time_column : int or None
        Which column (from 0) holds time, or None.
    sample_rate : float or None
        A sample rate the preamble states, per second.
    rate_line : int
        The line it was stated on.
    rate_problem : str
        Why a rate the preamble states cannot be used (its unit is not a
        frequency, or a step's not a time), or ''; the read refuses it
        unless a sample rate is stated.
    time_candidates : tuple of int
        Every column named for time. With more than one, `time_column`
        is None and the read refuses until one is stated.
    """

    delimiter: str
    decimal: str
    names_line: int
    units_line: int
    data_line: int
    columns: tuple[str, ...]
    units: tuple[str | None, ...]
    time_column: int | None
    sample_rate: float | None = None
    rate_line: int = 0
    rate_problem: str = ''
    time_candidates: tuple[int, ...] = ()

    def describe(self, path: str | os.PathLike | None = None) -> str:
        """The layout in one line, for a dialog's header."""
        named = DELIMITER_NAMES.get(self.delimiter, repr(self.delimiter))
        said = [f'{len(self.columns)} columns separated by {named}']
        if self.decimal == ',':
            said.append('decimal comma')
        if self.names_line:
            said.append(f'names on line {self.names_line}')
        if self.units_line:
            said.append(f'units on line {self.units_line}')
        said.append(f'data from line {self.data_line}')
        if self.sample_rate is not None:
            said.append(f'{self.sample_rate:g} samples per second stated on '
                        f'line {self.rate_line}')
        text = ', '.join(said)
        return f'{os.path.basename(str(path))}: {text}' if path else text


# ---- reading the text ------------------------------------------------------

def _read_lines(path: str | os.PathLike, limit: int | None = None,
                lines: int | None = None) -> list[str]:
    """The file's lines, decoded as UTF-8 (a byte-order mark dropped) or,
    failing that, as Windows-1252, the two encodings text exports use.

    `limit` reads no more than that many bytes; `lines` reads only as
    far as it takes to hold that many lines, so a preview of a large
    file reads its head and not the whole of it.
    """
    with open(path, 'rb') as f:
        if lines is not None:
            chunks, count = [], 0
            while count <= lines:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                chunks.append(chunk)
                count += chunk.count(b'\n')
            raw = b''.join(chunks)
            if count > lines:
                # whole lines only: the read ends after the line asked for
                end = -1
                for _ in range(lines):
                    end = raw.index(b'\n', end + 1)
                raw = raw[:end + 1]
        else:
            raw = f.read() if limit is None else f.read(limit)
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError as error:
        if limit is not None and len(raw) == limit and error.start >= limit - 3:
            # a read cut mid-character is not a wrong encoding
            text = raw[:error.start].decode('utf-8-sig')
        else:
            text = raw.decode('cp1252', errors='replace')
    out = text.splitlines()
    if limit is not None and out and len(raw) == limit:
        out = out[:-1]                      # the last line may be cut short
    return out


def _split(line: str, delimiter: str) -> list[str]:
    """One line's fields: quoted fields kept whole, a run of spaces one
    delimiter, and the fields stripped."""
    if delimiter == ' ':
        return line.split()
    return [field.strip() for field in
            next(csv.reader([line], delimiter=delimiter, quotechar='"',
                            skipinitialspace=True))]


def _quotes_pair(line: str, delimiter: str) -> bool:
    """Whether every quote of a data row opens or closes a whole field. One
    that does not is damage: read as a quote it joins what it should not,
    the next field or the digits after it."""
    if '"' not in line or delimiter == ' ':
        return True
    other = re.escape(delimiter)
    field = rf'\s*(?:"(?:[^"]|"")*"\s*|[^"{other}]*)'
    return re.fullmatch(rf'{field}(?:{other}{field})*', line) is not None


def _stray_quote(line: int, text: str) -> DamagedFile:
    return DamagedFile(f'line {line} has a quote that does not open or close a whole field: '
                       f'{text.strip()[:60]!r}; correct the line, or write the file again')


def _blank(line: str, delimiter: str) -> bool:
    """Whether a line holds nothing but delimiters and spaces: an empty
    row, which is no more a sample than an empty line is."""
    return not line.replace(delimiter, '').replace('"', '').strip()


def _number(text: str, decimal: str) -> float | None:
    """A cell's value; NaN for a missing sample; None for text that is not
    a number."""
    text = text.strip()
    if text.lower() in MISSING:
        return float('nan')
    if decimal == ',':
        text = text.replace(',', '.')
    try:
        return float(text)
    except ValueError:
        return None


def _numeric(fields: Sequence[str], decimal: str) -> bool:
    """Whether every field is a number or a missing sample, and at least
    one is a number."""
    values = [_number(field, decimal) for field in fields]
    return (all(v is not None for v in values)
            and not all(np.isnan(v) for v in values))


def _decimal_for(lines: Sequence[str], delimiter: str) -> str:
    """',' when a file split by anything but a comma writes its numbers
    with a decimal comma, '.' otherwise."""
    if delimiter == ',':
        return '.'
    for line in lines[-20:]:
        if any(_DECIMAL_COMMA.match(field) for field in _split(line, delimiter)):
            return ','
    return '.'


def _data_start(lines: Sequence[str], delimiter: str, decimal: str
                ) -> tuple[int, int] | None:
    """(index of the first data line, fields per line) for a delimiter,
    or None when the delimiter does not split the data evenly.

    The field count is the commonest among the numeric lines that end
    the head, and most of those lines must be numeric for the delimiter
    to be the file's. The data then start at the first two consecutive
    numeric lines with that count, read from the top: a header and a
    preamble hold words, and a stray word further down is a cell in the
    data, which the read refuses by line, not a second header that would
    quietly drop every row above it.
    """
    body = [(i, line) for i, line in enumerate(lines)
            if not _blank(line, delimiter)]
    tail = [_split(line, delimiter) for _i, line in body[-12:]]
    numeric = [len(parts) for parts in tail if _numeric(parts, decimal)]
    if len(numeric) < max(2, (len(tail) + 1) // 2):
        return None
    fields = max(set(numeric), key=numeric.count)
    if fields < (1 if delimiter == ' ' else 2):
        return None
    run = []
    for i, line in body:
        parts = _split(line, delimiter)
        if len(parts) == fields and _numeric(parts, decimal):
            run.append(i)
            if len(run) == 2:
                return run[0], fields
        else:
            if not _quotes_pair(line, delimiter):
                bare = line.replace('"', '').split(delimiter)
                if len(bare) == fields and _numeric(bare, decimal):
                    # a data row but for its quote: passed over, it would
                    # be taken for the header
                    raise _stray_quote(i + 1, line)
            run = []
    return None


def _unit_like(text: str) -> bool:
    """Whether a header field reads as a unit rather than a name."""
    from ..units import dimension_of

    text = text.strip()
    if not text or not re.search(r'[A-Za-z%µ°]', text):
        return False
    text = text.strip('()[]')
    return dimension_of(text) is not None and text.lower() not in TIME_NAMES - {'s'}


def _name_and_unit(header: str) -> tuple[str, str | None]:
    """'Accel (g)' -> ('Accel', 'g'); a header with no bracketed unit is
    all name."""
    match = _UNIT_IN_NAME.match(header.strip())
    if match and match.group(2):
        return match.group(1).strip(), match.group(2).strip()
    return header.strip(), None


def _preamble_rate(lines: Sequence[str], end: int
                   ) -> tuple[float | None, int, str]:
    """(samples per second, line number, problem) a preamble states, or
    (None, 0, '').

    A line whose key names a sample rate (``Sample Rate: 5120``) gives it
    directly; one naming a step (``dt = 1.953125e-4 s``) gives its
    inverse. A unit after the value is honored (``kHz``, ``ms``), and a
    unit that is not a frequency (for a rate) or a time (for a step) is
    not guessed at: the rate is None and `problem` says why, naming the
    line.
    """
    from ..units import dimension_of, si_factor

    for i in range(end):
        match = _KEY_VALUE.match(lines[i])
        if not match:
            continue
        key = re.sub(r'[^a-z]', '', match.group(1).lower())
        unit = (match.group(2) or match.group(3) or match.group(5) or '').strip()
        value = float(match.group(4))
        if not value > 0:
            continue
        if key in _RATE_KEYS:
            if not unit or unit.lower() in PER_SECOND:
                return value, i + 1, ''
            if dimension_of(unit) == 'frequency':
                return value * si_factor(unit, 'frequency'), i + 1, ''
            return None, 0, (f'line {i + 1} states a sample rate in '
                                 f'{unit!r}, which is not a frequency')
        if key in _STEP_KEYS:
            if not unit or unit.lower() in PER_SAMPLE:
                return 1.0 / value, i + 1, ''
            if dimension_of(unit) == 'time':
                return 1.0 / (value * si_factor(unit, 'time')), i + 1, ''
            return None, 0, (f'line {i + 1} states a sample step in '
                                 f'{unit!r}, which is not a time')
    return None, 0, ''


def text_layout(path: str | os.PathLike, *, delimiter: str | None = None,
                decimal: str | None = None, names_line: int | None = None,
                units_line: int | None = None,
                data_line: int | None = None) -> TextLayout:
    """Find how a delimited text file is laid out.

    Reads the first `HEAD_LINES` lines. Any argument given is taken as
    stated and the rest is found around it; the module docstring says
    how each part is found. Line numbers count from 1; a `names_line` or
    `units_line` of 0 says the file has none.

    Parameters
    ----------
    path : str or os.PathLike
        The file.
    delimiter : str, optional
        ``'\\t'``, ``';'``, ``','``, ``'|'``, or ``' '`` for spaces.
    decimal : str, optional
        ``'.'`` or ``','``.
    names_line, units_line, data_line : int, optional
        The line of column names, of units, and the first line of data.

    Returns
    -------
    TextLayout
        What was found and stated.

    Raises
    ------
    ValueError
        When no delimiter splits the data rows evenly into numbers, a
        stated line is past the lines read, or a stated delimiter or
        decimal is not one this reader takes.
    """
    if delimiter is not None and delimiter not in DELIMITERS:
        raise ValueError(f'delimiter must be one of {list(DELIMITERS)}, '
                         f'not {delimiter!r}')
    if decimal is not None and decimal not in ('.', ','):
        raise ValueError(f"decimal must be '.' or ',', not {decimal!r}")
    if decimal == ',' and delimiter == ',':
        raise ValueError('a comma cannot be both the delimiter and the '
                         'decimal point')
    lines = _read_lines(path, limit=1 << 20)[:HEAD_LINES]
    name = os.path.basename(str(path))
    if data_line is not None and not 1 <= data_line <= len(lines):
        raise ValueError(f'data_line {data_line} is past the {len(lines)} '
                         f'lines read from {name}')

    found = None
    for candidate in ([delimiter] if delimiter else DELIMITERS):
        point = decimal or _decimal_for(lines, candidate)
        if data_line is not None:
            parts = _split(lines[data_line - 1], candidate)
            if len(parts) >= (1 if candidate == ' ' else 2) and _numeric(parts, point):
                found = (candidate, point, data_line - 1, len(parts))
                break
            continue
        start = _data_start(lines, candidate, point)
        if start is not None:
            found = (candidate, point, *start)
            break
    if found is None:
        said = (f'line {data_line} does not split into numbers'
                if data_line is not None else
                'no delimiter splits its last lines into the same number of '
                'numeric fields')
        said += f' with delimiter {delimiter!r}' if delimiter else ''
        dated = next((match.group(0) for line in lines[-12:]
                      for match in [_DATE.search(line)] if match), None)
        if dated:
            said += (f'; it holds dates or clock times ({dated!r}), and this '
                     'reader takes numbers only: export the time as seconds, '
                     'or leave that column out of the export')
        raise ValueError(f'{name} is not read as delimited text: {said}')
    delimiter, decimal, start, fields = found

    # the header: names directly above the data (blank lines aside),
    # and a line of units between them
    above = [i for i in range(start) if not _blank(lines[i], delimiter)]
    names_at = (names_line - 1 if names_line else None
                ) if names_line is not None else None
    units_at = (units_line - 1 if units_line else None
                ) if units_line is not None else None

    # many exports end every line in the delimiter, and the empty field
    # after the last one is not a column: it is dropped when it is empty
    # in every data row read and has no name, so a named column that
    # happens to be empty is kept, and noted as empty by the read
    sample = [_split(line, delimiter) for line in lines[start:start + 64]
              if not _blank(line, delimiter)]
    trailing = delimiter != ' ' and fields > 1 and all(
        len(parts) == fields and not parts[-1] for parts in sample)

    def header_parts(i):
        # a file of one column has no delimiter in its data, and its header
        # ('Drive (V)') is one name, spaces and all, not words to count
        return ([lines[i].strip()] if fields == 1 else
                _split(lines[i], delimiter))

    def header_like(i):
        parts = header_parts(i)
        return (len(parts) == fields or trailing and len(parts) == fields - 1
                ) and not _numeric(parts, decimal)

    if names_line is None:
        nearest = above[-1] if above else None
        if units_at is not None:
            # the names are the header-like line over the stated units
            over = [i for i in above if i < units_at and header_like(i)]
            names_at = over[-1] if over else None
        elif nearest is not None and header_like(nearest):
            parts = header_parts(nearest)
            second = above[-2] if len(above) > 1 else None
            if (units_line is None and second is not None
                    and header_like(second) and any(parts)
                    and all(_unit_like(part) or not part for part in parts)):
                names_at, units_at = second, nearest
            else:
                led, over = _number(parts[0], decimal), second is not None and header_parts(second)
                if (led is not None and np.isfinite(led) and over and header_like(second)
                        and _number(over[0], decimal) is None):
                    # a header stands above it and it begins with a number,
                    # so it is the first row of data with a cell that is
                    # not one: taken for the names, it would be lost
                    k = next(k for k, part in enumerate(parts)
                             if _number(part, decimal) is None)
                    raise DamagedFile(
                        f'{name}, line {nearest + 1}: {over[k] if k < len(over) else k + 1} '
                        f'holds {parts[k]!r}, which is not a number; correct the cell, or say '
                        f'that the names are on this line with names_line={nearest + 1}')
                names_at = nearest
    for label, at in (('names_line', names_at), ('units_line', units_at)):
        if at is not None and not 0 <= at < start:
            raise ValueError(f'{label} {at + 1} is not above the data, which '
                             f'start on line {start + 1}')

    headers = (header_parts(names_at) if names_at is not None else [])
    if trailing and (len(headers) < fields or not headers[-1]):
        fields -= 1
    headers = (headers + [''] * fields)[:fields]
    columns, units = [], []
    for k, header in enumerate(headers):
        column, unit = _name_and_unit(header)
        columns.append(column or f'column {k + 1}')
        units.append(unit)
    if units_at is not None:
        row = (header_parts(units_at) + [''] * fields)[:fields]
        units = [cell.strip().strip('()[]') or units[k]
                 for k, cell in enumerate(row)]
    rate, rate_line, rate_problem = _preamble_rate(
        lines, min(i for i in (names_at, units_at, start) if i is not None))

    time_column, candidates = None, ()
    if names_at is not None:
        # two columns named for time ('Time (s)' and 'Time (ms)') do not
        # say which is the clock: neither is taken, and the read asks
        candidates = tuple(k for k, column in enumerate(columns)
                           if column.strip().lower() in TIME_NAMES)
        time_column = candidates[0] if len(candidates) == 1 else None
    else:
        time_column = _rising_first_column(lines[start:], delimiter, decimal)
    return TextLayout(delimiter, decimal,
                      0 if names_at is None else names_at + 1,
                      0 if units_at is None else units_at + 1,
                      start + 1, tuple(columns), tuple(units),
                      time_column, rate, rate_line, rate_problem, candidates)


def _rising_first_column(lines: Sequence[str], delimiter: str, decimal: str
                         ) -> int | None:
    """0 when the first column of an unnamed file rises in a step even
    to a few parts in a thousand over the first rows, else None."""
    values = []
    for line in lines[:64]:
        if not line.strip():
            continue
        parts = _split(line, delimiter)
        if len(parts) < 2:
            return None
        value = _number(parts[0], decimal)
        if value is None or np.isnan(value):
            return None
        values.append(value)
    if len(values) < 3:
        return None
    steps = np.diff(values)
    if not (steps > 0).all():
        return None
    return 0 if np.allclose(steps, steps.mean(), rtol=5e-3, atol=0) else None


def sniff(path: str | os.PathLike) -> bool:
    """Whether a file is delimited numeric text: a `SUFFIXES` name whose
    last lines split evenly into numbers."""
    if not str(path).lower().endswith(SUFFIXES):
        return False
    if text_head(path, 1) is None:
        return False
    try:
        text_layout(path)
    except DamagedFile:
        # it is this kind of file, and the read says what is wrong with it
        return True
    except Exception:  # noqa: BLE001 - sniffers must not raise on foreign files
        return False
    return True


# ---- the import -------------------------------------------------------------

def _column_index(key: Any, columns: Sequence[str], what: str) -> int:
    if isinstance(key, (int, np.integer)) and not isinstance(key, bool):
        if not 0 <= int(key) < len(columns):
            raise ValueError(f'{what} {key} is not a column: the file has '
                             f'{len(columns)}, indexed from 0')
        return int(key)
    return by_name(key, columns, what)


def _parse(rows: Sequence[tuple[int, str]], layout: TextLayout, name: str
           ) -> tuple[np.ndarray, list[int]]:
    """(values, short lines): the data rows as a (rows, columns) array
    with NaN for missing samples, and the line numbers of rows shorter
    than the header.

    numpy reads a well-formed file in one call; a file it cannot read
    (an empty cell, a short row, a stray word) is read again a cell at a
    time, which is slower and says exactly where the trouble is.
    """
    fields = len(layout.columns)
    for line, text in rows:
        if not _quotes_pair(text, layout.delimiter):
            raise _stray_quote(line, text)
    texts = [text for _n, text in rows]
    if layout.decimal == ',':
        texts = [text.replace(',', '.') for text in texts]
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            values = np.loadtxt(
                texts, dtype=np.float64, ndmin=2, comments=None,
                delimiter=None if layout.delimiter == ' ' else layout.delimiter,
                quotechar='"', usecols=range(fields))
        # usecols reads past a row that is too long without a word; the
        # slow read below is what refuses one, so a file with any row
        # carrying more delimiters than its columns need goes there
        if layout.delimiter == ' ':
            widest = max(len(text.split()) for text in texts)
        else:
            widest = max(text.rstrip().rstrip(layout.delimiter).count(
                layout.delimiter) for text in texts) + 1
        if widest <= fields:
            return values, []
    except ValueError:
        pass
    values = np.full((len(rows), fields), np.nan)
    short = []
    for k, (line, text) in enumerate(rows):
        parts = _split(text, layout.delimiter)
        if len(parts) > fields and any(parts[fields:]):
            raise ValueError(f'{name}, line {line}: {len(parts)} fields where '
                             f'the data above it have {fields}')
        parts = parts[:fields]
        if len(parts) < fields:
            if layout.delimiter == ' ':
                # split by spaces, a missing value leaves no gap to say
                # which column it was: the row cannot be read one way
                raise ValueError(
                    f'{name}, line {line}: {len(parts)} fields where the '
                    f'data above it have {fields}, and in a file split by '
                    'spaces the missing ones cannot be placed')
            short.append(line)
        for j, part in enumerate(parts):
            value = _number(part, layout.decimal)
            if value is None:
                hint = (' (a date or clock time: leave the column out with '
                        'columns=, and state the sample rate)'
                        if _DATE.search(part) else '')
                raise ValueError(f'{name}, line {line}: {layout.columns[j]} '
                                 f'holds {part!r}, which is not a number{hint}')
            values[k, j] = value
    return values, short


_PRINTED = re.compile(r'\s*"?\s*[-+]?\d*(?:\.(\d*))?(?:[eE]([-+]?\d+))?\s*"?\s*')


def _resolution(rows: Sequence[tuple[int, str]], layout: TextLayout,
                column: int) -> np.ndarray:
    """One unit of the last printed digit of each row's cell in
    `column`, in the column's own unit: how far the file may have
    rounded that value when it wrote it.

    Per row, not one figure for the column: a value written in a
    shortest form ('1' for 1.0, '0.5') carries few digits because it
    needed few, and a single coarsest figure would read the whole column
    as rounded to the second.
    """
    out = np.full(len(rows), np.inf)
    delimiter = layout.delimiter
    for k, (_line, text) in enumerate(rows):
        if delimiter == ' ':
            parts = text.split()
        elif '"' in text:
            parts = _split(text, delimiter)
        else:
            parts = text.split(delimiter)
        if column >= len(parts):
            continue
        cell = parts[column]
        if layout.decimal == ',':
            cell = cell.replace(',', '.')
        match = _PRINTED.fullmatch(cell)
        if match:
            out[k] = 10.0 ** (int(match.group(2) or 0) - len(match.group(1) or ''))
    return out


def _line_within(values: np.ndarray, reach: np.ndarray, at: np.ndarray | None = None) -> bool:
    """Whether a straight line over the indices passes within `reach[i]` of
    every `values[i]`; a row whose reach is infinite does not constrain it.
    `at` is where each value stands, ascending, where that is not its index.

    It does when the upper hull of the lowest values allowed nowhere rises
    above the lower hull of the highest allowed.
    """
    bounded = np.flatnonzero(np.isfinite(reach))
    index = bounded if at is None else np.asarray(at)[bounded]
    # the margin is for the arithmetic: a value exactly half a unit away
    # is still what rounding can do, and a tie is common (1/5120 s ends in a
    # 5 at the tenth place). It is that of the largest value for them all: the line is worked out
    # over every one, and a time beside zero, after a start before it, has next to none of its own
    margin = reach[bounded] * (1.0 + 1e-9) + 8.0 * np.spacing(
        np.abs(values[bounded]).max(initial=0.0))
    low, high = values[bounded] - margin, values[bounded] + margin

    def hull(heights: np.ndarray, sign: float) -> list[int]:
        kept: list[int] = []
        xs, ys = index.tolist(), heights.tolist()
        for k, (x, y) in enumerate(zip(xs, ys)):
            while len(kept) > 1:
                ax, ay = xs[kept[-2]], ys[kept[-2]]
                bx, by = xs[kept[-1]], ys[kept[-1]]
                if sign * ((bx - ax) * (y - ay) - (by - ay) * (x - ax)) < 0:
                    break
                kept.pop()
            kept.append(k)
        return kept

    upper, lower = hull(low, 1.0), hull(high, -1.0)
    return bool((np.interp(index, index[upper], low[upper])
                 <= np.interp(index, index[lower], high[lower])).all())


#: at most this many long steps read as missing rows. More, spaced evenly
#: enough to pass as rounding, is a step just over a whole digit
_MOST_GAPS = 2


def _dropped_rows(time: np.ndarray) -> tuple[float, int] | None:
    """(the step, the first sample after a gap) when every step of a time
    column is one value but for a long one or two that are whole multiples of
    it, otherwise None.

    The digits alone cannot refuse this. A long step among exact ones is what a
    rate just below a round one looks like when rounded (1 ms steps with one of
    2 ms over 200 rows is 992.5 per second, written to three places), so the
    digits pass, and the rate is off on every frequency in the record. A
    dropped row is the likelier story, and the person can say otherwise by
    stating the rate.
    """
    steps = np.diff(time)
    step = float(np.median(steps))
    whole = np.round(steps / step)
    close = 1e-6 * step + 1e-12 * float(np.abs(time).max())
    long_steps = np.flatnonzero(whole > 1)
    if (not 1 <= len(long_steps) <= _MOST_GAPS or len(steps) - len(long_steps) < 4
            or (np.abs(steps - whole * step) > close).any()):
        return None
    return step, int(long_steps[0]) + 1


def _fitted(time: np.ndarray, at: np.ndarray) -> tuple[float, float]:
    """(start, step) of the least-squares line through times that stand at the
    whole numbers `at`."""
    at = at.astype(np.float64)
    middle = at - at.mean()
    step = float(middle @ (time - time.mean()) / (middle @ middle))
    return float(time.mean() - step * at.mean()), step


def _rows_not_there(time: np.ndarray, reach: np.ndarray, stated_rate: float | None
                    ) -> TimeGrid | None:
    """The even grid a time column's rows stand on once those not there are
    counted, or None where they stand on none: `reach` is how far each time
    may have been rounded. `stated_rate` is taken for the step where given.

    Raises
    ------
    ValueError
        Where the times are too coarse to say how many rows a gap is of, or
        the gap is too long to lay out.
    """
    from ..core.time_mask import JUMP, grid_from_times

    steps = np.diff(time)
    usual = float(np.median(steps))
    jumps = np.flatnonzero(steps > JUMP * usual)
    if not len(jumps) or len(steps) - len(jumps) < 4:
        return None
    # the parts between the gaps, each on one step: the usual step is a
    # rounded one, and a long gap counted by it comes out samples off
    part = np.zeros(len(time), dtype=np.int64)
    part[jumps + 1] = 1
    part = np.cumsum(part)
    index = np.arange(len(time), dtype=np.float64)
    size = np.bincount(part)
    along = index - (np.bincount(part, index) / size)[part]
    up = time - (np.bincount(part, time) / size)[part]
    step = float(along @ up / (along @ along)) if stated_rate is None else 1.0 / stated_rate
    # the longest part says the step best, to the rounding at its two ends
    rounded = 2.0 * float(np.median(reach)) / max(float(size.max()) - 1.0, 1.0)
    unsure = stated_rate is None and float(steps.max()) / step * rounded / step >= 0.5
    try:
        grid = grid_from_times(time, sample_interval=step)
    except ValueError as error:
        if 'split the record' in str(error):
            raise
        return None
    start, step = _fitted(time, grid.positions)
    # a time exact but for the arithmetic is held to what an even column is
    reach = np.maximum(reach, 1e-6 * step)
    if stated_rate is not None and abs(step * stated_rate - 1.0) > RATE_TOLERANCE:
        return None
    off = np.abs(time - (start + step * grid.positions))
    if not ((off <= reach).all() or _line_within(time, reach, grid.positions)):
        return None
    if unsure:
        raise ValueError(
            f'rows look to be missing, {digits(float(steps.max()))} s of them, and its times are '
            'too coarse to say how many; state the sample rate')
    return replace(grid, sample_rate=1.0 / step, start=start_of(start, step, float(time[0])))


#: how many of a record's gaps its note places; the rest are counted
_GAPS_SAID = 3


def _said_of_gaps(grid: TimeGrid) -> str:
    """How much of a record is missing and where: '2 s from 62 s (10,000
    samples)', and with several, the total and the first few."""
    rate, gaps = grid.sample_rate, grid.gaps
    each = [f'{digits(gap.length / rate)} s from {digits(grid.start + gap.first / rate)} s'
            for gap in gaps[:_GAPS_SAID]]
    count = f'{grid.lost:,} sample{"s" * (grid.lost != 1)}'
    if len(gaps) == 1:
        return f'{each[0]} ({count})'
    more = f' and {len(gaps) - _GAPS_SAID:,} more' if len(gaps) > _GAPS_SAID else ''
    return f'{count} in {len(gaps):,} places, {", ".join(each)}{more}'


def _reads_as_time(time: np.ndarray) -> bool:
    """Whether a column reads as time: it rises throughout, nearly always in
    one step."""
    if len(time) < 5 or not np.isfinite(time).all():
        return False
    steps = np.diff(time)
    if not (steps > 0).all():
        return False
    # printed to a whole digit a step may be the next one up or down
    usual = float(np.median(steps))
    return float(np.mean(np.abs(steps - usual) <= 0.5 * usual)) >= 0.9


def _even_time(time: np.ndarray, rows: Sequence[tuple[int, str]],
               layout: TextLayout, column: int, scale: float, name: str,
               missing: bool = False, stated_rate: float | None = None
               ) -> tuple[float, float, float, TimeGrid | None]:
    """(start, step, rounding, grid) of an evenly stepped time column, in
    seconds; `rounding` is how far the times sat from the even step,
    zero when they were even as written. Refused when the column is out
    of order, when rows look to be missing (`_dropped_rows`), or when no
    even step lies within half a unit of the last digit each time was
    written to. With `missing`, a column whose rows stand on an even step once
    those not there are counted (`_rows_not_there`) gives that grid, and
    `stated_rate` settles which it is where rounding explains it as well;
    `grid` is None for a column with every row there."""
    from ..core.data import _even_steps

    try:
        _even_steps(time, 'A delimited-text import')
        exact = True
    except ValueError as error:
        if (np.diff(time) <= 0).any():
            raise ValueError(f'{name}: {error} (the time column, '
                             f'{layout.columns[column]})') from None
        exact, refusal = False, error
    if exact:
        step = float((time[-1] - time[0]) / (len(time) - 1))
        return start_of(float(time[0]), step, float(time[0])), step, 0.0, None
    # the even step that fits every time best, not the one through the
    # first and last: those two are rounded like the rest, and over a
    # short record their rounding moved the rate by hundredths of a hertz
    index = np.arange(len(time))
    start, step = _fitted(time, index)
    off = np.abs(time - (start + step * index))
    printed = _resolution(rows, layout, column) * scale
    dropped = _dropped_rows(time)

    def laid_out() -> TimeGrid | None:
        try:
            return _rows_not_there(time, printed / 2.0, stated_rate)
        except ValueError as error:
            raise ValueError(f'{name}: the time column, {layout.columns[column]}: '
                             f'{error}') from None

    if missing and (dropped is not None or stated_rate is not None
                    and abs(step * stated_rate - 1.0) > RATE_TOLERANCE):
        grid = laid_out()
        if grid is not None:
            return grid.start, 1.0 / grid.sample_rate, 0.0, grid
    if dropped is not None:
        raise ValueError(
            f'{name}: {refusal} (the time column, {layout.columns[column]}), and '
            f'every step is {dropped[0]:g} but at sample {dropped[1]}, a whole '
            "number of them: rows look to be missing. Read with uneven='missing' they "
            'are kept as missing samples, and the record keeps its true length') from None
    # rounding moves a value at most half a unit of the digit it printed, so
    # an even record has a straight line within that of every time. The fit
    # above is not that line: on a step just over a whole unit it can sit
    # almost a unit from a time, with the rounding entirely honest
    if _line_within(time, printed / 2.0):
        return start_of(start, step, float(time[0])), step, float(off.max()), None
    if missing and (grid := laid_out()) is not None:
        return grid.start, 1.0 / grid.sample_rate, 0.0, grid
    raise ValueError(
        f'{name}: {refusal} (the time column, {layout.columns[column]}), more '
        'than the digits it is written to can explain'
        + (', and the long steps are no whole number of the usual one, as they are where rows '
           'are missing. Correct the times where the file was written, or keep the file\'s own '
           'times' if missing else
           '; if the rows were sampled evenly, read them without it: time_column=False and the '
           'sample_rate')) from None


def _not_the_clock(time: np.ndarray, layout: TextLayout, column: int,
                   columns: Sequence[int | str] | None) -> list[str]:
    """What to say of a column that reads as time where the rows are read by a
    stated rate: that it is no clock here, and the widest jump in it."""
    from ..units import dimension_of, si_factor

    name, unit = layout.columns[column], layout.units[column]
    taken = columns is None or column in [_column_index(key, layout.columns, 'columns names')
                                          for key in columns]
    said = (f'{name} reads as time and was '
            + ('taken as a channel' if taken else 'left out')
            + ', as asked: the rows are read as evenly sampled, and jumps in it are not kept '
            'as gaps')
    seconds = time * (si_factor(unit, 'time') if unit and dimension_of(unit) == 'time' else 1.0)
    steps = np.diff(seconds)
    usual, at = float(np.median(steps)), int(np.argmax(steps))
    if steps[at] < 1.5 * usual:
        return [said]
    many = int(np.sum(steps >= 1.5 * usual))
    return [f'{said}. After row {at + 1:,} it jumps: {digits(steps[at] - usual)} s is '
            f'missing from {digits(seconds[at] + usual)} s' + (f', the widest of {many:,} jumps' if many > 1 else '')
            + f'. What follows it is early by that much; read again with the time column {name}, '
            'the rows not there are kept as missing samples']


def clock_of(path: str | os.PathLike, layout: TextLayout) -> str | None:
    """The name of the column of a text file that reads as time, by its first rows; None where
    none does."""
    column = layout.time_column if layout.time_column is not None else next(
        iter(layout.time_candidates), None)
    if column is None:
        return None
    lines = _read_lines(path, lines=layout.data_line + 200)
    rows = [(n + 1, text) for n, text in enumerate(lines)
            if n + 1 >= layout.data_line and not _blank(text, layout.delimiter)]
    values, _short = _parse(rows, layout, os.path.basename(str(path)))
    return layout.columns[column] if _reads_as_time(values[:, column]) else None


def read_delimited(path: str | os.PathLike, *, delimiter: str | None = None,
                   decimal: str | None = None, names_line: int | None = None,
                   units_line: int | None = None, data_line: int | None = None,
                   time_column: int | str | bool | None = None,
                   time_unit: str | None = None,
                   sample_rate: float | None = None,
                   columns: Sequence[int | str] | None = None,
                   names: Sequence[str] | None = None,
                   units: str | Sequence[str | None] | Mapping | None = None,
                   quantities: str | Sequence[str | None] | Mapping | None = None,
                   missing: str = 'keep', uneven: str = 'refuse',
                   max_rows: int | None = None) -> Any:
    """Read a delimited text file as a `TimeHistory`.

        history = read_delimited('run.csv')
        history = read_delimited('run.txt', time_column=False,
                                 sample_rate=5120, units='g',
                                 names=['101Z+', '102Z+'])

    The layout is found by `text_layout` and anything stated here is
    taken instead; the module docstring says how each part is found, and
    what is noted and refused. Notes are `ImportNote` warnings.

    Parameters
    ----------
    path : str or os.PathLike
        The file.
    delimiter, decimal, names_line, units_line, data_line
        As for `text_layout`.
    time_column : int, str or bool, optional
        The time column, by index (from 0) or name; False when the file
        has none, which needs a sample rate. Found when omitted.
    time_unit : str, optional
        The time column's unit, when its header does not give one.
    sample_rate : float, optional
        Samples per second. With a time column, it must agree with the
        column's step.
    columns : sequence of int or str, optional
        The channels to read, by index (from 0) or name, in the order
        given. Every column but the time column when omitted.
    names : sequence of str, optional
        A name for each channel read: a DOF such as '101X+' becomes the
        record's response DOF.
    units : str, sequence or mapping, optional
        The unit of every channel, one per channel, or {name or index:
        unit}; taken where the header gives none or one that cannot be
        read, and refused where it contradicts one that can.
    quantities : str, sequence or mapping, optional
        What each channel measures ('acceleration', 'force',
        'displacement'), in the same forms.
    missing : {'keep', 'refuse'}
        Whether a missing sample is kept as NaN, with a note, or refuses
        the file.
    uneven : {'refuse', 'missing', 'keep'}
        What a time column that is uneven beyond its rounding, or that looks
        to be missing rows, does: refuses the file; has the rows that are not
        there read as missing samples, which refuses one whose steps are not
        whole multiples of one step; or is kept, the history's `abscissa` then
        the file's own times, gaps and all. Nothing is resampled, and the last
        two say what they did in a note. A time column out of order is refused
        whichever is asked for.
    max_rows : int, optional
        Read only the first so many data rows (a preview).

    Returns
    -------
    TimeHistory
        One record per channel.

    Raises
    ------
    ValueError
        For anything the module docstring lists as refused, a stated
        unit or quantity that cannot be used, or a stated argument that
        names no column.
    """
    from ..core.data import TimeHistory
    from ..core.validate import dof_or_name
    from ..units import dimension_of, si_factor

    if missing not in ('keep', 'refuse'):
        raise ValueError(f"missing must be 'keep' or 'refuse', not {missing!r}")
    if uneven not in ('refuse', 'missing', 'keep'):
        raise ValueError(f"uneven must be 'refuse', 'missing' or 'keep', not {uneven!r}")
    if sample_rate is not None and not (np.isfinite(sample_rate)
                                        and sample_rate > 0):
        raise ValueError(f'sample_rate must be a positive number, not {sample_rate!r}')
    name = os.path.basename(str(path))
    layout = text_layout(path, delimiter=delimiter, decimal=decimal,
                         names_line=names_line, units_line=units_line,
                         data_line=data_line)
    # a preview reads the head of the file: its data rows, and room for
    # the blank lines among them
    lines = _read_lines(path, lines=None if max_rows is None else
                        layout.data_line + 2 * max(int(max_rows), 0) + 64)
    rows = [(n + 1, text) for n, text in enumerate(lines)
            if n + 1 >= layout.data_line and not _blank(text, layout.delimiter)]
    if max_rows is not None:
        rows = rows[:max(int(max_rows), 0)]
    values, short = _parse(rows, layout, name)
    # rows empty in every column at the end (',,,') are not samples
    filled = ~np.isnan(values).all(axis=1)
    if not filled.all():
        last = int(np.flatnonzero(filled)[-1]) + 1 if filled.any() else 0
        values, rows = values[:last], rows[:last]
        short = [line for line in short if line <= (rows[-1][0] if rows else 0)]
    if len(values) < 2:
        raise ValueError(f'{name} holds {len(values)} data row'
                         f'{"s" * (len(values) != 1)}; a time history needs two')
    notes: list[str] = []
    if not layout.names_line and (over := [
            n for n in range(1, layout.data_line) if n not in (layout.units_line, layout.rate_line)
            and not _blank(lines[n - 1], layout.delimiter)]):
        text = lines[over[-1] - 1].strip()
        count = len(layout.columns)
        notes.append(
            (f'line {over[0]} was' if len(over) == 1 else
             f'{len(over)} lines above the data were') + ' left out, and the channels are named by '
            f'their columns: line {over[-1]} holds {text[:60] + "…" if len(text) > 60 else text}, '
            f'which is not a name for each of the {count} columns. Correct it and import the file '
            'again to have the names')
    if short:
        notes.append(f'{len(short)} row{"s" * (len(short) != 1)} shorter than the '
                     f'header (the first on line {short[0]}): the cells missing '
                     'from the end of a short row read as missing samples')

    # ---- the time column and the sample rate ---------------------------
    if time_column is None:
        time_index = layout.time_column
        if time_index is not None and not layout.names_line:
            notes.append('column 1 rises in an even step and no line of the file was read as the '
                         'names of its columns: read as time')
    elif time_column is False:
        time_index = None
    elif time_column is True:
        raise ValueError('time_column takes an index, a name or False, not True')
    else:
        time_index = _column_index(time_column, layout.columns, 'time_column')
    if time_column is None and len(layout.time_candidates) > 1:
        said = ' and '.join(layout.columns[k] for k in layout.time_candidates)
        raise ValueError(f'{name}: {said} are each named for time; say which '
                         'is the clock with time_column, or time_column=False')
    if sample_rate is None and layout.rate_problem:
        raise ValueError(f'{name}: {layout.rate_problem}; state the '
                         'sample_rate')
    stated_rate = sample_rate
    rate_source = 'the stated sample rate'
    if stated_rate is None and layout.sample_rate is not None:
        stated_rate = layout.sample_rate
        rate_source = f'the rate stated on line {layout.rate_line}'
    grid = None
    if time_index is not None:
        column = layout.columns[time_index]
        # one with no name is "column 1", which is said once
        clock = f'the time column {column}' if layout.names_line else column
        unit = time_unit or layout.units[time_index]
        if unit:
            if dimension_of(unit) != 'time':
                raise ValueError(f'{name}: the time column {column} is in '
                                 f'{unit!r}, which is not a unit of time')
            scale = si_factor(unit, 'time')
        else:
            scale = 1.0
        time = values[:, time_index] * scale
        gaps = np.flatnonzero(~np.isfinite(time))
        if len(gaps):
            raise ValueError(f'{name}, line {rows[gaps[0]][0]}: the time column '
                             f'{column} '
                             + ('has no value' if np.isnan(time[gaps[0]]) else 'is infinite')
                             + ', so the row has no time')
        abscissa = None
        try:
            start, step, rounding, grid = _even_time(
                time, rows, layout, time_index, scale, name, uneven == 'missing', stated_rate)
            if uneven == 'keep' and rounding and gapped(time):
                # several gaps spread through a coarsely printed column can
                # lie within its rounding of a slower even step; asked to
                # keep gaps, the times are the safer reading
                raise ValueError
        except ValueError:
            if uneven != 'keep':
                raise
            what = f'the time column {column}'
            rising(time, f'{name}: {what}')
            if stated_rate is not None:
                # the usual digit, not the coarsest: a time written '0.5'
                # was not rounded to the tenth
                printed = np.median(_resolution(rows, layout, time_index)) * scale
                agreed_rate(float(np.median(np.diff(time))), stated_rate,
                            f'{name}: {what}',
                            float(printed) if np.isfinite(printed) else 0.0)
            notes.append(kept_clock(time, what))
            if not unit:
                notes.append(f'{what} names no unit: read as seconds')
            abscissa = time
        if abscissa is None:
            rate = 1.0 / step
            count = len(values) if grid is None else grid.samples
            if stated_rate is not None:
                if abs(rate - stated_rate) > RATE_TOLERANCE * stated_rate:
                    raise ValueError(
                        f'{name}: the time column {column} steps at {step:g} s '
                        f'({rate:.6g} per second) and {rate_source} is '
                        f'{stated_rate:g}; one of them is wrong')
                rate = float(stated_rate)
            else:
                printed = np.median(_resolution(rows, layout, time_index)) * scale
                whole = plain_rate(rate, step * (count - 1), float(printed)) \
                    if np.isfinite(printed) else None
                if whole is not None:
                    notes.append(Routine(
                        f'{clock} steps at {rate:.12g} samples per second as printed, which is '
                        f'{whole:g} to within the rounding of its times: read as that'))
                    rate = whole
            if stated_rate is None and not unit:
                notes.append(f'{clock} names no unit: read as '
                             f'seconds, {rate:.6g} samples per second')
            if rounding:
                doubted = uneven == 'missing' and gapped(time)
                notes.append((str if doubted else Routine)(
                    f'{clock} was rounded when it was written, and its times sit up to '
                    f'{rounding:.3g} s off an even step, within that rounding: read as an even '
                    f'{rate:.6g} samples per second'))
                if doubted:
                    steps = np.diff(time)
                    long_steps = int(np.sum(steps >= 1.5 * np.median(steps)))
                    notes.append(f'{long_steps:,} of the steps of {column} are longer than the '
                                 'usual one. That is how this rate is written to so few digits; '
                                 'if rows are missing instead, state the sample rate and they '
                                 'are kept as missing samples')
            if grid is not None:
                grid = replace(grid, sample_rate=rate)
                if missing == 'refuse':
                    raise ValueError(f'{name}: rows are missing, {_said_of_gaps(grid)}')
                notes.insert(0, f'rows are missing from the file: {_said_of_gaps(grid)}. They are '
                             'kept as missing samples of every channel, and the record keeps '
                             f'its true length of {digits((count - 1) / rate)} s')
            abscissa = start + np.arange(count) / rate
    else:
        if stated_rate is None:
            raise ValueError(f'{name} says its sampling with neither a time '
                             'column nor a stated sample rate: give '
                             'sample_rate, or time_column if one of its '
                             f'columns {list(layout.columns)} holds time')
        rate = float(stated_rate)
        abscissa = np.arange(len(values)) / rate
        notes.append(f'no time column was read: the rows are taken as evenly sampled, {rate:.6g} a '
                     'second, and missing rows cannot be seen')
        clock = layout.time_column if layout.time_column is not None else next(
            iter(layout.time_candidates), None)
        if clock is not None and _reads_as_time(values[:, clock]):
            notes += _not_the_clock(values[:, clock], layout, clock, columns)

    # ---- the channels ---------------------------------------------------
    if columns is None:
        indices = [k for k in range(len(layout.columns)) if k != time_index]
    else:
        indices = []
        for key in columns:
            k = _column_index(key, layout.columns, 'columns names')
            if k == time_index:
                raise ValueError(f'columns names {key!r}, which is the time column')
            if k not in indices:
                indices.append(k)
    if not indices:
        # an empty selection is the caller's, not the file's, and is
        # said as such: the window's channel table shows it as the
        # reason Import is off
        raise ValueError('columns names no channel: choose at least one to read'
                         if columns is not None else
                         f'{name} holds no channel beside its time column')
    channels = [layout.columns[k] for k in indices]
    labels = renamed(names, channels)
    settled = settle(labels, channels, indices, units, quantities,
                     [layout.units[k] for k in indices])

    data = values[:, indices].T
    if missing == 'refuse':
        # the first missing sample in the file's order: by line, then
        # by column along it
        bad = ~np.isfinite(data.T)
        if bad.any():
            sample, channel = (int(v[0]) for v in np.nonzero(bad))
            kind = 'a missing' if np.isnan(data[channel, sample]) else 'an infinite'
            raise ValueError(f'{name}, line {rows[sample][0]}: {labels[channel]} '
                             f'has {kind} sample')

    if grid is not None:
        data = grid.place(data)
    history = TimeHistory(
        abscissa, data, response_dof=[dof_or_name(label) for label in labels],
        dimension_hint=settled.quantity,
        comment=[f'column {k + 1} of {name}' for k in indices])
    notes += declare(history, labels, settled, name, None if grid is None else grid.gaps)
    for note in notes:
        warnings.warn(noted(name, note), stacklevel=2)
    return history


def load(path: str | os.PathLike, **kwargs: Any) -> Any:
    """`read_delimited`, as the importer registry calls it."""
    return read_delimited(path, **kwargs)


# ---- writing ----------------------------------------------------------------

def handles(obj: Any) -> bool:
    """Whether `save` can write `obj`: a time history."""
    from ..core.data import TimeHistory

    return isinstance(obj, TimeHistory)


def save(history: Any, path: str | os.PathLike, unit_system: Any = None,
         **_kwargs: Any) -> None:
    """Write a time history as a CSV this module reads back.

    One line naming what the file holds, then a header of ``time (s)``
    and one column per record named by its label with its unit in
    brackets, then one row per sample, every value written to the
    digits that read back as the same number. With `unit_system` each
    record is written in that system's unit for its quantity (g
    included, since a header can say g); without one, as stored, in SI.
    A record with no units is written as its numbers, with no unit in
    its header.

    Parameters
    ----------
    history : TimeHistory
        What to write.
    path : str or os.PathLike
        Where.
    unit_system : UnitSystem, optional
        The units to write in.

    Returns
    -------
    None
    """
    from ..units import SI, UNKNOWN

    system = SI if unit_system is None else unit_system
    header = ['time (s)']
    columns = [np.asarray(history.abscissa, dtype=np.float64)]
    ordinate = np.real(np.asarray(history.ordinate))
    for i in range(history.num_records):
        label = history.record_label(i) or f'record {i + 1}'
        dimension = history.ordinate_dim[i]
        if dimension == UNKNOWN:
            header.append(label)
            columns.append(ordinate[i])
        else:
            header.append(f'{label} ({system.unit(dimension)})')
            columns.append(system.from_si(ordinate[i], dimension))
    rate = ''
    try:
        rate = f' at {history.sample_rate:.17g} samples per second'
    except (ValueError, AttributeError):
        pass
    with open(path, 'w', newline='', encoding='utf-8') as f:
        f.write(f'# Hertzforge time history: {history.num_records} records, '
                f'{len(history.abscissa)} samples{rate}\n')
        writer = csv.writer(f, lineterminator='\n')
        writer.writerow(header)
        for row in np.column_stack(columns):
            writer.writerow([repr(float(v)) for v in row])
