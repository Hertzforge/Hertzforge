"""How a specification was derived, for a report: read from its issued record, so the report
cannot disagree with what was done.

It has two lengths. `content` gives the sections of the full one as plain data and `sheet` the
one page of it: the specification's table and plot, its statistic, margin and duration, and the
record's hash. `derivation_blocks` writes both as blocks of the Specification template
(`core.report.specify_template`), the page first. None of them knows any operation: a step says
its own name, parameters, note, references, presets and the quality of what it read, and all of
it is printed. What the kinds of work have in common is gathered under a heading of its own by the
names their settings go by (`TOPICS`); a setting no heading knows is still with its step."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

import numpy as np

from ..core.data import (
    HARDWARE,
    SIM,
    DataArray,
    Psd,
    Srs,
    TransientSpecification,
    autospectrum,
)
from ..core.data_index import CHANGED, NOT_FOUND
from ..core.derivation import STAGES, DerivationRecord, settled_in_use
from ..core.environment import KINDS, Environment, content_hash
from ..core.sine import LINEAR, SineSweepSpecification
from ..core.specify_findings import SEVERITIES, SpecifyFinding
from ..units import SI, UNKNOWN, UnitSystem, from_si, pretty_unit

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


#: the settings and results the kinds of work go by, gathered under a heading each: the names
#: that say a step is of that work, then every name shown there, with its words and its unit.
#: The names are those of the mathematics' parameters and results. A step also prints all of
#: its own, so a name missing here is not a value missing from the report
TOPICS: dict[str, tuple[frozenset[str], dict[str, tuple[str, str]]]] = {
    'Mission and Damage': (
        frozenset(('b', 'exponent', 'user_damage_factor', 'compression', 'compression_db',
                   'price', 'service_duration', 'service_seconds')), {
            'b': ('Fatigue exponent b', ''), 'exponent': ('Exponent of the time rule', ''),
            'convention': ('What the exponent is of', ''), 'q': ('Q', ''),
            'proxy': ('Damage is read from', ''),
            'service_duration': ('Time in service', 's'), 'service_seconds': ('Time in service', 's'),
            'test_duration': ('Time on test', 's'), 'test_seconds': ('Time on test', 's'),
            'duration': ('Time on test', 's'),
            'user_damage_factor': ('Factor on the damage', ''), 'form': ('Form', ''),
            'level_db': ('Level raised by', 'dB'), 'compression': ('Compression', ''),
            'compression_db': ('Level raised by the compression', 'dB'),
            'earlier_db': ('Raised before', 'dB'),
            'price': ('Price of the compression', ''),
            'price_db': ('Extreme response over the service', 'dB'),
            'allowed_db': ('Allowed over the service', 'dB'),
            'accept_above_cap': ('Accepted above the cap', ''),
            'acceptance': ('Accepted', ''), 'kurtosis': ('Kurtosis', ''),
            'kurtosis_threshold': ('Kurtosis taken as Gaussian up to', ''),
            'events': ('Events', ''), 'occurrences': ('Occurrences', ''),
            'margin_db': ('Margin', 'dB'), 'floor': ('Floor', ''),
            'governs': ('Floor governs', 'Hz')}),
    'Shock': (
        frozenset(('per_octave', 'effective', 'concentrated', 'duration_range', 'crest',
                   'over_mean_db', 'carries_timing', 'floor_governs', 'durations')), {
            'q': ('Q', ''), 'kind': ('Type', ''), 'per_octave': ('Points to an octave', ''),
            'effective': ('Effective duration Te', 's'),
            'concentrated': ('Duration of the concentrated part TE', 's'),
            'duration_range': ('Shares of TE allowed', ''),
            'crest': ('Crest factor TE is read at', ''), 'slope': ('Slope', 'dB/octave'),
            'over_mean_db': ('Least over the mean', 'dB'), 'floor': ('Floor', ''),
            'floor_governs': ('Floor governs', 'Hz'), 'tolerance': ('Tolerance', ''),
            'known_change': ('Velocity change stated', 'm/s'),
            'carries_timing': ('Says when each control moves', ''),
            'carries_coherence': ('Says how the controls move together', ''),
            'statement': ('Several controls', '')}),
    'Tones': (
        frozenset(('rise_db', 'tones', 'families', 'fundamental', 'floor_lines', 'exclusion',
                   'sweep_seconds', 'fixed_hz')), {
            'tones': ('Tones', ''), 'families': ('Harmonic families', ''),
            'fundamental': ('Fundamental', 'Hz'), 'order': ('Order', ''),
            'rise_db': ('Counted as a tone from', 'dB over the floor'),
            'chance': ('Chance of a false tone', ''),
            'floor_lines': ('Lines the floor is read over', ''),
            'exclusion': ('Kept clear of the tones', 'Hz'), 'fixed_hz': ('Fixed within', 'Hz'),
            'sweep_seconds': ('One sweep', 's'), 'together': ('Run together', ''),
            'tones_mean_square': ('Mean square in the tones', ''),
            'floor_mean_square': ('Mean square in the floor', '')}),
    'Replication Reference': (
        frozenset(('segment', 'trim', 'high_pass', 'low_pass', 'resample_to', 'taper_s',
                   'at_rest', 'time_compression', 'peaks')), {
            'segment': ('Segment', 's'), 'trim': ('Kept', 's'), 'measure': ('Ranked by', ''),
            'min_duration': ('Shortest segment', 's'), 'remove_mean': ('Mean taken out', ''),
            'high_pass': ('High-pass', 'Hz'), 'low_pass': ('Low-pass', 'Hz'),
            'filter_order': ('Filter order', ''), 'resample_to': ('Resampled to', 'Hz'),
            'sample_rate': ('Sample rate', 'Hz'), 'sample_rate_hz': ('Sample rate', 'Hz'),
            'duration': ('Duration', 's'), 'duration_s': ('Duration', 's'),
            'taper_s': ('Taper at each end', 's'), 'at_rest': ('Ends at rest', ''),
            'scale': ('Scaled by', ''), 'time_compression': ('Played faster by', ''),
            'peaks': ('Peaks', ''), 'change_db': ('Spectrum changed by', 'dB')}),
    'Reference for Several Shakers': (
        frozenset(('cross_terms', 'coherence_confidence', 'coherence_floor', 'cross_bands',
                   'transform', 'transformation', 'states', 'limited', 'free', 'rigid_share',
                   'ceilings', 'valid_to', 'validity_band', 'validity', 'leave_out',
                   'condition_limit')), {
            'method': ('Method', ''), 'levels': ('Levels', ''),
            'cross_terms': ('Cross terms', ''),
            'coherence': ('Coherence', ''), 'phase': ('Phase', 'degrees'),
            'coherence_confidence': ('Coherence kept from, by confidence', ''),
            'coherence_floor': ('Coherence kept from', ''),
            'cross_bands': ('Cross terms kept in', 'Hz'), 'zeroed': ('Cross terms set to zero', ''),
            'repair': ('Repair to a matrix that can be run', ''),
            'repairs_made': ('Lines repaired', ''),
            'transform': ('Transformation', ''), 'transformation': ('Transformation', ''),
            'geometry': ('Sensors', ''), 'reference_point': ('Motions are at', 'm'),
            'rotations': ('Rotations as', ''), 'states': ('Motions', ''),
            'limited': ('Limited motions', ''), 'free': ('Free motions', ''),
            'ceilings': ('Ceilings', ''), 'resolved': ('Motions the sensors resolve', ''),
            'rigid_share': ('Least share a rigid motion explains', ''),
            'condition': ('Condition number', ''), 'condition_limit': ('Condition number allowed', ''),
            'rule': ('Modes', ''), 'bands': ('Bands fitted', 'Hz'),
            'allowed_db': ('Error allowed at a gauge left out', 'dB'),
            'leave_out': ('Left out at a time', ''), 'limit': ('Model used up to', 'Hz'),
            'valid_to': ('Model valid up to', 'Hz'), 'validity': ('Model valid in', 'Hz'),
            'validity_band': ('Model valid in', 'Hz'), 'step_db': ('Step where they join', 'dB'),
            'tolerances': ('Tolerances', '')}),
}

#: the keys of a quality entry with words of their own (`_worth`, `_topics`); any other is printed
#: by its key
_WORTH = frozenset(('step', 'operation', 'record', 'channels', 'share_used', 'share_valid', 'frames',
                    'frames_unmasked', 'equivalent_frames', 'repairs', 'bands_not_valid', 'notes',
                    'findings', 'durations'))
#: the most numbers of one value written out, this project's own choice; a longer one is said by
#: how many it has and what they run between, and the record has them all
_MOST = 12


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
        `findings` (what they found of them: `severity`, `finding`,
        `effect`, `accepted`, the acceptance that settles it or None, and
        `in_use`, how leaving its record out or restoring it settled it, as
        `core.derivation.settled_in_use` says it, or None),
        `topics` (the settings and results of each kind of work, `TOPICS`),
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

    settled = {each['finding']: each for each in record.acceptances}
    in_use = settled_in_use(record, record.specification['name'])
    found = []
    for k, step in enumerate(steps):
        for entry in step.get('quality', ()):
            for each in entry.get('findings') or ():
                finding = SpecifyFinding.from_dict(
                    {**each, 'record_name': each.get('record_name') or entry['record']})
                found.append({'step': k + 1, 'operation': step['operation'],
                              'severity': finding.severity, 'finding': finding.name,
                              'effect': finding.effect if finding.measured is not None else '',
                              'accepted': settled.get(finding.name),
                              'in_use': in_use(step, entry, finding)})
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
            'made': [entry['name'] for entry in step['produced']], 'note': step['note'],
            'linked': [entry['name'] for entry in step.get('linked', ())],
            'objects': [{'name': entry['name'], 'is': _is_a(objects, record, entry)}
                        for entry in step['produced']]})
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
    limits += [f'Found and not accepted, step {each["step"]}: {_said(each["finding"])}.'
               for each in found if each['accepted'] is None and each['severity'] == 'look']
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
        'inputs': inputs, 'quality': quality, 'findings': found, 'stages': stages,
        'topics': _topics(steps),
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


def _is_a(objects: Mapping[str, Any] | None, record: DerivationRecord,
          entry: Mapping[str, Any]) -> str:
    """What a step's product is, while it is in the project as the step left it; else ''."""
    from ..project import describe

    obj = (objects or {}).get(record.aliases.get(entry['name'], entry['name']))
    if obj is None or content_hash(obj) != entry['sha256']:
        return ''
    return f'{type(obj).__name__}, {describe(obj)}'


