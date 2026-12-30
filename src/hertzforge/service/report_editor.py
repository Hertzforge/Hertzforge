"""Editing a report on the connection's project.

The shell draws the report's page itself (`report.views`); a click on a
block there selects it, and `report.editor` answers with the pane for
it. Every act (insert, move, delete, a field, the text, the title and
the marking) is on the shell's bar and pane, and each is one
`report.operate`. Inserting binds the new block to the first object in
the project it can show.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from hertzforge.report.identity import record_edit
from hertzforge.report.persons import wrote
from hertzforge.report.standing import issued_in

from . import acting
from .protocol import bad_request, refused

# The Insert menu: Markdown, plus the Result drop-down's options. Each
# template's '_bind' fields are pointed at the first compatible object in
# the project on insert, so a result appears at once and the pane's
# drop-downs are there to repoint it.
BLOCK_TEMPLATES: dict[str, dict[str, Any]] = {
    'markdown': {'kind': 'text', 'text': ''},
    'geometry': {'kind': 'scene', 'geometry': '', 'shapes': '',
                 'caption': '', '_bind': ('geometry',)},
    'modes': {'kind': 'scene', 'geometry': '', 'shapes': '',
              'caption': '', '_bind': ('geometry', 'shapes')},
    'cmif': {'kind': 'plot', 'source': '', 'mode': 'cmif', 'shapes': '',
             'caption': '', '_bind': ('source', 'shapes')},
    'coherence': {'kind': 'plot', 'source': '', 'mode': 'map',
                  'caption': '', '_bind': ('source',)},
    'stage': {'kind': 'plot', 'source': '', 'mode': 'stage',
              'caption': '', '_bind': ('source',)},
    'mac': {'kind': 'plot', 'source': '', 'mode': 'mac', 'caption': '',
            '_bind': ('source',)},
    'photos': {'kind': 'photo', 'source': '', 'photo': '', 'caption': '',
               '_bind': ('source', 'photo')},
    'channel_table': {'kind': 'table', 'source': '', 'caption': '',
                      '_bind': ('source',), '_only': 'ChannelTable'},
    'matches': {'kind': 'pairs', 'source': '', 'caption': '',
                '_bind': ('source',), '_only': 'MatchedModes'},
    'overlay': {'kind': 'overlay', 'source': '', 'caption': '',
                '_bind': ('source',), '_only': 'MatchedModes'},
    'bars': {'kind': 'bars', 'mode': 'error', 'source': '', 'measured': '',
             'caption': '', '_bind': ('source', 'measured'),
             '_only': 'Specification'},
    'verdict': {'kind': 'verdict', 'source': '', 'measured': '',
                '_bind': ('source', 'measured'), '_only': 'Specification'},
    'prediction': {'kind': 'prediction', 'source': '', 'measured': '',
                   'level': None, 'caption': '',
                   '_bind': ('source', 'measured')},
    'article_model': {'kind': 'article_model', 'source': '', 'gauge': '', 'drive': '',
                      'caption': '', '_bind': ('source',)},
}

#: the operations `report.operate` takes
OPERATIONS = ('insert', 'remove', 'move', 'field', 'text', 'title', 'marking',
              'marking_color')

#: the fields of a block the pane may set, beside its text and caption
FIELDS = ('source', 'geometry', 'shapes', 'channel', 'dofs_source', 'photo', 'measured',
          'gauge', 'drive')


def _template(kind: str) -> dict[str, Any] | None:
    """The block Insert makes for `kind`, one of the menu's kinds."""
    if kind.startswith(('time:', 'spectrum:', 'psd:')):
        # Time (Acceleration), Spectra (Force), PSD (...): one per quantity
        # that kind of data holds
        prefix, _, dimension = kind.partition(':')
        return {'kind': 'plot', 'source': '', 'mode': 'curves',
                'select': f'dim:{dimension}', 'caption': '', '_bind': ('source',),
                '_only': {'time': 'TimeHistory', 'spectrum': 'Spectrum',
                          'psd': 'Psd'}[prefix]}
    if kind.startswith('dofs:'):
        return {'kind': 'scene', 'geometry': '', 'shapes': '',
                'dofs': kind.partition(':')[2], 'dofs_source': '', 'caption': '',
                '_bind': ('geometry', 'dofs_source')}
    if kind.startswith('frf_drive'):
        return {'kind': 'plot', 'source': '', 'mode': 'curves', 'select': 'drive',
                'component': kind.partition(':')[2] or 'magnitude', 'shapes': '',
                'caption': '', '_bind': ('source', 'shapes')}
    return BLOCK_TEMPLATES.get(kind)


