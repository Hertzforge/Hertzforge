"""What fits on one printed page, by the heights its blocks are set at.

A report is drawn on two pages: the shell's, which `export_report_pdf` prints, and the page of
`report.page`, which prints itself. Each fixes the height of a line, of a row and of a low plot, so
the height of a page of them is a sum. The numbers in `DRAWN` are those heights, in CSS pixels as
printed on Letter paper; `tests/test_specify_sheet_walk.py` compares the sums with what a browser
lays out, so a change to either page's style shows there. Only the width of a text is estimated,
from the widths letters have in the fonts of a screen."""

from __future__ import annotations

import functools
import math
import re
from collections.abc import Sequence
from typing import Any, NamedTuple

from ..units import SI
from .identity import MARGINS
from .shown import InSI, in_units

#: a Letter page inside its margins: its height, and the width its text is set in
HEIGHT, WIDTH = (11.0 - 2 * MARGINS[0]) * 96, (8.5 - 2 * MARGINS[1]) * 96


class Drawn(NamedTuple):
    """The heights one of the pages draws a sheet's blocks at, and the size of its letters."""

    #: a heading of one line with the space under it, each line more, and the size of its letters
    title: float
    title_line: float
    title_size: float
    #: a row of a table, each line more in a row, the size of its letters, and the space beside
    #: a cell's text
    row: float
    line: float
    size: float
    pad: float
    #: a table's rules, and a title over a table that follows another
    rules: float
    heading: float
    #: a line of text over a table, with the space under it
    note: float
    #: the space between blocks
    gap: float
    #: one low plot with its legend, a line of small ones, and the legend under all of those
    plot: float
    panels: float
    key: float
    #: a line of a caption, and the size of its letters
    caption: float
    caption_size: float


#: the shell's page, then the page of `report.page`
DRAWN = (
    Drawn(25.5, 18.7, 12.5, 19.33, 16.0, 10.7, 14.0, 1.8, 37.1, 24.0, 16.0,
          308.1, 155.2, 17.4, 17.3, 11.5),
    Drawn(40.6, 24.7, 16.0, 18.05, 15.7, 11.6, 9.5, 0.8, 57.5, 40.0, 25.6,
          230.3, 153.5, 28.7, 22.4, 14.4))