def _topics(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The settings and results the steps have of each kind of work in `TOPICS`: `topic` and
    `values`, each a `step`, its `words`, `value`, `unit` and `record`, the one a quality entry is
    of. A setting left empty is not among them."""
    out = []
    for topic, (leads, names) in TOPICS.items():
        values = []
        for k, step in enumerate(steps):
            quality = step.get('quality', ())
            held = [(None, step['params']), *((entry['record'], entry) for entry in quality),
                    # a shock's durations are held by event and channel
                    *((of, each) for entry in quality
                      for of, each in (entry.get('durations') or {}).items())]
            if not any(name in leads and value not in (None, '', [], {})
                       for _record, each in held for name, value in each.items()):
                continue
            values += [{'step': k + 1, 'words': names[name][0], 'unit': names[name][1],
                        'value': value, 'record': of}
                       for of, each in held for name, value in each.items()
                       if name in names and value not in (None, '', [], {})]
        if values:
            out.append({'topic': topic, 'values': values})
    return out


def _own(values: Any, dimension: str, unit: str | None, unit_system: UnitSystem | None
         ) -> tuple[np.ndarray, str]:
    """SI values in a unit system or, without one, in the unit they were written in, and that
    unit as text. Values with no declared unit are as written, with none."""
    values = np.asarray(values, dtype=np.float64)
    if dimension == UNKNOWN:
        return values, ''
    if unit_system is not None:
        return unit_system.from_si(values, dimension), unit_system.label_text(dimension)
    if not unit:
        return SI.from_si(values, dimension), SI.label_text(dimension)
    # a unit is checked against a single tag only: an expression of tags has none to check
    tag = None if re.search(r'[*/]', dimension) else dimension
    return from_si(values, unit, tag), pretty_unit(unit)


def _table(spec: Any, unit_system: UnitSystem | None, most: int) -> dict[str, Any]:
    """A specification's points for one page: `columns`, `rows` and `why`, which says why there
    are no rows where there are none. Channels held to the same levels share their rows."""
    if isinstance(spec, TransientSpecification):
        return {'columns': [], 'rows': [], 'why': 'A waveform has no table: the plot shows it.'}
    # (what the rows are of, frequencies, levels, limits, dimension), a curve each
    # and its unit
    curves: list[tuple[str, Any, Any, dict[str, Any], str, str | None]] = []
    crossed = 0
    if isinstance(spec, SineSweepSpecification):
        dimension = spec.ordinate_dim if spec.ordinate_unit is not None else UNKNOWN
        curves = [(f'{dof} ({tone.name})' if len(spec.tones) > 1 else dof, tone.frequency,
                   tone.amplitude[:, k],
                   {name: values[:, k] for name, values in tone.limits.items()}, dimension, spec.ordinate_unit)
                  for tone in spec.tones for k, dof in enumerate(spec.response_dof)]
    elif isinstance(spec, DataArray):
        own = [k for k in range(spec.num_records)
               if not isinstance(spec, Psd) or autospectrum(spec, k)]
        crossed = spec.num_records - len(own)
        curves = [(spec.response_dof[k], spec.abscissa, np.real(spec.ordinate[k]),
                   {name: values[k] for name, values in getattr(spec, 'limits', {}).items()},
                   spec.ordinate_dim[k], spec.ordinate_unit[k]) for k in own]
    held: dict[Any, list[Any]] = {}
    limits = [name for name in LIMIT_WORDS if any(name in curve[3] for curve in curves)]
    for channel, frequency, level, bounds, dimension, own_unit in curves:
        levels, unit = _own(level, dimension, own_unit, unit_system)
        columns = [levels]
        columns += [_own(bounds[name], dimension, own_unit, unit_system)[0] if name in bounds
                    else np.full(len(frequency), np.nan) for name in limits]
        points = np.column_stack([np.asarray(frequency, dtype=np.float64), *columns])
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


def _root(unit: str) -> str:
    """The unit an autospectrum's rms is in: `g` of `g**2/Hz`, `m/s**2` of
    `(m/s**2)**2/Hz`; '' for a spelling that is neither."""
    found = re.fullmatch(r'\(?(.+?)\)?\*\*2/Hz', unit or '')
    return found.group(1) if found else ''


def _numbers(value: float, digits: int = 4) -> str:
    return f'{value:.{digits}g}'


def _specified(spec: Any, tones: SineSweepSpecification | None,
               unit_system: UnitSystem | None) -> dict[str, Any]:
    """What a specification is besides its table: `said`, a line each, and `tables`, each with
    a `title`, `columns` and `rows`, in the same units as the table."""
    said: list[str] = []
    tables: list[dict[str, Any]] = []
    if isinstance(spec, SineSweepSpecification):
        tables.append(_tone_table(spec, unit_system))
    elif isinstance(spec, TransientSpecification):
        said, tables = _waveform(spec, unit_system)
    elif isinstance(spec, Srs):
        said.append(f'Shock response spectrum at Q {spec.q:g}, {spec.kind}')
    elif isinstance(spec, Psd):
        said, tables = _density(spec, unit_system)
        if tones is not None:
            tables.append({**_tone_table(tones, unit_system),
                           'title': 'Tones Beside the Random'})
    return {'said': said, 'tables': tables}


def _tone_table(spec: SineSweepSpecification, unit_system: UnitSystem | None) -> dict[str, Any]:
    """Every segment of every tone: what it sweeps, how fast, how long and how high."""
    dimension = spec.ordinate_dim if spec.ordinate_unit is not None else UNKNOWN
    rows = []
    for tone in spec.tones:
        seconds = tone.segment_seconds()
        for k in range(len(tone.segment_rate)):
            low, high = tone.frequency[k], tone.frequency[k + 1]
            rate = f'{abs(tone.segment_rate[k]):.4g} ' + (
                'Hz/s' if tone.segment_type[k] == LINEAR else 'octaves/min')
            for channel, name in enumerate(spec.response_dof):
                levels, unit = _own(tone.amplitude[k:k + 2, channel], dimension,
                                    spec.ordinate_unit, unit_system)
                rows.append([tone.name, name, float(low), float(high),
                             'Dwell' if tone.is_dwell(k) else rate, float(seconds[k]),
                             float(levels[0]), float(levels[1]), unit])
    return {'title': 'Tones', 'columns': ['Tone', 'Channel', 'From (Hz)', 'To (Hz)', 'Rate',
                                          'Lasts (s)', 'Peak at start', 'Peak at end', 'Unit'],
            'rows': rows}


def _waveform(spec: TransientSpecification, unit_system: UnitSystem | None
              ) -> tuple[list[str], list[dict[str, Any]]]:
    from ..core.stroke import read_stroke

    samples = len(spec.abscissa)
    length = float(spec.abscissa[-1] - spec.abscissa[0])
    try:
        rate = f'{spec.sample_rate:g} samples/s'
    except ValueError:
        rate = 'not evenly sampled'
    said = [f'A time history of {samples} samples, {length:.6g} s long, {rate}']
    rows = []
    for k, name in enumerate(spec.response_dof):
        level, unit = _own(np.max(np.abs(spec.ordinate[k])), spec.ordinate_dim[k],
                           spec.ordinate_unit[k], unit_system)
        row: list[Any] = [name, float(level), unit]
        try:
            reading = read_stroke(spec, k)
        except ValueError:                      # not an acceleration in declared units
            rows.append([*row, None, '', None, ''])
            continue
        for value, dimension in ((reading.peak_velocity, 'velocity'),
                                 (max(reading.travel_down, reading.travel_up), 'length')):
            moved, its = _own(value, dimension, None, unit_system)
            row += [float(moved), its]
        rows.append(row)
    said.append('The velocity and the displacement are integrated from rest with nothing removed')
    return said, [{'title': 'Peaks', 'columns': [
        'Channel', 'Peak', 'Unit', 'Peak velocity', 'Velocity unit', 'Peak displacement',
        'Displacement unit'], 'rows': rows}]


def _density(spec: Psd, unit_system: UnitSystem | None
             ) -> tuple[list[str], list[dict[str, Any]]]:
    from ..core.compliance import specification_rms

    said, tables = [], []
    own = {k for k in range(spec.num_records) if autospectrum(spec, k)}
    level = []
    for k in sorted(own):
        if spec.ordinate_dim[k] != 'acceleration**2/frequency':
            continue
        unit = _root(spec.ordinate_unit[k] or '')
        value, words = _own(specification_rms(spec, k), 'acceleration', unit, unit_system)
        level.append(f'{spec.response_dof[k]} {_numbers(float(value))} {words}')
    if level:
        said.append(f'Overall rms: {", ".join(level)}')
    bands = tuple(getattr(spec, 'narrowbands', ()) or ())
    if bands:
        first = min(own, default=0)
        rows = []
        for band in bands:
            low, high = band.edges()
            value, unit = _own(band.level, spec.ordinate_dim[first], spec.ordinate_unit[first],
                               unit_system)
            sweep = '' if band.sweep_to is None else (
                f'to {band.sweep_to:g} Hz and back at {band.rate:g} '
                + ('Hz/s' if band.mode == LINEAR else 'octaves/min'))
            rows.append([band.name, float(low), float(high), float(value), unit, sweep,
                         band.tolerance_db])
        tables.append({'title': 'Narrowbands Over the Floor', 'columns': [
            'Band', 'From (Hz)', 'To (Hz)', 'Added', 'Unit', 'Sweeps', 'Tolerance (dB)'],
            'rows': rows})
        if getattr(spec, 'tone_exclusion', None):
            said.append(f'The floor is not judged within {spec.tone_exclusion:g} Hz of a tone')
    crossed = [k for k in range(spec.num_records) if k not in own]
    if crossed:
        tables.append(_pairs(spec, own, crossed))
        said.append('The phase of a pair is how far its second channel leads its first; below '
                    'zero, the second lags')
    return said, tables


def _pairs(spec: Psd, own: set[int], crossed: list[int]) -> dict[str, Any]:
    """The coherence and the phase of each pair of channels: the least and the most over the
    lines written."""
    levels = {str(spec.response_dof[k]): np.real(spec.ordinate[k]) for k in own}
    rows = []
    for k in crossed:
        pair = str(spec.response_dof[k]), str(spec.reference_dof[k])
        first, second = (levels.get(name) for name in pair)
        row: list[Any] = [f'{pair[0]}, {pair[1]}', None, None, None, None]
        if first is not None and second is not None:
            with np.errstate(divide='ignore', invalid='ignore'):
                coherence = np.abs(spec.ordinate[k]) ** 2 / (first * second)
            coherence = coherence[np.isfinite(coherence)]
            if coherence.size:
                row[1:3] = float(coherence.min()), float(coherence.max())
        there = np.asarray(spec.ordinate[k])
        there = there[np.isfinite(there) & (np.abs(there) > 0.0)]
        if there.size:
            # about their middle, so that phases either side of 180 degrees are not a turn apart
            middle = np.angle(np.sum(there / np.abs(there)))
            phase = np.degrees(middle + np.angle(there * np.exp(-1j * middle)))
            row[3:5] = float(phase.min()), float(phase.max())
        rows.append(row)
    return {'title': 'Between Channels', 'columns': [
        'Pair', 'Least coherence', 'Most coherence', 'Least phase (degrees)',
        'Most phase (degrees)'], 'rows': rows}


def sheet(record: DerivationRecord, environment: Environment | None = None,
          objects: Mapping[str, Any] | None = None, unit_system: UnitSystem | None = None,
          rows: int = SHEET_ROWS) -> dict[str, Any]:
    """The one page of a derivation report, from the same record as `content`.

    Parameters
    ----------
    record, environment, objects
        As `content` takes them. Without `objects` it has no table or plot.
    unit_system : UnitSystem, optional
        The units the tables are written in; those the specification was
        written in when omitted.
    rows : int, default 24
        The most rows the table may have, this project's own choice. A
        specification with more has none, and `table` says why.

    Returns
    -------
    dict
        `title` (`content`'s), `table` (`columns`, `rows` and `why`),
        `specified` (what else it says of itself: `said`, a line each, and
        `tables`: a shock's Q and type, its tones and narrowbands, a
        waveform's peaks, how several channels move together),
        `plot` (`source`, the specification's name in the project, or
        None when it is not there as issued), `statistic` and `margin`
        (`step`, `operation`, `param` and `value`, a parameter to an
        entry), `presets`, `duration_s`, `occurrences`, `sha256` (the
        record's), `specification_sha256`, and `marks`, which say whether
        simulated data, inherited tables or model predictions are in it, or
        that this is not recorded.
    """
    return _sheet_of(content(record, environment, objects), record, objects,
                     unit_system, rows)


def _sheet_of(held: Mapping[str, Any], record: DerivationRecord,
              objects: Mapping[str, Any] | None, unit_system: UnitSystem | None,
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

    beside = None
    if same and isinstance(spec, Psd):
        from ..io.seeds import tones_of

        beside = objects[tones] if objects is not None and (
            tones := tones_of(objects, record)) else None
    specified = _specified(spec, beside, unit_system) if same else {'said': [], 'tables': []}
    if same and title['kind'] == 'random_and_tones' and isinstance(spec, Psd) and beside is None:
        specified['said'].append('The tones that go with it are not in the project as its '
                                 'derivation left them')
    return {
        'title': title, 'specified': specified,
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


def _words(value: Any) -> str:
    """Any value a step can hold, in words: a mapping by its keys, a list by its entries, and
    more numbers than a line holds by how many they are and what they run between."""
    if isinstance(value, Mapping):
        return '; '.join(f'{_plainly(name)} {_words(each)}' for name, each in value.items()) \
            or '(blank)'
    if isinstance(value, (list, tuple)):
        flat = np.asarray(value, dtype=object).ravel() if value else ()
        numbers = [each for each in flat if isinstance(each, (int, float))
                   and not isinstance(each, bool)]
        if len(numbers) > _MOST and len(numbers) == len(flat):
            return (f'{len(numbers)} values from {min(numbers):.6g} to {max(numbers):.6g}, all in '
                    'the record')
        return '; '.join(_words(each) for each in value) if any(
            isinstance(each, (Mapping, list, tuple)) for each in value) else _said(value)
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    if value is None:
        return 'none'
    return _said(value)


def _plainly(name: Any) -> str:
    """A key as words, as code like any other text a step wrote."""
    return _said(str(name).replace('_', ' '))


def _settled(found: Mapping[str, Any]) -> str:
    """Who settled a finding, how and when, or that nobody did."""
    accepted, used = found['accepted'], found['in_use']
    if accepted is not None:
        return f'; accepted by {_said(accepted["by"])}, {accepted["at"]}'
    if used is None:
        return '; not accepted by anyone'
    if used['how'] == 'left out':
        return f'; its record was left out by {_who(used["by"])}, {used["at"]}'
    return f'; its record is used, accepted by {_said(used["by"])}, {used["at"]}'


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
                       if repair.get('samples') is not None else '')
                    + ''.join(f', {_plainly(name)} {_words(value)}'
                              for name, value in repair.items()
                              if name not in ('kind', 'channel', 'samples')
                              and value not in (None, '', [], {})))
    if entry.get('repairs') is not None and not entry['repairs']:
        said.append('no repairs')
    if bands := _bands(entry):
        said.append(f'not valid in {_said(bands)}')
    said += [f'{_plainly(name)} {_words(value)}' for name, value in entry.items()
             if name not in _WORTH and value not in (None, '', [], {})]
    said += [_said(note) for note in entry.get('notes') or ()]
    channels = ', '.join(map(_said, entry.get('channels') or ()))
    return (f'Step {entry["step"]}, {_said(entry["record"])}{f", {channels}" if channels else ""}: '
            + ('; '.join(said) or 'nothing said'))


def _preset(entry: Mapping[str, Any]) -> str:
    sets = ', '.join(f'{_said(name)} {_said(value)}'
                     for name, value in (entry.get('sets') or {}).items())
    return (f'{_said(entry["name"])}{f" set {sets}" if sets else ""}; '
            + (f'reference {_said(entry["reference"])}' if entry['reference']
               else "this project's own, with no published source"))


def _cell(value: Any) -> str:
    """A value in a pipe table."""
    if value is None:
        return ''
    said = f'{value:.4g}' if isinstance(value, float) else _said(value) if value else ''
    return said.replace('|', '\\|')


def _pipes(columns: list[str], rows: list[list[Any]]) -> str:
    """Rows as a pipe table, a column of numbers to the right."""
    edge = ['---:' if any(isinstance(row[k], (int, float)) for row in rows) else '---'
            for k in range(len(columns))]
    return '\n'.join(f'| {" | ".join(cells)} |' for cells in (
        columns, edge, *(map(_cell, row) for row in rows)))


def sheet_blocks(held: Mapping[str, Any]) -> list[dict[str, Any]]:
    """`sheet` as a report's blocks: what it is, its plot, its table, then how it was made. It
    begins a new page in print, so it can be handed on alone."""
    title, table = held['title'], held['table']
    head = [f'Environment: {_said(title["environment"])}, event {_said(title["event"])}'
            + (f', at {_said(title["location"])}' if title['location'] else '')]
    if held['duration_s'] is not None:
        head.append(f'Lasts {held["duration_s"]:g} s each time, {held["occurrences"]} '
                    f'time{"s" * (held["occurrences"] != 1)} in the life')
    head += held['specified']['said']
    head += held['marks']
    out = [{'kind': 'text', 'new_page': True,
            'text': f'## Specification Sheet: {_said(title["specification"])}, '
                    f'Revision {title["revision"]}\n\n{_list(head)}'}]
    if held['plot']['source']:
        out.append({'kind': 'plot', 'source': held['plot']['source'], 'mode': 'curves',
                    'caption': f'{title["specification"]}, revision {title["revision"]}'})
    said = []
    if table['rows']:
        said.append(_pipes(table['columns'], table['rows']))
    if table['why']:
        said.append(table['why'])
    for each in held['specified']['tables']:
        said.append(f'### {each["title"]}')
        said.append(_pipes(each['columns'], each['rows']) if len(each['rows']) <= SHEET_ROWS
                    else f'Its {len(each["rows"])} rows are more than a page holds (at most '
                         f'{SHEET_ROWS}): the specification has them.')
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


def _measured(value: Any) -> bool:
    """Whether a unit can follow a value: a number, or numbers."""
    if isinstance(value, (list, tuple)):
        return bool(value) and all(map(_measured, value))
    return isinstance(value, (int, float)) and not isinstance(value, bool)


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
            if step['linked']:
                said += f'; what they are linked to: {", ".join(map(_said, step["linked"]))}'
            said += ''.join(f'; {_said(each["name"])} is a {_said(each["is"])}'
                            for each in step['objects'] if each['is'])
            if step['note']:
                said += f'; {_said(step["note"])}'
            done.append((step['step'], said))

    def given(entry: Mapping[str, Any]) -> str:
        return (f'Step {entry["step"]}, {_said(entry["param"])}: {_said(entry["value"])}')

    statistics = [f'Step {step["step"]}, {_said(param)}: {_said(value)}'
                  for step in held['statistics'] for param, value in step['params'].items()]
    reproduce = held['reproduce']
    sections = [
        (f'## Derivation of {_said(title["specification"])}, Revision {title["revision"]}', head),
        ('### Inputs', inputs), ('### Data Quality', [_worth(each) for each in held['quality']]),
        ('### Findings', [
            f'Step {each["step"]}, {SEVERITIES[each["severity"]].lower()}: {_said(each["finding"])}'
            + (f': {_said(each["effect"])}' if each['effect'] else '')
            + _settled(each)
            for each in held['findings']]),
        ('### Steps', [said for _k, said in sorted(done)]),
        *((f'### {each["topic"]}', [
            f'Step {value["step"]}, {value["words"]}'
            + (f' ({_said(value["record"])})' if value['record'] else '')
            + f': {_words(value["value"])}'
            + (f' {value["unit"]}' if value['unit'] and _measured(value['value']) else '')
            for value in each['values']]) for each in held['topics']),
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
        ('### References', [
            *(_said(each) for each in held['references']),
            *(f"This project's own, with no published source: {_said(name)}"
              for name in dict.fromkeys(each['name'] for each in held['presets']
                                        if not each['reference']))]),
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
            out += sheet_blocks(_sheet_of(held, record, objects, None, SHEET_ROWS))
            out += blocks_from(held, name)
    return out