def _options(field: str, block: Mapping[str, Any], objects: Mapping[str, Any],
             object_groups: Any = None) -> list[str]:
    """The project's objects a block's `field` may name."""
    from hertzforge.core.report import (
        dofs_source_options,
        measured_options,
        photo_options,
        shape_options,
        source_options,
    )
    from hertzforge.report import scalogram_channel_options
    from hertzforge.report.article_model import channel_options

    if field == 'shapes':
        return shape_options(objects)
    if field == 'photo':
        return photo_options(block, objects)
    if field == 'dofs_source':
        return dofs_source_options(block, objects)
    if field == 'measured' and block.get('kind') == 'prediction':
        return measured_options(objects)
    if field in ('gauge', 'drive'):
        return [channel for channel, _ in channel_options(field, block, objects, object_groups)]
    if field == 'channel':
        return list(scalogram_channel_options(block, objects, object_groups))
    return source_options(block, objects)


def insert(report: Any, kind: str, at: int | None, objects: Mapping[str, Any]) -> int:
    """A block of `kind` inserted at `at` (the end when None), its sources
    bound to the first compatible objects; its index."""
    from hertzforge.core.report import record_dimensions

    template = _template(kind)
    if not template:
        raise refused(f'{kind!r} is not something the report can insert')
    block = {key: value for key, value in template.items() if not key.startswith('_')}
    for field in template.get('_bind', ()):
        options = _options(field, block, objects)
        only = template.get('_only')
        if field == 'source' and only:
            options = [name for name in options if type(objects[name]).__name__ == only]
        select = block.get('select', '')
        if field == 'source' and select.startswith('dim:'):
            # bound to data that holds the quantity, not any data of the kind
            options = [name for name in options
                       if select[4:] in record_dimensions(objects[name])]
        if options:
            block[field] = options[0]
    if at is not None and not 0 <= at <= report.num_blocks:
        raise refused(f'the report has {report.num_blocks} blocks; it cannot insert at {at}')
    report.add(block, at=at)
    return report.num_blocks - 1 if at is None else at


def _index(report: Any, params: Mapping[str, Any], key: str = 'at') -> int:
    at = params.get(key)
    if isinstance(at, bool) or not isinstance(at, int):
        raise bad_request(f'report.operate "{key}" is a block index')
    if not 0 <= at < report.num_blocks:
        raise refused(f'the report has {report.num_blocks} blocks; there is no block {at + 1}')
    return at


