"""The subset of Markdown a report's text blocks are written in.

It is written here, as the viewers are, so that no third-party code is
carried inside a report. The subset is what a test report uses:
headings with # to ####, **bold**, *italic*, `code`, bullet lists (- or
*), numbered lists (1. or 1)), and paragraphs separated by blank lines.
The text is HTML-escaped first, so HTML typed into a text block is shown
as text, not interpreted.

Pipe tables are read when asked for (`to_html(..., tables=True)`, which
the report feature `skeleton_sections` does, so a section's author can
type the table a section asks for): a header row, a delimiter row of
dashes with optional colons for alignment, and body rows, each line
opening and closing with `|`. A backslash before a pipe makes it part
of a cell.
"""

from __future__ import annotations

import html
import re

_BOLD = re.compile(r'\*\*(.+?)\*\*')
_ITALIC = re.compile(r'(?<!\*)\*([^*]+)\*(?!\*)')
_CODE = re.compile(r'`([^`]+)`')
_HEADING = re.compile(r'^(#{1,4})\s+(.*)$')
_BULLET = re.compile(r'^[-*]\s+(.*)$')
_NUMBERED = re.compile(r'^\d+[.)]\s+(.*)$')
_ROW = re.compile(r'^\|.*\|$')
_DELIMITER = re.compile(r'^:?-+:?$')
#: what a delimiter cell's colons say
_ALIGN = {(True, False): 'left', (True, True): 'center',
          (False, True): 'right'}


def _inline(text):
    text = html.escape(text, quote=False)
    text = _CODE.sub(r'<code>\1</code>', text)
    text = _BOLD.sub(r'<strong>\1</strong>', text)
    return _ITALIC.sub(r'<em>\1</em>', text)


#: a name set as code in an exact text, in as many backticks as it needs
_EXACT = re.compile(r'\\([\\*`])|(?<!`)(`+)(?!`)(.+?)(?<!`)\2(?!`)')
#: a number with its exponent or its unit's sign, or a date, which is read as one
_WHOLE = re.compile(r'(?<![\w.])(?:\d{4}-\d\d-\d\d|-?\d+(?:\.\d+)?e[+-]\d+)(?![\w.])')


def exactly(name: str) -> str:
    """`name` as code that an exact text (`to_html`) gives back letter for letter: in more
    backticks than it holds in a row, with a space at either end where it has one there."""
    name = str(name)
    fence = '`' * (max((len(run) for run in re.findall('`+', name)), default=0) + 1)
    pad = ' ' if '`' in name else ''
    return f'{fence}{pad}{name}{pad}{fence}'


def literal(text: str) -> str:
    """`text` as prose of an exact text (`to_html`) in which no star or backtick is markup."""
    return re.sub(r'([\\*`])', r'\\\1', ' '.join(str(text).split()))


def _exact_inline(text: str) -> str:
    """`_inline`, with a name in code left as it is: no star or backtick in it is markup, and a
    number, a date or a signed name is not broken over two lines."""
    held: list[str] = []

    def kept(found: re.Match[str]) -> str:
        if found[1]:
            held.append(html.escape(found[1], quote=False))
            return f'\x00{len(held) - 1}\x00'
        name = found[3]
        if len(name) > 2 and name[0] == name[-1] == ' ' and '`' in name:
            name = name[1:-1]
        # a short one, a channel's or a preset's, stays on its line
        whole = '; white-space: nowrap' if len(name) <= 12 else ''
        # in the letters of the words around it: it is a name a person gave, and no code
        held.append(f'<code style="font: inherit{whole}">{html.escape(name, quote=False)}</code>')
        return f'\x00{len(held) - 1}\x00'

    text = html.escape(_EXACT.sub(kept, text.replace('\x00', '')), quote=False)
    text = _BOLD.sub(r'<strong>\1</strong>', text)
    text = _ITALIC.sub(r'<em>\1</em>', text)
    text = _WHOLE.sub(r'<span style="white-space: nowrap">\g<0></span>', text)
    return re.sub('\x00(\\d+)\x00', lambda found: held[int(found[1])], text)


