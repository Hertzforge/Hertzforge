"""How a specification was derived, for a report: read from its issued record, so the report
cannot disagree with what was done.

It has two lengths. `content` gives the sections of the full one as plain data and `sheet` the
one page of it: the specification's table and plot, its statistic, margin and duration, and the
record's hash. `derivation_blocks` writes both as blocks of the Specification template
(`core.report.specify_template`), the page first. None of them knows any operation: a step says
its own name, parameters, note, references, presets and the quality of what it read."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import numpy as np

from ..core.data import HARDWARE, SIM, DataArray, Psd, TransientSpecification, autospectrum
from ..core.data_index import CHANGED, NOT_FOUND
from ..core.derivation import STAGES, DerivationRecord
from ..core.environment import KINDS, Environment, content_hash
from ..core.sine import SineSweepSpecification
from ..units import DEFAULT_SYSTEM, UNKNOWN, UnitSystem

#: the stages, as a report names them
STAGE_WORDS = {'sources': 'Sources', 'screen': 'Data quality', 'reduce': 'Reduction',
               'combine': 'Statistics', 'shape': 'Shaping',
               'margin_duration': 'Margin and duration', 'check_issue': 'Check and issue'}
LABEL_WORDS = {SIM: 'simulated', HARDWARE: 'measured'}
#: the most rows the one page's table has, this project's own choice: what fits beside a plot
SHEET_ROWS = 24
#: what a report says is in a specification or is not, by the mark a step keeps of what it read
MARKS = {'simulated': 'Simulated data', 'inherited': 'Inherited tables',
         'predicted': 'Model predictions'}
#: the limit curves, as the one page's table heads them
LIMIT_WORDS = {'warning_lower': 'Warning low', 'warning_upper': 'Warning high',
               'abort_lower': 'Abort low', 'abort_upper': 'Abort high'}


def _measure(obj: Any) -> dict[str, Any]:
    """How large a source is: its records, and a history's rate and length."""
    out: dict[str, Any] = {}
    if hasattr(obj, 'num_records'):
        out['records'] = int(obj.num_records)
    if type(obj).__name__ == 'TimeHistory' and len(obj.abscissa) > 1:
        out['length_s'] = float(obj.abscissa[-1] - obj.abscissa[0])
        try:
            out['sample_rate_hz'] = float(obj.sample_rate)
        except ValueError:                          # not evenly sampled: no one rate
            pass
    return out


def _files(objects: Any, name: str) -> list[dict[str, Any]]:
    """The files `name` was read from, or that what it was made from was read from, as the
    project's data index has them: each a `name`, `sha256` and `status`, and `through`, the object
    read from the file where that is not `name` itself. Empty where the project does not know."""
    index = getattr(objects, 'data_index', None)
    if index is None:
        return []
    from ..project import _names_read

    provenance = getattr(objects, 'provenance', {})
    found: dict[str, dict[str, Any]] = {}
    seen, waiting = {name}, [name]
    while waiting:
        each = waiting.pop(0)
        entries = [entry for entry in index if each in entry.objects]
        for entry in entries:
            found.setdefault(entry.sha256, {
                'name': entry.name, 'sha256': entry.sha256, 'status': entry.status,
                'through': None if each == name else each})
        made = None if entries else provenance.get(each)
        if made:
            for before in (made.get('source'),
                           *_names_read(made.get('verb') or '', made.get('params') or {})):
                if isinstance(before, str) and before not in seen:
                    seen.add(before)
                    waiting.append(before)
    return list(found.values())


def _is(mark: str, entry: Mapping[str, Any]) -> bool | None:
    """Whether a source or a read carries a mark (`MARKS`); None where it does not say. A class
    says it where the mark itself was not kept."""
    if mark == 'simulated':
        return {SIM: True, HARDWARE: False}.get(entry.get('label') or '')
    if entry.get('class') == {'inherited': 'table', 'predicted': 'model'}[mark]:
        return True
    return entry.get(mark)


