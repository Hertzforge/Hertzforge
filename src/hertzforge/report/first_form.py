"""The first form of the hash an issue record holds, for the records that name no form.

Such a record holds the SHA-256 of the page as it was then drawn, its stylesheet and the names of
its limit lines among it. What this build draws has another hash though nothing in the report
changed, so a report with such a record is drawn once more the way it was, for the hash alone.
What is here is that way of drawing: it is not kept in step with the page, and is never edited. A
record made now names its form and is of what the report says (`identity.content_hash`)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

#: the margins of the printed page, and the run log's part of a flash report, as they were
_MARGINS = 'margin: 0.75in 0.6in;'
_LOG_CSS = """
body { font-size: 12px; line-height: 1.2; }
h1 { font-size: 1.15rem; margin: 0 0 .25rem; }
p.flash-preliminary { padding: .2rem .6rem; }
table.identity th, table.identity td { padding: 0 .4rem; font-size: .74rem;
  line-height: 1.15; }
.authorized { margin-top: .2rem; }
.signature .line { margin-top: .45rem; }
h2.flash { font-size: .92rem; margin: .1rem 0 .1rem; }
.flash-line, .flash-note, .flash-finding, .flash-typed, .flash-opinion,
p.finding-none, .authorized p.label { margin: .03rem 0; }
p.endmark { margin-top: .25rem; }
p.flash-log-source, p.flash-log { white-space: normal; margin: .03rem 0;
  font-size: .74rem; line-height: 1.18; }
p.flash-log-source { color: var(--faint); font-style: italic; }
"""


def _style(report: Any, objects: Mapping[str, Any]) -> str:
    from ..core.run_log_extract import held as logs
    from .features import enabled
    from .identity import NOT_ENTERED, _css_string, _identity, _name, status_words

    active = enabled(report)
    css = ''
    if 'report_identity' in active:
        held = _identity(report)
        identity, status = _name(held), status_words(report)
        if status != 'Issued':
            identity += f', {status}'
        small = 'font-size: 8pt; color: #1f2328;'
        laboratory = str(held.get('laboratory', '')) or f'(laboratory {NOT_ENTERED})'
        rules = [f'  @top-left {{ content: {_css_string(laboratory)}; {small} }}',
                 f'  @top-right {{ content: {_css_string(identity)}; {small} }}',
                 f'  @bottom-left {{ content: {_css_string(str(report.title))}; {small} }}',
                 ('  @bottom-right { content: "Page " counter(page) " of " '
                  f'counter(pages); {small} }}')]
        marking = str(report.marking).strip()
        if marking:
            color = '#d02b2b' if report.marking_color == 'red' else '#1f2328'
            mark = (f'content: {_css_string(marking)}; font-size: 10pt; font-weight: 700; '
                    f'letter-spacing: .12em; color: {color};')
            rules += [f'  @top-center {{ {mark} }}', f'  @bottom-center {{ {mark} }}']
        css = f'\n@page {{ {_MARGINS}\n' + '\n'.join(rules) + ' }\n'
    if 'flash_report' in active and logs(objects or {}):
        css += _LOG_CSS
    return css


def drawn(report: Any, objects: Mapping[str, Any], unit_system: Any = None,
          object_groups: Any = None, issued_index: Any = None) -> dict[str, Any]:
    """What a record of the first form holds the `digest` of, if nothing in `report` changed:
    its title, marking, stylesheet and blocks, without what is `identity.outside` it.
    `issued_index` is what its data index is taken to have listed (`report.first_index`)."""
    from ..service import frames
    from .identity import outside
    from .views import page_blocks

    blocks = page_blocks(report, objects, unit_system, object_groups=object_groups,
                         first_form=True, issued_index=issued_index)
    held = {'name': str(report.title), 'title': str(report.title),
            'marking': str(report.marking), 'css': _style(report, objects),
            'blocks': [block for block in blocks if not outside(block, first_form=True)]}
    # as it is read back from a page, which is what was hashed
    packed = frames.pack({'type': 'response', 'id': 0, 'result': held})
    return frames.decode(packed)['result']


def digest(held: Any) -> str:
    """The SHA-256 (hex) of a message: its JSON, then each array's type, shape and bytes."""
    from ..service import frames

    wire, arrays = frames.to_wire(held)
    found = hashlib.sha256(json.dumps(wire, sort_keys=True, ensure_ascii=False,
                                      separators=(',', ':')).encode('utf-8'))
    for ident, array in arrays.items():
        found.update(f'{ident}:{array.dtype.str}:{array.shape}'.encode('ascii'))
        found.update(array.tobytes())
    return found.hexdigest()
