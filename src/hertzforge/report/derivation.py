"""How a specification was derived, for a report: read from its issued record, so the report
cannot disagree with what was done.

It has two lengths. `content` gives the sections of the full one as plain data and `sheet` the
one page of it: the specification's table or plot, its identity, its statistic, margin and
duration with where each came from, its sources and acceptances by count, and the record's hash. `derivation_blocks` writes both as blocks of the Specification template
(`core.report.specify_template`), the page first. None of them knows any operation: a step says
its own name, parameters, note, references, presets and the quality of what it read, and all of
it is printed. `derivation_body` lays the sections out, and `derivation_kinds` says what each kind
of specification has beside the entries of every kind."""

from __future__ import annotations

import copy
import json
import math
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any

import numpy as np

from hertzforge.core.ranges import (
    FIGURES,
    digits,
    figures,
    hertz,
    lasting,
    lasting_whole,
    low_to_high,
)
from hertzforge.core.wording import count_of, unmarked, when_said

from ..core.acts import PERSON
from ..core.data import (
    HARDWARE,
    SIM,
    DataArray,
    Frf,
    Psd,
    ShockSpecification,
    Specification,
    Srs,
    TimeHistory,
    TransientSpecification,
    autospectrum,
    parse_dof,
)
from ..core.data_index import CHANGED, NOT_FOUND
from ..core.derivation import (
    CHECKS,
    STAGES,
    DerivationRecord,
    accepted_in,
    canonical,
    one_finding,
    open_findings,
    refuse_stale,
    rests_on_simulated,
    roles_of,
    settled_in_use,
    simulated_in,
    since_issue,
    stale_in,
    void_acceptances,
)
from ..core.environment import (
    Environment,
    by_a_map,
    content_hash,
    form_of,
    how_mapped,
    issued_object,
    of_a_model,
)
from ..core.limit_words import pair_word
from ..core.mission import (
    FLOOR_NOT_APPLIED,
    MARGINS,
    ORDER_WORDS,
    floor_of_table,
    floor_said,
    orders_of,
)
from ..core.names_said import with_names
from ..core.profile_shape import STATISTIC_PRESETS
from ..core.reference_matrix import COVERAGE_HOLDS
from ..core.report import Report
from ..core.screen_record import named
from ..core.sine import LINEAR, SineSweepSpecification
from ..core.specify_findings import SEVERITIES, SpecifyFinding, with_unit
from ..core.tailored import tailoring_of
from ..core.tone_phase import phases_told
from ..units import SI, UNKNOWN, UnitSystem, dimension_of, from_si, pretty_unit
from . import derivation_body as body
from . import derivation_kinds as kinds
from . import from_system, labels, measured_behind, one_page, points_file, sheet_lists, shown
from .derivation_figures import NARROW
from .markdown import exactly
from .recorded import (
    EARLIER,
    EVENTS_COUNTED,
    MADE_AFTER,
    MARGIN,
    OPEN_FINDINGS,
    PRESET_LABEL,
    SERVICE_DURATION,
)
from .revision_change import change_said, change_since
from .standing import since_words, superseded_by, superseded_words

#: the stages, by the names the app has them under
STAGE_WORDS = {'sources': 'Sources', 'screen': 'Screen', 'reduce': 'Reduce',
               'combine': 'Combine', 'shape': 'Shape',
               'margin_duration': 'Margin and duration', 'check_issue': 'Check and issue'}
LABEL_WORDS = {SIM: 'simulated', HARDWARE: 'measured'}
#: the most columns of points the one page sets beside each other, this project's own choice, and
#: the most points its table is tried with: more than those columns hold on a page of nothing else
SHEET_COLUMNS = 3
#: and beside a small plot
MOST_COLUMNS = 5
SHEET_ROWS = SHEET_COLUMNS * 40
#: the fewest points a page starts a table with that goes on in the derivation report, this
#: project's own choice
LEAST_POINTS = 6
#: the most small plots of one figure of the derivation report, so that none is over a page
PLOTS_A_FIGURE = 12
#: what a Specification report can be of
SPECIFICATIONS = (Specification, ShockSpecification, SineSweepSpecification,
                  TransientSpecification)
#: what a table of points at the back of a report is headed
APPENDIX = 'Appendix'
#: the table of a matrix's cross terms
BETWEEN = 'Between Channels'
#: the table of what is played at each control of tones held at a frequency, which a test is set up
#: from, so a sheet leaves out a plot before it; and the table of what each control of a matrix is held
#: to where a page has no room for its points, which a sheet has beside every plot or not at all
#: the most rows of a table of tones or narrowbands an entry says in its place
IN_A_LINE = 3
TONES_AT, LEVELS_AT = 'Tones at Each Control', 'Level at Each Control'
#: the rows of the levels before they are set beside each other, and the most of them beside each
#: other, this project's own choice
LEVELS_DOWN, LEVELS_ACROSS = 6, 3
#: how far either way the phase of a pair may go over the band and still be said as one number, in
#: degrees; past it the plots have it by frequency. This project's own.
ONE_PHASE = 30.0
#: the longest a text is on the one page before the rest of it is left to the derivation report:
#: the first of these with which the page holds its tables and its plot, else its tables, else
#: its entries alone
SHEET_TEXTS = (330, 150, 100, 60)
#: longer than any text: for a place that has the whole of each
WHOLE = 10 ** 6
#: the most open findings of one severity the one page names, this project's own choice, and the
#: longest their names are together, which leaves the entry one line. It is the same however full
#: the page is, so that the sheets of two revisions say the same findings alike.
FINDINGS_NAMED, FINDINGS_ROOM = 3, 80
#: what a report says is in a specification or is not, by the mark a step keeps of what it read
MARKS = {'simulated': 'Simulated data', 'inherited': 'Inherited tables',
         'predicted': 'Model predictions'}
#: the limit curves, as the one page's table heads them
LIMIT_WORDS = {f'{pair}_{side}': f'{pair_word(pair).capitalize()} {words}'
               for pair in ('warning', 'abort')
               for side, words in (('lower', 'low'), ('upper', 'high'))}



def _measure(obj: Any) -> dict[str, Any]:
    """How large a source is: its records, and a history's rate and length."""
    out: dict[str, Any] = {}
    if hasattr(obj, 'num_records'):
        out['records'] = int(obj.num_records)
        rows, across = (list(map(str, getattr(obj, name, None) or ()))
                        for name in ('response_dof', 'reference_dof'))
        if across and rows != across:
            # a matrix has a record for each pair of its channels
            out['records'] = len(set(rows))
        places = {parse_dof(dof)[0] for k, dof in enumerate(rows)
                  if str(obj.known_dim(k) or '').startswith('acceleration')} - {None}
        out['locations'] = len(places)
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


def _has_prediction(entry: Mapping[str, Any], made: Sequence[Any],
                    objects: Mapping[str, Any]) -> bool | None:
    """Whether a source, or what a step read that made `made`, puts a model's prediction in a
    specification. What a map to a component gave is held as a model's, since no gauge measured it
    there, and has one only where a route was a model's or the system's record it was mapped from
    has one; a map puts in what its routes to `made` are. None where neither is known."""
    mapped = entry.get('mapped') or {}
    obj = objects.get(entry.get('object') or entry['name'])
    if type(obj).__name__ == 'ComponentMap' and all(each is not None for each in made):
        of = [of_a_model(how) for each in made if by_a_map(how := how_mapped(each))]
        return True if True in of else None if None in of else False
    how = mapped.get('reached') or ('' if obj is None or content_hash(obj) != entry['sha256']
                                    else how_mapped(obj))
    if not by_a_map(how):
        said = _is('predicted', entry)
        return said if said is not None else _system_says(
            objects, entry.get('object') or entry['name'], entry['sha256'])
    if of_a_model(how) is not False:
        return of_a_model(how)
    return _system_says(objects, mapped['record'], mapped['sha256']) if mapped else None


def _system_says(objects: Mapping[str, Any], name: str, sha256: str) -> bool | None:
    """Whether a record of this content, or the matrix one was reduced to before it was mapped, is a
    model's prediction by the environments that list it; None where none does."""
    sources = [source for each in objects.values() if isinstance(each, Environment)
               for event in each.events for source in event['sources']]
    of = {(name, sha256), *((source['mapped']['record'], source['mapped']['sha256'])
                            for source in sources
                            if source.get('mapped') and source['mapped']['matrix'] == name)}
    said = [_has_prediction(source, (), objects) if source.get('mapped') else _is('predicted', source)
            for source in sources if (source['object'], source['sha256']) in of]
    return True if True in said else None if None in said or not said else False


def _without_data(record: DerivationRecord, entry: Mapping[str, Any]) -> bool:
    """Whether what a step read holds no data, so that it is neither measured nor simulated: a
    geometry, a channel table, a tailoring policy, a component or a region
    (`core.environment.holds_data`), by where its fingerprint's values are."""
    held = (record.fingerprint(entry['name'], entry['sha256']) or {}).get('fields', {})
    return bool(held) and {re.split('[/@]', place)[0] for place in held if place[0] != '@'} <= {
        'geometry', 'channel_table', 'tailoring_policy', 'component', 'region',
        'component_map'}


def _simulated(record: DerivationRecord, objects: Mapping[str, Any] | None) -> list[str]:
    """The names of what is simulated in a specification: by its record and, with the project at
    hand, by the one function the check, the seed and the series ask, so that an origin stated of
    a source does not hide what it was computed from."""
    assert record.specification is not None
    held, name = simulated_in(record), record.specification['name']
    if objects is not None and rests_on_simulated(objects, record.aliases.get(name, name)):
        held += [each for each in record.inputs()
                 if rests_on_simulated(objects, record.aliases.get(each, each))]
        held = held or [name]
    return list(dict.fromkeys(held))


def _in_its_life(record: DerivationRecord, environment: Environment | None
                 ) -> dict[tuple[str, str], dict[str, Any]]:
    """{(object, content): what its event says of it} of the sources of every event of the life a
    derivation is of. A specification for several events reads the records of events that are not
    its own, and what those are is said where they are listed."""
    events = [] if environment is None else environment.events
    return {(source['object'], source['sha256']): source
            for event in (*events, record.event_held or {}) for source in event.get('sources', ())}


def _marked(record: DerivationRecord, objects: Mapping[str, Any] | None = None,
            life: Mapping[tuple[str, str], Mapping[str, Any]] = {},
            chain: Sequence[Mapping[str, Any]] = ()) -> dict[str, dict[str, list[str]]]:
    """{mark: `in`, the names of what carries it, `unknown`, why it cannot be said that
    nothing else does, `silent`, the names of what does not say, and `unread`, the sources of the
    event that carry it and that no step read, of this derivation or of the `chain` it rests on,
    where every step says what it read}, from what every step says it
    read and made and the sources of the event as it was issued, and for simulated data from the
    project (`_simulated`), and from the `life` for a source of another of its events
    (`_in_its_life`). Nothing carries a mark only where every one of them says so."""
    steps = record.steps
    first = set(record.inputs().items())
    listed = (record.event_held or {}).get('sources', ())
    read = {entry['name'] for step in steps for entry in step['reads']}
    assert record.specification is not None
    made = next(entry for step in reversed(steps) for entry in step['produced']
                if entry['name'] == record.specification['name'])
    simulated = _simulated(record, objects)
    # by the name it has now as well, which is what a derivation of the chain read it under
    read |= {record.aliases.get(name, name) for name in read}
    elsewhere = {name for link in chain for step in link['steps'] for name in step['read']}
    all_say = all(step['reads'] for step in steps)

    def carries(mark: str, entry: Mapping[str, Any],
                produced: Sequence[Mapping[str, Any]] = ()) -> bool | None:
        if mark != 'predicted' or objects is None:
            return _is(mark, entry)
        return _has_prediction(entry, [objects.get(record.aliases.get(each['name'], each['name']))
                                       for each in produced], objects)

    out: dict[str, dict[str, list[str]]] = {}
    for mark in MARKS:
        found = simulated if mark == 'simulated' else ()
        held: list[str] = []
        silent: list[str] = []
        unread: list[str] = []
        unknown = [f'step {k + 1} does not say what it read' for k, step in enumerate(steps)
                   if not step['reads']]
        if not listed:
            unknown.append('the event lists no sources')
        for step in steps:
            for entry in step['reads']:
                if (entry['name'], entry['sha256']) not in first:
                    continue            # a step before made it: what that step read says it
                entry = {**life.get((entry['name'], entry['sha256']), {}), **entry}
                said = entry['name'] in found or carries(mark, entry, step['produced'])
                if said:
                    held.append(entry['name'])
                elif said is None and not (mark == 'simulated' and _without_data(record, entry)):
                    silent.append(entry['name'])
                    unknown.append(f'{_said(entry["name"])} does not say')
        for source in listed:
            said = source['object'] in found or carries(mark, source)
            if said and source['object'] in read:
                held.append(source['object'])
            elif said and all_say and source['object'] not in elsewhere:
                unread.append(source['object'])
            elif said:
                unknown.append(f'{_said(source["object"])} is a source of the event, and no step says it '
                               'read it')
            elif said is None and not (mark == 'simulated' and _without_data(
                    record, {'name': source['object'], 'sha256': source['sha256']})):
                silent.append(source['object'])
                unknown.append(f'{_said(source["object"])} does not say')
        if mark == 'simulated':
            held = simulated
            # what is made of a source whose origin a person stated has no label of its own
            stated = any('label' in source.get('chosen', {}) for source in listed)
            if made.get('label') not in (SIM, HARDWARE) and not stated:
                unknown.append('the specification does not say')
        out[mark] = {'in': list(dict.fromkeys(held)), 'unknown': list(dict.fromkeys(unknown)),
                     'silent': list(dict.fromkeys(silent)), 'unread': list(dict.fromkeys(unread))}
    return out


def _data(title: Mapping[str, Any]) -> list[str]:
    """What is in a specification and what is not known of it, a line to a mark; the marks
    established to be absent share the last."""
    lines, absent = [], []
    for mark, words in MARKS.items():
        held, unknown = title['marks'][mark]['in'], title['marks'][mark]['unknown']
        unread = title['marks'][mark]['unread']
        why = '; '.join(unknown)
        if held:
            lines.append(f'{words} {"is" if mark == "simulated" else "are"} in it: '
                         f'{", ".join(map(_said, held))}'
                         + (f'. Whether more is, is not recorded: {why}' if unknown else ''))
        elif unknown:
            lines.append(f'{words}: not recorded whether any is in it: {why}')
        elif unread:
            lines.append(f'{words}: none in it. {", ".join(map(_said, unread))} '
                         f'{"is a source" if len(unread) == 1 else "are sources"} of the event, '
                         'and no step read ' + ('it' if len(unread) == 1 else 'them'))
        else:
            absent.append(words[0].lower() + words[1:])
    if absent:
        lines.append(f'No {" or ".join(absent)} in it: every source and step says so')
    return lines