def _marked(record: DerivationRecord) -> dict[str, dict[str, list[str]]]:
    """{mark: `in`, the names of what carries it, and `unknown`, why it cannot be said that
    nothing else does}, from the record alone: what every step says it read and made and the
    sources of the event as it was issued. Nothing carries a mark only where every one of them
    says so."""
    steps = record.steps
    first = set(record.inputs().items())
    listed = (record.event_held or {}).get('sources', ())
    read = {entry['name'] for step in steps for entry in step['reads']}
    assert record.specification is not None
    made = next(entry for step in reversed(steps) for entry in step['produced']
                if entry['name'] == record.specification['name'])
    out: dict[str, dict[str, list[str]]] = {}
    for mark in MARKS:
        held: list[str] = []
        unknown = [f'step {k + 1} does not say what it read' for k, step in enumerate(steps)
                   if not step['reads']]
        if not listed:
            unknown.append('the event lists no sources')
        for step in steps:
            for entry in step['reads']:
                if (entry['name'], entry['sha256']) not in first:
                    continue            # a step before made it: what that step read says it
                said = _is(mark, entry)
                if said:
                    held.append(entry['name'])
                elif said is None:
                    unknown.append(f'{_said(entry["name"])} does not say')
        for source in listed:
            said = _is(mark, source)
            if said and source['object'] in read:
                held.append(source['object'])
            elif said:
                unknown.append(f'{_said(source["object"])} is a source of the event, and no step says it '
                               'read it')
            elif said is None:
                unknown.append(f'{_said(source["object"])} does not say')
        if mark == 'simulated':
            if not held:                # what it was made from was not recorded, or did not say
                held = [entry['name'] for step in steps for entry in step['produced']
                        if entry.get('label') == SIM]
            if made.get('label') not in (SIM, HARDWARE):
                unknown.append('the specification does not say')
        out[mark] = {'in': list(dict.fromkeys(held)), 'unknown': list(dict.fromkeys(unknown))}
    return out


def _data(title: Mapping[str, Any]) -> list[str]:
    """What is in a specification and what is not known of it, a line to a mark; the marks
    established to be absent share the last."""
    lines, absent = [], []
    for mark, words in MARKS.items():
        held, unknown = title['marks'][mark]['in'], title['marks'][mark]['unknown']
        why = '; '.join(unknown)
        if held:
            lines.append(f'{words} {"is" if mark == "simulated" else "are"} in it: '
                         f'{", ".join(map(_said, held))}'
                         + (f'. Whether more is, is not recorded: {why}' if unknown else ''))
        elif unknown:
            lines.append(f'{words}: not recorded whether any is in it: {why}')
        else:
            absent.append(words[0].lower() + words[1:])
    if absent:
        lines.append(f'No {" or ".join(absent)} in it: every source and step says so')
    return lines


