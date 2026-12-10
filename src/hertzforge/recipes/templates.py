"""Report templates: how a verdict is laid out as a report, one file per template, so each
institution keeps its own beside the default.

A template is a JSON object (`hertzforge-report-template/1`):

- `format`, `id` (a lowercase name), `version`, `title`;
- `institution`: `name`, `lines` (address or department lines) and `logo` (a file path or
  null), printed at the head; the default template leaves them empty;
- `sections`, in order, each `{"kind", ...}`:
  - `heading`: `text`, a line that may hold fields in braces ("{recipe.title}");
  - `fields`: `fields`, a list of [label, field] pairs shown as a table;
  - `checks`: `show` "all" or "failed": the verdict's checks as a table;
  - `narrative`: `label`: the words the caller gives (`narrative`), marked as the author's and
    not part of the verdict; left out when none are given;
  - `text`: `text`, fixed words, fields allowed;
  - `signatures`: `lines`, a list of roles, each with a line to sign.

The fields are the verdict's members by dotted name: `verdict`, `judged_by`, `recipe.id`,
`recipe.version`, `recipe.digest`, `recipe.title`, `data.run_folder`, `data.run_uid`,
`data.source`, `data.stream`, `data.stream_sha256`, `counts.passed`, `counts.failed`,
`counts.not_judged`. A field the verdict lacks reads as a dash.

`render` makes Markdown. The verdict's words come from the verdict alone, and a verdict that is
not sealed by this service (`verdict.sealed`) is refused.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

FORMAT = 'hertzforge-report-template/1'
KINDS = ('heading', 'fields', 'checks', 'narrative', 'text', 'signatures')
SHIPPED = Path(__file__).resolve().parent / 'templates'
ID = re.compile(r'^[a-z][a-z0-9_-]*$')
FIELD = re.compile(r'\{([a-z_]+(?:\.[a-z_0-9]+)*)\}')
WORDS = {'pass': 'PASS', 'fail': 'FAIL', 'not_judged': 'NOT JUDGED', 'not_checked': 'NOT CHECKED'}


class TemplateError(ValueError):
    """A template that is not the format, with the reason."""


def check(body: Any) -> dict[str, Any]:
    """`body` as a template, every member checked."""
    if not isinstance(body, dict):
        raise TemplateError('a report template is a JSON object')
    extra = sorted(set(body) - {'format', 'id', 'version', 'title', 'institution', 'sections'})
    if extra:
        raise TemplateError(f'a report template has no member {", ".join(map(repr, extra))}')
    if body.get('format') != FORMAT:
        raise TemplateError(f'a report template\'s format is {FORMAT!r}')
    if not isinstance(body.get('id'), str) or not ID.match(body['id']):
        raise TemplateError('a report template\'s id is a lowercase name')
    if isinstance(body.get('version'), bool) or not isinstance(body.get('version'), int) \
            or body['version'] < 1:
        raise TemplateError('a report template\'s version is a whole number from 1')
    if not isinstance(body.get('title'), str):
        raise TemplateError('a report template has a title')
    inst = body.get('institution')
    if (not isinstance(inst, dict) or set(inst) - {'name', 'lines', 'logo'}
            or not isinstance(inst.get('name'), str)
            or not isinstance(inst.get('lines'), list)
            or not all(isinstance(x, str) for x in inst['lines'])
            or not (inst.get('logo') is None or isinstance(inst.get('logo'), str))):
        raise TemplateError('institution is {"name", "lines", "logo"}')
    sections = body.get('sections')
    if not isinstance(sections, list) or not sections:
        raise TemplateError('a report template lists its sections')
    for s in sections:
        if not isinstance(s, dict) or s.get('kind') not in KINDS:
            raise TemplateError(f'a section is one of {", ".join(KINDS)}')
        kind = s['kind']
        if kind in ('heading', 'text') and not isinstance(s.get('text'), str):
            raise TemplateError(f'a {kind} section has text')
        if kind == 'fields' and not (isinstance(s.get('fields'), list) and all(
                isinstance(p, list) and len(p) == 2 and all(isinstance(x, str) for x in p)
                for p in s['fields'])):
            raise TemplateError('a fields section lists [label, field] pairs')
        if kind == 'checks' and s.get('show') not in ('all', 'failed'):
            raise TemplateError('a checks section shows "all" or "failed"')
        if kind == 'narrative' and not isinstance(s.get('label'), str):
            raise TemplateError('a narrative section has a label')
        if kind == 'signatures' and not (isinstance(s.get('lines'), list) and all(
                isinstance(x, str) for x in s['lines'])):
            raise TemplateError('a signatures section lists its roles')
    return body


def _folder() -> Path:
    from hertzforge.io.data_folder import data_root
    return Path(data_root()) / 'report_templates'


def every(saved: Path | None = None) -> list[dict[str, Any]]:
    """The shipped templates, then a station's own (`report_templates` in the data folder);
    a file that is not a template is left out."""
    out = []
    for path in sorted(SHIPPED.glob('*.json')):
        out.append(check(json.loads(path.read_text(encoding='utf-8'))))
    folder = saved if saved is not None else _folder()
    if folder.is_dir():
        for path in sorted(folder.glob('*.json')):
            try:
                one = check(json.loads(path.read_text(encoding='utf-8')))
            except (OSError, ValueError):
                continue
            if not any(t['id'] == one['id'] and t['version'] == one['version'] for t in out):
                out.append(one)
    return out


def find(template_id: Any = None, saved: Path | None = None) -> dict[str, Any]:
    """The template `template_id` at its highest version; 'default' when None."""
    name = template_id or 'default'
    found = [t for t in every(saved) if t['id'] == name]
    if not found:
        raise LookupError(f'no report template {name!r}; recipe.templates names them')
    return max(found, key=lambda t: t['version'])


def _field(verdict: Mapping[str, Any], name: str) -> str:
    value: Any = verdict
    for part in name.split('.'):
        value = value.get(part) if isinstance(value, Mapping) else None
    if value is None:
        return '-'
    if name == 'verdict':
        return WORDS.get(str(value), str(value))
    return str(value)


def _fill(text: str, verdict: Mapping[str, Any]) -> str:
    return FIELD.sub(lambda m: _field(verdict, m.group(1)), text)


def _cell(value: Any) -> str:
    return '-' if value is None else str(value).replace('|', '/')


def _departures(verdict: Mapping[str, Any]) -> list[str]:
    """What every report says, whatever its template, when the verdict was judged with
    parameters other than the recipe's: which, and whether a pass criterion was loosened."""
    departures = verdict.get('departures') or []
    if not departures:
        return []
    if verdict.get('limits') == 'loosened':
        out = ['**Judged against pass criteria loosened from the recipe\'s.**', '']
    else:
        out = ['**Judged with parameters changed from the recipe\'s.**', '']
    out += ['| Parameter | Recipe | Used | Change |', '|---|---|---|---|']
    out += [f'| {_cell(d.get("name"))} | {_cell(d.get("default"))} | {_cell(d.get("given"))} '
            f'| {_cell(d.get("kind"))} |' for d in departures]
    return [*out, '']