def operate(project: Any, name: str, params: Mapping[str, Any]) -> int | None:
    """One of the editor operations on the report `name`; the block
    selected after it, or None for the report itself."""
    report = project[name]
    objects = dict(project)
    op = params.get('op')
    selected = params.get('selected')
    if op not in OPERATIONS:
        raise bad_request(f'report.operate "op" is one of {", ".join(OPERATIONS)}')
    if op == 'insert':
        kind = params.get('kind')
        if not isinstance(kind, str):
            raise bad_request('report.operate insert needs "kind", one of '
                              + ', '.join(sorted(BLOCK_TEMPLATES)))
        at = params.get('at')
        if at is not None and (isinstance(at, bool) or not isinstance(at, int)):
            raise bad_request('report.operate "at" is a block index')
        return insert(report, kind, at, objects)
    if op == 'remove':
        at = _index(report, params)
        if report.blocks[at].get('findings'):
            from .ops_report import _a_persons_in

            _a_persons_in(project, name, f'removing block {at + 1}, which holds its findings',
                          'why the findings are to go, and that they remove them with Finding')
        report.remove([at])
        return None
    if op == 'move':
        source = _index(report, params, 'from')
        to = params.get('to')
        if isinstance(to, bool) or not isinstance(to, int):
            raise bad_request('report.operate move needs "to", the index to move before')
        if not 0 <= to <= report.num_blocks:
            raise refused(f'the report has {report.num_blocks} blocks, so there is no place to '
                          f'move to at {to}')
        report.move([source], to)
        return to - 1 if to > source else to
    if op in ('title', 'marking', 'marking_color'):
        value = params.get('value')
        if not isinstance(value, str):
            raise bad_request(f'report.operate {op} needs "value", text')
        if op == 'title':
            if not value.strip():
                raise refused('a report needs a title')
            report.title = value.strip()
        elif op == 'marking':
            # one value behind both banners
            report.marking = value.strip()
        else:
            report.marking_color = value if value in ('ink', 'red') else 'ink'
        return selected if isinstance(selected, int) else None
    at = _index(report, params)
    block = report.blocks[at]
    value = params.get('value')
    if op == 'text':
        if block.get('kind') != 'text' or not isinstance(value, str):
            raise refused(f'block {at + 1} is not a text block')
        block['text'] = value
        return at
    field = params.get('field')
    if field == 'caption':
        if not isinstance(value, str):
            raise bad_request('a caption is text')
        block['caption'] = value
        return at
    if field not in FIELDS:
        raise bad_request(f'report.operate field is caption or one of {", ".join(FIELDS)}')
    if not isinstance(value, str):
        raise bad_request(f'{field} names an object, or is empty')
    if field == 'source' and block.get('kind') == 'scene':
        field = 'geometry'
    allowed = _options(field, block, objects, project.object_groups)
    symbolic = value.startswith('@')
    if value and not symbolic and value not in allowed:
        raise refused(f'{value!r} is not something block {at + 1} can show as its {field}')
    block[field] = value
    return at


def _done(params: Mapping[str, Any], selected: int | None) -> str:
    """What an operation did, in words; a block by its number at the time."""
    op, at = params['op'], params.get('at')
    if op in ('insert', 'remove'):
        return f'Block {(selected if op == "insert" else at) + 1} {op.removesuffix("e")}ed'
    if op == 'move':
        return f'Block {params["from"] + 1} moved to {selected + 1}'
    if op in ('title', 'marking', 'marking_color'):
        return f'{op.capitalize().replace("_", " ")} written'
    what = 'text' if op == 'text' else str(params['field'])
    return f'{what.capitalize().replace("_", " ")} of block {at + 1} written'


def record(project: Any, name: str, params: Mapping[str, Any], selected: int | None) -> None:
    """Keep who made the edit with the report, and say it in the journal. No verb of the
    project makes these edits, so the line is a comment; typing on in one place is one line."""
    done = _done(params, selected)
    text = params['op'] if params['op'] == 'text' else params.get('field')
    if text in ('text', 'caption'):
        wrote(project[name].blocks[params['at']], text, acting.who())
    start = f'# {done} in {name!r}, not replayable: '
    line = start + record_edit(project[name], done, params.get('value'), acting.who())
    if project.journal and project.journal[-1].rpartition(', ')[0] == line.rpartition(', ')[0]:
        project.journal[-1] = line
    else:
        project.journal.append(line)