def _cells(line: str) -> list[str]:
    """A table row's cells, stripped: split on every pipe not escaped,
    the outer pipes dropped."""
    inner = line.strip()[1:-1]
    cells, cell, escaped = [], [], False
    for char in inner:
        if escaped:
            # only a pipe is escaped; any other backslash is kept
            cell.append(char if char == '|' else '\\' + char)
            escaped = False
        elif char == '\\':
            escaped = True
        elif char == '|':
            cells.append(''.join(cell).strip())
            cell = []
        else:
            cell.append(char)
    if escaped:
        cell.append('\\')
    cells.append(''.join(cell).strip())
    return cells


def _alignments(line: str) -> list[str] | None:
    """The alignment of each column ('' for none) when `line` is a
    delimiter row, else None."""
    if not _ROW.match(line):
        return None
    cells = _cells(line)
    if not all(_DELIMITER.match(cell) for cell in cells):
        return None
    return [_ALIGN.get((cell.startswith(':'), cell.endswith(':')), '')
            for cell in cells]


def _table(header: list[str], aligns: list[str],
           rows: list[list[str]], beside: str = '', inline=_inline) -> str:
    """A pipe table as HTML. A row is cut or padded to the header's
    width, as the header sets the columns. `beside` is the space at
    either side of a cell's text, where the page's own is not to set it."""
    space = f'padding-inline: {beside}' if beside else ''

    def cell(tag, text, align):
        said = '; '.join(filter(None, (f'text-align: {align}' if align else '', space)))
        style = f' style="{said}"' if said else ''
        return f'<{tag}{style}>{inline(text)}</{tag}>'

    width = len(header)
    aligns = (aligns + [''] * width)[:width]
    head = ''.join(cell('th', text, align)
                   for text, align in zip(header, aligns, strict=True))
    body = ''.join(
        '<tr>' + ''.join(cell('td', text, align) for text, align in zip(
            (row + [''] * width)[:width], aligns, strict=True)) + '</tr>'
        for row in rows)
    return (f'<div class="tablewrap"><table><thead><tr>{head}</tr></thead>'
            f'<tbody>{body}</tbody></table></div>')


def to_html(text: str, tables: bool = False, beside: str = '', exact: bool = False) -> str:
    """The Markdown subset in `text` as an HTML string.

    A heading becomes h2 to h5, since h1 is the report's title. Lines of
    one paragraph are kept as lines, joined with <br>. With `tables`,
    pipe tables are read; without, a pipe is text like any other.
    `beside` is the space at either side of a table's cells (`_table`).
    With `exact`, a name in code is given letter for letter whatever is in
    it (`exactly`), and a number or a date is not broken over two lines.
    """
    inline = _exact_inline if exact else _inline
    out, paragraph, listing = [], [], None

    def flush_paragraph() -> None:
        if paragraph:
            out.append('<p>' + '<br>'.join(paragraph) + '</p>')
            paragraph.clear()

    def flush_list() -> None:
        nonlocal listing
        if listing:
            out.append(f'</{listing}>')
            listing = None

    lines = (text or '').splitlines()
    at = 0
    while at < len(lines):
        line = lines[at]
        at += 1
        stripped = line.strip()
        aligns = (_alignments(lines[at].strip())
                  if tables and at < len(lines) and _ROW.match(stripped)
                  else None)
        if aligns is not None:
            # a header row with its delimiter under it: the table runs
            # while the lines are rows
            flush_paragraph()
            flush_list()
            rows = []
            at += 1
            while at < len(lines) and _ROW.match(lines[at].strip()):
                rows.append(_cells(lines[at]))
                at += 1
            out.append(_table(_cells(stripped), aligns, rows, beside, inline))
            continue
        heading = _HEADING.match(stripped)
        bullet = _BULLET.match(stripped)
        numbered = _NUMBERED.match(stripped)
        if not stripped:
            flush_paragraph()
            flush_list()
        elif heading:
            flush_paragraph()
            flush_list()
            level = len(heading.group(1)) + 1   # h1 is the report title
            out.append(f'<h{level}>{inline(heading.group(2))}</h{level}>')
        elif bullet or numbered:
            flush_paragraph()
            wanted = 'ul' if bullet else 'ol'
            if listing != wanted:
                flush_list()
                out.append(f'<{wanted}>')
                listing = wanted
            out.append(f'<li>{inline((bullet or numbered).group(1))}</li>')
        else:
            flush_list()
            paragraph.append(inline(stripped))
    flush_paragraph()
    flush_list()
    return '\n'.join(out)