@with_names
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
        `share_used`, the least any step used of it, and `role`, what it is
        where it is no source of the event, `core.derivation.roles_of`),
        `tailoring` (`core.tailored.tailoring_of`; None for one tailored to
        no article, with no step of tailoring), `quality` (what
        the steps said of the records they read, a step to an entry),
        `findings` (what they found of them: `severity`, `finding`,
        `effect`, `accepted`, the acceptance that settles it or None, and
        `in_use`, how leaving its record out or restoring it settled it, as
        `core.derivation.settled_in_use` says it, or None),
        `chain` (every other derivation it rests on, `core.derivation_inputs.chain_of`),
        `lists` (what the sheet lists after its one page, `sheet_lists.of`),
        `stages` (every step, by stage), `statistics` (the combine
        stage's parameters), `margin` (the margin and duration stage's),
        `environment_choices` (`of` the event or a source, `param`,
        `value` and who chose it and when), `presets`, `choices` and `defaults` (each parameter by who chose
        it), `acceptances`, those of what this revision holds (`_acceptances_of`), `references`, `limits` (what the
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
    life = _in_its_life(record, environment)
    # what a field record of the system was reduced to before it was mapped to the component
    mapped = {source['mapped'].get('matrix') for source in life.values()
              if source.get('mapped') and 'of' not in source['mapped']}
    chain = kinds.chain_of(record, objects)
    marks = _marked(record, objects, life, chain)
    on_event = [{'of': of, 'param': 'origin' if name == 'label' else name,
                 'value': LABEL_WORDS.get(each.get(name), each.get(name)) if name == 'label'
                 else each.get(name), **who}
                for of, each in ((f'Event {_said(record.event)}', held),
                                 *((f'Source {_said(source["object"])}', source)
                                   for source in held.get('sources', ())))
                for name, who in each.get('chosen', {}).items()]

    in_use = settled_in_use(record, record.specification['name'])
    at_issue = None if OPEN_FINDINGS not in record.issued else {
        each['finding'] for each in record.issued[OPEN_FINDINGS]}
    found = []
    for k, step in enumerate(steps):
        for entry in step.get('quality', ()):
            for each in entry.get('findings') or ():
                finding = SpecifyFinding.from_dict(
                    {**each, 'record_name': each.get('record_name') or entry['record']})
                found.append({'step': k + 1, 'operation': step['operation'],
                              'severity': finding.severity, 'finding': finding.name,
                              'shown': finding.shown,
                              'also': named(finding, finding.record_name),
                              'title': finding.title, 'of_record': finding.record_name,
                              'of_channel': finding.channel_name, 'bands': finding.bands,
                              'amount': _amount_of(finding),
                              'effect': finding.effect if finding.measured is not None else '',
                              'accepted': accepted_in(record, step, entry['record'], finding),
                              'at_issue': at_issue is None or bool(at_issue & {
                                  finding.name, named(finding, finding.record_name)}),
                              'in_use': in_use(step, entry, finding)})
    found = _as_at_issue(record, found)
    found += _open_at_issue(record, objects, steps)
    steps = [{**step, 'quality': _labeled(step.get('quality', ())),
              'presets': _presets_labeled(step)} for step in steps]
    quality = [{'step': k + 1, 'operation': step['operation'], **entry}
               for k, step in enumerate(steps) for entry in step.get('quality', ())]
    presets = [{'step': k + 1, 'operation': step['operation'], **entry}
               for k, step in enumerate(steps) for entry in step.get('presets', ())]
    inputs = []
    roles = roles_of(record, record.specification['name']) | _no_data(record)
    for name, sha256 in record.inputs().items():
        source, read = life.get((name, sha256), {}), reads[name, sha256]
        said = {**source, **read}
        # a source of another event of the life is of the class the step says that event gave it
        said['class'] = said.get('class') or next((
            entry['class'] for entry in quality if entry['record'] == name and entry.get('class')
        ), None) or (None if name in roles else 'model' if said.get('predicted')
                     else 'field' if name in mapped else None)
        obj = (objects or {}).get(record.aliases.get(name, name))
        same = obj is not None and content_hash(obj) == sha256
        shares = [entry['share_used'] for entry in quality
                  if entry['record'] == name and entry.get('share_used') is not None]
        inputs.append({
            'name': name, 'class': said['class'],
            'label': SIM if name in marks['simulated']['in'] else said.get('label'),
            'sha256': sha256, 'role': roles.get(name) or (
                'frequency response' if isinstance(obj, Frf) else None),
            **{key: listed.get((name, sha256), {}).get(key)
               for key in ('unit', 'weight', 'uncertainty_db')},
            'applied': _applied_to(quality, name),
            'applied_through': _applied_through(steps, quality, name),
            'inherited': _is('inherited', said), 'predicted': _is('predicted', said),
            'mapped': by_a_map((said.get('mapped') or {}).get('reached')
                               or (how_mapped(obj) if same else '')),
            # at the system's gauges as it is read, and at the component in what the test is made from
            'mapped_after': name in mapped,
            'share_used': min(shares, default=None), 'as_recorded': same,
            'files': _files(objects, record.aliases.get(name, name)) if same else [],
            **(_measure(obj) if same else {})})

    stages: dict[str, list[dict[str, Any]]] = {stage: [] for stage in STAGES}
    choices, defaults = [], []
    for k, step in enumerate(steps):
        stages[step['stage']].append({
            'step': k + 1, 'operation': step['operation'], 'params': step['params'],
            'by_hand': bool(step.get('by_hand')), 'recorded_by': step.get('recorded_by'),
            'references': list(step.get('references', ())),
            'read': [entry['name'] for entry in step['reads']],
            'made': [entry['name'] for entry in step['produced']], 'note': step['note'],
            'linked': [entry['name'] for entry in step.get('linked', ())]})
        for name, value in step['params'].items():
            chosen = step['chosen'][name]
            entry = {'step': k + 1, 'operation': step['operation'], 'param': name,
                     'value': value, **chosen}
            (defaults if chosen['by'] == 'default' else choices).append(entry)

    unlabeled = [each['name'] for each in inputs if each['label'] not in (SIM, HARDWARE)
                 and not _without_data(record, each)]
    # it was issued, or it would have no report
    without = ['Check' if stage == 'check_issue' else STAGE_WORDS[stage] for stage in STAGES
               if not stages[stage] and stage != 'sources']
    limits = [f'No step was recorded of: {", ".join(without)}.'] if without else []

    def listed_names(held: Sequence[str]) -> str:
        return ', '.join(map(_said, held))

    if unlabeled:
        limits.append(f'Whether {listed_names(unlabeled)} {"is" if len(unlabeled) == 1 else "are"} '
                      'measured or simulated is not recorded.')
    names = {name for name, _sha256 in listed}
    apart = [each['name'] for each in inputs
             if held and each['name'] not in names and not each['role']]
    if apart:
        limits.append(f'Read, and not listed as a source of the event: {listed_names(apart)}.')
    other = [each['name'] for each in inputs
             if each['name'] in names and (each['name'], each['sha256']) not in listed]
    if other:
        limits.append('Read with another content than the source the event lists under that name: '
                      f'{listed_names(other)}.')
    if objects is not None and (changed := [
            each['name'] for each in inputs if not each['as_recorded']
            and record.aliases.get(each['name'], each['name']) in objects]):
        limits.append(f'Changed in the project since the issue: {listed_names(changed)}.')
    unsaid = [str(k + 1) for k, step in enumerate(steps) if not step['reads']]
    if unsaid:
        limits.append(f'What it read is not recorded for step{"s" * (len(unsaid) != 1)} '
                      f'{", ".join(unsaid)}.')
    # what any step read, of this derivation or of one it rests on: made here or listed, it was read
    read = {name for step in steps for entry in step['reads']
            for name in (entry['name'], record.aliases.get(entry['name'], entry['name']))} | {
        name for link in chain for step in link['steps'] for name in step['read']}
    unread = [name for name, _sha256 in listed if name not in read]
    if unread:
        limits.append(f'Listed as a source of the event, and not read: {listed_names(unread)}.')
    limits += _unchecked(inputs, quality, stages)
    # what was found of a step the line does not come from is open for nothing that was issued
    apart_from = _replaced({'title': {'specification': (record.specification or {}).get('name')},
                            'stages': stages})
    accepted = _acceptances_of(record, found, apart_from)
    for each in found:
        if each['step'] in apart_from:
            # nor does an acceptance of it, given for the step or for a revision before, count
            each['accepted'], each['at_issue'] = None, False
    waiting = len(body.open_by_severity(found).get('look', ()))
    if waiting:
        limits.append(f'{count_of(waiting, "finding that needs a look", "findings that need a look")}'
                      f' {"was" if waiting == 1 else "were"} not accepted by anyone: see Findings.')
    by_hand: dict[str, list[str]] = {}
    for k, step in enumerate(steps):
        if step.get('by_hand'):
            by_hand.setdefault(_who(step['recorded_by']), []).append(str(k + 1))
    limits += [f'Step{"s" * (len(of) > 1)} {", ".join(of)} {"were" if len(of) > 1 else "was"} recorded '
               f'by hand, by {who}: no operation did {"them" if len(of) > 1 else "it"} here, and '
               f'a replay cannot do {"them" if len(of) > 1 else "it"} again.'
               for who, of in by_hand.items()]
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
    made_after = [{'name': each['name'], 'step': each['step'] + 1}
                  for each in (record.issued.get(EARLIER) or {}).get(MADE_AFTER, ())]
    if made_after:
        limits.insert(0, 'Issued by choice, and not where the derivation ends. Made after it: '
                         + ', '.join(f'{_said(each["name"])} (step {each["step"]})'
                                     for each in made_after) + '.')
    tailoring = tailoring_of(objects, record) or kinds.tailoring_said(record, objects)
    if tailoring is not None and tailoring['inside'] is not True:
        limits.insert(0, f'{body.prose(tailoring["says"])}.')
    differences = kinds.known_differences(record, objects, inputs, held.get('kind'))
    limits[:0] = map(body.prose, differences)
    before = record.supersedes or {}
    if before.get('intact') is False:
        limits.insert(0, f'Started from revision {before["revision"]} when that record was not as '
                         f'it was issued (it began `{str(before["found"])[:12]}`), by '
                         f'{_who(before["revised_by"])}.')

    return {
        'title': {
            'environment': (environment.title if environment is not None else '')
            or record.environment,
            'event': record.event, 'kind': held.get('kind'),
            'form': _form(held['kind'], (objects or {}).get(record.specification['name']))
            if held.get('kind') else None, 'location': held.get('location', ''),
            'duration_s': held.get('duration_s'), 'occurrences': held.get('occurrences'),
            'specification': record.specification['name'],
            'specification_sha256': record.specification['sha256'],
            'revision': record.revision, 'supersedes': record.supersedes,
            'issued_by': record.issued['by'],
            'issued_at_station': record.issued.get('at_station', ''), 'issued_at': record.issued['at'],
            'made_after': made_after,
            **{mark: marks[mark]['in'] for mark in MARKS}, 'marks': marks,
            'unlabeled': unlabeled, 'intact': record.intact, 'listed': listed_as,
            'called': next((entry['name'] for entry in (
                environment.specifications if environment is not None else ())
                for revision in entry['revisions']
                if revision['record_sha256'] == record.sha256), ''),
            'change': None if objects is None else change_since(objects, record)},
        'chain': chain, 'tailoring': tailoring, 'known_differences': differences,
        'lists': sheet_lists.of(record.issued),
        'inputs': inputs, 'quality': quality, 'findings': found, 'stages': stages,
        'orders': [{'step': k + 1, 'order': order} for k, order in orders_of(steps)],
        **{key: [{'step': each['step'], 'operation': each['operation'],
                  'params': each['params']} for each in stages[stage]]
           for key, stage in (('statistics', 'combine'), ('margin', 'margin_duration'))},
        'environment_choices': on_event, 'presets': presets, 'choices': choices, 'defaults': defaults, 'acceptances': accepted,
        'void': void_acceptances(record),
        'references': list(dict.fromkeys(each for step in steps
                                         for each in (
                                             *step['references'],
                                             *(preset['reference']
                                               for preset in step.get('presets', ()))) if each)),
        'limits': limits,
        'reproduce': {'schema': record.as_dict()['schema'], 'sha256': record.seal,
                      'software': sorted({record.software,
                                          *(step['software'] for step in steps)})}}


def _labeled(value: Any) -> Any:
    """What a step recorded, each preset in it named by the words recorded beside its name."""
    if isinstance(value, Mapping):
        out = {key: _labeled(each) for key, each in value.items()}
        if 'name' in out and out.get(PRESET_LABEL):
            out['name'] = out.pop(PRESET_LABEL)
        return out
    return [_labeled(each) for each in value] if isinstance(value, (list, tuple)) else value


def _presets_labeled(step: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The presets of a step, each margin with the words its quality has beside its name."""
    words = {margin['name']: margin[PRESET_LABEL] for entry in step.get('quality', ())
             for margin in [entry.get(MARGIN)]
             if isinstance(margin, Mapping) and margin.get(PRESET_LABEL)}
    return [{**each, PRESET_LABEL: said} if (said := words.get(
        each['name'].removesuffix(f', {OWN}'))) else dict(each)
        for each in step.get('presets', ())]


def _no_data(record: DerivationRecord) -> dict[str, str]:
    """{name: what it is} of what the steps read that holds no data: a policy, a model of the test
    article, a geometry, a channel table or a region is counted as no source."""
    out = {}
    for step in record.steps:
        for entry in step['reads']:
            held = (record.fingerprint(entry['name'], entry['sha256']) or {}).get('fields', {})
            of = {re.split('[/@]', place)[0] for place in held if place[0] != '@'}
            words = {'policy': 'tailoring policy', 'model': 'article model'}.get(entry.get('param'))
            if words is None and of and of <= {
                    'geometry', 'channel_table', 'tailoring_policy', 'component', 'region',
        'component_map'}:
                words = min(of).replace('_', ' ')
            if words:
                out[entry['name']] = words
    return out


def _amount_of(finding: SpecifyFinding) -> str:
    """How much a finding is of, and against what, in words; '' for one with no size."""
    if finding.measured is None:
        return ''
    said = ' '.join(each for each in (
        digits(finding.measured), pretty_unit(finding.unit or ''), finding.measure) if each)
    return said if finding.limit is None else finding.in_words(
        f'{said}, against {digits(finding.limit)}')


#: a finding's name as text: what it is, the record it is of, and what it does
_FOUND_IN = re.compile(r'(.+?) \((.+?)\)(?:: .*)?')


def _open_finding(each: Mapping[str, Any]) -> dict[str, Any]:
    step, of = each.get('step'), _FOUND_IN.fullmatch(each['finding'])
    return {'step': None if step is None else step + 1, 'operation': None,
            'stage': each.get('stage') or 'sources',
            'severity': each['severity'], 'finding': each['finding'],
            'shown': each['finding'],
            'title': of[1] if of else each['finding'], 'of_record': of[2] if of else '',
            'effect': each.get('effect', ''), 'accepted': each.get('accepted'), 'in_use': None}


def _as_at_issue(record: DerivationRecord, found: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the steps found, with the step and the acceptance the issue had for each. A reduction
    repeats what its screened record holds, and the app, which the issue is of, has that at the
    step that screened it."""
    held = {each['finding']: each for each in (record.issued or {}).get(OPEN_FINDINGS) or ()}
    out = []
    for each in found:
        names = (each['finding'], each.pop('also'))
        its = next((held[name] for name in names if name in held), None)
        if its is not None:
            given = its.get('accepted')
            each = {**each, 'step': each['step'] if its.get('step') is None else its['step'] + 1,
                    'accepted': given and next((
                        whole for whole in reversed(record.acceptances)
                        if (whole['by'], whole['at']) == (given['by'], given['at'])
                        and one_finding(whole, its)), given)}
        out.append(each)
    return out


def _acceptances_of(record: DerivationRecord, found: Sequence[Mapping[str, Any]],
                    apart: Mapping[int, str]) -> list[dict[str, Any]]:
    """The acceptances of a record that are of what this revision holds: not one of a finding only
    of steps it does not come from (`apart`), not one that no longer held (`void_acceptances`), and
    not one that came along from the revision before of a finding nothing here has. Each stays with
    the revision it was given for."""
    held = OPEN_FINDINGS in (record.issued or {})
    void = void_acceptances(record)
    out = []
    for given in record.acceptances:
        if any(one_finding(given, each) and (given['by'], given['at']) == (each['by'], each['at'])
               for each in void):
            continue
        settles = [each['step'] in apart for each in found if each['accepted'] is not None
                   and (each['accepted'].get('finding') or each['finding']) == given['finding']
                   and (each['accepted']['by'], each['accepted']['at']) == (given['by'], given['at'])]
        # a record from before an issue kept its findings cannot say what one without a match is of
        if not all(settles) or not settles and not (held and given.get('carried_from')):
            out.append(given)
    return out


def _open_at_issue(record: DerivationRecord, objects: Mapping[str, Any] | None,
                   steps: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """What was open or accepted at the issue and no step recorded, as the record holds it; what an
    agent chose and the issue approved is said where the choice is. One issued by a version that
    held none: what needs a look, as `core.derivation.open_findings` has it of the
    event as it was issued: a source nobody said the origin of, one with nothing to screen. Only
    these can be open in an issue without a person's acceptance; whatever else is open now came
    to the project after it."""
    by_steps = {name for step in steps for entry in step.get('quality', ())
                for each in entry.get('findings') or ()
                for finding in [SpecifyFinding.from_dict(
                    {**each, 'record_name': each.get('record_name') or entry['record']})]
                for name in (finding.name, named(finding, finding.record_name))}
    if record.issued is not None and OPEN_FINDINGS in record.issued:
        return [_open_finding(each) for each in record.issued[OPEN_FINDINGS]
                if each['finding'] not in by_steps and 'approved_by' not in each]
    held = record.event_held
    if held is None:
        return []
    assert record.specification is not None
    before = DerivationRecord.from_json(canonical({**record.as_dict(), 'issued': None}))
    life = Environment(record.environment)
    life.events = [copy.deepcopy(held)]
    return [_open_finding({'step': each.step, 'stage': each.stage, 'severity': each.severity,
                           'finding': each.finding, 'effect': each.effect})
            for each in open_findings(objects or {}, before, life, held,
                                      record.specification['name'])
            if each.severity == 'look' and each.finding not in by_steps]


def _unchecked(inputs: list[dict[str, Any]], quality: list[dict[str, Any]],
               stages: Mapping[str, list[dict[str, Any]]]) -> list[str]:
    """What the record and the project show was not checked, a sentence each."""
    def names(held: list[str]) -> str:
        return ', '.join(map(_said, held))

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
                   f'recorded for step{"s" * (len(blind) != 1)} {", ".join(blind)}.')
    partly = list(dict.fromkeys(entry['record'] for entry in quality
                                if any((entry.get('bands_not_valid') or {}).values())))
    if partly:
        out.append(f'Some bands are not valid, and Data Quality says which: {names(partly)}.')
    return out


def _of_density(unit: str, dimension: str) -> str:
    """The unit an autospectrum's levels are in. `Psd` names a density by its channel's unit,
    `g`, and a level read in that is wrong in number and in name; one already spelled as a
    density, `g**2/Hz`, is as it is."""
    base = re.fullmatch(r'(\w+)\*\*2/frequency', dimension)
    if base is None or dimension_of(unit) != base.group(1):
        return unit
    return f'({unit})**2/Hz' if re.search(r'[*/]', unit) else f'{unit}**2/Hz'


class _Words(str):
    """A cell already in words or numbers, which no person named."""

    __slots__ = ()


class _AsShown:
    """In place of a unit system, for a page: values stay in SI and are put in the units the
    project is shown in when the page is drawn (`report.shown`)."""

    @staticmethod
    def from_si(values: Any, _dimension: str) -> Any:
        return values

    @staticmethod
    def label_text(dimension: str) -> str:
        return shown.unit(dimension)


AS_SHOWN = _AsShown()
#: the units a page's numbers are put in; None for those a specification was written in
Units = UnitSystem | _AsShown | None


def _number(value: Any, dimension: str, unit_system: Units) -> float:
    """A level as a cell of a table has it."""
    if unit_system is not AS_SHOWN:
        return float(value)
    return shown.Figures(value) if dimension == UNKNOWN else shown.Level(value, dimension)


def _own(values: Any, dimension: str, unit: str | None, unit_system: Units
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
    unit = _of_density(unit, dimension)
    # a unit is checked against a single tag only: an expression of tags has none to check
    tag = None if re.search(r'[*/]', dimension) else dimension
    return from_si(values, unit, tag), pretty_unit(unit)


def _turning(curve: tuple[Any, ...], points: Sequence[Mapping[str, Any]]) -> tuple[Any, ...]:
    """A curve of `_table` at the points its lines turn at: the breakpoints a step recorded for it
    where it is those, else the points of its own grid."""
    channel, x, level, bounds, *its = curve
    x = np.asarray(x, float)
    values = np.abs(np.array([level, *bounds.values()], float))
    own = [each for each in points if each.get('channel') in (None, '', channel)]
    held = kinds.defining(x, values, own)
    if held is None:
        kept = kinds.corners(x, values)
        held = x[kept], values[:, kept]
    at, turned = held
    # and either side of where a limit changes its band, which is not to be drawn as a slope from
    # one point to the next
    with np.errstate(divide='ignore', invalid='ignore'):
        edges = {k + side for limit in values[1:]
                 for k in kinds.band_edges(20.0 * np.log10(limit / values[0])) for side in (0, 1)}
    more = [k for k in sorted(edges) if not np.any(np.isclose(at, x[k], rtol=1e-6))]
    if more:
        at, turned = np.append(at, x[more]), np.hstack([turned, values[:, more]])
        order = np.argsort(at)
        at, turned = at[order], turned[:, order]
    level, *others = turned
    return (channel, at, level, dict(zip(bounds, others, strict=True)), *its)


def _curves(spec: Any, breakpoints: Sequence[Mapping[str, Any]]
            ) -> tuple[list[tuple[str, Any, Any, dict[str, Any], str, str | None]], int]:
    """(what it is of, frequencies, levels, limits, dimension, unit), a curve each, of a
    specification's levels at the points a page or a file lists, and how many cross terms are not
    among them."""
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
        crossed = len(_crossed(spec))
        curves = [(spec.response_dof[k], spec.abscissa, np.real(spec.ordinate[k]),
                   {name: values[k] for name, values in getattr(spec, 'limits', {}).items()},
                   spec.ordinate_dim[k], spec.ordinate_unit[k]) for k in own]
    if isinstance(spec, Srs) or (isinstance(spec, SineSweepSpecification) and all(
            np.all(np.diff(tone.frequency) > 0.0) for tone in spec.tones)):
        # a shock or a sweep is set up from the points its lines turn at, and not from every line
        # of its grid
        curves = [_turning(curve, breakpoints) for curve in curves]
    if isinstance(spec, SineSweepSpecification):
        curves = [_once(curve) for curve in curves]
    return curves, crossed


def _once(curve: tuple[str, Any, Any, dict[str, Any], str, str | None]
          ) -> tuple[str, Any, Any, dict[str, Any], str, str | None]:
    """A tone held at one frequency and level, which is recorded by its two ends, as one point."""
    of, frequency, level, limits, dimension, unit = curve
    if len(frequency) < 2 or any(np.ptp(np.asarray(each, float)) > 1e-3 * np.max(np.abs(each))
                                 for each in (frequency, level, *limits.values())):
        return curve
    return (of, frequency[:1], level[:1], {name: each[:1] for name, each in limits.items()},
            dimension, unit)


def own_points(spec: Any, breakpoints: Sequence[Mapping[str, Any]] = ()
               ) -> Iterator[tuple[str, str, np.ndarray, np.ndarray, dict[str, np.ndarray]]]:
    """(channel, unit, frequencies, levels, limits) of each channel of a specification, in the unit
    its levels were written in."""
    for channel, frequency, level, bounds, dimension, unit in _curves(spec, breakpoints)[0]:
        levels, said = _own(level, dimension, unit, None)
        yield channel, said, np.asarray(frequency, dtype=np.float64), levels, {
            name: _own(values, dimension, unit, None)[0] for name, values in bounds.items()}


def _table(spec: Any, unit_system: Units, most: int | None,
           breakpoints: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """A specification's points for one page: `columns`, `rows` and `why`, which says why there
    are no rows where there are none: more than `most`, None for no most. Channels held to the same
    levels share their rows."""
    if isinstance(spec, TransientSpecification):
        return {'columns': [], 'rows': [], 'why': 'A waveform has no table: the plot shows it.'}
    curves, crossed = _curves(spec, breakpoints)
    held: dict[Any, list[Any]] = {}
    limits = [name for name in LIMIT_WORDS if any(name in curve[3] for curve in curves)]
    for channel, frequency, level, bounds, dimension, own_unit in curves:
        levels, unit = _own(level, dimension, own_unit, unit_system)
        columns = [levels]
        columns += [_own(bounds[name], dimension, own_unit, unit_system)[0] if name in bounds
                    else np.full(len(frequency), np.nan) for name in limits]
        points = np.column_stack([np.asarray(frequency, dtype=np.float64), *columns])
        held.setdefault((points.tobytes(), unit), [[], points, unit, dimension])[0].append(channel)
    rows = [[', '.join(channels), float(point[0]), _number(point[1], dimension, unit_system), unit,
             *(None if np.isnan(value) else _number(value, dimension, unit_system)
               for value in point[2:])]
            for channels, points, unit, dimension in held.values() for point in points]
    out = {'columns': ['Channel', 'Frequency (Hz)', 'Level', 'Unit',
                       *(LIMIT_WORDS[name] for name in limits)], 'rows': rows, 'why': ''}
    if most is not None and len(rows) > most:
        out.update(rows=[], why=f'Its {count_of(len(rows), "point", verb="are")} more than a page holds (at most '
                                f'{most}): the plot shows them and ' + (
                                    'the table file of the derivation report has them.'
                                    if len(rows) > points_file.PRINTED else
                                    'the derivation report lists them.'))
    # one with a table of its pairs has them there
    if crossed and not (isinstance(spec, Psd) and _crossed(spec)):
        said = ('1 cross term between channels is' if crossed == 1
                else f'{crossed} cross terms between channels are')
        out['why'] = f'{out["why"]} {said} not in the table.'.strip()
    return out


def _root(unit: str) -> str:
    """The unit an autospectrum's rms is in: `g` of `g**2/Hz`, `m/s**2` of
    `(m/s**2)**2/Hz`; '' for a spelling that is neither."""
    found = re.fullmatch(r'\(?(.+?)\)?\*\*2/Hz', unit or '')
    return found.group(1) if found else ''


def _numbers(value: float, places: int = 4) -> str:
    return figures(value) if places == FIGURES else f'{value:.{places}g}'


def _specified(spec: Any, tones: SineSweepSpecification | None,
               unit_system: Units) -> dict[str, Any]:
    """What a specification is besides its table: `said`, a line each, and `tables`, each with
    a `title`, `columns` and `rows`, in the same units as the table."""
    said: list[str] = []
    tables: list[dict[str, Any]] = []
    if isinstance(spec, SineSweepSpecification):
        if _held_still(spec):
            tables.append(_tones_at(spec, unit_system))
        tables.append(_with_rates(_tone_table(spec, unit_system)))
        said = _tone_phases(spec)
    elif isinstance(spec, TransientSpecification):
        said, tables = _waveform(spec, unit_system)
    elif isinstance(spec, Srs):
        said.append(f'Shock response spectrum at Q {spec.q:g}, {spec.kind}')
    elif isinstance(spec, Psd):
        said, tables = _density(spec, unit_system, tones)
        if tones is not None:
            if _held_still(tones):
                tables.insert(0, _tones_at(tones, unit_system))
            tables.append({**_with_rates(_tone_table(tones, unit_system)),
                           'title': 'Tones Beside the Random'})
            said = [*said, *_tone_phases(tones)]
    return {'said': said, 'tables': tables}


def _with_rates(table: dict[str, Any]) -> dict[str, Any]:
    """A table of tones with the line that says how each is swept or held, and for how long."""
    rows = [dict(zip(table['columns'], row, strict=True)) for row in table['rows']]
    return {**table, **_in_a_line('Rates', list(dict.fromkeys(
        f'{each["Tone"]}, {each["Rate"]} for {lasting(each["Lasts (s)"])}' for each in rows
        if {'Tone', 'Rate', 'Lasts (s)'} <= set(each))))}


def _in_a_line(name: str, said: Sequence[str]) -> dict[str, Any]:
    """What an entry of the sheet says for a short table the page has no room for."""
    return {'line': (name, '; '.join(said))} if 0 < len(said) <= IN_A_LINE else {}


def _tone_phases(spec: SineSweepSpecification) -> list[str]:
    """Each tone's phase between its controls, a line each, where the sines say what it rests on."""
    told, out = phases_told(spec), []
    for tone in spec.tones:
        if tone.name not in told:
            continue
        where, first = told[tone.name], spec.response_dof[0]
        angles = ', '.join(f'{dof} {angle:.0f}°' for dof, angle in zip(
            spec.response_dof[1:], np.degrees(tone.phase[0, 1:]) + 0.0, strict=True))
        if _held_still(spec):               # the table of the tones has the angles
            out.append(f'{tone.name}, phase between controls: ' + (
                'in phase, assumed' if where is None else f'measured in {where}'))
            continue
        out.append(f'{tone.name}, phase between controls: ' + (
            'in phase, assumed' if where is None else
            f'{angles} from {first}, measured in {where}'))
    return out


def _held_still(spec: SineSweepSpecification) -> bool:
    """Whether every tone is one level and one phase at a frequency, or over a few hertz."""
    return bool(spec.tones) and all(
        float(np.max(tone.frequency)) <= NARROW * float(np.min(tone.frequency))
        and np.all(np.ptp(tone.amplitude, axis=0) <= 1e-9 * np.max(tone.amplitude))
        and np.all(np.ptp(tone.phase, axis=0) <= 1e-9) for tone in spec.tones)


def _tones_at(spec: SineSweepSpecification, unit_system: Units) -> dict[str, Any]:
    """The frequency of each tone, and its peak and its phase at each control: the fewer of the two
    across the page. A phase is from the first control, so that control's is zero."""
    dimension = spec.ordinate_dim if spec.ordinate_unit is not None else UNKNOWN
    names, unit = [str(dof) for dof in spec.response_dof], ''
    cells: list[list[_Words]] = []
    called: list[_Words] = []
    for tone in spec.tones:
        low, high = float(np.min(tone.frequency)), float(np.max(tone.frequency))
        called.append(_Words(f'{body.prose(tone.name)}, ' + (
            f'{figures(low)} Hz' if high - low <= 1e-4 * low else
            f'{figures(low)} to {figures(high)} Hz')))
        levels, unit = _own(tone.amplitude[0], dimension, spec.ordinate_unit, unit_system)
        turns = np.degrees(tone.phase[0] - tone.phase[0, 0])
        turns = (turns + 180.0) % 360.0 - 180.0
        cells.append([_Words(f'{_number(level, dimension, unit_system)}'
                             if unit_system is AS_SHOWN else figures(float(level)))
                      if len(names) == 1 else
                      _Words((f'{_number(level, dimension, unit_system)}'
                              if unit_system is AS_SHOWN else figures(float(level)))
                             + f', {turn + 0.0:.1f}°')
                      for level, turn in zip(levels, turns, strict=True)])
    what = f'peak{f" ({unit})" if unit else ""}' + (', phase' if len(names) > 1 else '')
    if len(called) <= len(names):
        rows = [[name, *(line[k] for line in cells)] for k, name in enumerate(names)]
        return {'title': TONES_AT, 'columns': ['Control', *(f'{tone}: {what}' for tone in called)],
                'rows': rows}
    return {'title': TONES_AT, 'columns': ['Tone', *(f'{name}: {what}' for name in names)],
            'rows': [[tone, *line] for tone, line in zip(called, cells, strict=True)]}


def _levels_at(spec: Psd, unit_system: Units, floor: bool = False) -> dict[str, Any] | None:
    """What each control of a matrix is held to where a page has no room for its points: its
    overall rms, and its highest level with the frequency it is at. `floor` where tones go beside it."""
    from ..core.compliance import specification_rms

    lines = []
    for k in range(spec.num_records):
        of = {'acceleration**2/frequency': 'acceleration',
              'angular_acceleration**2/frequency': 'angular_acceleration'}.get(
                  str(spec.ordinate_dim[k]))
        if not autospectrum(spec, k) or of is None:
            continue
        level = np.real(spec.ordinate[k])
        top = int(np.argmax(level))
        out = [str(spec.response_dof[k])]
        for size, dimension, unit in (
                (specification_rms(spec, k), of,
                 _root(_of_density(spec.ordinate_unit[k] or '', spec.ordinate_dim[k]))),
                (level[top], spec.ordinate_dim[k], spec.ordinate_unit[k])):
            value, words = _own(size, dimension, unit, unit_system)
            out.append(_Words(shown.held(float(value), dimension, full=True)
                              if unit_system is AS_SHOWN else f'{figures(float(value))} {words}'))
        lines.append([*out, float(spec.abscissa[top])])
    if len(lines) < 2 or len(lines) > LEVELS_DOWN * LEVELS_ACROSS * 2:
        return None
    across = min(math.ceil(len(lines) / LEVELS_DOWN), LEVELS_ACROSS)
    down = math.ceil(len(lines) / across)
    heads = ['Control', f'{"Floor" if floor else "Overall"} rms', 'Highest level', 'At (Hz)']
    return {'title': LEVELS_AT, 'columns': [each for k in range(across)
                                            for each in ([''] if k else []) + heads],
            'rows': [[each for k in range(across) for each in ([None] if k else []) + (
                lines[at + k * down] if at + k * down < len(lines) else [None] * len(heads))]
                for at in range(down)]}


def _tone_table(spec: SineSweepSpecification, unit_system: Units) -> dict[str, Any]:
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
                             *(_number(level, dimension, unit_system) for level in levels), unit])
    return {'title': 'Tones', 'columns': ['Tone', 'Channel', 'From (Hz)', 'To (Hz)', 'Rate',
                                          'Lasts (s)', 'Peak at start', 'Peak at end', 'Unit'],
            'rows': rows}


def _waveform(spec: TransientSpecification, unit_system: Units
              ) -> tuple[list[str], list[dict[str, Any]]]:
    from ..core.stroke import read_stroke

    samples = len(spec.abscissa)
    length = float(spec.abscissa[-1] - spec.abscissa[0])
    try:
        rate = f'{spec.sample_rate:g} samples/s'
    except ValueError:
        rate = 'not evenly sampled'
    said = [f'A time history of {count_of(samples, "sample")}, {lasting_whole(length)} long, {rate}']
    rows = []
    moves = False
    for k, name in enumerate(spec.response_dof):
        level, unit = _own(np.max(np.abs(spec.ordinate[k])), spec.ordinate_dim[k],
                           spec.ordinate_unit[k], unit_system)
        row: list[Any] = [name, _number(level, spec.ordinate_dim[k], unit_system), unit]
        try:
            reading = read_stroke(spec, k)
        except ValueError:                      # not an acceleration in declared units
            rows.append([*row, None, '', None, ''])
            continue
        moves = True
        for value, dimension in ((reading.peak_velocity, 'velocity'),
                                 (max(reading.travel_down, reading.travel_up), 'length')):
            moved, its = _own(value, dimension, None, unit_system)
            row += [_number(moved, dimension, unit_system), its]
        rows.append(row)
    columns = ['Channel', 'Peak', 'Unit', 'Peak velocity', 'Velocity unit', 'Peak displacement',
               'Displacement unit']
    if moves:
        said.append('The velocity and the displacement are integrated from rest with nothing '
                    'removed')
    else:                                       # a drive has neither
        columns, rows = columns[:3], [row[:3] for row in rows]
    return said, [{'title': 'Peaks', 'columns': columns, 'rows': rows}]


def _tones_square(spec: Any, tones: SineSweepSpecification | None, dof: str) -> float:
    """The mean square of everything that stands over a floor at a channel, SI: half the square of
    each tone's largest peak, and the added level of each narrowband over its band."""
    out = 0.0
    if tones is not None and dof in tones.response_dof:
        k = list(tones.response_dof).index(dof)
        out += sum(float(np.max(tone.amplitude[:, k])) ** 2 / 2.0 for tone in tones.tones)
    for band in getattr(spec, 'narrowbands', ()) or ():
        low, high = band.edges()
        out += float(np.max(band.level)) * float(high - low)
    return out


#: how the table of the pairs is read, for a page that has it
OF_A_PHASE = ('The phase of a pair is how far its second channel leads its first; below zero, the '
              'second lags')
#: the most levels each said with the unit; of more in one unit, it is said once
UNITS_SAID = 4


def _density(spec: Psd, unit_system: Units, tones: SineSweepSpecification | None = None
             ) -> tuple[list[str], list[dict[str, Any]]]:
    from ..core.compliance import specification_rms

    said, tables = [], []
    own = {k for k in range(spec.num_records) if autospectrum(spec, k)}
    level = []
    #: the name, the rms and its unit of each with nothing over its floor
    plain: list[tuple[str, float, str, str]] = []
    for k in sorted(own):
        dimension = {'acceleration**2/frequency': 'acceleration',
                     'angular_acceleration**2/frequency': 'angular_acceleration'}.get(
                         str(spec.ordinate_dim[k]))
        if dimension is None:
            continue
        unit = _root(_of_density(spec.ordinate_unit[k] or '', spec.ordinate_dim[k]))
        floor, over = specification_rms(spec, k), _tones_square(spec, tones, str(spec.response_dof[k]))

        def shown_as(size: float, unit: str = unit, dimension: str = dimension) -> str:
            value, words = _own(size, dimension, unit, unit_system)
            return shown.held(float(value), dimension, full=True) if unit_system is AS_SHOWN \
                else f'{_numbers(float(value))} {words}'

        if not over:
            plain.append((str(spec.response_dof[k]), floor, dimension, unit))
        # what each number covers, where something stands on the floor
        level.append(f'{spec.response_dof[k]} {shown_as(floor)}' if not over else
                     (f'{spec.response_dof[k]} {shown_as(floor)} the floor alone, '
                      f'{shown_as(math.sqrt(over))} the tones and narrowbands, '
                      f'{shown_as(math.sqrt(floor ** 2 + over))} together'))
    if len(level) > UNITS_SAID and len(plain) == len(level) \
            and len({(dimension, unit) for _name, _size, dimension, unit in plain}) == 1:
        # many in one unit, which is said once
        _name, _size, dimension, unit = plain[0]
        numbers = ', '.join(
            f'{name} ' + (shown.held(float(size), dimension, 'value', full=True)
                          if unit_system is AS_SHOWN else
                          _numbers(float(_own(size, dimension, unit, unit_system)[0])))
            for name, size, _dimension, _unit in plain)
        said.append(f'Overall rms: {numbers}, all in ' + (
            shown.unit(dimension) if unit_system is AS_SHOWN
            else _own(0.0, dimension, unit, unit_system)[1]))
    elif level:
        said.append(f'Overall rms: {("; " if tones is not None else ", ").join(level)}')
    bands = tuple(getattr(spec, 'narrowbands', ()) or ())
    if bands:
        first = min(own, default=0)
        rows = []
        for band in bands:
            low, high = band.edges()
            value, unit = _own(band.level, spec.ordinate_dim[first], spec.ordinate_unit[first],
                               unit_system)
            sweep = '' if band.sweep_to is None else (
                f'to {hertz(band.sweep_to)} and back at {band.rate:g} '
                + ('Hz/s' if band.mode == LINEAR else 'octaves/min'))
            rows.append([band.name, float(low), float(high),
                         _number(value, spec.ordinate_dim[first], unit_system), unit, sweep,
                         band.tolerance_db])
        columns = ['Band', 'From (Hz)', 'To (Hz)', 'Added', 'Unit', 'Sweeps', 'Tolerance (dB)']
        # a column nothing is in is left out
        filled = [k for k in range(len(columns)) if any(row[k] not in (None, '') for row in rows)]
        tables.append({'title': 'Narrowbands Over the Floor',
                       **_in_a_line('Narrowbands', [
                           f'{row[1]:.4g} to {row[2]:.4g} Hz, '
                           f'{shown.held(float(band.level), spec.ordinate_dim[first], full=True)} '
                           'over the floor' + (f', {row[5]}' if row[5] else '')
                           for row, band in zip(rows, bands, strict=True)]),
                       'columns': [columns[k] for k in filled],
                       'rows': [[row[k] for k in filled] for row in rows]})
        if getattr(spec, 'tone_exclusion', None):
            said.append(f'The floor is not judged within {hertz(spec.tone_exclusion)} of a tone')
    if crossed := _crossed(spec):
        tables.append(_pairs(spec, own, crossed))
        said.append(OF_A_PHASE)
    return said, tables


def _rms_ends(spec: Psd, tones: SineSweepSpecification | None, unit_system: Units,
              rest: str | None = None) -> str:
    """The least and the most of the overall rms of a specification's many channels, and where the
    `rest` of them are."""
    from ..core.compliance import specification_rms

    held = sorted((math.sqrt(specification_rms(spec, k) ** 2
                             + _tones_square(spec, tones, str(spec.response_dof[k]))), k)
                  for k in range(spec.num_records) if autospectrum(spec, k)
                  and spec.ordinate_dim[k] == 'acceleration**2/frequency')

    def said(level: float, k: int) -> str:
        value, words = _own(level, 'acceleration', _root(_of_density(
            spec.ordinate_unit[k] or '', spec.ordinate_dim[k])), unit_system)
        return (shown.held(float(value), 'acceleration', full=True) if unit_system is AS_SHOWN
                else f'{_numbers(float(value))} {words}') + f' at {spec.response_dof[k]}'

    if rest is None:
        rest = f', of {count_of(len(held), "channel")}, each in the derivation report'
    return f'Overall rms: {said(*held[0])} to {said(*held[-1])}{rest}'


def _crossed(spec: Any) -> list[int]:
    """The records of a density between two channels, one to a pair: a matrix stored whole has
    each twice, one the conjugate of the other."""
    held: dict[frozenset[str], int] = {}
    for k in range(spec.num_records if isinstance(spec, Psd) else 0):
        if not autospectrum(spec, k):
            held.setdefault(frozenset((str(spec.response_dof[k]), str(spec.reference_dof[k]))), k)
    return list(held.values())


def _pairs(spec: Psd, own: set[int], crossed: list[int]) -> dict[str, Any]:
    """The coherence and the phase of each pair of channels: the least and the most coherence over
    the lines written, and the phase as its middle, within half a turn either way, with how far
    either side of that it goes. A pair that is zero at every line has no phase, and one that
    goes further than `ONE_PHASE` has no one phase to say."""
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
            off = np.degrees(np.angle(there * np.exp(-1j * middle)))
            centered = np.degrees(middle) + (off.min() + off.max()) / 2.0
            row[3:5] = (float((centered + 180.0) % 360.0 - 180.0),
                        float(max(off.max() - off.min(), 0.0) / 2.0))
            # half a turn is written as itself, and a hair of rounding as no change
            row[3] = 180.0 if row[3] < -179.9995 else round(row[3], 9)
            row[4] = round(row[4], 9)
            if row[4] > ONE_PHASE:
                row[3:5] = None, None
        rows.append(row)
    return {'title': BETWEEN, 'columns': [
        'Pair', 'Least coherence', 'Most coherence', 'Phase (degrees)',
        'Give or take (degrees)'], 'rows': rows}


def _panels(spec: Any) -> list[dict[str, Any]]:
    """The curves a specification's plots are of, a channel's to an entry, as a
    plot block's `panels` names them. The cross terms of a matrix are not among them."""
    if isinstance(spec, SineSweepSpecification):
        # every tone of a channel on one plot
        return [{'record': k, 'label': str(dof)} for k, dof in enumerate(spec.response_dof)]
    if not isinstance(spec, DataArray):
        return []
    return [{'record': k, 'label': str(spec.response_dof[k])} for k in range(spec.num_records)
            if not isinstance(spec, Psd) or autospectrum(spec, k)]


def _between(spec: Any, specified: Mapping[str, Any]) -> dict[str, Any] | None:
    """How many pairs of a matrix's channels have a cross term, of how many there are and how many
    are written, and the least and the most coherence among them; None for one channel or a kind
    with none. A pair written as zero at every line has none."""
    channels = len(_panels(spec)) if isinstance(spec, Psd) else 0
    if channels < 2:
        return None
    pairs = next((each['rows'] for each in specified['tables']
                  if each['title'] == BETWEEN), [])
    written, pairs = len(pairs), [row for row in pairs if row[2] is None or row[2] > 0.0]
    return {'channels': channels, 'pairs': len(pairs), 'written': written,
            'of': channels * (channels - 1) // 2,
            'least': min((row[1] for row in pairs if row[1] is not None), default=None),
            'most': max((row[2] for row in pairs if row[2] is not None), default=None),
            'records': _crossed(spec)}


@with_names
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
        entry), `facts` (what the printed page says beside its table: a
        heading and a line each, `sheet_facts`), `presets`, `duration_s`, `occurrences`, `sha256` (the
        record's), `specification_sha256`, and `marks`, which say whether
        simulated data, inherited tables or model predictions are in it, or
        that this is not recorded.
    """
    return _sheet_of(content(record, environment, objects), record, objects,
                     unit_system, rows)


def _sheet_of(held: Mapping[str, Any], record: DerivationRecord,
              objects: Mapping[str, Any] | None, unit_system: Units,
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

    beside = tones = None
    if same and objects is not None and isinstance(spec, Psd):
        from ..io.seeds import tones_of

        # by the name and the content the record holds them with
        tones = tones_of(objects, record)
        beside = objects[tones] if tones else None
    specified = _specified(spec, beside, unit_system) if same else {'said': [], 'tables': []}
    if same and title['kind'] == 'random_and_tones' and isinstance(spec, Psd) and beside is None:
        specified['said'].append('The tones that go with it are not in the project as its '
                                 'derivation left them')
    if isinstance(spec, SineSweepSpecification) and kinds.last(held['quality'], 'segments'):
        # one sweep whose segments the sheet says in a line, as they were asked for: the object has
        # dozens, a row each at every channel
        specified['tables'] = []
    between = _between(spec, specified) if same else None
    if same and objects is not None:
        held = {**held, 'chosen_by': kinds.chosen_by(objects, record, title['specification']),
                'tones_chosen_by': kinds.chosen_by(objects, record, tones) if tones else ''}
    more = kinds.kind_facts(held, spec, beside) if same else []
    if same and isinstance(spec, TransientSpecification):
        held = {**held, 'waveform_s': float(spec.abscissa[-1] - spec.abscissa[0])}
    turns = kinds.last(held['quality'], 'breakpoints') or () if isinstance(spec, Srs) else ()
    table = _table(spec, unit_system, rows, turns) if same else {
        'columns': [], 'rows': [],
        'why': 'The specification is not in the project as it was issued.'}
    # the report is the complete record: it lists every point a page has no room for
    listed = _table(spec, unit_system, None, turns) \
        if same and table['columns'] and not table['rows'] else None
    # or, of more than it prints, says which file has them
    kept = points_file.block(spec, turns) \
        if listed and len(listed['rows']) > points_file.PRINTED else None
    # whether its channels have cross terms, for what the sheet says of its coverage
    held = {**held, 'matrix': same and isinstance(spec, Psd) and any(
        not autospectrum(spec, k) for k in range(spec.num_records))}
    # one that states no limits is drawn in the bands the app draws it in
    usual = same and isinstance(spec, Specification) and not spec.has_limits
    page = {
        'usual_limits': usual, 'lists': held['lists'],
        'title': title, 'specified': specified, 'table': table, 'points': listed,
        'points_block': kept,
        'limits_even': _limits_even(spec),
        'plot': {'source': name if same else None, 'beside': tones,
                 'beside_sha256': content_hash(beside) if beside is not None else None,
                 'panels': [*(_panels(spec) if same else []),
                            *({**each, 'beside': True, 'label': f'{each["label"]}, its tones'}
                              for each in (_panels(beside) if beside is not None else []))],
                 'tones': same and isinstance(spec, SineSweepSpecification), 'between': between,
                 'limits': [
            words for words, start in ((f'{pair_word("warning")} limits dashed', 'warning'),
                                       ('abort limits dotted', 'abort'))
            if usual or same and isinstance(spec, (Specification, ShockSpecification))
            and any(spec.limits.get(f'{start}_{side}') is not None
                    for side in ('lower', 'upper'))]},
        'statistic': flat(held['statistics']), 'margin': flat(held['margin']),
        'presets': held['presets'], 'duration_s': title['duration_s'],
        'occurrences': title['occurrences'], 'sha256': held['reproduce']['sha256'],
        'specification_sha256': title['specification_sha256'], 'marks': marks}
    # of many channels the page says the least and the most, and the derivation has each
    said = [
        _rms_ends(spec, beside, unit_system) if each.startswith('Overall rms: ')
        and (each.count(', ') if ', all in ' in each else
             each.count(' g') + each.count('{{si:')) > RMS_NAMED else each
        for each in specified['said']]

    def with_facts(page: dict[str, Any], said: Sequence[str]
                   ) -> tuple[dict[str, Any], list[list[tuple[str, str]]]]:
        # each control's level where there is room for them, else the least and the most
        ends = [_rms_ends(spec, beside, unit_system, '') if each.startswith('Overall rms: ') else each
                for each in said]
        every = [sheet_facts(held, marks[:len(marks) - len(_data(title))], its, most, between,
                             more) for its, most in (*((said, most) for most in SHEET_TEXTS),
                                                     *([(ends, SHEET_TEXTS[-1])]
                                                       if ends != said else []))]
        if unit_system is AS_SHOWN:
            every = [[(name, shown.readings(line)) for name, line in facts] for facts in every]
        return {**page, 'facts': _facts_that_fit(page, every)}, every

    page, every = with_facts(page, said)
    if listed and isinstance(spec, Psd) and (
            levels := _levels_at(spec, unit_system, beside is not None)):
        # what a matrix is held to, of which its sheet has no points, where that costs it nothing
        fuller = with_facts({**page, 'specified': {
            **specified, 'tables': [levels, *specified['tables']]}}, [
                each for each in said if beside is not None
                or not each.startswith('Overall rms: ')])
        now, then = _laid_out(page), _laid_out(fuller[0])
        if (len(now['plots_left']), len(now['tables_left'])) == (
                len(then['plots_left']), len(then['tables_left'])):
            page, every = fuller
    # even limits are a tolerance the page has said, so its table may leave them
    return _with_plot(page, every, _limits_even(spec)) if same else page


def _with_plot(page: dict[str, Any], every: Sequence[list[tuple[str, str]]], even: bool
               ) -> dict[str, Any]:
    """The page with all of its plots and the most of its points there is room for beside them:
    one channel's plot is a small one where a wide one leaves no room for the table, and the table
    leaves out the limits where they are `even`. Of a table that still does not fit, the page has the
    first points and says that it goes on in the derivation report, which has it whole
    (`points`)."""
    laid, one = _laid_out(page), len(page['plot']['panels']) == 1
    if one and laid['plots_left'] and not page['table']['rows']:
        # a waveform has no table, so its plot is all the page shows of it
        small = {**page, 'small': True}
        small['facts'] = _facts_that_fit(small, every)
        return page if _laid_out(small)['plots_left'] else small
    if not page['table']['rows'] or not page['plot']['panels'] or not (
            one and laid['plots_left'] or _points_left(laid) and not laid['plots_left']):
        return page
    tables = [page['table']]
    if even:
        kept = [k for k, name in enumerate(page['table']['columns'])
                if name not in LIMIT_WORDS.values()]
        tables.append({
            'columns': [page['table']['columns'][k] for k in kept],
            'rows': [[row[k] for k in kept] for row in page['table']['rows']],
            'why': f'{page["table"]["why"]} The limits of each point: they are the tolerance '
                   'above, at every frequency.'.lstrip()})
    best = page
    for table in tables:
        best = {**page, 'small': True, 'table': table}
        best['facts'] = _facts_that_fit(best, every)
        laid = _laid_out(best)
        if not laid['plots_left'] and not _points_left(laid):
            return best

    def cut(count: int, facts: list[tuple[str, str]]) -> dict[str, Any]:
        rows = best['table']['rows']
        return {**best, 'facts': facts, 'points': page['table'], 'table': {
            **best['table'], 'rows': rows[:count], 'why': (
                f'{best["table"]["why"]} All but the first {count} of its {len(rows)} points: the '
                'table continues in the derivation report.').strip()}}

    def whole(held: Mapping[str, Any]) -> bool:
        laid = _laid_out(held)
        return not laid['plots_left'] and not _points_left(laid)

    # the entries stay as long as they can be with a table worth starting
    for facts in every:
        low, high = 0, len(best['table']['rows']) - 1
        while low < high:
            middle = (low + high + 1) // 2
            low, high = (middle, high) if whole(cut(middle, facts)) else (low, middle - 1)
        if low >= LEAST_POINTS:
            return cut(low, facts)
    return page


def _points_left(laid: Mapping[str, Any]) -> bool:
    """Whether a page has no room for the table of the points."""
    return any(not heading for heading, _columns, _rows in laid['tables_left'])


def _needed_left(laid: Mapping[str, Any]) -> bool:
    """Whether a page has no room for a table a test cannot be set up without."""
    return any(heading == TONES_AT for heading, _columns, _rows in laid['tables_left'])


def _limits_even(spec: Any) -> bool:
    """Whether each limit of a sweep is as many decibels off its level at every point of it, or
    of a random specification as many at every point of every channel."""
    if isinstance(spec, SineSweepSpecification):
        return all(np.ptp(20.0 * np.log10(held / tone.amplitude)) <= kinds.VARIES_DB
                   for tone in spec.tones for held in tone.limits.values()
                   if np.all(held > 0.0) and np.all(tone.amplitude > 0.0))
    if not isinstance(spec, Specification):
        return False
    own = [k for k in range(spec.num_records) if autospectrum(spec, k)]
    level = np.real(spec.ordinate[own])
    limits = [np.asarray(held)[own] for held in spec.limits.values() if held is not None]
    return bool(limits) and bool(np.all(level > 0.0)) and all(
        np.all(held > 0.0) and np.ptp(10.0 * np.log10(held / level)) <= kinds.VARIES_DB
        for held in limits)


def _rounded(value: Any) -> Any:
    """A value with each of its numbers to six figures; the record has them whole."""
    if isinstance(value, float) and math.isfinite(value):
        return float(f'{value:.6g}')
    if isinstance(value, (list, tuple)):
        return [_rounded(each) for each in value]
    return {name: _rounded(each) for name, each in value.items()} \
        if isinstance(value, Mapping) else value


def _said(value: Any) -> str:
    """A value as a report's text shows it: as code, so nothing in it is read as markup or as
    a reference to fill in, and a number to six figures."""
    value = _rounded(value)
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = ', '.join(text.split('\n'))
    while '{{' in text or '}}' in text:
        text = text.replace('{{', '{ {').replace('}}', '} }')
    return exactly(text) if text.strip() else '(blank)'


def _operation(name: str) -> str:
    """An operation by its title, or by the name recorded where the table has none of it."""
    return labels.title_of(name) or _said(name)


def _settled(found: Mapping[str, Any]) -> str:
    """Who settled a finding, how and when, or that nobody did."""
    accepted, used = found['accepted'], found['in_use']
    if accepted is not None:
        return (f'; accepted by {_said(accepted["by"])}, {when_said(accepted["at"])}'
                + (f', for revision {accepted["carried_from"]}, of the same content'
                   if accepted.get('carried_from') else '')
                + (f': {_said(accepted["text"])}' if accepted.get('text') else ''))
    if used is None:
        return '; not accepted by anyone'
    if used['how'] == 'left out':
        return f'; its record was left out by {_who(used["by"])}, {when_said(used["at"])}'
    return f'; its record is used, accepted by {_said(used["by"])}, {when_said(used["at"])}'


def _who(entry: Mapping[str, Any], brief: bool = False) -> str:
    """Who chose or did something, in words: a person nothing named is said not to be named.
    `brief`, as on the one page, leaves the names to the derivation report."""
    said = 'an agent' if entry['by'] == 'agent' else 'a person' if entry.get('name') else PERSON
    if brief:
        return said
    if entry.get('name'):
        said += f' ({_said(entry["name"])})'
    if entry.get('approved_by'):
        said += f', approved by {_said(entry["approved_by"])}'
    if entry.get('policy'):
        said += f', inside the policy {_said(entry["policy"])}'
    return said


def _applied_to(quality: Sequence[Mapping[str, Any]], name: str) -> list[dict[str, Any]]:
    """What each step that says so did with the weight and the uncertainty stated of an object
    it read."""
    return [{'step': entry['step'], **entry['applied']} for entry in quality
            if entry['record'] == name and isinstance(entry.get('applied'), Mapping)]


def _applied_through(steps: Sequence[Mapping[str, Any]], quality: Sequence[Mapping[str, Any]],
                     name: str) -> list[dict[str, Any]]:
    """What the steps did with the weight and the uncertainty of a source when they read what was
    made of that source and of no other."""
    of = {name: {name}}
    for step in steps:
        came = set().union(*(of.get(entry['name'], {entry['name']}) for entry in step['reads']))
        # a step that makes one thing of each it reads names each after what it is of
        for made in step['produced']:
            its = max((entry['name'] for entry in step['reads']
                       if made['name'].startswith(entry['name'])), key=len, default='')
            of[made['name']] = of.get(its, {its}) if its else came
    return [each for made, sources in of.items() if made != name and sources == {name}
            for each in _applied_to(quality, made)]


def _terms_said(each: Mapping[str, Any]) -> list[str]:
    """A source's weight and adder as the steps that read it applied them, and what the event
    states of it that none of them did."""
    out, applied = [], each['applied']
    for key, usual, words in (('weight', 1.0, 'weight {:g}'),
                              ('uncertainty_db', 0.0, 'uncertainty adder {:g} dB')):
        steps: dict[float, list[str]] = {}
        for entry in applied:
            if entry[key] != usual:
                steps.setdefault(entry[key], []).append(str(entry['step']))
        out += [f'{words.format(value)} applied in step {", ".join(at)}'
                for value, at in steps.items()]
        if not steps and each[key] not in (None, usual):
            made = list(dict.fromkeys(str(entry['step']) for entry in each['applied_through']
                                      if entry[key] == each[key]))
            out.append(f'{words.format(each[key])} stated by the event and not applied to it '
                       + (f'but to what was made of it, in step {", ".join(made)}' if made
                          else 'by any step'))
    return out


def _preset_label(entry: Mapping[str, Any]) -> str | None:
    """A preset in the words its step recorded, or else those of the form as it is now."""
    return entry.get(PRESET_LABEL) or labels.option(entry['operation'], entry['name'])


#: the columns of a specification's tables that are no name a person gave: these are not in code
_IN_WORDS = frozenset(('Unit', 'Velocity unit', 'Displacement unit', 'Rate', 'Sweeps'))


def _preset_said(entry: Mapping[str, Any], most: int) -> str:
    """A preset by its label, or by the name recorded where it has none: as words where it is the
    program's, of a published source or of its own, and as code where a person may have named it."""
    label = _preset_label(entry)
    said = str(label or entry['name']).removesuffix(f', {OWN}')
    known = label or entry['reference'] or said != entry['name']
    return body.prose(said) if known and len(said) <= most else _name_of(said, most)


def _cell(value: Any, column: str = '') -> str:
    """A value in a pipe table, a name as code and what a column of words has as words."""
    if value is None:
        return ''
    if isinstance(value, (shown.InSI, shown.Figures, shown.UnitOf, _Words)):
        return str(value)
    said = f'{value:.4g}' if isinstance(value, float) else '' if not value else \
        body.prose(value) if column in _IN_WORDS else _said(value)
    return said.replace('|', '\\|')


def _pipes(columns: list[str], rows: list[list[Any]]) -> str:
    """Rows as a pipe table, a column of numbers to the right."""
    edge = ['---:' if any(isinstance(row[k], (int, float)) for row in rows) else '---'
            for k in range(len(columns))]
    return '\n'.join(f'| {" | ".join(cells)} |' for cells in (
        columns, edge, *(map(_cell, row, columns) for row in rows)))


#: the controls set side by side in the report's list of points, and the longest name of one there
ACROSS, WIDEST_NAME = 8, 10
#: the content of an object a step wrote in its note, which tells a reader nothing
_CONTENT = re.compile(r',? ?(?:sha256:)?\b[0-9a-f]{64}\b')
#: the most channels whose overall rms a sheet writes out, this project's own choice
RMS_NAMED = 16
#: what a preset with no published source is said to be, and says itself after its name
OWN = "this project's own"
#: how a statistic is recorded, in words; another is printed as it is recorded
STATISTIC_WORDS = {'tolerance': 'Tolerance limit', 'envelope': 'Envelope',
                   'distribution_free': 'Distribution-free limit', 'mean_k': 'Mean plus k sigma',
                   'mean_db': 'Mean plus a margin'}
#: the settings a statistic's source is of, a margin's names, and a time on test's
_OF_STATISTIC = frozenset(('coverage', 'confidence', 'k', 'above_db', 'sigma_db'))
_OF_MARGIN = ('margin_db', 'decibels')
_OF_TIME = ('test_duration', 'test_seconds', 'seconds')
#: every setting of an operation that is the time on test of what it makes: one of an operation
#: added since is not read until it is here, which a test asks of each setting in seconds
TIMES_ON_TEST = frozenset((
    ('project.compress_test', 'test_duration'), ('project.damage_test', 'test_duration'),
    ('project.derive_reference_matrix', 'test_seconds'),
    ('project.derive_table_reference', 'test_seconds'),
    ('project.mixed_specification', 'seconds'),
    ('project.set_test_duration', 'test_duration')))
#: the settings each statistic reads: a step records every one its form has, and only these say
#: how the level was found
_READS_OF_STATISTIC = {
    'tolerance': ('coverage', 'confidence', 'sigma_db'),
    'distribution_free': ('coverage', 'confidence'), 'mean_k': ('k', 'sigma_db'),
    'mean_db': ('above_db',), 'envelope': (),
    # a named pair has its own coverage and confidence, whatever its form has beside it
    **dict.fromkeys(STATISTIC_PRESETS, ('sigma_db',))}
#: the settings each method of `method` leaves unread, though its step records them
_UNREAD_BY_METHOD = {
    'annex': ('statistic', *sorted(_OF_STATISTIC)),
    'limit_rebuild': ('combine_by', 'exponent', 'service_seconds', 'test_seconds', 'margin_db',
                      'lift_cap', 'hold_db', 'level_raise')}
#: what sets a level by a method with no statistic, in words: by the operation (or the method of
#: `method`, whatever the operation), the param that says how the records or the events were
#: combined and what each value of it is. One a step records and nothing here knows is printed as
#: it is recorded, never as one of these
_RECORDS = ('combine_by', {
    'annex': "The records' weighted average, no statistic",
    'damage_weighted': ('A damage-weighted sum over the events, each scaled by its share of the '
                        'life at a fatigue exponent of {exponent}; no statistical limit')})
METHODS: dict[str, tuple[str, dict[str, str]]] = {
    'annex': _RECORDS, 'project.derive_reference_matrix': _RECORDS,
    'project.life_damage': ('together', {
        'series': 'The sum of the damage of the events, no statistic',
        'alternatives': ('The envelope of the damage of the events, of which any one happens, no '
                         'statistic')}),
    'project.damage_test': ('together', {
        'series': ('The spectrum that does the summed damage of the events in the time on test, no '
                   'statistic'),
        'alternatives': ('The spectrum that does the enveloped damage of the events, of which any '
                         'one happens, in the time on test, no statistic')})}


def _method_said(step: Mapping[str, Any]) -> str:
    """The method with no statistic that set a step's level, by what the step recorded and no
    default; '' for a step of no such method."""
    params = step['params']
    held = METHODS.get(step['operation']) or METHODS.get(str(params.get('method')))
    if held is None:
        return ''
    param, words = held
    if not params.get(param):
        return 'How the records were combined is not recorded'
    said = words.get(params[param], f'Combined by {_said(params[param])}')
    exponent = params.get('exponent')
    return said.replace('{exponent}', 'a value not recorded' if exponent is None
                        else _level(exponent, 1.0))


def _read_by(step: Mapping[str, Any]) -> dict[str, Any]:
    """The parameters of a step its method read, of those it records."""
    params = dict(step['params'])
    if not params.get('highest_hz', True):
        params.pop('highest_hz')            # of a shock, and 0 where the record is of none
    for name in _UNREAD_BY_METHOD.get(params.get('method'), ()):
        params.pop(name, None)
    if (reads := _READS_OF_STATISTIC.get(params.get('statistic'))) is not None:
        for name in _OF_STATISTIC.difference(reads):
            params.pop(name, None)
        if not params.get('sigma_db'):
            # zero is a scatter taken from the records and not one stated
            params.pop('sigma_db', None)
    return params


def _form(kind: str, made: Any) -> str:
    """What a specification is, in words: as its event's kind has it, but for the tones or the
    waveform of an event of random and tones issued by themselves."""
    if kind == 'random_and_tones' and isinstance(made, SineSweepSpecification):
        return 'the tones of a mixed environment'
    if isinstance(made, TransientSpecification):
        return 'a time history'
    if isinstance(made, ShockSpecification):
        return 'a shock response spectrum'
    if isinstance(made, SineSweepSpecification):
        return 'a sine sweep'
    return form_of(kind, made)


def _lower(words: str) -> str:
    return words[:1].lower() + words[1:]


def _made_by(steps: Sequence[dict[str, Any]], names: Iterable[str]) -> list[dict[str, Any]]:
    """Of steps in their order, those that made something of these names or what one of them
    read."""
    wanted, found = set(names), []
    for step in reversed(steps):
        if wanted & set(step['made']):
            found.append(step)
            # what a step before made under the same name was replaced by this
            wanted = wanted - set(step['made']) | set(step['read'])
    return found[::-1]


#: the steps that take tones off a record, lay them on a floor, and raise them alone
_LIFT, _LAY = 'project.lift_tones', 'project.mixed_specification'
_ON_TONES = 'project.margin_on_tones'


def _parts_of(held: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """{part: the steps its level came from} of a specification of tones on a floor, whose two
    levels are found and raised apart; the one way there is under '' for any other."""
    led = _led_to(held)
    laid = next((step for step in reversed(led) if step['operation'] == _LAY), None)
    if laid is None:
        return {'': led}
    before = [step for step in led if step['step'] < laid['step']]
    after = [step for step in led if step['step'] > laid['step']]
    given = laid['params']
    floor = [step for step in _made_by(before, [str(given.get('floor') or '')])
             if step['operation'] != _LIFT]
    tones = _made_by(before, [str(given[key]) for key in ('tones', 'narrowbands')
                              if given.get(key)])
    return {'Floor': [*floor, *(step for step in after if step['operation'] != _ON_TONES)],
            'Tones': [*tones, *(step for step in after if step['operation'] == _ON_TONES)]}


def _by_part(held: Mapping[str, Any], said: Any) -> str:
    """What is `said` of the steps of each part of a specification, by its name where it has
    parts."""
    def within(words: str) -> str:
        return _lower(words) if words.startswith(('No ', 'None', 'The ', 'Envelope')) else words

    return '. '.join(f'{part}: {within(said(steps))}' if part else said(steps)
                     for part, steps in _parts_of(held).items())


def _led_to(held: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The steps the specification came from, in their order: each that made it or what one of
    them read. Every step, where none says it made the specification."""
    steps = sorted((step for steps in held['stages'].values() for step in steps),
                   key=lambda step: step['step'])
    return _made_by(steps, [held['title']['specification']]) or steps


def _replaced(held: Mapping[str, Any]) -> dict[int, str]:
    """{step: what became of it} of the steps the specification does not come from: done again by a
    later one, or beside the way to it."""
    steps = sorted((step for steps in held['stages'].values() for step in steps),
                   key=lambda step: step['step'])
    led = {step['step'] for step in _led_to(held)}
    limited = {each['step']: set(each['response_limits']) for each in held.get('quality', ())
               if each.get('response_limits')}
    out = {}
    for k, step in enumerate(steps):
        if step['step'] in led:
            continue
        # limits at other points are beside these, and do not replace them
        points = limited.get(step['step'], set())
        again = next((each['step'] for each in reversed(steps[k + 1:])
                      if each['operation'] == step['operation']
                      and (step['made'] or each['read'] == step['read'])
                      and points <= limited.get(each['step'], points)), None)
        if again is not None:
            out[step['step']] = f'that was done again as step {again}'
        elif points:
            out[step['step']] = body.MADE_LIMITS
        elif step['made']:
            out[step['step']] = 'this specification does not come from'
    return out


def _cross_terms(held: Mapping[str, Any], step: int) -> str:
    """What a step says its cross terms are, '' where it says nothing."""
    return next((str(each['cross_terms']) for each in held['quality']
                 if each['step'] == step and each.get('cross_terms')), '')


def _of_matrix(held: Mapping[str, Any], key: str) -> str:
    """What is said of the specification's matrix under `key`: the `drive_estimate` its cross terms
    rest on, by the step that gave them last, or the `sum_excess` of its events, by the step that
    summed them, which no later step takes back; '' where neither is said."""
    says = {each['step']: str(each[key]['words']) for each in held['quality'] if each.get(key)}
    said = next((says.get(step['step'], '') for step in reversed(_led_to(held))
                 if (step['step'] in says if key == 'sum_excess'
                     else _cross_terms(held, step['step']))), '')
    return said[:1].upper() + said[1:]


def _whole(text: Any, most: int) -> str:
    """A text as the one page gives it: whole up to `most` characters, over as many lines as it
    takes, else its first statements, each of them whole, and where the rest is. Nothing on an
    issued page is cut in the middle."""
    said = ' '.join(str(text).split())
    if shown.length(said) <= most:
        return said
    rest = 'the rest is in the derivation report'
    ends = [found.start() for found in re.finditer(r'(?<=[;.]) ', said)
            if shown.length(said[:found.start()]) + len(rest) + 2 <= most and said[:found.start()].count('`') % 2 == 0]
    if not ends:
        return 'in the derivation report'
    return f'{said[:ends[-1]].rstrip(";.")}; {rest}'


def _family(title: Mapping[str, Any]) -> str:
    """What every revision of a specification is called, where its revision is said beside it: the
    name its environment lists it by. One issued by an earlier version may be called `<name>
    Revision <letter>`. A step names what it makes after the event, and one word at the end of the
    event and the start of the rest, 'Table Table Reference', is said once."""
    name = str(title.get('called') or title['specification']).removesuffix(
        f' Revision {title["revision"]}')
    event = str(title['event'])
    last = event.split(' ')[-1]
    return f'{event}{name[len(event) + 1 + len(last):]}' \
        if last and name.startswith(f'{event} {last} ') else name


def _at_station(title: Mapping[str, Any], most: int | None = None) -> str:
    """Whose station a revision was issued at, where that is another than who issued it."""
    name = title['issued_at_station']
    return f', at the station of {_said(name) if most is None else _name_of(name, most)}' if name else ''


def _name_of(text: Any, most: int) -> str:
    """A name, or a word a person wrote, as code and whole; one longer than `most` is said to be
    in the derivation report, since part of a name is another name."""
    said = ' '.join(str(text).split())
    return _said(said) if len(said) <= most else \
        '(a long name, in the derivation report)'


def _origin(held: Mapping[str, Any], step: int, name: str, sets: Any,
            most: int, said: str | None = None) -> str:
    """Where a setting came from: the preset of its step that sets it, by its reference, else
    who chose it. `said` is what the line has said the setting is: a preset of that name, or one
    with no source, which has only that to say, is not named again."""
    for each in held['presets']:
        if each['step'] == step and set(each.get('sets') or {}) & set(sets):
            came = _whole(each['reference'], most) if each['reference'] else OWN
            if not each['reference']:
                # a value of the project's own stands on who stated it
                came += ''.join(f', chosen by {_who(chosen, brief=True)}'
                                for chosen in held['choices']
                                if (chosen['step'], chosen['param']) == (step, name)
                                and (chosen['by'], chosen.get('name')) != ('person', None))
            if said is not None and (not each['reference'] or each['name'] == said):
                return came
            return f'{_preset_said(each, most)}, {came}'
    for each in (*held['choices'], *held['defaults']):
        if (each['step'], each['param']) == (step, name):
            return ("this project's own default" if each['by'] == 'default'
                    else f'chosen by {_who(each, brief=True)}')
    return 'no source recorded'


def _statistic(held: Mapping[str, Any], most: int = SHEET_TEXTS[0]) -> str:
    """How the level was found, by what the steps that led to it recorded: the last statistic
    used, or the method that has none with the statistic of the levels it went over; and the way
    the cross terms were filled after it. The floor and the tones of one that has both are said
    apart."""
    return _by_part(held, lambda led: _statistic_by(held, led, most))


def _statistic_by(held: Mapping[str, Any], led: Sequence[dict[str, Any]], most: int) -> str:
    out: list[str] = []
    for k, step in reversed(list(enumerate(led))):
        if name := _read_by(step).get('statistic'):
            # an envelope of limits says nothing of how each was found
            under = next((each for each in reversed(led[:k])
                          if _read_by(each).get('statistic') not in (None, 'envelope')),
                         None) if name == 'envelope' else None
            out.append(_statistic_of(held, step, most)
                       + (f'; over levels found as {_statistic_of(held, under, most)}'
                          if under else ''))
            break
        if (one := next((each['one_record'] for each in held.get('quality', ())
                         if each['step'] == step['step'] and each.get('one_record')), None)) \
                and step['params'].get('combine_by') == 'annex':
            # a damage-weighted sum of one event still scales it by its share of the life
            out.append(f'One record, {_name_of(one, most)}: nothing to average')
            break
        if method := _method_said(step):
            under = next((each for each in reversed(led[:k]) if _read_by(each).get('statistic')),
                         None)
            out.append(f'{method}: {_method_from(held, step["step"], most)}'
                       + (f'; over levels found as {_statistic_of(held, under, most)}'
                          if under else ''))
            break
        if step['params'].get('cross') and (filled := _cross_terms(held, step['step'])):
            out.append(f'the cross terms by a fill, no statistic: {_whole(filled, most)}')
    if out:
        said = '; '.join(reversed(out))
        return said[0].upper() + said[1:]
    if any('part_kept_s' in each or 'conditioning' in each for each in held.get('quality', ())
           if each['step'] in {step['step'] for step in led}):
        return 'None: the waveform is of one record'
    if held['stages']['combine']:
        return ('None named; the sources were combined by '
                + _operation(held['stages']['combine'][-1]['operation']))
    return 'No step combined the sources'


def _statistic_of(held: Mapping[str, Any], step: Mapping[str, Any], most: int) -> str:
    """The statistic one step recorded, with its numbers and where it came from."""
    given = _read_by(step)
    name = given['statistic']
    counted = kinds.records_said([each for each in held['quality'] if each['step'] == step['step']],
                                 str(step.get('note') or ''))
    said = (STATISTIC_WORDS.get(name) or labels.option(step['operation'], name, 'statistic')
            or _name_of(name, most))
    if name in ('tolerance', 'distribution_free') and 'coverage' in given:
        said += f' {_level(given["coverage"])} / {_level(given.get("confidence"))}'
    elif name == 'mean_k' and 'k' in given and 'k = ' not in counted:
        said += f', k {_level(given["k"], 1.0)}'
    elif step['operation'] == _LIFT:
        of = [each.get('records') for each in kinds.last(
            [each for each in held['quality'] if each['step'] == step['step']], 'tones') or ()]
        most_read = max((each for each in of if isinstance(each, int)), default=0)
        if most_read == 1:
            said = 'The level read in one record, no statistic'
        elif most_read:
            said += f' ({count_of(most_read, "record")})'
        if step['params'].get('tracked'):
            said += (', of a tone that is followed '
                     + _lower(labels.option(step['operation'], step['params']['tracked'], 'tracked')
                              or str(step['params']['tracked'])))
    elif name == 'mean_db' and 'above_db' in given:
        said += f' of {_level(given["above_db"], 1.0)} dB'
    return (f'{said}{counted}: {_origin(held, step["step"], "statistic", _OF_STATISTIC, most, name)}'
            + _coverage_holds(held, step))


def _coverage_holds(held: Mapping[str, Any], step: Mapping[str, Any]) -> str:
    """What the coverage a step states holds for, where the specification is a matrix: said of a
    limit rebuild as `core.reference_matrix` says it; a limit taken a channel at a time, given
    cross terms after, holds at no combination of the channels."""
    params = step['params']
    if params['statistic'] not in ('tolerance', 'distribution_free') or 'coverage' not in params:
        return ''
    if params.get('method') == 'limit_rebuild' or step['operation'] == 'project.derive_limit_rebuild':
        return f'; {COVERAGE_HOLDS}'
    return ('; the coverage stated holds at each control, one at a time, and not at a combination '
            'of them, and is not a statement about whole flights') if held.get('matrix') else ''


def _method_from(held: Mapping[str, Any], step: int, most: int) -> str:
    """The published outline a step's method follows, or that none is recorded."""
    for each in held['presets']:
        if each['step'] == step and each['reference']:
            return f'{_preset_said(each, most)}, {_whole(each["reference"], most)}'
    return next(('; '.join(_whole(each, most) for each in entry['references'])
                 for steps in held['stages'].values() for entry in steps
                 if entry['step'] == step and entry.get('references')), 'no source recorded')


def _level(value: Any, scale: float = 100.0) -> str:
    """A number at a scale (a coverage as the percent it is read by), or any other value."""
    return f'{scale * value:g}' if _measured(value) and not isinstance(value, (list, tuple)) \
        else _whole(body.plain(value), SHEET_TEXTS[-1])


def _floor_said(held: Mapping[str, Any], step: int) -> str:
    """Whether the minimum workmanship spectrum was applied that the table a margin is from sets
    beside it, as the step says it (`minimum_workmanship` in its quality); not applied where it
    says nothing. A floor put on by another step of the same specification, which a margin's
    step ahead of it cannot know of, is said by what that step records. '' for a margin from no
    table that has one."""
    margin = next((each['name'] for each in held['presets']
                   if each['step'] == step and each['name'] in MARGINS), None)
    if margin is None:
        return ''
    said = next((each['minimum_workmanship'] for each in held['quality']
                 if each['step'] == step and each.get('minimum_workmanship')),
                FLOOR_NOT_APPLIED)
    if said == FLOOR_NOT_APPLIED:
        said = floor_of_table(margin, [
            str(each['params']['floor']) for each in _led_to(held)
            if each['operation'] == 'project.workmanship_floor'])
    return floor_said(said)


#: the steps that leave every level as they read it: they set limits, put tones beside a floor or
#: cross terms between its levels, or check it
_LEVEL_KEPT = ('project.set_band_edge', 'project.set_tolerance', 'project.mixed_specification',
               'project.reference_from_levels', 'project.attach_article_model',
               'project.tailor_feasibility')


def _order_said(held: Mapping[str, Any], order: Mapping[str, Any]) -> str:
    """The order of a margin and a floor, and where the bands raised stand by it: where they
    stood, by a step after which the level was changed again."""
    said = ORDER_WORDS[order['order']]
    after = [step for step in _led_to(held) if step['step'] > order['step']
             and step['operation'] not in _LEVEL_KEPT]
    if not after:
        return said
    titles = list(dict.fromkeys(_operation(step['operation']) for step in after))
    return (f'{said.partition(", so the ")[0]}; the level was changed again after that '
            f'({", ".join(titles[:3])}{" and others" * (len(titles) > 3)})')


def _margin(held: Mapping[str, Any], most: int = SHEET_TEXTS[0]) -> str:
    """Every margin a step added, where each came from, and the order it and a workmanship floor
    were applied in where there are both. The floor and the tones of one that has both are said
    apart."""
    return _by_part(held, lambda led: _margin_by(held, led, most))


def _margin_by(held: Mapping[str, Any], steps: Sequence[dict[str, Any]], most: int) -> str:
    out = []
    for step in steps:
        given = _read_by(step)
        for name in _OF_MARGIN:
            if given.get(name) is None:
                continue
            preset = next((each for each in held['presets']
                           if each['step'] == step['step'] and name in (each.get('sets') or {})),
                          None)
            value = given[name] if preset is None else preset['sets'][name]
            # a table's margin by its name in the form, which has the decibels in it
            named = preset and _preset_label(preset)
            floor = _floor_said(held, step['step'])
            why = str(given.get('reason') or '').strip()
            out.append((value, (f'{named or f"{_level(value, 1.0)} dB"}: '
                                + _origin(held, step['step'], name, _OF_MARGIN, most,
                                          preset['name'] if preset and named else None)
                                + (f'. Reason: {_said(_whole(why, most))}' if why else '')
                                + (f'; {floor}' if floor else ''))))
    led = {step['step'] for step in steps}
    orders = list(dict.fromkeys(
        _order_said(held, each)
        + (', stated by a person' if any(
            (said['step'], said['param'], said['by']) == (each['step'], 'order', 'person')
            for said in held['choices']) else '')
        for each in held.get('orders', ()) if each['step'] in led))
    # a step that could add one and added none says nothing beside one that did, but where it
    # came from a table with a floor
    added = [said for value, said in out if value] or [said for _value, said in out[-1:]]
    said = '; then '.join(added[:3]) or 'No step added one'
    if len(added) > 3:
        said += f'; and {len(added) - 3} more, in the derivation report'
    came = kinds.margin_delivered([each for each in held.get('quality', ()) if each['step'] in led])
    return '. '.join([said, *([f'As delivered: {came}'] if came else []),
                      *(f'Order: {each}' for each in orders)])


def _time_set(step: Mapping[str, Any]) -> str | None:
    """The setting of a step that is a time on test, None where it set none."""
    given = _read_by(step)
    return next((name for name in _OF_TIME if given.get(name)), None)


def _time_said(held: Mapping[str, Any], step: Mapping[str, Any], name: str,
               most: int = SHEET_TEXTS[0]) -> str:
    """A time on test as its step recorded it: for how long in service, and the exponent the
    level was raised by, where it says them, and who chose each."""
    given = _read_by(step)
    service = given.get('service_seconds') or next(
        (each[SERVICE_DURATION] for each in held['quality']
         if each['step'] == step['step'] and each.get(SERVICE_DURATION)), None)
    exponent = next((each for each in ('exponent', 'b') if given.get(each)), None)
    of = 'PSD' if given.get('convention') == 'asd_exponent' else 'rms'
    came = _origin(held, step['step'], name, _OF_TIME, most)
    said = (lasting_whole(given[name])
            + (f' for {lasting_whole(service)} of service' if service else '')
            + _level_added(held, step['step']))
    if exponent is None:
        return f'{said}: {came}'
    chose = _origin(held, step['step'], exponent, (exponent,), most)
    raised = f'exponent {_level(given[exponent], 1.0)} on the {of}'
    return (f'{said}, at {raised}: both {came}' if chose == came else
            f'{said}: {came}; at {raised}: {chose}')


def _level_added(held: Mapping[str, Any], step: int) -> str:
    """What a step raised the level by for a test shorter than the service, with what the steps
    before it had, as it recorded them; '' where it says neither."""
    said = [each for each in held['quality'] if each['step'] == step]
    level, total = kinds.last(said, 'level_db'), kinds.last(said, 'compression_db')
    if level is None:
        level = total
    if isinstance(rows := kinds.last(said, 'level_added_db'), Mapping) and rows:
        low, high = min(rows.values()), max(rows.values())
        return f', level added {low_to_high(_numbers(low), _numbers(high))} dB' + (
            ' by control' if _numbers(low) != _numbers(high) else '')
    if not isinstance(level, (int, float)):
        return ''
    return f', level added {_numbers(level)} dB' + (
        f' ({_numbers(total)} dB with the time compressed before)'
        if isinstance(total, (int, float)) and abs(total - level) > body.HAIR_DB else '')


def time_on_test(record: DerivationRecord, specification: str) -> float | None:
    """The seconds on test that the steps a specification of a record came from set, issued or
    still open, else the length a waveform was made at; None where no step says."""
    led, quality = _came_from(record, specification)
    for step in reversed(led):
        if name := _time_set(step):
            return float(_read_by(step)[name])
    said = kinds.last(quality, 'test_seconds')
    return None if said is None else float(said)


def counts_on_test(record: DerivationRecord, specification: str) -> dict[str, tuple[int, str]]:
    """How many of what the test runs, as `time_on_test` finds it: {'shock' or 'sweep': the count
    and what it is counted in, '' where nothing is said of that}. What no step says is not in it."""
    led, quality = _came_from(record, specification)
    out: dict[str, tuple[int, str]] = {}
    run = next((entry for entry in reversed(quality) if entry.get('shocks_to_run')), None)
    if run is not None:
        out['shock'] = int(run['shocks_to_run']['count']), 'in each of both directions' \
            if run['shocks_to_run'].get('directions') == 'both' else 'in one direction'
    step = next((step for step in reversed(led)
                 if step['operation'] == 'project.set_number_of_shocks'), None)
    if step is not None and (run is None or step['step'] > run['step']):
        out['shock'] = (int(step['params']['number_of_shocks']),
                        str(step['params'].get('each') or '').replace('_', ' '))
    if sweeps := (kinds.last(quality, 'sweep') or {}).get('sweeps'):
        out['sweep'] = int(sweeps), ''
    return out


def _came_from(record: DerivationRecord, specification: str
               ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The steps a specification of a record came from, as `_led_to` has them, and what they
    recorded, each entry with its `step`."""
    names = {old for old, new in record.aliases.items() if new == specification} | {specification}
    steps = [{'step': k + 1, 'operation': step['operation'], 'params': step['params'],
              'read': [entry['name'] for entry in step['reads']],
              'made': [entry['name'] for entry in step['produced']]}
             for k, step in enumerate(record.steps)]
    led = next((_led_to({'title': {'specification': name}, 'stages': {'': steps}})
                for name in names if any(name in step['made'] for step in steps)), steps)
    used = {step['step'] for step in led}
    return led, [{**entry, 'step': k} for k, step in enumerate(record.steps, 1) if k in used
                 for entry in step.get('quality', ())]


def _duration(held: Mapping[str, Any], most: int = SHEET_TEXTS[0]) -> str:
    """How long the event lasts, and the time on test that a step the specification came from set.
    One set for another specification of the same derivation is said to be of that one: the level
    here was not raised for it."""
    title, out = held['title'], []
    if title['duration_s'] is not None:
        out.append(f'In service {lasting_whole(title["duration_s"])} each time, '
                   f'{count_of(title["occurrences"], "time")} in the life (the event)')
    led = _led_to(held)
    tests = [(step, name) for step in led if (name := _time_set(step))]
    if tests:
        step, name = tests[-1]
        out.append(f'on test {_time_said(held, step, name, most)}')
        return '; '.join(out)
    used = {step['step'] for step in led}
    length = kinds.last([each for each in held['quality'] if each['step'] in used],
                        'test_seconds') or held.get('waveform_s')
    if length:
        return '; '.join([*out, f'on test {lasting_whole(length)}'
                          + (', the length of the waveform' if held.get('waveform_s') else '')])
    other = [(step, name) for steps in held['stages'].values() for step in steps
             if step['step'] not in used and step['made'] and (name := _time_set(step))]
    if not other:
        return '; '.join([*out, 'no step set a time on test'])
    step, name = max(other, key=lambda each: each[0]['step'])
    return '; '.join([
        *out, 'no step set a time on test for this specification',
        (f'step {step["step"]} set {lasting_whole(_read_by(step)[name])} for '
         f'{_name_of(step["made"][-1], most)}, which is not the one issued')])


def _between_said(held: Mapping[str, Any], between: Mapping[str, Any], most: int) -> str:
    """How a matrix's channels go together, in a line: how many pairs have a cross term, how
    coherent they are and what the terms are."""
    filled = next((said for step in reversed(_led_to(held))
                   if (said := _cross_terms(held, step['step']))), '')
    made = f'cross terms: {_whole(filled, most)}' if filled else \
        'no step says what the cross terms are'
    if not between['pairs']:
        none = 'every cross term zero' if between['written'] else 'levels only'
        return f'{count_of(between["channels"], "channel")}, {none}; {made}'
    ranged = '' if between['least'] is None else (
        f'; coherence {low_to_high(_numbers(between["least"], 3), _numbers(between["most"], 3))}')
    pairs = f'the {count_of(between["of"], "pair")} of {count_of(between["channels"], "channel")}'
    return (f'The{pairs[3:]} has' if between['of'] == 1 else
            f'{between["pairs"]} of {pairs} {"has" if between["pairs"] == 1 else "have"}'
            ) + ' a cross term' + (', the rest zero at every line' * (
                between['written'] > between['pairs'])) + f'{ranged}; {made}'


def _sources(held: Mapping[str, Any]) -> str:
    """The sources by count and class, one a map to a component gave as mapped, with how many are
    simulated, inherited or predicted where their class does not say it, and what is not known of the
    specification; then what was read in a role of its own, which is no source."""
    def counted(entries: Sequence[Mapping[str, Any]]) -> str:
        counts = (('simulated', 'simulated', sum(each['label'] == SIM for each in entries)),
                  ('inherited table', 'inherited tables',
                   sum(bool(each['inherited']) for each in entries if each['class'] != 'table')),
                  ('model prediction', 'model predictions',
                   sum(bool(each['predicted']) for each in entries if each['class'] != 'model')))
        return ''.join(
            f', {"all" if count == len(entries) > 1 else count if len(entries) > 1 else ""} '
            .replace('  ', ' ') + (one if count == 1 else several)
            for one, several, count in counts if count)

    sources = [each for each in held['inputs'] if not each['role']]
    classes: dict[str, int] = {}
    for each in sources:
        name = each['class'] or ''
        if name == 'table' and each['inherited']:
            name = 'inherited table'
        if each['mapped'] or each.get('mapped_after'):
            name = 'mapped'
        classes[name] = classes.get(name, 0) + 1

    def noun(count: int, name: str) -> str:
        if not name:
            return f'{count} of no class stated'
        return count_of(count, name) if name.endswith('table') else f'{count} {name}'

    if len(classes) == 1:
        (name, count), = classes.items()
        said = f'{count_of(count, "record")} of no class stated' if not name else \
            count_of(count, name if name.endswith('table') else f'{name} record')
    else:
        said = (f'{count_of(len(sources), "record")}: ' + ', '.join(
            noun(count, name) for name, count in classes.items())) if classes else 'None'
    said += counted(sources)
    for role in dict.fromkeys(each['role'] for each in held['inputs'] if each['role']):
        beside = [each for each in held['inputs'] if each['role'] == role]
        said += (f'; beside {"it" if len(sources) == 1 else "them"}, '
                 f'{count_of(len(beside), role, re.sub("y$", "ie", role) + "s")}{counted(beside)}')
    return said


def _unmarked(names: Iterable[str]) -> list[str]:
    """Findings by what they say, without the mark each is told apart by where two would then
    read the same."""
    given = list(names)
    said = [unmarked(each) for each in given]
    return [each if said.count(short) > 1 else short
            for each, short in zip(given, said, strict=True)]


def _findings_said(held: Mapping[str, Any], most: int = FINDINGS_ROOM) -> str:
    """How many findings a person accepted, and those open, by how much they matter: each by its
    name where they are few, and where they are named otherwise (`derivation_body.open_by_severity`,
    which the report counts by too)."""
    out, room = [f'{len(held["acceptances"])} accepted by a person'], most
    waiting = body.open_by_severity(held['findings'])
    for severity, words in SEVERITIES.items():
        names = _unmarked(waiting.get(severity, ()))
        if names:
            said = '; '.join(map(body.prose, names)) if len(names) <= FINDINGS_NAMED else ''
            named = bool(said) and len(said) <= room    # the severities share the cell
            room -= len(said) if named else 0
            out.append(f'{len(names)} open, {words.lower()}: '
                       + (said if named else 'named in the derivation report'))
    return '; '.join(out if len(out) > 1 else [*out, 'none open'])


def _marks_said(held: Mapping[str, Any], most: int = SHEET_TEXTS[0]) -> str:
    marks = held['title']['marks']
    out = []
    for mark, words in MARKS.items():
        said = ('**in it**' if marks[mark]['in'] else
                'not recorded' if marks[mark]['unknown'] else
                f'none read, {len(unread)} listed and not read'
                if (unread := marks[mark]['unread']) else 'none')
        if mark == 'simulated' and (silent := marks[mark]['silent']):
            named = ', '.join(_name_of(each, SHEET_TEXTS[-1]) for each in silent)
            origin = ('origin not stated for ' + (named if len(named) <= most else
                                                  f'{count_of(len(silent), "source")}'))
            said = f'{said}, {origin}' if marks[mark]['in'] else f'not ruled out, {origin}'
        out.append(f'{words}: {said}')
    return '; '.join(out)


def _agents_said(held: Mapping[str, Any]) -> str:
    """That an agent took part, which it was, what it chose and in which step, and who approved
    it; '' where none did. Of the steps the specification does not come from it says nothing."""
    replaced = _replaced(held)
    steps = {step['step']: step for stage in STAGES for step in held['stages'][stage]
             if step['step'] not in replaced}
    chose: dict[tuple[str, str], dict[str, list[str]]] = {}
    for each in (*held['environment_choices'], *held['choices']):
        at = each.get('step')
        if each['by'] != 'agent' or at is not None and (
                at not in steps or each['param'] not in _read_by(steps[at])):
            continue
        of, param = (each['operation'], each['param']) if at is not None else \
            labels.stated(each['param'])
        where = f'step {at}, {_operation(each["operation"])}' if at is not None else each['of']
        name, value = body.setting_said(of, param, each['value'])
        chose.setdefault((each.get('name') or '', each.get('approved_by') or ''), {}).setdefault(
            where, []).append(f'{name} {value}'.strip())
    ran: dict[str, list[int]] = {}
    for k, step in steps.items():
        if (step['recorded_by'] or {}).get('by') == 'agent':
            ran.setdefault(step['recorded_by'].get('name') or '', []).append(k)

    def called(name: str) -> str:
        return f'An agent, {_said(name)},' if name else 'An agent nobody named'

    out = [f'{called(name)} ran step{"s" * (len(at) != 1)} {", ".join(map(str, at))}'
           for name, at in ran.items()]
    for (name, by), places in chose.items():
        out += [f'{called(name)} chose in {where}: {", ".join(values)}'
                + (f' (approved by {_said(by)})' if by else '') for where, values in places.items()]
    return '; '.join(out[:1] + [each[0].lower() + each[1:] for each in out[1:]])


def _made_after_said(made_after: Sequence[Mapping[str, Any]], most: int) -> str:
    """That a specification is not where its derivation ends, and what was made after it."""
    said = ', '.join(f'{_name_of(each["name"], most)} (step {each["step"]})'
                     for each in made_after)
    if len(said) > most:
        said = f'{count_of(len(made_after), "other")}, named in the derivation report'
    return f'An earlier specification than the derivation ends in. Made after it: {said}'


def sheet_facts(held: Mapping[str, Any], cautions: Sequence[str] = (),
                said: Sequence[str] = (), most: int = SHEET_TEXTS[0],
                between: Mapping[str, Any] | None = None,
                more: Sequence[tuple[str, str]] = ()) -> list[tuple[str, str]]:
    """What the one page says beside the table and the plot, a heading and a line each: no
    step's parameters, which the derivation report has. `held` is `content`, `cautions` what
    makes the record not to be relied on, `said` what the specification says of itself, and `more`
    the entries of its kind (`derivation_kinds.kind_facts`). A
    text of more than `most` characters is given as `_whole` gives it."""
    title = held['title']
    before = title['supersedes']
    return [
        *(('**Caution**', f'**{_whole(each, most)}**') for each in cautions),
        ('Environment', f'{_name_of(title["environment"], most)}, event '
                        f'{_name_of(title["event"], most)}'
                        + (f', at {_name_of(title["location"], most)}' if title['location'] else '')),
        # what it says of itself is not said after its kind in the same words
        ('Specified as', '; '.join(dict.fromkeys([*([title['form'] or 'Kind not recorded'] if not said
                                      or not title['form'] or not said[0].lower().startswith(
                                          title['form'].removeprefix('a ')) and not
                                      said[0].lower().startswith(title['form']) else []),
                                    # a test is set up from its levels, so they are whole
                                    *(_whole(each, SHEET_TEXTS[0] if each.startswith(
                                        'Overall rms: ') else most) for each in said
                                      # how a table is read goes with the table, where it is short
                                      if each != OF_A_PHASE or len(each) <= most)]))),
        *((name, _whole(line, SHEET_TEXTS[0] if name in kinds.WHOLE_ROWS else most))
          for name, line in more),
        *([('Between channels', _between_said(held, between, most))] if between else []),
        *([('Drive estimate', _whole(drives, most))]
          if between and (drives := _of_matrix(held, 'drive_estimate')) else []),
        ('Issued', f'Revision {title["revision"]}, {when_said(title["issued_at"])}, by '
                   f'{_name_of(title["issued_by"], most)}{_at_station(title, most)}'
                   + (f'; supersedes revision {before["revision"]}' if before else '')
                   + (f'; **{_replaced_said(title)}**' if title.get('superseded_by') else '')),
        *([('Agent', _whole(agents, most))] if (agents := _agents_said(held)) else []),
        *([('**Not current**', _whole(since_words(title['since_issue']), most))]
          if title.get('since_issue') else []),
        *([('Change', change_said(title['change'], title['revision']))]
          if title.get('change') else []),
        *([('Tailored', _whole(body.prose(held['tailoring']['says']), most))] if held.get('tailoring') else []),
        *([('Issued by choice', _made_after_said(title['made_after'], most))]
          if title['made_after'] else []),
        ('Statistic', _statistic(held, most)),
        # one short statement, whose number is what the line is for however full the page is
        *([('Excess of the sum', excess)]
          if (excess := _of_matrix(held, 'sum_excess')) else []),
        # one entry, so that the sheets of two revisions have the same rows whichever of them read
        # the damage
        *([('Area added', f'{area}; {kinds.damage_added(held["quality"])}')]
          if (area := kinds.area_added(held['quality'])) else []),
        ('Margin', _margin(held, most)),
        *([('Response limits', _whole(limits, most))] if (limits := kinds.response_limits_said(
            held['quality'], {step['step']: step['made'] for steps in held['stages'].values()
                              for step in steps})) else []),
        ('Duration', _duration(held, most)),
        *([('Events in it', _whole(events, most))] if (events := kinds.events_said(held)) else []),
        ('Sources', _sources(held)),
        *([('Lost data', lost)] if (lost := kinds.lost_said([
            each for each in held['quality']
            if each['step'] in {step['step'] for step in _led_to(held)}])) else []),
        ('Data in it', _marks_said(held, most)),
        *([('Known differences', body.prose(kinds.differences_said(held)))]
          if held['known_differences'] else []),
        ('Findings', _findings_said(held)),
        *sheet_lists.fact(held['lists']),
        ('The rest', ('See the derivation report: Derivation of '
                      f'{_name_of(_family(title), most)}, Revision {title["revision"]}. '
                      f'Its record begins `{held["reproduce"]["sha256"][:12]}`'))]


def _upper(text: str) -> str:
    return text[:1].upper() + text[1:]


def _replaced_said(title: Mapping[str, Any]) -> str:
    return superseded_words(title['superseded_by'], title['superseded_at'])


def _standing(title: Mapping[str, Any]) -> dict[str, Any]:
    """How a derivation stands, for the margin of every printed page (`report.standing`): its
    revision, and what is in the specification that was not measured, or may be."""
    said = [f'{words}{"" if title["marks"][mark]["in"] else " not ruled out"}'
            for mark, words in MARKS.items()
            if title['marks'][mark]['in'] or title['marks'][mark]['unknown']]
    return {'of': _family(title), 'revision': title['revision'], 'marks': [
        each[0].lower() + each[1:] for each in said],
        **({'record': title['record']} if title.get('record') else {}),
        **({'superseded_by': title['superseded_by']} if title.get('superseded_by') else {})}


def _limits_said(limits: Sequence[str]) -> str:
    """What the lines of the sheet's plot are, after its caption, where it has any."""
    return f'; the level solid, {", ".join(limits)}' if limits else ''


def _sheet_tables(table: Mapping[str, Any], specified: Mapping[str, Any]
                  ) -> list[tuple[str, list[str], list[Any]]]:
    return [*([('', table['columns'], table['rows'])] if table['rows'] else []),
            *((each['title'], each['columns'], each['rows']) for each in specified['tables'])]


def _title_said(title: Mapping[str, Any]) -> str:
    return (f'Specification Sheet: {_name_of(_family(title), SHEET_TEXTS[0])}, '
            f'Revision {title["revision"]}')


def _caption_said(page: Mapping[str, Any], drawn: int) -> str:
    """The caption under the sheet's first `drawn` plots."""
    title, panels = page['title'], page['plot']['panels']
    # the tones of a channel are a plot of their own, and not a channel more
    every = sum(not each.get('beside') for each in panels)
    left = f', the first {drawn} of {count_of(every, "channel")}' if drawn < every else \
        ', without the tones beside it' if drawn < len(panels) else ''
    return _captioned(title) + left + _limits_said(page['plot']['limits'])


def _captioned(title: Mapping[str, Any]) -> str:
    """What a plot of the sheet is of, as its caption has it."""
    name = _family(title)
    return (f'{name if len(name) <= SHEET_TEXTS[1] else "The specification of this sheet"}, '
            f'revision {title["revision"]}')


def _facts_with(page: Mapping[str, Any], laid: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The page's entries, and what it leaves out where it leaves something out."""
    facts = list(page['facts'])
    if _on_more_pages(page, laid):
        # the pages of plots come between
        lists = [name for name, _line in sheet_lists.fact(page['lists'])]
        facts = [(name, line.replace('the page after', 'a later page') if name in lists else line)
                 for name, line in facts]
    if laid.get('lines'):
        left_out = {heading for heading, _columns, _rows in laid['tables_left']}
        said = {each['title']: each['line'] for each in page['specified']['tables']
                if each.get('line') and each['title'] in left_out}
        facts[-1:-1] = said.values()
        laid = {**laid, 'tables_left': [each for each in laid['tables_left']
                                        if each[0] not in said]}
    left = _left_out(page, laid)
    if any(heading == BETWEEN for heading, _columns, _rows in laid['tables_left']):
        facts = [(name, line.removesuffix(f'; {OF_A_PHASE}')) for name, line in facts]
    return [*facts[:-1], ('Not here', left), facts[-1]] if left else facts


def _in_columns(columns: list[str], rows: list[Any], across: int) -> tuple[str, list[str], list[Any]]:
    """The table of the points in columns beside each other, read down each and then the next: the
    line over it that says what every row has in common, its headings and its rows."""
    same = [k for k, name in enumerate(columns) if name in ('Channel', 'Unit')
            and rows and rows[0][k] and all(row[k] == rows[0][k] for row in rows)]
    words = {'Channel': '{}', 'Unit': 'every level in {}'}
    note = ', '.join(words[columns[k]].format(_cell(rows[0][k], columns[k])) for k in same)
    left = [k for k in range(len(columns)) if k not in same]
    down = math.ceil(len(rows) / across)
    starts = range(0, len(rows), down)
    heads: list[str] = []
    for _start in starts:
        # an empty column between one and the next
        heads += [*([''] if heads else []), *(columns[k] for k in left)]
    out = []
    for at in range(down):
        line: list[Any] = []
        for start in starts:
            row = rows[start + at] if start + at < min(start + down, len(rows)) else None
            line += [*([None] if start else []), *(None if row is None else row[k] for k in left)]
        out.append(line)
    return note, heads, out


def _arranged(page: Mapping[str, Any], count: int) -> dict[str, Any] | None:
    """The first `count` plots and every table there is room for beside them, None where there is
    no room for the plots. The plots go more beside each other (`one_page.grids`) where that
    leaves out less. The points are set in as many columns beside each other as it takes for
    all of the tables to fit, up to `SHEET_COLUMNS`, or `MOST_COLUMNS` beside a small plot."""
    panels = page['plot']['panels'] if page['plot']['source'] else []
    tables = _sheet_tables(page['table'], page['specified'])

    lines = any(each.get('line') for each in page['specified']['tables'])

    def with_tables(kept: Sequence[int], across: int, beside: int) -> dict[str, Any] | None:
        note, set_out = '', []
        for k in kept:
            heading, columns, rows = tables[k]
            if not heading:
                note, columns, rows = _in_columns(columns, rows, across)
            set_out.append((heading, columns, rows))
        laid = {'plots': panels[:count], 'plots_left': panels[count:], 'note': note,
                'beside': beside,
                'close': across > 1 and any(one_page.close(columns, rows)
                                            for _heading, columns, rows in set_out),
                'tables': set_out,
                'tables_left': [each for k, each in enumerate(tables) if k not in kept]}
        # with a line for a short table it leaves out, where there is room for that
        return next((each for each in (*([{**laid, 'lines': True}] if lines else []), laid) if one_page.fits(
            _title_said(page['title']), _facts_with(page, each), count,
            _caption_said(page, count), laid['tables'], note, laid['close'], beside)), None)

    points = len(page['table']['rows'])
    most = MOST_COLUMNS if page.get('small') else SHEET_COLUMNS
    tried = range(1, min(most, max(points, 1)) + 1)
    # all of it first: what is left out takes a line to say
    grids: Sequence[int] = one_page.grids(count) if count != 1 else \
        (one_page.across(1),) if page.get('small') else (0,)
    for beside in grids:
        for across in tried:
            if (whole := with_tables(range(len(tables)), across, beside)) is not None:
                return whole
    # then as many tables as go, over the fewest lines of plots
    beside = grids[-1]
    kept: list[int] = []
    set_in = 1
    for k in range(len(tables)):
        for across in tried if points and k == 0 else (set_in,):
            if with_tables([*kept, k], across, beside) is not None:
                kept, set_in = [*kept, k], across
                break
    # and the widest plots that leave no less
    return next(filter(None, (with_tables(kept, set_in, each) for each in grids)), None)


def _facts_that_fit(page: Mapping[str, Any], every: Sequence[list[tuple[str, str]]]
                    ) -> list[tuple[str, str]]:
    """Of the page's entries with shorter and shorter texts, the longest beside which it has room
    for its plots and its tables; where none leave that room, for the most plots of its several
    channels; else for its tables; else for no more."""
    count = len(page['plot']['panels']) if page['plot']['source'] else 0
    for plots, whole in ((count, True), *((k, False) for k in range(count, 1, -1) if count > 1), (0, True),
                         (0, False)):
        for facts in every:
            laid = _arranged({**page, 'facts': facts}, plots)
            if laid is not None and not (whole and laid['tables_left']) \
                    and not _needed_left(laid):
                return facts
    return every[-1]


def _laid_out(page: Mapping[str, Any]) -> dict[str, Any]:
    """What the one page has room for, whole: `plots` and `tables`, those it has, and `plots_left`
    and `tables_left`, those it has not. All of both where they fit; else a plot of every channel
    and the tables that fit beside them; else the plots of the first channels there is room
    for, and what fits beside those. One channel whose tables fit without its plot has them."""
    count = len(page['plot']['panels']) if page['plot']['source'] else 0
    first = _arranged(page, count)
    if first is not None and not first['tables_left']:
        return first
    if count == 1 and page['table']['rows']:
        alone = _arranged(page, 0)
        if alone is not None and not alone['tables_left']:
            return alone
    found = [laid for k in range(count, -1, -1) if (laid := _arranged(page, k)) is not None]
    return next((laid for laid in found if not _needed_left(laid)), found[0] if found else {
        'plots': [], 'plots_left': page['plot']['panels'][:count], 'note': '', 'close': False,
        'beside': 0,
        'tables': [],
        'tables_left': _sheet_tables(page['table'], page['specified'])})


def _named(panels: Sequence[Mapping[str, Any]]) -> str:
    """The channels of plots, by name while a line holds them, else by how many and their ends."""
    names = [_name_of(each['label'], SHEET_TEXTS[-1]) for each in panels]
    if len(names) > 6:
        return f'{count_of(len(names), "channel")}, {names[0]} to {names[-1]}'
    return ', '.join(names)


def _on_more_pages(held: Mapping[str, Any], laid: Mapping[str, Any]) -> list[list[dict[str, Any]]]:
    """The plots of a specification of several channels its sheet's first page has no room for, a
    list for each page more, so that every control is on the sheet."""
    left = laid['plots_left'] if len(held['plot']['panels']) > 1 else []
    return [left[k:k + PLOTS_A_FIGURE] for k in range(0, len(left), PLOTS_A_FIGURE)]


def _left_out(held: Mapping[str, Any], laid: Mapping[str, Any]) -> str:
    """What the page has no room for and where that is, '' where it has everything."""
    pages = len(_on_more_pages(held, laid))
    rows = [(heading, (f'{heading or "the table of its points"}, {len(each)} '
                       f'row{"s" * (len(each) != 1)}'))
            for heading, _columns, each in laid['tables_left']]
    report = [said for heading, said in rows if heading]
    if laid['plots_left'] and not pages:
        report.insert(0, ('the plots of ' if laid['plots'] or len(laid['plots_left']) > 1
                          else 'its plot, ') + _named(laid['plots_left']))
    report += [said for heading, said in rows if not heading]
    return ' '.join(filter(None, (
        held['table']['why'],
        f'On page{"s 2 to" if pages > 1 else ""} {pages + 1} of this sheet: the '
        f'plot{"s" * (len(laid["plots_left"]) > 1)} of {_named(laid["plots_left"])}.'
        if pages else '',
        f'In the derivation report: {"; ".join(report)}.' if report else '')))


def _plot_of(held: Mapping[str, Any], panels: Sequence[Mapping[str, Any]], caption: str,
             beside: int = 0) -> dict[str, Any]:
    """The plot block of some of a specification's channels, `beside` of them in a line where that
    is not the usual: its limits as lines that differ by their dash, since the page is read on
    paper."""
    block = {'kind': 'plot', 'source': held['plot']['source'], 'mode': 'curves',
             'limit_lines': True, 'log_frequency': True,
             **({'usual_limits': True} if held['usual_limits'] else {}),
             'sha256': held['specification_sha256'], 'caption': caption}
    if held['points_block']:
        # the file beside the report has every point, so its plots are kept to what a page shows
        channels = len(held['plot']['panels'])
        most = block['most_points'] = max(points_file.DRAWN // channels, points_file.DRAWN_EACH)
        if held['points_block']['points_file']['points'] > most * channels:
            block['caption'] += (f'; drawn at no more than {most} lines a channel, its highs and '
                                 'lows kept')
    if held['plot'].get('tones'):
        block['mode'] = 'tones'
    if any(each.get('beside') for each in panels):
        block |= {'mode': 'mixed', 'tones': held['plot']['beside'],
                  'tones_sha256': held['plot']['beside_sha256']}
    # one alone is low, so a short specification's page has its table too
    return {**block, 'short': True} if len(held['plot']['panels']) == 1 and not beside \
        and block['mode'] == 'curves' else {**block, 'panels': [dict(each) for each in panels],
         **({'across': beside} if beside and (
             beside != one_page.across(len(panels)) or len(panels) == 1) else {})}


def sheet_blocks(held: Mapping[str, Any]) -> list[dict[str, Any]]:
    """`sheet` as a report's blocks, one printed page: what the specification is and
    where it came from, then its plots and its tables. It begins a new page, so it can be handed
    on alone. Where the page has no room for the plots of all of several channels, the rest are on
    a second page, or as many more as they take, and the first says so. Of a table it has no room
    for it says where that is; it never cuts a table, a legend or a caption short. What it rests on
    that has a sentence of its own is on a page after all of those (`sheet_lists`), and the lines to
    sign are there."""
    title, laid = held['title'], _laid_out(held)
    lines = '\n'.join(f'| {name} | {line.replace("|", "\\|")} |'
                      for name, line in _facts_with(held, laid))
    out = [{'kind': 'text', 'new_page': True, 'tables': True, 'tight': True, 'exact': True,
            'entry': 2,
            'standing': _standing(title),
            'text': f'## {_title_said(title)}\n\n| Item | As recorded |\n| --- | --- |\n{lines}'}]
    if laid['plots']:
        out.append(_plot_of(held, laid['plots'], _caption_said(held, len(laid['plots'])),
                            laid['beside']))
    if laid['tables']:
        out.append({'kind': 'text', 'tables': True, 'exact': True,
                    'tight': 'close' if laid['close'] else True,
                    'text': '\n\n'.join(
            (f'### {heading}\n\n' if heading else f'{laid["note"]}\n\n' if laid['note'] else '')
            + _pipes(columns, rows) for heading, columns, rows in laid['tables'])})
    lists = sheet_lists.blocks(held['lists'], _title_said(title))
    # the foot of the sheet, for whoever prepared it and whoever approves it: under everything the
    # signature covers
    if lists:
        lists[-1]['sign'] = True
    elif laid['tables']:
        out[-1]['sign'] = True
    else:
        out.append({'kind': 'text', 'text': '', 'tables': True, 'exact': True, 'sign': True})
    # the pages of plots are counted with the first, so the lists come after the last of them
    pages = _on_more_pages(held, laid)
    for number, panels in enumerate(pages, 2):
        out += [{'kind': 'text', 'new_page': True, 'exact': True, 'standing': _standing(title),
                 'text': f'### {_title_said(title)}, Page {number} of {len(pages) + 1}'},
                _plot_of(held, panels, f'{_captioned(title)}, page {number} of the sheet'
                         f'{_limits_said(held["plot"]["limits"])}')]
    return out + lists


def _side_by_side(table: Mapping[str, Any], even: bool) -> str:
    """Every point of a table a frequency to a row and `ACROSS` controls to a table, which takes a
    fraction of the pages of a point to a row; '' where a sheet's table holds as many points, or
    the controls do not share their frequencies and unit, or have limits that are not `even`,
    which the sheet's tolerance says."""
    channels: dict[str, list[list[Any]]] = {}
    for row in table['rows']:
        channels.setdefault(row[0], []).append(row)
    first, *others = channels.values()
    if (len(table['rows']) <= SHEET_ROWS or not others or max(map(len, channels)) > WIDEST_NAME
            or len(table['columns']) > 4 and not even
            or len({str(row[3]) for row in table['rows']}) > 1
            or any([row[1] for row in rows] != [row[1] for row in first] for rows in others)):
        return ''
    names = list(channels)
    said = f'Every level is in {_cell(first[0][3])}.' + (
        ' The limits of each point are the tolerance on the sheet, at every frequency.'
        if len(table['columns']) > 4 else '')
    return '\n\n'.join([said, *(
        _pipes(['Frequency (Hz)', *map(_cell, names[k:k + ACROSS])],
               [[row[1], *(channels[name][at][2] for name in names[k:k + ACROSS])]
                for at, row in enumerate(first)])
        for k in range(0, len(names), ACROSS))])


def rest_blocks(held: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What `sheet_blocks` had no room for and how a matrix's channels go together, for the
    derivation report the sheet points to; none where the sheet has everything."""
    laid = _laid_out(held)
    name = _family(held['title'])
    out: list[dict[str, Any]] = []
    if laid['plots_left'] and not _on_more_pages(held, laid):
        out.append(_plot_of(held, laid['plots_left'],
                            f'{name}, which the sheet has no room for'
                            f'{_limits_said(held["plot"]["limits"])}'))
    if out:
        out.insert(0, {'kind': 'text', 'text': '### Plots Not on the Sheet', 'heads': True,
                       'entry': 3})
    if any('in the derivation report' in line for name_, line in held['facts']
           if name_ == 'Specified as'):
        out.append({'kind': 'text', 'tables': True, 'exact': True, 'entry': 3,
                    'text': '### What It Specifies\n\n' + '\n'.join(
                        f'- {each}' for each in held['specified']['said'])})
    for heading, columns, rows in laid['tables_left']:
        if heading and heading != BETWEEN:
            out.append({'kind': 'text', 'tables': True, 'exact': True, 'entry': 3,
                        'text': f'### {heading}\n\n{_pipes(columns, rows)}'})
    return [*out, *_between_blocks(held)]


def appendix_blocks(held: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every point of a specification its sheet has no room for, for the back of the report: a
    table of many pages that a person looks a level up in, and does not read on the way to what
    was found. None where the sheet lists them all."""
    points = held.get('points') or (held['table'] if _points_left(_laid_out(held)) else None)
    if held['points_block']:
        listed = held['points_block']
    elif points:
        listed = {'kind': 'text', 'tables': True, 'exact': True, 'entry': 3,
                  'text': '### Points of the Specification\n\n' + (
                      _side_by_side(points, held.get('limits_even', False))
                      or _pipes(points['columns'], points['rows']))}
    else:
        return []
    title = held['title']
    return [{'kind': 'text', 'exact': True, 'heads': True, 'entry': 2, 'text': (
        f'## {APPENDIX}: {_said(_family(title))}, Revision {title["revision"]}')}, listed]


def _shakers_text(held: Mapping[str, Any], seen: set[str]) -> str:
    """How a matrix for several shakers was made, of the steps it came from: the policy for the
    coherence and phase, whether it can be played, and the mapping with what leaving each gauge
    out showed. What it says is put in `seen`."""
    steps = {step['step']: step for step in _led_to(held)}
    entries = [each for each in held['quality'] if each['step'] in steps]

    def line(what: str, said: Iterable[tuple[int, str]], none: str) -> str:
        of: dict[str, list[int]] = {}
        for step, text in said:
            of.setdefault(body.prose(text).removesuffix('.'), []).append(step)
        return f'- {what}: ' + ('; '.join(
            f'{text} (step{"s" * (len(set(at)) > 1)} '
            f'{", ".join(map(str, dict.fromkeys(at)))})' for text, at in of.items()) or none)

    playable = [(each['step'], str(each['realizable']['words'])) for each in entries
                if isinstance(each.get('realizable'), Mapping) and each['realizable'].get('words')
                and each['operation'] != CHECKS[0]]
    seen |= {body.prose(f'realizable: {text}').removesuffix('.') for _step, text in playable}
    mapped = [(number, _said(', '.join(step['read'])) + ', '
               + _CONTENT.sub('', str(step.get('note') or 'a model\'s prediction')))
              for number, step in steps.items() if step['operation'] == 'project.expand_field']
    checks = [(each['step'], str(each['left_out_check'])) for each in entries
              if each.get('left_out_check')]
    return '\n'.join([
        line('Coherence and phase', [(each['step'], str(each['cross_terms'])) for each in entries
                                     if each.get('cross_terms')], 'not recorded'),
        line('Whether it is realizable', playable, 'not recorded'),
        line('Mapping', mapped, 'no step mapped it through a model'),
        *([line('Each gauge left out in turn', checks, 'not recorded')] if mapped else [])])


def _between_blocks(held: Mapping[str, Any]) -> list[dict[str, Any]]:
    """How each pair of a matrix's channels goes together. A page can plot a few pairs and list
    some more; of many there is a map of them all, the most coherent drawn, and a line to a
    channel. A term that is zero has no phase, so none is drawn or said."""
    between = held['plot']['between']
    if not between or not between['written']:
        return []
    rows = next(each['rows'] for each in held['specified']['tables'] if each['title'] == BETWEEN)
    columns = next(each['columns'] for each in held['specified']['tables']
                   if each['title'] == BETWEEN)
    name, count = _family(held['title']), len(rows)
    pairs = [(k, row) for k, row in zip(between['records'], rows, strict=True)
             if row[2] is None or row[2] > 0.0]
    drawn = pairs if len(pairs) <= body.PAIRS_DRAWN else sorted(
        pairs, key=lambda each: -(each[1][2] or 0.0))[:body.MOST_COHERENT]
    zero = count - len(pairs)
    said = [f'{count_of(count, "pair")} of channels {"has" if count == 1 else "have"} a cross term'
            if not zero else f'{len(pairs) or "None"} of the {count_of(count, "pair")} of channels '
            f'{"has" if len(pairs) < 2 else "have"} a cross term']
    if zero:
        said.append(f'{"All" if zero == count > 1 else "The other"}'
                    f'{f" {zero}" if zero > 1 and pairs else ""} '
                    f'{"is" if zero == 1 else "are"} zero at every line, so '
                    f'{"it has" if zero == 1 else "they have"} no phase and '
                    f'{"is" if zero == 1 else "are"} not drawn')
    if turning := sum(1 for _k, row in pairs if row[3] is None):
        said.append(f'The phase of {turning} of them changes by more than {ONE_PHASE:g} degrees '
                    'either way over the band, so no one phase is listed: read it by frequency')
    if len(drawn) < len(pairs):
        said.append(f'The {len(drawn)} most coherent are drawn; the map has the most coherence of '
                    'each')
    out: list[dict[str, Any]] = []
    if count <= body.PAIRS_LISTED:
        table = _pipes(columns, rows)
    else:
        said.append('The table has a line to a channel, and the specification has every pair')
        table = _pipes(*_of_each_channel(rows))
    out.append({'kind': 'text', 'tables': True, 'exact': True, 'entry': 3,
                'text': f'### {BETWEEN}\n\n{". ".join(said)}.\n\n{table}'})
    whole = {'kind': 'plot', 'source': held['plot']['source'],
             'sha256': held['specification_sha256']}
    if len(drawn) < len(pairs):
        out.append({**whole, 'mode': 'coherence_map',
                    'caption': f'{name}, the most coherence of each pair of channels'})
    some = f'the {len(drawn)} most coherent cross terms' if len(drawn) < len(pairs) else \
        'each cross term'
    for component, words in (('magnitude', f'the size of {some}'),
                             ('phase', (f'the phase of {some}, how far the second channel leads '
                                        'the first'))):
        if drawn:
            out.append(_plot_of({**held, 'plot': {**held['plot'], 'panels': drawn, 'tones': False}},
                                [{'record': k, 'label': row[0], 'component': component}
                                 for k, row in drawn],
                                f'{name}, {words}'))
    return out


def _of_each_channel(rows: Sequence[Sequence[Any]]) -> tuple[list[str], list[list[Any]]]:
    """The pairs of a matrix a line to a channel: which other it goes with most, and the ends of
    its coherence with them all."""
    held: dict[str, list[tuple[str, float, float]]] = {}
    for pair, least, most, *_phase in rows:
        first, _comma, second = str(pair).partition(', ')
        for one, other in ((first, second), (second, first)):
            if least is not None:
                held.setdefault(one, []).append((other, least, most))
    out = []
    for channel, others in held.items():
        best = max(others, key=lambda each: each[2])
        out.append([channel, best[0], best[2], min(each[1] for each in others)])
    return ['Channel', 'Most coherent with', 'Their most coherence',
            'Its least coherence with any'], out


def _measured(value: Any) -> bool:
    """Whether a unit can follow a value: a number, or numbers."""
    if isinstance(value, (list, tuple)):
        return bool(value) and all(map(_measured, value))
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _sources_text(held: Mapping[str, Any]) -> str:
    """What the steps read of the world, a row each, with what is known of it."""
    files = [file for each in held['inputs'] for file in each['files']]
    shared = {file['name'] for file in files
              if len({other['sha256'] for other in files if other['name'] == file['name']}) > 1}
    rows = []
    for each in held['inputs']:
        is_a = [*([each['role']] if each['role'] else [
                    'mapped' if each['mapped'] else each['class'] or 'class not stated']),
                *([(f'from {LABEL_WORDS[each["label"]]} data' if each['mapped'] and each['label'] else
                    LABEL_WORDS.get(each['label'], 'not stated whether measured or simulated'))]
                  if each['label'] or not each['role'] else []),
                *(word for word, mark in (('an inherited table', 'inherited'),
                                          ('an estimate at the points mapped to' if each['mapped'] else
                                           'predicted by a model', 'predicted')) if each[mark])]
        said = [*([f'measured on the unit {_said(each["unit"])}'] if each['unit'] else []),
                *_terms_said(each)]
        if each['share_used'] is not None:
            said.append(f'{100.0 * each["share_used"]:.3g} % of it used')
        rows.append([
            _said(each['name']), ', '.join(is_a), each.get('records'),
            each.get('sample_rate_hz'), each.get('length_s'),
            ', '.join(_said(file['name'])
                      + (f' ({file["sha256"][:8]})' if file['name'] in shared else '')
                      + (f' through {_said(file["through"])}' if file['through'] else '')
                      for file in each['files']), '; '.join(said)])
    return body.pipes(['Source', 'What it is', 'Channels', 'Samples/s', 'Lasts (s)', 'Read from',
                       'Beside that'], rows)


def _done_to(step: Mapping[str, Any]) -> str:
    """What a step read, changed where it stands and made, after its operation: *read Flight 1 and
    made Flight 1 PSD*. An object it both read and made under one name is one it changed."""
    read, made = (list(map(_said, step.get(key) or ())) for key in ('read', 'made'))
    did = [f'{verb} {", ".join(names)}' for verb, names in (
        ('read', [each for each in read if each not in made]),
        ('changed', [each for each in made if each in read]),
        ('made', [each for each in made if each not in read])) if names]
    return ''.join([f' {did[0]}' if did else '', *(f', {each}' for each in did[1:-1]),
                    *(f' and {each}' for each in did[1:][-1:])])


def _steps_text(held: Mapping[str, Any], replaced: Mapping[int, str], seen: set[str]) -> str:
    """Each step in a line, with what it said that no step before it did."""
    steps = sorted((step for steps in held['stages'].values() for step in steps),
                   key=lambda step: step['step'])
    stages = {step['step']: stage for stage, of in held['stages'].items() for step in of}
    ran = [_who(step['recorded_by']) for step in steps if step['recorded_by']
           and not step['by_hand']]
    usual = ran[0] if len(ran) == len(steps) > 1 and len(set(ran)) == 1 else ''
    out = [f'Every step was run by {usual}.\n'] if usual else []
    # with a long one among them each step is a paragraph, and what a long one said a list under it
    apart = any(len(str(step.get('note') or '')) > body.LONG for step in steps
                if step['step'] not in replaced)
    for step in steps:
        said = f'{"" if apart else "- "}Step {step["step"]}, {STAGE_WORDS[stages[step["step"]]]}: ' \
               f'{_operation(step["operation"])}'
        if step['recorded_by'] and not (usual and not step['by_hand']):
            said += (f' ({"recorded by hand" if step["by_hand"] else "run"} by '
                     f'{_who(step["recorded_by"])})')
        said += _done_to(step)
        if step['linked']:
            said += f'; what they are linked to: {", ".join(map(_said, step["linked"]))}'
        if step['step'] in replaced:
            out.append(f'{said}. *A step {replaced[step["step"]]}.*' + '\n' * apart)
            continue
        note = labels.in_words(_CONTENT.sub('', str(step.get('note') or '')),
                               step['operation']).strip()
        if note and note not in seen:
            seen.add(note)
            # and what it said is not said again under Data Quality
            typed = [str(value).strip() for name, value in step.get('params', {}).items()
                     if name in ('basis', 'reason', 'why') and value]
            parts = [body.prose(each) for each in body.clauses(note, typed)]
            seen |= {each.removesuffix('.') for each in map(body.prose, re.split(r'; ', note))}
            if len(note) > body.LONG and len(parts) > 1:
                said += '.\n\n' + '\n'.join(f'- {each[0].upper()}{each[1:]}' for each in parts)
            else:
                said += f'. {body.prose(note[0].upper() + note[1:])}'
        out.append(said + '\n' * apart)
    return '\n'.join(out)


def _chain_text(held: Mapping[str, Any]) -> str:
    """The derivations a specification rests on through what they made, and the records behind
    each."""
    rows, lines = [], []
    for link in held['chain']:
        open_ = link.get('open') or ()
        rows.append([
            _said(link['derivation']), f'{_said(link["event"])} of {_said(link["environment"])}',
            None if link.get('duration_s') is None else lasting_whole(link['duration_s']),
            link.get('occurrences'), ', '.join(_said(each['name']) for each in link['products']),
            ', '.join(_said(each['name']) for each in link['records']),
            f'revision {link["revision"]}' if link.get('revision') else 'not issued',
            count_of(len(open_), 'finding') + ' open' if open_ else 'nothing open'])
        for step in link.get('steps') or ():
            # recorded as its place in the record, and a reader counts from one
            lines.append(f'- {_said(link["derivation"])}, step {step["step"] + 1}: '
                         f'{_operation(step["operation"])}'
                         + _done_to(step))
    return body.pipes(['Derivation', 'Event', 'Lasts', 'Times', 'Made', 'From', 'Stands as',
                       'Findings'], rows) + ('\n\n' + '\n'.join(lines) if lines else '')


def _events_text(held: Mapping[str, Any]) -> str:
    """The events a specification of several was counted over, with the time and the share of
    each."""
    counted = kinds.last(held['quality'], EVENTS_COUNTED) or ()
    total = [each.get('seconds') for each in counted]
    return '' if not counted else body.pipes(['Event', 'Time (s)', 'Share (%)', 'From'], [
        [_said(each['event']), each.get('seconds'),
         None if each.get('share') is None else 100.0 * each['share'],
         ', '.join(map(_said, each.get('matrices') or ()))] for each in counted]) + (
        f'\n\n{lasting_whole(sum(total))} in all.' if None not in total else '')


def _outside_text(held: Mapping[str, Any]) -> list[str]:
    """What a tailoring did outside its policy, and who accepted that."""
    out = []
    for each in (held.get('tailoring') or {}).get('outside') or ():
        by = each.get('accepted_by')
        by = by.get('name') or by.get('by') if isinstance(by, Mapping) else by
        out.append(f'**Outside the policy**, step {each["step"]}: '
                   f'{body.plain(each.get("reason") or "no reason recorded")}; '
                   + (f'accepted by {_said(by)}'
                      + (f', {when_said(each["accepted_at"])}' if each.get('accepted_at') else '')
                      + (f': {_said(each["text"])}' if each.get('text') else '')
                      if by else 'not accepted by anyone'))
    return out


def blocks_from(held: Mapping[str, Any], name: str, figures: Sequence[dict[str, Any]] = (),
                rest: Sequence[dict[str, Any]] = (), several: bool = False,
                appendix: bool = False, system: Sequence[dict[str, Any]] = ()) -> list[dict[str, Any]]:
    """`content` as a report's blocks, from the data to the line: what was issued and the
    `figures` of its line over what it came from, then the sources, the steps, what they found,
    the `rest` of what the sheet has no room for, and the settings. A section with nothing to say
    is left out. `name` is the record's name in the project, and `several` is whether what was
    issued has cross terms between its channels, and `appendix` whether its points are listed at
    the back of the report. `system` is how a component's came from the system it is in
    (`from_system`), after the sources and ahead of what was made of them."""
    title, replaced, seen = held['title'], _replaced(held), set()
    head = [f'Environment: {_said(title["environment"])}, event {_said(title["event"])}'
            + (f', at {_said(title["location"])}' if title['location'] else '')]
    head += [f'Issued by {_said(title["issued_by"])}{_at_station(title)}, {when_said(title["issued_at"])}',
             *([f'Supersedes revision {title["supersedes"]["revision"]}']
               if title['supersedes'] else []),
             *([f'**{_upper(_replaced_said(title))}**'] if title.get('superseded_by') else []),
             *([f'**{since_words(title["since_issue"])}**'] if title.get('since_issue') else []),
             *([change_said(title['change'], title['revision'])] if title.get('change') else []),
             *([body.prose(held['tailoring']['says'])] if held.get('tailoring') else []),
             *([agents] if (agents := _agents_said(held)) else []),
             *_outside_text(held), *_data(title),
             *(['Every point of it is listed in the appendix at the back'] if appendix else [])]
    steps = _steps_text(held, replaced, seen)
    shakers = _shakers_text(held, seen) if several else ''
    findings = body.findings_text(held, replaced, _settled)
    called = {each['finding']: each['shown'] for each in held['findings']}
    seen |= {*called, *called.values()}
    told = {(unmarked(each['accepted'].get('finding') or each['finding']),
             each['accepted']['by'], each['accepted']['at'])
            for each in held['findings'] if each['accepted']}
    reproduce = held['reproduce']
    own = [said for said in dict.fromkeys(_preset_said(each, SHEET_TEXTS[0]) for each in {
        each['name']: each for each in held['presets'] if not each['reference']}.values())
        if said.lower() != OWN]

    def listed(lines: Sequence[str]) -> str:
        return '\n'.join(f'- {line}' for line in lines)

    first = [
        (f'## Derivation of {_said(_family(title))}, Revision {title["revision"]}',
         listed(head))]
    second = [
        ('### Sources', _sources_text(held) if held['inputs'] else ''),
        ('### Derivations It Rests On', _chain_text(held) if held['chain'] else ''),
        ('### Events Combined', _events_text(held)),
        ('### What Each Step Did', steps),
        ('### Several Shakers', shakers),
        ('### Data Quality', body.quality_text(held, seen, replaced)),
        ('### Findings', findings),
        ('### Settled at Screen', listed(sheet_lists.settled(held['lists']))),
        # under the findings they settle, and here all of them where any is of none of those
        ('### Acceptances', listed([] if all(
            (unmarked(each['finding']), each['by'], each['at']) in told
            for each in (*held['acceptances'], *held['void'])) else [
            f'{body.prose(found).rstrip(". ")}; accepted by {_said(each["by"])}, {when_said(each["at"])}'
            + (f', for revision {each["carried_from"]}' if each.get('carried_from') else '')
            + (', of the same content' if each.get('carried_from') and not each.get('why') else '')
            + (f': {_said(each["text"])}' if each['text'] else '')
            + (f'. **No longer holds: {each["why"]}**' if each.get('why') else '')
            for given in ([*held['acceptances'], *held['void']],)
            for each, found in zip(given, _unmarked(
                called.get(each['finding']) or with_unit(each['finding']) for each in given), strict=True)]))]
    third = [
        ('### Settings', body.settings_text(held, replaced, _who, _read_by, _operation, when_said)),
        # stated as what was read, not as requirements met
        ('### References', listed([
            *(body.prose(each) for each in held['references']),
            *([f"This project's own, with no published source: {', '.join(own)}"] if own else [])
        ])),
        ('### What This Does Not Cover', listed(held['limits'])),
        ('### To Reproduce', listed([
            f'{_operation("project.replay_derivation")} on {_said(name)} runs it again',
            (f'Made with Hertzforge {", ".join(reproduce["software"])}, record '
            f'`{reproduce["schema"]}`, SHA-256 `{reproduce["sha256"]}`'),
            ('The SHA-256 shows a record changed by accident or in passing. It is not a '
             'signature, and does not prove who issued the record or gave an approval'),
            'Readings here are to four figures and settings to six; the record holds them whole']))]

    def blocks(sections: Sequence[tuple[str, str]]) -> list[dict[str, Any]]:
        return [{'kind': 'text', 'tables': True, 'exact': True, 'entry': 3,
                 'text': f'{heading}\n\n{shown.readings(text)}'} for heading, text in sections if text]

    opening, = blocks(first)
    # off the page of the sheet before it
    opening |= {'new_page': True, 'entry': 2, 'standing': _standing(title),
                'of': [title['environment'], _family(title), title['revision']]}
    return [opening, *figures, *blocks(second[:1]), *system, *blocks(second[1:]), *rest, *blocks(third)]


def _superseded(held: Mapping[str, Any], page: Mapping[str, Any]) -> list[dict[str, Any]]:
    """A revision another took the place of, in short: what its sheet said beside its table, and
    where the rest is."""
    title = held['title']
    facts = [(name, line) for name, line in page['facts'] if name not in ('The rest', 'Not here')]
    lines = _outside_code('\n'.join(
        f'| {name} | {line.replace("|", "\\|")} |' for name, line in facts),
        (('the derivation report', 'a report of it alone'),))
    return [{'kind': 'text', 'tables': True, 'exact': True, 'tight': True, 'entry': 2,
             'standing': _standing(title), 'of': [
                 title['environment'], _family(title), title['revision']], 'text': (
                 f'## {_said(_family(title))}, Revision {title["revision"]}, Superseded by '
                 f'Revision {title["superseded_by"]}\n\n| Item | As recorded |\n| --- | --- |\n'
                 f'{lines}\n\nA report of this revision alone has the whole of its derivation. Its '
                 f'record begins `{held["reproduce"]["sha256"][:12]}`.')}]


def _issued_in(objects: Mapping[str, Any]) -> list[tuple[str, DerivationRecord]]:
    return [(name, record) for name, record in objects.items()
            if isinstance(record, DerivationRecord) and record.frozen]


def _revision_of(objects: Mapping[str, Any], name: str, revision: str
                 ) -> tuple[str, DerivationRecord]:
    """The record that issued a revision of a specification: of those that issued the name, or
    that took the place of one that did or had their place taken by one, the one of that letter."""
    issued = _issued_in(objects)
    family = {record.sha256 for _each, record in issued if record.specification is not None
              and name in (record.specification['name'], record.aliases.get(
                  record.specification['name'], record.specification['name']))}
    grown = 0
    while grown != len(family):
        grown = len(family)
        for _each, record in issued:
            before = (record.supersedes or {}).get('sha256')
            if before in family or record.sha256 in family:
                family |= {record.sha256, *([before] if before else [])}
    found = [(each, record) for each, record in issued
             if record.sha256 in family and record.revision == revision]
    if len(found) != 1:
        held = ', '.join(sorted({str(record.revision) for _each, record in issued
                                 if record.sha256 in family}))
        raise ValueError(f'{name!r} has no revision {revision} to report on; '
                         + (f'it has {held}' if held else 'no derivation issued it'))
    (each, record), = found
    assert record.specification is not None
    if kinds.unchanged(objects, record, record.specification['name'],
                       record.specification['sha256']) is None:
        raise ValueError(f'the project does not hold revision {revision} of {name!r} as it was '
                         'issued, so no report of it can be made: put it back as it was issued')
    return each, record


def _of_specification(objects: Mapping[str, Any], name: str, revision: str | None = None
                      ) -> list[tuple[str, DerivationRecord]]:
    """The records that issued the specification the project holds under this name, by its
    content too; none for one no derivation issued. ValueError for a name that is no
    specification's and for one that is not as it was issued."""
    if revision:
        return [_revision_of(objects, name, revision)]
    if not isinstance(objects.get(name), SPECIFICATIONS):
        raise ValueError(  # noqa: TRY004 - a name, whatever object has it
            f'the project holds no specification {name!r} to report on')
    named = [(each, record) for each, record in _issued_in(objects)
             if record.specification is not None and record.aliases.get(
                 record.specification['name'], record.specification['name']) == name]
    now = content_hash(objects[name])
    mine = [(each, record) for each, record in named
            if (record.specification or {})['sha256'] == now]
    if named and not mine:
        raise ValueError(f'{name!r} is not as revision {named[-1][1].revision} issued it, so no '
                         'report of it can be made: put it back as it was issued')
    return mine


def _line_blocks(held: Mapping[str, Any], page: Mapping[str, Any], record: DerivationRecord,
                 objects: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The figure that shows where the line came from: for each channel the records its level was
    found over, the limit taken over them and what was issued (`derivation_figures.lines_block`).
    None where the project holds neither the records nor the limit as the steps read them."""
    name = page['plot']['source']
    if name is not None and page['plot']['tones']:
        return _sweep_blocks(held, name, record, objects)
    if name is None or not isinstance(objects[name], (Psd, Srs)):
        return []
    spec, holds = objects[name], {}
    led = _led_to(held)
    combined = [step for step in led if step['step'] in {
        each['step'] for each in held['stages']['combine']}]

    def usable(step: Mapping[str, Any], key: str) -> list[str]:
        out = []
        for entry in record.steps[step['step'] - 1][{'read': 'reads', 'made': 'produced'}[key]]:
            now = kinds.unchanged(objects, record, entry['name'], entry['sha256'])
            if now is None or now == name or entry['name'] in held['roles'] or \
                    not isinstance(objects[now], (Psd, Srs)) or \
                    str(objects[now].ordinate_dim[0]) != str(spec.ordinate_dim[0]):
                continue
            holds[now] = entry['sha256']
            out.append(now)
        return out

    sources = next((found for step in combined if (found := usable(step, 'read'))), [])
    limit = next((found[0] for step in reversed(combined) if (found := usable(step, 'made'))), None)
    # the spectra of a shock limit's events, which are read from their records
    behind: dict[str, list[Any]] = {}
    if isinstance(spec, Srs):
        for step in combined:
            if step['operation'] == measured_behind.LIMIT_SHOCKS:
                behind = measured_behind.shock_spectra(
                    objects, record, step,
                    lambda name, sha256: kinds.unchanged(objects, record, name, sha256))
    if not sources and limit is None and not behind:
        return []
    inherited = {record.aliases.get(each['name'], each['name']) for each in held['inputs']
                 if each['inherited'] or each['class'] == 'table'}
    # a limit read off time histories has records behind it that no curve here can show
    unseen = list(dict.fromkeys(
        now for step in combined for entry in record.steps[step['step'] - 1]['reads']
        if (now := kinds.unchanged(objects, record, entry['name'], entry['sha256'])) is not None
        and isinstance(objects[now], TimeHistory))) if not behind else []
    taken = {entry['record']: entry['records_read'] for entry in held['quality']
             if isinstance(entry.get('records_read'), (list, tuple))}

    def of(each: str, dof: str) -> list[list[Any]]:
        obj = objects[each]
        own = [k for k in range(obj.num_records) if not isinstance(obj, Psd) or autospectrum(obj, k)]
        read = [k for k in own if k + 1 in taken.get(each, range(1, obj.num_records + 1))] or own
        return [[each, k] for k in read if str(obj.response_dof[k]) == dof] or (
            [[each, k] for k in read] if len(page['plot']['panels']) == 1 else [])

    panels = []
    for panel in page['plot']['panels']:
        if panel.get('beside'):
            continue
        dof = str(spec.response_dof[panel['record']])
        over = of(limit, dof)[:1] if limit else []
        came = [pair for each in sources if each not in inherited for pair in of(each, dof)]
        tables = [pair for each in sources if each in inherited for pair in of(each, dof)]
        # one line for every control is over the events of them all
        events = behind.get(dof, []) if len(page['plot']['panels']) > 1 else [
            each for of_one in behind.values() for each in of_one]
        if came or over or tables or events:
            panels.append({'record': panel['record'], 'label': dof, 'sources': came,
                           **({'tables': tables} if tables else {}),
                           **({'measured': measured_behind.drawn(events)} if events else {}),
                           **({'limit': over[0]} if over else {})})
    if not panels:
        return []
    out = []
    for k in range(0, len(panels), PLOTS_A_FIGURE):
        out.append({'kind': 'plot', 'source': name, 'mode': 'derived', 'holds': holds,
                    'sha256': held['title']['specification_sha256'],
                    'panels': panels[k:k + PLOTS_A_FIGURE],
                    'caption': f'{_family(held["title"])}, revision '
                               f'{held["title"]["revision"]}: from the data to the line'
                               + ('' if not unseen else '; not drawn: the time histories '
                                  + ', '.join(unseen) if len(unseen) < 4 else
                                  f'; not drawn: {len(unseen)} time histories')})
    return [{'kind': 'text', 'text': '### From the Data to the Line', 'entry': 3, 'heads': True,
             'tables': True, 'exact': True}, *out]


def _sweep_blocks(held: Mapping[str, Any], name: str, record: DerivationRecord,
                  objects: Mapping[str, Any]) -> list[dict[str, Any]]:
    """`_line_blocks` of a swept sine: the levels its limit was taken over, tables told apart from
    what was measured, the limit and the sweep that was issued."""
    spec = objects[name]
    step = next((step for step in reversed(_led_to(held))
                 if step['operation'] == measured_behind.LIMIT_SINES), None)
    if step is None or len(spec.tones) != 1:
        return []
    done = record.steps[step['step'] - 1]

    def levels(entries: Sequence[Mapping[str, Any]]) -> list[tuple[str, str, Any]]:
        return [(now, dof, curve) for entry in entries
                if (now := kinds.unchanged(objects, record, entry['name'], entry['sha256']))
                for dof, curve in measured_behind.sine_levels(
                    objects, now, str(done['params'].get('amplitude') or ''))]

    came, limit = levels(done['reads']), levels(done['produced'])
    if not came:
        return []
    inherited = {record.aliases.get(each['name'], each['name']) for each in held['inputs']
                 if each['inherited'] or each['class'] == 'table'}
    panels = []
    alone = len(spec.response_dof) == 1
    for k, dof in enumerate(map(str, spec.response_dof)):
        its = [(now, curve) for now, of, curve in came if alone or of in ('', dof)]
        tables = [curve for now, curve in its if now in inherited]
        measured = [curve for now, curve in its if now not in inherited]
        over = [curve for _now, of, curve in limit if alone or of in ('', dof)][:1]
        tone = spec.tones[0]
        x, first = np.unique(np.asarray(tone.frequency, float), return_index=True)
        panels.append({
            'record': k, 'label': dof, 'of': 'level',
            'line': measured_behind.kept(x, np.asarray(tone.amplitude, float)[first, k]),
            **({'measured': measured_behind.drawn(measured)} if measured else {}),
            **({'own_tables': [measured_behind.kept(*curve[1:]) for curve in tables]}
               if tables else {}),
            **({'own_limit': measured_behind.kept(*over[0][1:])} if over else {})})
    return [{'kind': 'text', 'text': '### From the Data to the Line', 'entry': 3, 'heads': True,
             'tables': True, 'exact': True},
            *({'kind': 'plot', 'source': name, 'mode': 'derived', 'holds': {},
               'sha256': held['title']['specification_sha256'],
               'panels': panels[k:k + PLOTS_A_FIGURE],
               'caption': f'{_family(held["title"])}, revision {held["title"]["revision"]}: from '
                          'the data to the line'}
              for k in range(0, len(panels), PLOTS_A_FIGURE))]


def _as_issued(page: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The first plots of a specification with no line to draw from its data: what was issued, so
    that a person who opens the report sees it ahead of its tables."""
    panels = page['plot']['panels'][:PLOTS_A_FIGURE] if page['plot']['source'] else []
    return [_plot_of(page, panels, f'{_caption_said(page, len(panels))}, as issued')] \
        if panels else []


def _by_event(read: Sequence[Read]) -> list[tuple[tuple[str, str], list[Read]]]:
    """What was issued, by environment and event in the project's order, each with its revisions
    in the order of their letters."""
    out: dict[tuple[str, str], list[Read]] = {}
    for each in read:
        title = each[0]['title']
        out.setdefault((title['environment'], title['event']), []).append(each)
    return [(event, _in_order(held)) for event, held in out.items()]


def _in_order(held: Sequence[Read]) -> list[Read]:
    """Each specification of an event in the project's order, its revisions A, B and so on."""
    first: dict[str, int] = {}
    for each in held:
        first.setdefault(_family(each[0]['title']), len(first))

    def place(each: Read) -> tuple[int, int, str]:
        letter = str(each[0]['title']['revision'])
        return first[_family(each[0]['title'])], len(letter), letter     # AA is after Z

    return sorted(held, key=place)


@with_names
def derivation_blocks(objects: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The blocks for every issued derivation in a project: the one page of each, then the whole
    of it, and in short what a later revision took the place of. None when it has none, so a
    report without one is as it was."""
    read = [each for _event, held in _by_event(_read(_issued_in(objects), objects)) for each in held]
    return [*(block for each in read for block in _derived(each, objects)),
            *_appendices(read, new_page=False)]


def _appendices(read: Sequence[Read], new_page: bool) -> list[dict[str, Any]]:
    """The points of each specification told whole, at the back of a report; the first of them on a
    `new_page` where what is before it is a page of its own."""
    out = [block for each in read if not each[0]['in_short'] for block in appendix_blocks(each[1])]
    if out and new_page:
        out[0] = {**out[0], 'new_page': True}
    return out


#: what `_read` has of a record: its `content`, its `sheet`, its name and itself
Read = tuple[dict[str, Any], dict[str, Any], str, DerivationRecord]


def _read(records: Sequence[tuple[str, DerivationRecord]], objects: Mapping[str, Any]
          ) -> list[Read]:
    """`content` and `sheet` of each record, with its name and itself."""
    out = []
    for name, record in records:
        life = objects.get(record.aliases.get(record.environment, record.environment))
        held = content(record, life if isinstance(life, Environment) else None, objects)
        last = superseded_by(record, objects)
        held['title'] |= {'superseded_by': last and last[0], 'superseded_at': last and last[1],
                          'record': record.sha256, 'since_issue': since_issue(record, objects)}
        # beside the one that took its place it is told in short; asked for alone it is told whole
        held['in_short'] = any((other.supersedes or {}).get('sha256') in (record.sha256, record.seal)
                               for _name, other in records)
        held['roles'] = {each['name'] for each in held['inputs'] if each['role']}
        out.append((held, _sheet_of(held, record, objects, AS_SHOWN, SHEET_ROWS), name, record))
    return out


@with_names
def sheet_report(objects: Mapping[str, Any], specification: str | None = None,
                 revision: str | None = None) -> Report:
    """The specification sheet alone, as a report of one printed page, and of the lists after it
    where it has any (`sheet_lists`): `sheet_blocks` and nothing else, under its own heading, which
    is the report's title and is not drawn twice (`report.standing`). It prints as any report does (`Project.export_report_pdf`).

    `specification` names the one it is of, and may be left out where a project has issued one. A
    name that cannot be found as it was issued, and none given where there is not one, is a
    ValueError. `revision` is the letter of the one wanted where the specification has several,
    whatever name each was issued under; without it the sheet is of what the name holds."""
    if specification is not None and not revision:
        specification = issued_object(objects, specification)
    records = _issued_in(objects) if specification is None else \
        _of_specification(objects, specification, revision)
    if not records and specification is not None:
        refuse_stale(objects, specification)
        raise ValueError(f'a specification sheet is of an issued specification, and no derivation '
                         f'issued {specification}')
    if len(records) != 1:
        names = ', '.join((record.specification or {})['name'] for _name, record in records)
        raise ValueError('a specification sheet is of one issued specification; '
                         + (f'name one of {names}' if names else 'none is issued'))
    ((_held, page, _name, _record),) = _read(records, objects)
    first, *rest = sheet_blocks(page)
    del first['new_page']
    return Report(_title_said(page['title']).replace('`', ''), [first, *rest])


def _outside_code(text: str, pairs: Sequence[tuple[str, str]]) -> str:
    """A text with some of its words for others, but in what is set as code, which a person named."""
    parts = re.split(r'(`[^`]*`)', text)
    for k in range(0, len(parts), 2):
        for old, new in pairs:
            parts[k] = parts[k].replace(old, new)
    return ''.join(parts)


#: what a sheet says of the derivation report, where that is the report it is a page of
_IN_THIS = (('See the derivation report: ', 'See in this report: '),
            ('the derivation report', 'this report'))


def _sheet_within(read: Read) -> list[dict[str, Any]]:
    """The sheet of a derivation as a page of the report that has the derivation too."""
    return [{**block, 'text': _outside_code(block['text'], _IN_THIS)} if block.get('text') else block
            for block in sheet_blocks(read[1])]


def _derived(read: Read, objects: Mapping[str, Any], within: bool = False) -> list[dict[str, Any]]:
    """One derivation's part of a report: its sheet, then the whole of it on a page of its own.
    `within` a report that has the figure of its line ahead of it and its sheet at the end
    (`specification_blocks`), only the whole of it, which follows on."""
    held, page, name, record = read
    if held['in_short']:
        return _superseded(held, page)
    said = {'several': bool((page['plot']['between'] or {}).get('written')),
            'appendix': bool(appendix_blocks(page)),
            'system': from_system.blocks(held['lists']['system'], objects)}
    if within:
        opening, *others = blocks_from(held, name, (), rest_blocks(page), **said)
        del opening['new_page']
        return [opening, *others]
    return [*sheet_blocks(page), *blocks_from(
        held, name, _line_blocks(held, page, record, objects), rest_blocks(page), **said)]


def _summary(read: Sequence[Read]) -> dict[str, Any]:
    """Every specification issued, a line each, with how it stands."""
    rows, records = [], []
    for _event, held in _by_event(read):
        for content_, _page, _name, record in held:
            title = content_['title']
            records.append(record.sha256)
            rows.append([_said(_family(title)), str(title['revision']),
                         f'{_said(title["event"])} of {_said(title["environment"])}',
                         title['form'] or 'kind not recorded', when_said(title['issued_at']),
                         _replaced_said(title) if title['superseded_by'] else
                         'not current: inputs changed since issue' if title['since_issue'] else
                         'in force'])
    return {'kind': 'text', 'tables': True, 'exact': True, 'stands': records, 'text': body.pipes(
        ['Specification', 'Revision', 'Event', 'Specified as', 'Issued', 'Stands'], rows)}


def _of_event(event: tuple[str, str], read: Sequence[Read], objects: Mapping[str, Any]
              ) -> list[dict[str, Any]]:
    """An event's part of a report: what it is, its line over the data it came from, then the
    derivation of each specification of it. Each follows the one before it on the page."""
    title = read[0][0]['title']
    current = [each for each in read if not each[0]['in_short']]
    said = [f'- Specified as {title["form"]}'] if title['form'] else []
    if title['duration_s'] is not None:
        said.append(f'- Lasts {lasting_whole(title["duration_s"])} each time, '
                    f'{count_of(title["occurrences"], "time")} in the life')
    said += [f'- {_said(_family(each[0]["title"]))}, revision '
             f'{each[0]["title"]["revision"]}: {_sources(each[0])}. '
             f'{_statistic(each[0], WHOLE)}' for each in current]
    out: list[dict[str, Any]] = [{
        'kind': 'text', 'entry': 1, 'exact': True, 'tables': True,
        'text': f'## Environment {_said(event[0])}, Event {_said(event[1])}\n\n' + '\n'.join(said)}]
    for held, page, _name, record in current:
        if page['plot']['source'] is None:
            out.append({'kind': 'text', 'exact': True, 'text': (
                f'The project does not hold {_said(held["title"]["specification"])}, revision '
                f'{held["title"]["revision"]}, or does not hold it as it was issued, so nothing '
                'is drawn of it.')})
        out += _line_blocks(held, page, record, objects) or _as_issued(page)
    return [*out, *(block for each in read for block in _derived(each, objects, within=True))]


def report_title(blocks: Sequence[Mapping[str, Any]]) -> str:
    """What a report of these blocks (`specification_blocks`) is called: the one derivation it is
    of, or the environments of several."""
    of = [block['of'] for block in blocks if block.get('of')]
    if len(of) == 1:
        return f'Derivation of {of[0][1]}, Revision {of[0][2]}'
    environments = dict.fromkeys(each[0] for each in of)
    if not environments:
        return 'Specification Report'
    return f'Specifications of {" and ".join(environments)}' if len(environments) < 3 else \
        f'Specifications of {len(environments)} environments'


@with_names
def specification_blocks(objects: Mapping[str, Any], specification: str | None = None,
                         revision: str | None = None) -> list[dict[str, Any]]:
    """The body of the Specification template (`core.report.specify_template`): each issued
    specification under its environment and event, its line drawn over the data it came from, then
    its derivation, after a table of contents. The sheets come after them, a page each, so that no
    other section leaves a page unfinished for one, and the tables of points are at the back
    (`appendix_blocks`). Where a project has issued
    none, each specification it holds, under its name and said not to be issued. `specification`
    names the one wanted, and a name that cannot be found as it was issued is a ValueError."""
    if specification is not None and not revision:
        specification = issued_object(objects, specification)
    records = _issued_in(objects) if specification is None else \
        _of_specification(objects, specification, revision)
    if records:
        read = _read(records, objects)
        in_turn = [each for _event, held in _by_event(read) for each in held]
        return [_summary(read),
                {'kind': 'text', 'text': '## Contents', 'contents': True, 'exact': True},
                *(block for event, held in _by_event(read)
                  for block in _of_event(event, held, objects)),
                *(block for each in in_turn if not each[0]['in_short']
                  for block in _sheet_within(each)),
                *_appendices(in_turn, new_page=True)]
    if specification is not None:
        refuse_stale(objects, specification)
    from .lab_pages import requirements_block, unissued_blocks

    names = [name for name, obj in objects.items() if isinstance(obj, SPECIFICATIONS)
             ] if specification is None else [specification]
    out: list[dict[str, Any]] = []
    for name in names:
        obj = objects[name]
        stale = stale_in(objects, name)
        if stale:
            # one of all the project holds: the others are still reported on
            out.append({'kind': 'text', 'text': (
                f'## {_said(name)}\n\nNot drawn, since it is not to be used. '
                f'{_said("; ".join(stale))}.')})
            continue
        out += unissued_blocks(name, obj, new_page=bool(out))
        if specification is not None:
            # one that was asked for by name is to be run from, so what a laboratory needs besides
            # its levels goes with it, and says what nobody has settled
            out.append(requirements_block(name, {}))
    return out
