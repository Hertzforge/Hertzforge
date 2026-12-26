"""A report's table of contents, and the page each of its parts begins on.

A browser does not say in a style sheet which page a link's target is printed on (Chrome 159 has no
`target-counter`), and a page is only known once the report is laid out on paper. So the contents is
written with a place for each number, and `figure.print_pdf` prints the report, reads from the PDF
where each part landed (`pages_of`), fills the places in (`FILL`) and prints it again. A report
printed from a browser's own dialog has the names, each a link, and no number, since one put there
could be wrong; the foot of each of its pages says which page it is.
"""

from __future__ import annotations

import html
import json
import re
import zlib
from collections.abc import Mapping, Sequence
from typing import Any

_HEADING = re.compile(r'<h[2-5]>(.*?)</h[2-5]>', re.DOTALL)


def part(k: int) -> str:
    """The name of a report's k-th listed part, which its contents links to."""
    return f'part-{k}'


def fill(blocks: Sequence[dict[str, Any]], parts: Sequence[tuple[int, str]]) -> None:
    """Write the contents, where a report has one, from the `parts` it lists: the level of each and
    what it is drawn as, whose first heading is its name."""
    for built in blocks:
        if not built.pop('contents', False):
            continue
        lines = []
        for k, (level, drawn) in enumerate(parts, 1):
            found = _HEADING.search(drawn)
            name = re.sub('<[^>]+>', '', found[1]) if found else html.escape(part(k))
            lines.append(
                f'<div style="display: flex; gap: .6em; margin: .15em 0 .15em '
                f'{1.4 * (level - 1):g}em"><a href="#{part(k)}" style="color: inherit; '
                f'text-decoration: none; min-width: 0; overflow-wrap: anywhere'
                f'{"; font-weight: 600" if level == 1 else ""}">{name}</a>'
                f'<span style="flex: 1; min-width: 1em; border-bottom: 1px dotted; opacity: .4; '
                f'margin-bottom: .3em"></span><span data-part="{part(k)}"></span></div>')
        built['html'] += '<div data-contents="">' + ''.join(lines) + '</div>'


#: puts each number at its place in the page; `%s` is the part's name to its page, as JSON
FILL = ("(() => { const at = %s; for (const e of document.querySelectorAll('[data-part]')) "
        "e.textContent = at[e.dataset.part] ?? ''; return true; })()")


def filled(pages: Mapping[str, int]) -> str:
    """The script that puts `pages` in the contents."""
    return FILL % json.dumps(dict(pages))


def _objects(pdf: bytes) -> dict[int, bytes]:
    """Every object of a PDF by its number, those held in a compressed stream too."""
    out = {int(found[1]): found[2] for found in re.finditer(
        rb'(?<!\d)(\d+) 0 obj\b(.*?)\bendobj', pdf, re.DOTALL)}
    for body in list(out.values()):
        head, _, rest = body.partition(b'stream')
        if b'/ObjStm' not in head:
            continue
        held = zlib.decompressobj().decompress(rest.lstrip(b'\r\n'))
        first = int(re.search(rb'/First (\d+)', head)[1])
        numbers = [int(each) for each in held[:first].split()]
        starts = [*numbers[1::2], len(held) - first]
        for number, a, b in zip(numbers[::2], starts, starts[1:], strict=False):
            out[number] = held[first + a:first + b]
    return out


def pages_of(pdf: bytes) -> dict[str, int]:
    """The page, from 1, each named part of a printed report begins on; empty where the PDF does
    not say it in a way read here, which leaves the contents without numbers."""
    objects = _objects(pdf)
    order: list[int] = []

    def walk(number: int) -> None:
        body = objects.get(number, b'')
        kids = re.search(rb'/Kids\s*\[(.*?)\]', body, re.DOTALL)
        if kids:
            for each in re.findall(rb'(\d+) 0 R', kids[1]):
                walk(int(each))
        elif re.search(rb'/Type\s*/Page\b', body):
            order.append(number)

    for body in objects.values():
        root = re.search(rb'/Pages\s+(\d+) 0 R', body) if b'/Catalog' in body else None
        if root:
            walk(int(root[1]))
            break
    at = {number: k for k, number in enumerate(order, 1)}
    out = {}
    for body in objects.values():
        for name, page in re.findall(rb'/(part-\d+)\s*\[\s*(\d+) 0 R', body):
            if int(page) in at:
                out[name.decode()] = at[int(page)]
    return out