def content(record: DerivationRecord, environment: Environment | None = None,
            objects: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The content of a derivation report.

    Parameters
    ----------
    record : DerivationRecord
        An issued one.
    environment : Environment, optional
        The one it was issued from, for its title and for the hash it
        lists the record with. Everything else is read from the record.
    objects : mapping, optional
        The project, for what a source's object says of itself (its
        records, sample rate and length) and the files it was read from,
        while it is still the object recorded.

    Returns
    -------
    dict
        `title` (environment, event, kind, form, location, duration and
        occurrences, specification, revision, supersedes, issued by and
        at, which sources are simulated, inherited, predicted or have no
        label, `marks`, for each of the first three what carries it and why
        it cannot be said that nothing else does, whether the record is as
        issued, and `listed`, whether its environment lists it with the
        hash it has, None without one), `inputs` (each with its `files`
        and `share_used`, the least any step used of it), `quality` (what
        the steps said of the records they read, a step to an entry),
        `stages` (every step, by stage), `statistics` (the combine
        stage's parameters), `margin` (the margin and duration stage's),
        `environment_choices` (`of` the event or a source, `param`,
        `value` and who chose it and when), `presets`, `choices` and `defaults` (each parameter by who chose
        it), `acceptances`, `references`, `limits` (what the
        specification does not cover and what was not checked) and
        `reproduce`.
    """
    if not record.frozen:
        raise ValueError('an open derivation has no report: issue it first')
    assert record.specification is not None and record.issued is not None
    held = record.event_held or {}
    # an object is the source listed only with the content it was listed with
    listed = {(source['object'], source['sha256']): source for source in held.get('sources', ())}
    steps = record.steps
    reads = {(entry['name'], entry['sha256']): entry for step in reversed(steps)
             for entry in step['reads']}
    marks = _marked(record)
    on_event = [{'of': of, 'param': name, 'value': each.get(name), **who}
                for of, each in ((f'Event {_said(record.event)}', held),
                                 *((f'Source {_said(source["object"])}', source)
                                   for source in held.get('sources', ())))
                for name, who in each.get('chosen', {}).items()]

    quality = [{'step': k + 1, 'operation': step['operation'], **entry}
               for k, step in enumerate(steps) for entry in step.get('quality', ())]
    presets = [{'step': k + 1, 'operation': step['operation'], **entry}
               for k, step in enumerate(steps) for entry in step.get('presets', ())]
    inputs = []
    for name, sha256 in record.inputs().items():
        source, read = listed.get((name, sha256), {}), reads[name, sha256]
        said = {**source, **read}
        obj = (objects or {}).get(record.aliases.get(name, name))
        same = obj is not None and content_hash(obj) == sha256
        shares = [entry['share_used'] for entry in quality
                  if entry['record'] == name and entry.get('share_used') is not None]
        inputs.append({
            'name': name, 'class': said.get('class'), 'label': said.get('label'),
            'sha256': sha256,
            'weight': source.get('weight'), 'uncertainty_db': source.get('uncertainty_db'),
            'inherited': _is('inherited', said), 'predicted': _is('predicted', said),
            'share_used': min(shares, default=None), 'as_recorded': same,
            'files': _files(objects, record.aliases.get(name, name)) if same else [],
            **(_measure(obj) if same else {})})

    stages: dict[str, list[dict[str, Any]]] = {stage: [] for stage in STAGES}
    choices, defaults = [], []
    for k, step in enumerate(steps):
        stages[step['stage']].append({
            'step': k + 1, 'operation': step['operation'], 'params': step['params'],
            'read': [entry['name'] for entry in step['reads']],
            'made': [entry['name'] for entry in step['produced']], 'note': step['note']})
        for name, value in step['params'].items():
            chosen = step['chosen'][name]
            entry = {'step': k + 1, 'operation': step['operation'], 'param': name,
                     'value': value, **chosen}
            (defaults if chosen['by'] == 'default' else choices).append(entry)

    unlabeled = [each['name'] for each in inputs if each['label'] not in (SIM, HARDWARE)]
    limits = [f'No step of the stage {STAGE_WORDS[stage]} was recorded.'
              for stage in STAGES if not stages[stage] and stage != 'sources']
    if unlabeled:
        limits.append(f'Whether {", ".join(unlabeled)} is measured or simulated is not recorded.'
                      if len(unlabeled) == 1 else
                      f'Whether {", ".join(unlabeled)} are measured or simulated is not recorded.')
    names = {name for name, _sha256 in listed}
    apart = [each['name'] for each in inputs if held and each['name'] not in names]
    if apart:
        limits.append(f'Read, and not listed as a source of the event: {", ".join(apart)}.')
    other = [each['name'] for each in inputs
             if each['name'] in names and (each['name'], each['sha256']) not in listed]
    if other:
        limits.append('Read with another content than the source the event lists under that name: '
                      f'{", ".join(other)}.')
    unsaid = [str(k + 1) for k, step in enumerate(steps) if not step['reads']]
    if unsaid:
        limits.append(f'What it read is not recorded for step{"s" * (len(unsaid) != 1)} '
                      f'{", ".join(unsaid)}.')
    unread = [name for name, _sha256 in listed if name not in {each['name'] for each in inputs}]
    if unread:
        limits.append(f'Listed as a source of the event, and not read: {", ".join(unread)}.')
    limits += _unchecked(inputs, quality, stages)
    limits += [step['note'] for step in steps if step['note']]
    if not record.intact:
        limits.insert(0, 'The record was changed after it was issued, so nothing here can be '
                         'relied on.')
    listed_as = None if environment is None else any(
        revision['record_sha256'] == record.sha256 for issued in environment.specifications
        for revision in issued['revisions'])
    if listed_as is None:
        limits.insert(0, 'The environment is not at hand, so the record was not checked against '
                         'the one it lists as issued.')
    elif not listed_as and record.intact:
        limits.insert(0, 'The environment does not list this record as one it issued, so nothing '
                         'here can be relied on.')
    before = record.supersedes or {}
    if before.get('intact') is False:
        limits.insert(0, f'Started from revision {before["revision"]} when that record was not as '
                         f'it was issued (it had the SHA-256 {before["found"]}), by '
                         f'{_who(before["revised_by"])}.')

    return {
        'title': {
            'environment': (environment.title if environment is not None else '')
            or record.environment,
            'event': record.event, 'kind': held.get('kind'),
            'form': KINDS.get(held.get('kind', '')), 'location': held.get('location', ''),
            'duration_s': held.get('duration_s'), 'occurrences': held.get('occurrences'),
            'specification': record.specification['name'],
            'specification_sha256': record.specification['sha256'],
            'revision': record.revision, 'supersedes': record.supersedes,
            'issued_by': record.issued['by'], 'issued_at': record.issued['at'],
            **{mark: marks[mark]['in'] for mark in MARKS}, 'marks': marks,
            'unlabeled': unlabeled, 'intact': record.intact, 'listed': listed_as},
        'inputs': inputs, 'quality': quality, 'stages': stages,
        **{key: [{'step': each['step'], 'operation': each['operation'],
                  'params': each['params']} for each in stages[stage]]
           for key, stage in (('statistics', 'combine'), ('margin', 'margin_duration'))},
        'environment_choices': on_event, 'presets': presets, 'choices': choices, 'defaults': defaults, 'acceptances': record.acceptances,
        'references': list(dict.fromkeys(each for step in steps
                                         for each in (
                                             *step['references'],
                                             *(preset['reference']
                                               for preset in step.get('presets', ()))) if each)),
        'limits': limits,
        'reproduce': {'schema': record.as_dict()['schema'], 'sha256': record.seal,
                      'software': sorted({record.software,
                                          *(step['software'] for step in steps)})}}


def _unchecked(inputs: list[dict[str, Any]], quality: list[dict[str, Any]],
               stages: Mapping[str, list[dict[str, Any]]]) -> list[str]:
    """What the record and the project show was not checked, a sentence each."""
    def names(held: list[str]) -> str:
        return ', '.join(held)

    out = []
    gone = [each['name'] for each in inputs if not each['as_recorded']]
    if gone:
        out.append('Not in the project as it was read, so its files, records and length are not '
                   f'stated: {names(gone)}.')
    unfiled = [each['name'] for each in inputs if each['as_recorded'] and not each['files']]
    if unfiled:
        out.append(f'No source file is recorded for: {names(unfiled)}.')
    for status, said in ((CHANGED, 'Changed since it was read'),
                         (NOT_FOUND, 'Not found when the files were last checked'),
                         ('', 'Not checked again since it was read')):
        files = list(dict.fromkeys(file['name'] for each in inputs for file in each['files']
                                   if file['status'] == status))
        if files:
            out.append(f'{said}: {names(files)}.')
    judged = {entry['step'] for entry in quality}
    blind = [str(step['step']) for stage in ('screen', 'reduce') for step in stages[stage]
             if step['read'] and step['step'] not in judged]
    if blind:
        out.append('The share of the record used, the repairs and the bands not valid are not '
                   f'recorded for step{"s" * (len(blind) != 1)} {names(blind)}.')
    out += [f'Not valid in {entry["record"]}, step {entry["step"]}: {bands}.'
            for entry in quality if (bands := _bands(entry))]
    return out


def _bands(entry: Mapping[str, Any]) -> str:
    """The bands a quality entry marks as not valid, by channel."""
    return '; '.join(f'{channel} {", ".join(f"{low:g} to {high:g} Hz" for low, high in bands)}'
                     for channel, bands in (entry.get('bands_not_valid') or {}).items() if bands)


def _in_units(values: Any, dimension: str, unit_system: UnitSystem) -> np.ndarray:
    values = np.asarray(values, dtype=np.float64)
    return values if dimension == UNKNOWN else unit_system.from_si(values, dimension)


def _table(spec: Any, unit_system: UnitSystem, most: int) -> dict[str, Any]:
    """A specification's points for one page: `columns`, `rows` and `why`, which says why there
    are no rows where there are none. Channels held to the same levels share their rows."""
    if isinstance(spec, TransientSpecification):
        return {'columns': [], 'rows': [], 'why': 'A waveform has no table: the plot shows it.'}
    # (what the rows are of, frequencies, levels, limits, dimension), a curve each
    curves: list[tuple[str, Any, Any, dict[str, Any], str]] = []
    crossed = 0
    if isinstance(spec, SineSweepSpecification):
        dimension = spec.ordinate_dim if spec.ordinate_unit is not None else UNKNOWN
        curves = [(f'{dof} ({tone.name})' if len(spec.tones) > 1 else dof, tone.frequency,
                   tone.amplitude[:, k],
                   {name: values[:, k] for name, values in tone.limits.items()}, dimension)
                  for tone in spec.tones for k, dof in enumerate(spec.response_dof)]
    elif isinstance(spec, DataArray):
        own = [k for k in range(spec.num_records)
               if not isinstance(spec, Psd) or autospectrum(spec, k)]
        crossed = spec.num_records - len(own)
        curves = [(spec.response_dof[k], spec.abscissa, np.real(spec.ordinate[k]),
                   {name: values[k] for name, values in getattr(spec, 'limits', {}).items()},
                   spec.ordinate_dim[k]) for k in own]
    held: dict[Any, list[Any]] = {}
    limits = [name for name in LIMIT_WORDS if any(name in curve[3] for curve in curves)]
    for channel, frequency, level, bounds, dimension in curves:
        columns = [_in_units(level, dimension, unit_system)]
        columns += [_in_units(bounds[name], dimension, unit_system) if name in bounds
                    else np.full(len(frequency), np.nan) for name in limits]
        points = np.column_stack([np.asarray(frequency, dtype=np.float64), *columns])
        unit = '' if dimension == UNKNOWN else unit_system.label_text(dimension)
        held.setdefault((points.tobytes(), unit), [[], points, unit])[0].append(channel)
    rows = [[', '.join(channels), float(point[0]), float(point[1]), unit,
             *(None if np.isnan(value) else float(value) for value in point[2:])]
            for channels, points, unit in held.values() for point in points]
    out = {'columns': ['Channel', 'Frequency (Hz)', 'Level', 'Unit',
                       *(LIMIT_WORDS[name] for name in limits)], 'rows': rows, 'why': ''}
    if len(rows) > most:
        out.update(rows=[], why=f'Its {len(rows)} points are more than a page holds (at most '
                                f'{most}): the plot shows them and the specification has them.')
    if crossed:
        said = ('1 cross term between channels is' if crossed == 1
                else f'{crossed} cross terms between channels are')
        out['why'] = f'{out["why"]} {said} not in the table.'.strip()
    return out


def sheet(record: DerivationRecord, environment: Environment | None = None,
          objects: Mapping[str, Any] | None = None, unit_system: UnitSystem | None = None,
          rows: int = SHEET_ROWS) -> dict[str, Any]:
    """The one page of a derivation report, from the same record as `content`.

    Parameters
    ----------
    record, environment, objects
        As `content` takes them. Without `objects` it has no table or plot.
    unit_system : UnitSystem, optional
        The units the table is written in, `units.DEFAULT_SYSTEM` when
        omitted.
    rows : int, default 24
        The most rows the table may have, this project's own choice. A
        specification with more has none, and `table` says why.

    Returns
    -------
    dict
        `title` (`content`'s), `table` (`columns`, `rows` and `why`),
        `plot` (`source`, the specification's name in the project, or
        None when it is not there as issued), `statistic` and `margin`
        (`step`, `operation`, `param` and `value`, a parameter to an
        entry), `presets`, `duration_s`, `occurrences`, `sha256` (the
        record's), `specification_sha256`, and `marks`, which say whether
        simulated data, inherited tables or model predictions are in it, or
        that this is not recorded.
    """
    return _sheet_of(content(record, environment, objects), record, objects,
                     DEFAULT_SYSTEM if unit_system is None else unit_system, rows)


def _sheet_of(held: Mapping[str, Any], record: DerivationRecord,
              objects: Mapping[str, Any] | None, unit_system: UnitSystem,
              rows: int) -> dict[str, Any]:
    title = held['title']
    name = record.aliases.get(title['specification'], title['specification'])
    spec = (objects or {}).get(name)
    same = spec is not None and content_hash(spec) == title['specification_sha256']
    marks = [] if title['intact'] else ['The record was changed after it was issued']
    if title['listed'] is False and title['intact']:
        marks.append('The environment does not list this record as one it issued')
    before = title['supersedes'] or {}
    if before.get('intact') is False:
        marks.append(f'Started from a revision {before["revision"]} that was not as issued, by '
                     f'{_who(before["revised_by"])}')
    marks += _data(title)

    def flat(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{'step': step['step'], 'operation': step['operation'], 'param': param,
                 'value': value} for step in steps for param, value in step['params'].items()]

    return {
        'title': title,
        'table': _table(spec, unit_system, rows) if same else {
            'columns': [], 'rows': [],
            'why': 'The specification is not in the project as it was issued.'},
        'plot': {'source': name if same else None},
        'statistic': flat(held['statistics']), 'margin': flat(held['margin']),
        'presets': held['presets'], 'duration_s': title['duration_s'],
        'occurrences': title['occurrences'], 'sha256': held['reproduce']['sha256'],
        'specification_sha256': title['specification_sha256'], 'marks': marks}


def _said(value: Any) -> str:
    """A value as a report's text shows it: as code, so nothing in it is read as markup or as
    a reference to fill in."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = ', '.join(text.split('\n')).replace('`', "'")
    while '{{' in text or '}}' in text:
        text = text.replace('{{', '{ {').replace('}}', '} }')
    return f'`{text}`' if text.strip() else '(blank)'


def _who(entry: Mapping[str, Any]) -> str:
    said = {'person': 'a person', 'agent': 'an agent'}[entry['by']]
    if entry.get('name'):
        said += f' ({_said(entry["name"])})'
    if entry.get('approved_by'):
        said += f', approved by {_said(entry["approved_by"])}'
    return said


def _list(lines: list[str]) -> str:
    return '\n'.join(f'- {line}' for line in lines)


def _worth(entry: Mapping[str, Any]) -> str:
    """A quality entry in a line."""
    said = []
    if entry.get('share_used') is not None:
        said.append(f'{100.0 * entry["share_used"]:.3g} % of the record used')
    if entry.get('share_valid') is not None:
        said.append(f'{100.0 * entry["share_valid"]:.3g} % of it valid')
    if entry.get('frames') is not None:
        said.append(f'{entry["frames"]} frame{"s" * (entry["frames"] != 1)} averaged'
                    + (f' of {entry["frames_unmasked"]}'
                       if entry.get('frames_unmasked') is not None else '')
                    + (f', worth {entry["equivalent_frames"]:.3g} independent ones'
                       if entry.get('equivalent_frames') is not None else ''))
    for repair in entry.get('repairs') or ():
        if not isinstance(repair, Mapping):
            said.append(f'repair {_said(repair)}')
            continue
        said.append(f'repair {_said(repair.get("kind", "not named"))}'
                    + (f' of {_said(repair["channel"])}' if repair.get('channel') else '')
                    + (f', {repair["samples"]} samples changed'
                       if repair.get('samples') is not None else ''))
    if entry.get('repairs') is not None and not entry['repairs']:
        said.append('no repairs')
    if bands := _bands(entry):
        said.append(f'not valid in {_said(bands)}')
    said += [_said(note) for note in entry.get('notes') or ()]
    channels = ', '.join(map(_said, entry.get('channels') or ()))
    return (f'Step {entry["step"]}, {_said(entry["record"])}{f", {channels}" if channels else ""}: '
            + ('; '.join(said) or 'nothing said'))


def _preset(entry: Mapping[str, Any]) -> str:
    sets = ', '.join(f'{_said(name)} {_said(value)}'
                     for name, value in (entry.get('sets') or {}).items())
    return (f'{_said(entry["name"])}{f" set {sets}" if sets else ""}; '
            + (f'reference {_said(entry["reference"])}' if entry['reference']
               else 'no published source'))


def _cell(value: Any) -> str:
    """A value in a pipe table."""
    if value is None:
        return ''
    said = f'{value:.4g}' if isinstance(value, float) else _said(value) if value else ''
    return said.replace('|', '\\|')


def sheet_blocks(held: Mapping[str, Any]) -> list[dict[str, Any]]:
    """`sheet` as a report's blocks: what it is, its plot, its table, then how it was made. It
    begins a new page in print, so it can be handed on alone."""
    title, table = held['title'], held['table']
    head = [f'Environment: {_said(title["environment"])}, event {_said(title["event"])}'
            + (f', at {_said(title["location"])}' if title['location'] else '')]
    if held['duration_s'] is not None:
        head.append(f'Lasts {held["duration_s"]:g} s each time, {held["occurrences"]} '
                    f'time{"s" * (held["occurrences"] != 1)} in the life')
    head += held['marks']
    out = [{'kind': 'text', 'new_page': True,
            'text': f'## Specification Sheet: {_said(title["specification"])}, '
                    f'Revision {title["revision"]}\n\n{_list(head)}'}]
    if held['plot']['source']:
        out.append({'kind': 'plot', 'source': held['plot']['source'], 'mode': 'curves',
                    'caption': f'{title["specification"]}, revision {title["revision"]}'})
    said = []
    if table['rows']:
        right = ['---', '---:', '---:', '---', *['---:'] * (len(table['columns']) - 4)]
        said.append('\n'.join(f'| {" | ".join(cells)} |' for cells in (
            table['columns'], right, *(map(_cell, row) for row in table['rows']))))
    if table['why']:
        said.append(table['why'])
    if said:
        out.append({'kind': 'text', 'tables': True, 'text': '\n\n'.join(said)})

    def given(entries: list[dict[str, Any]]) -> list[str]:
        return [f'Step {each["step"]}, {_said(each["param"])}: {_said(each["value"])}'
                for each in entries]

    sections = [
        ('### Statistic', given(held['statistic'])),
        ('### Presets Used', [_preset(each) for each in held['presets']]),
        ('### Margin and Test Duration', given(held['margin'])),
        ('### Record', [f'SHA-256 `{held["sha256"]}`',
                        f'Issued by {_said(title["issued_by"])}, {title["issued_at"]}'])]
    out.append({'kind': 'text', 'text': '\n\n'.join(
        f'{heading}\n\n{_list(lines)}' for heading, lines in sections if lines)})
    return out


def blocks_from(held: Mapping[str, Any], name: str) -> list[dict[str, Any]]:
    """`content` as a report's text blocks, a block a section; one with nothing to say is left
    out. `name` is the record's name in the project."""
    title = held['title']
    head = [f'Environment: {_said(title["environment"])}, event {_said(title["event"])}'
            + (f', at {_said(title["location"])}' if title['location'] else '')]
    if title['form']:
        head.append(f'Specified as {title["form"]}')
    if title['duration_s'] is not None:
        head.append(f'Lasts {title["duration_s"]:g} s each time, {title["occurrences"]} '
                    f'time{"s" * (title["occurrences"] != 1)} in the life')
    head += [f'Issued by {_said(title["issued_by"])}, {title["issued_at"]}',
             *([f'Supersedes revision {title["supersedes"]["revision"]}']
               if title['supersedes'] else []),
             *_data(title)]

    inputs = []
    for each in held['inputs']:
        said = [each['class'] or 'class not stated',
                LABEL_WORDS.get(each['label'], 'not stated whether measured or simulated'),
                *(word for word, mark in (('an inherited table', 'inherited'),
                                          ('predicted by a model', 'predicted')) if each[mark])]
        if 'records' in each:
            said.append(f'{each["records"]} record{"s" * (each["records"] != 1)}')
        if 'sample_rate_hz' in each:
            said.append(f'{each["sample_rate_hz"]:g} samples/s')
        if 'length_s' in each:
            said.append(f'{each["length_s"]:g} s')
        if each['weight'] not in (None, 1.0):
            said.append(f'weight {each["weight"]:g}')
        if each['uncertainty_db']:
            said.append(f'uncertainty adder {each["uncertainty_db"]:g} dB')
        if each['share_used'] is not None:
            said.append(f'{100.0 * each["share_used"]:.3g} % of the record used')
        said += [f'read from {_said(file["name"])} (SHA-256 `{file["sha256"]}`)'
                 + (f' through {_said(file["through"])}' if file['through'] else '')
                 for file in each['files']]
        inputs.append(f'{_said(each["name"])}: {", ".join(said)}; SHA-256 `{each["sha256"]}`')

    done = []
    for stage, steps in held['stages'].items():
        for step in steps:
            said = f'Step {step["step"]}, {STAGE_WORDS[stage]}: {_said(step["operation"])}'
            if step['read']:
                said += f' read {", ".join(map(_said, step["read"]))}'
            if step['made']:
                said += (' and' if step['read'] else '') + \
                    f' made {", ".join(map(_said, step["made"]))}'
            done.append((step['step'], said))

    def given(entry: Mapping[str, Any]) -> str:
        return (f'Step {entry["step"]}, {_said(entry["param"])}: {_said(entry["value"])}')

    statistics = [f'Step {step["step"]}, {_said(param)}: {_said(value)}'
                  for step in held['statistics'] for param, value in step['params'].items()]
    reproduce = held['reproduce']
    sections = [
        (f'## Derivation of {_said(title["specification"])}, Revision {title["revision"]}', head),
        ('### Inputs', inputs), ('### Data Quality', [_worth(each) for each in held['quality']]),
        ('### Steps', [said for _k, said in sorted(done)]),
        ('### Statistics', statistics),
        ('### Presets', [f'Step {each["step"]}: {_preset(each)}' for each in held['presets']]),
        ('### Values Chosen', [
            *(f'{each["of"]}, {_said(each["param"])}: {_said(each["value"])}, chosen by '
              f'{_who(each)}, {each["at"]}' for each in held['environment_choices']
              if each['by'] != 'default'),
            *(f'{given(each)}, chosen by {_who(each)}' for each in held['choices'])]),
        ('### Defaults Used', [
            *(f'{each["of"]}, {_said(each["param"])}: {_said(each["value"])}'
              for each in held['environment_choices'] if each['by'] == 'default'),
            *map(given, held['defaults'])]),
        ('### Acceptances', [f'{_said(each["finding"])}, accepted by {_said(each["by"])}, '
                             f'{each["at"]}' + (f': {_said(each["text"])}' if each['text'] else '')
                             for each in held['acceptances']]),
        # stated as what was read, not as requirements met
        ('### References', [_said(each) for each in held['references']]),
        ('### Limits', [_said(each) if '{{' in each else each for each in held['limits']]),
        ('### To Reproduce', [
            f'Record `{reproduce["schema"]}`, SHA-256 `{reproduce["sha256"]}`',
            f'Made with Hertzforge {", ".join(reproduce["software"])}',
            ('The SHA-256 shows a record changed by accident or in passing. It is not a '
            'signature, and does not prove who issued the record or gave an approval'),
            f'Replay Derivation (`project.replay_derivation`) on {_said(name)} runs it again']),
    ]
    blocks: list[dict[str, Any]] = [
        {'kind': 'text', 'text': f'{heading}\n\n{_list(lines)}'}
        for heading, lines in sections if lines]
    # off the page of the sheet before it
    blocks[0]['new_page'] = True
    return blocks


def derivation_blocks(objects: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The blocks for every issued derivation in a project, in its order: the one page of each,
    then the whole of it. None when it has none, so a report without one is as it was."""
    out: list[dict[str, Any]] = []
    for name, record in objects.items():
        if isinstance(record, DerivationRecord) and record.frozen:
            life = objects.get(record.aliases.get(record.environment, record.environment))
            held = content(record, life if isinstance(life, Environment) else None, objects)
            out += sheet_blocks(_sheet_of(held, record, objects, DEFAULT_SYSTEM, SHEET_ROWS))
            out += blocks_from(held, name)
    return out