def pane(project: Any, name: str, selected: int | None) -> dict[str, Any]:
    """What the shell's pane shows for the selection: the report's own
    title and marking with nothing selected, a text block's text, or a
    figure block's sources and caption, each with the options the pane
    lists."""
    from hertzforge.core.report import insert_options, symbolic_options, takes_shapes
    from hertzforge.report.article_model import channel_options

    report = project[name]
    objects = dict(project)
    out: dict[str, Any] = {
        'title': report.title, 'marking': report.marking,
        'marking_color': report.marking_color, 'blocks': report.num_blocks,
        'insert': [['markdown', 'Markdown']] + [list(pair) for pair in insert_options(objects)],
        'block': None}
    if selected is None or not 0 <= selected < report.num_blocks:
        return out
    block = report.blocks[selected]
    entry: dict[str, Any] = {'index': selected, 'kind': block.get('kind', ''),
                             'mode': block.get('mode') or '', 'fields': []}
    if block.get('kind') == 'text':
        entry['text'] = block.get('text', '')
        # a skeleton section, a check or a requirement has a pane of its own
        entry['special'] = next((key for key in ('section', 'check', 'requirement')
                                 if key in block), None)
    else:
        source_key = 'geometry' if block.get('kind') == 'scene' else 'source'
        entry['fields'].append(_field('source', 'Source', block.get(source_key, ''),
                                      [('', '(source)'), *symbolic_options(block)]
                                      + [(n, n) for n in _options('source', block, objects)]))
        if takes_shapes(block):
            entry['fields'].append(_field(
                'shapes', 'Shapes', block.get('shapes', ''),
                [('', '(no shapes)'), ('@basis:ShapeSet', 'Basis Shape Set (auto)'),
                 ('@other:ShapeSet', 'Other Shape Set (auto)')]
                + [(n, n) for n in _options('shapes', block, objects)]))
        if block.get('mode') == 'scalogram':
            entry['fields'].append(_field(
                'channel', 'Channel', block.get('channel', ''),
                [(n, n) for n in _options('channel', block, objects, project.object_groups)]))
        if block.get('dofs'):
            entry['fields'].append(_field(
                'dofs_source', 'DOFs from', block.get('dofs_source', ''),
                [('', '(DOFs from)')] + [(n, n) for n in _options('dofs_source', block,
                                                                  objects)]))
        if block.get('kind') == 'photo':
            entry['fields'].append(_field(
                'photo', 'Photo', block.get('photo', ''),
                [('', '(photo)')] + [(n, n) for n in _options('photo', block, objects)]))
        if 'measured' in block:
            entry['fields'].append(_field(
                'measured', 'Measured', block.get('measured', ''),
                [('', '(measured)')] + [(n, n) for n in _options('measured', block,
                                                                 objects)]))
        if block.get('kind') == 'article_model':
            for field, label, first in (('gauge', 'Gauge', '(first control gauge)'),
                                        ('drive', 'Drive', '(first drive)')):
                entry['fields'].append(_field(
                    field, label, block.get(field, ''),
                    [('', first), *channel_options(field, block, objects,
                                                   project.object_groups)]))
        entry['caption'] = block.get('caption', '')
    out['block'] = entry
    return out


def _field(field: str, label: str, value: Any, options: list[tuple[str, str]]
           ) -> dict[str, Any]:
    seen = dict.fromkeys(options)
    if value and value not in {v for v, _ in seen}:
        # a name bound before and gone since: kept, so the pane says it
        seen[(value, f'{value} (not in the project)')] = None
    return {'field': field, 'label': label, 'value': value or '',
            'options': [[v, lab] for v, lab in seen]}


def editor(project: Any, name: str, selected: int | None) -> dict[str, Any]:
    """`report.editor`: the pane for the block at `selected` (the report
    itself when None or out of range). Nothing is rendered: the page and
    the labels a text block may reference come with `report.views`."""
    report = project[name]
    if selected is not None and not 0 <= selected < report.num_blocks:
        selected = None
    out = pane(project, name, selected)
    out['selected'] = selected
    out['no_issue'] = _no_issue(report, project)
    if issued := issued_in(report, project):
        out['issued'] = issued
    return out


def _no_issue(report: Any, objects: Mapping[str, Any]) -> str | None:
    """Why the report cannot be issued yet and where that is put right; None when it can be asked
    for. The sections it still owes are read when it is issued, not here: they take the data."""
    from hertzforge.report.features import enabled
    from hertzforge.report.identity import FEATURE, NOT_ENTERED, issue_ready, missing

    if FEATURE not in enabled(report):
        return ('It has no identity to be issued under: turn on Identity and issue with Report '
                'Features in the Report workspace')
    try:
        issue_ready(report)
    except ValueError as error:
        if gaps := missing(report):
            return (f'{", ".join(gaps)} {"is" if len(gaps) == 1 else "are"} {NOT_ENTERED}: enter '
                    f'{"it" if len(gaps) == 1 else "them"} with Report Identity in the Report workspace')
        return str(error)
    from hertzforge.report.persons import unsettled

    return '; '.join(unsettled(report, objects)) or None