def render(template: Mapping[str, Any], verdict: Mapping[str, Any],
           narrative: str | None = None) -> str:
    """The report, as Markdown. A verdict judged with parameters other than the recipe's says
    so at the top, whatever the template (`_departures`)."""
    out: list[str] = []
    inst = template['institution']
    if inst['name']:
        out.append(f'**{inst["name"]}**')
        out.extend(inst['lines'])
        out.append('')
    out += _departures(verdict)
    for s in template['sections']:
        kind = s['kind']
        if kind == 'heading':
            out += [f'# {_fill(s["text"], verdict)}', '']
        elif kind == 'text':
            out += [_fill(s['text'], verdict), '']
        elif kind == 'fields':
            out += ['| Field | Value |', '|---|---|']
            out += [f'| {label} | {_cell(_field(verdict, name))} |' for label, name in
                    s['fields']]
            out.append('')
        elif kind == 'checks':
            shown = [c for c in verdict.get('checks', [])
                     if s['show'] == 'all' or c.get('result') != 'pass']
            out += ['| Criterion | Channel | Measured | Test | Limit | Result |',
                    '|---|---|---|---|---|---|']
            for c in shown:
                measured = c.get('measured', c.get('why'))
                out.append(f'| {_cell(c.get("criterion"))} | {_cell(c.get("channel"))} '
                           f'{_cell(c.get("label"))} | {_cell(measured)} | '
                           f'{_cell(c.get("test"))} | {_cell(c.get("limit"))} | '
                           f'{WORDS.get(c.get("result"), _cell(c.get("result")))} |')
            if not shown:
                out.append('| - | - | - | - | - | - |')
            if verdict.get('more_checks'):
                out.append(f'\n{verdict["more_checks"]} more checks are in the verdict.')
            out.append('')
        elif kind == 'narrative' and narrative:
            out += [f'## {s["label"]}', '',
                    '*Written by the author of this report; not part of the verdict.*', '',
                    narrative.strip(), '']
        elif kind == 'signatures':
            out += [f'{role}: ______________________  Date: __________' for role in
                    s['lines']]
            out.append('')
    return '\n'.join(out).rstrip() + '\n'