#: the least a small plot is drawn at and still read, this project's own choice from looking at
#: them printed: its curves, its limits and the numbers of its axes. Its width and its height, in
#: CSS pixels, and the space between two beside each other
LEAST_PLOT, BETWEEN_PLOTS = (150.0, 134.0), 12.0
#: so the most of them beside each other. Both pages draw every small plot at that least height
MOST_ACROSS = int((WIDTH + BETWEEN_PLOTS) // (LEAST_PLOT[0] + BETWEEN_PLOTS))
#: the width of a letter, in the size of its font: narrow ones, wide ones, capitals, and others
_WIDTHS = ((frozenset(' '), 0.285), (frozenset("iljtfrI.,;:'|!()[]/-"), 0.31),
           (frozenset('mwMW@%'), 0.88), (frozenset('0123456789'), 0.59),
           (frozenset('ABCDEFGHJKLNOPQRSTUVXYZ'), 0.68))
_OTHER, _CODE = 0.56, 0.603
#: how much wider a heading's heavy letters are
_BOLD = 1.1
#: the widest a page makes the column of the entries' names, a longer one being broken over lines
_NAMES = 76.0
#: the size a table is set at, of the page's own: a sheet's, and one too wide for the page at that
TIGHT, CLOSE = 0.85, 0.72
#: the space at either side of a cell's text in a sheet's tables, so that two headings beside each
#: other are read as two: one of the pages leaves none of its own
BESIDE = '7px'
#: the lines a person signs on at the foot of a sheet, in the order they are signed, and the height
#: they take on the page, in CSS pixels, half of it to write in. Nothing on the page is under them,
#: so where they are a block of their own they take back `TUCKED` of the space a page leaves
#: over a block
SIGNED, SIGN, TUCKED = (('Prepared by', 'Date'), ('Approved by', 'Date')), 36.0, 24.0


def sign_html(alone: bool = False) -> str:
    """The lines to sign, `alone` in a block of their own or under a table, styled on the elements themselves, since two pages draw them under two
    style sheets."""
    line = 'border-top: 1px solid currentColor; padding-top: 2px; white-space: nowrap'
    cells = ''.join(f'<span style="flex: {grow} 1 0; {line}">{name}</span>'
                    for pair in SIGNED for name, grow in zip(pair, (3, 1), strict=True))
    return (f'<div class="sign" style="box-sizing: border-box; height: {SIGN:g}px; '
            f'margin-top: {-TUCKED if alone else 0:g}px; '
            'display: flex; align-items: flex-end; gap: 14px; font-size: 11px; '
            f'line-height: 14px; white-space: normal; break-inside: avoid">{cells}</div>')


@functools.lru_cache(maxsize=4096)
def _width(word: str, code: bool = False) -> float:
    return _CODE * len(word) if code else sum(
        next((width for letters, width in _WIDTHS if each in letters), _OTHER) for each in word)


@functools.lru_cache(maxsize=4096)
def _words(text: str) -> tuple[tuple[float, float], ...]:
    """The space before each of a text's words and the width of the word, those in code in the
    letters code is set in, whose space is as wide as any of them. Kept, since a page is measured
    again for each way its tables may be laid out."""
    out: list[tuple[float, float]] = []
    for k, part in enumerate(re.split(r'(`[^`]*`)', in_units(text, SI).replace('**', ''))):
        code = bool(k % 2)
        words = part.strip('`').split(' ') if code else part.split(' ')
        for n, word in enumerate(words):
            if n or not out:
                out.append((_width(' ', code and n > 0) if out else 0.0, _width(word, code)))
            else:                               # no space between it and what is before
                out[-1] = out[-1][0], out[-1][1] + _width(word, code)
    return tuple(out)


def _widths(text: str) -> list[float]:
    """The widths of a text's words."""
    return [width for _space, width in _words(text)]


def lines(text: str, size: float, width: float) -> int:
    """The lines a text takes, broken between its words, in letters of a size."""
    count, at = 1, 0.0
    for space, word in _words(text):
        if at and (at + space + word) * size > width:
            count, at = count + 1, word
        else:
            at += word + space * bool(at)
        over = math.ceil(at * size / width) - 1
        if over > 0:                            # a word longer than a line is broken in it
            count, at = count + over, at - over * width / size
    return count


def _across(text: Any, size: float) -> float:
    # a number as a cell has it; one whose units the page chooses, at its longest in any
    said = ('' if text is None else '0.0001234' if isinstance(text, InSI)
            else f'{text:.4g}' if type(text) is float else str(text))
    return size * sum(space + width for space, width in _words(said))


def _facts(page: Drawn, facts: Sequence[tuple[str, str]]) -> float:
    names = min(max(_across(name, page.size) for name, _line in facts), _NAMES)
    room = WIDTH - names - 2 * page.pad
    # where an entry needs more than its line, a browser gives the names less than the widest
    # of them asks, down to their longest word: a name of several words wider than that is
    # then broken, the widest always
    pressed = any(lines(line, page.size, room) > 1 for _name, line in facts)
    least = min(names, max(page.size * max(_widths(name)) for name, _line in facts)
                ) if pressed else names
    return page.rules + page.row * (len(facts) + 1) + page.line * sum(
        max(lines(name, page.size, least), lines(line, page.size, room))
        - 1 for name, line in facts)


def close(columns: Sequence[Any], rows: Sequence[Sequence[Any]]) -> bool:
    """Whether a table is wider than one of the pages as a sheet's tables are set, so that it is
    set closer (`CLOSE`)."""
    return any(_least(page, columns, rows) > WIDTH for page in DRAWN)


def _least(page: Drawn, columns: Sequence[Any], rows: Sequence[Sequence[Any]]) -> float:
    """The narrowest a table is with no number in it broken, its headings between their words."""
    return sum(max([page.size * max(_widths(str(name))), *(_across(cell, page.size)
                                                           for cell in cells)]) + page.pad
               for name, *cells in zip(columns, *rows, strict=True))


def _table(page: Drawn, columns: Sequence[Any], rows: Sequence[Sequence[Any]]) -> float:
    cells = [max((_across(cell, page.size) for cell in column), default=0.0)
             for column in zip(*rows, strict=True)]
    heads = [_across(name, page.size) for name in columns]
    pads = page.pad * len(columns)
    widest = sum(max(each) for each in zip(heads, cells, strict=True)) + pads
    if widest <= WIDTH:
        return page.rules + (len(rows) + 1) * page.row
    # a heading is broken between its words where that leaves room for the numbers
    words = [page.size * max(_widths(name)) for name in columns]
    if sum(max(each) for each in zip(words, cells, strict=True)) + pads <= WIDTH:
        most = max(len(_widths(name)) for name in columns)
        return page.rules + (len(rows) + 1) * page.row + (most - 1) * page.line
    # and one still wider has its cells broken over lines
    return page.rules + (len(rows) + 1) * (page.row + (math.ceil(widest / WIDTH) - 1) * page.line)


def across(count: int) -> int:
    """How many small plots a figure of `count` sets beside each other unless it says."""
    return 2 if count in (1, 2, 4) else 3


def grids(count: int) -> range:
    """The numbers of plots beside each other to try for `count` of them, the widest plots
    first."""
    return range(across(count), max(across(count), min(count, MOST_ACROSS)) + 1)


def _plots(page: Drawn, count: int, caption: str, beside: int = 0) -> float:
    # one alone has the page's width, unless it is set as one of several beside each other
    under = page.caption * lines(f'Figure 00: {caption}', page.caption_size, WIDTH)
    if count == 1 and not beside:
        return page.plot + under
    return page.panels * math.ceil(count / (beside or across(count))) + page.key + under


def height(page: Drawn, title: str, facts: Sequence[tuple[str, str]], plots: int = 0,
           caption: str = '', tables: Sequence[tuple[str, Sequence[Any], Sequence[Any]]] = (),
           note: str = '', closer: bool = False, beside: int = 0) -> float:
    """The height of a heading and the table of facts under it, then `plots` plots in a figure of
    its own, `beside` of them in a line where it says, then tables, each with its heading, columns
    and rows, under a `note` of a line, set at `CLOSE` where `closer`. Endless where they are wider than the page even so."""
    out = page.title + page.title_line * (
        lines(title, page.title_size * _BOLD, WIDTH) - 1)
    out += _facts(page, facts)
    if plots:
        out += page.gap + _plots(page, plots, caption, beside)
    if tables:
        by = CLOSE / TIGHT if closer else 1.0
        set_at = page._replace(row=page.row * by, line=page.line * by, size=page.size * by,
                               pad=page.pad * by)
        if closer and any(_least(set_at, columns, rows) > WIDTH
                          for _heading, columns, rows in tables):
            return math.inf
        out += page.gap + by * page.note * bool(note) + sum(
            by * page.heading * bool(heading) + _table(set_at, columns, rows)
            for heading, columns, rows in tables)
    # under the last table, or in a block of their own
    return out + SIGN + (0.0 if tables else page.gap - TUCKED)


def fits(*args: Any) -> bool:
    """Whether what `height` measures is one page, on both of the pages it is drawn on. The space
    over the first block is on the page too, but on the page of `report.page`, which takes it off
    a block that begins a page."""
    # a table of more rows than a page has lines is not measured, letter by letter, to say so
    least = min(page.row for page in DRAWN) * CLOSE / TIGHT
    if sum(len(rows) for _heading, _columns, rows in (args[4] if len(args) > 4 else ())) \
            * least > HEIGHT:
        return False
    return all(height(page, *args) + gap <= HEIGHT
               for page, gap in zip(DRAWN, (DRAWN[0].gap, 0.0), strict=True))
