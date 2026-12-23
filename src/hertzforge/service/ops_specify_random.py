"""Combine, Shape and Margin for a random event on one control, each a step of its own on the
derivation (`ops_environment.step_of`): the limit over an event's sources by a named statistic, a
profile a controller plays drawn over that limit, and the margin added to the profile.

The mathematics is `core.field_limit` and `core.profile_shape`; the margins' values are
`core.mission.MARGINS`. What a source's event says of it, its weight and its uncertainty, is read
here for Derive Specification as well (`source_terms`), so the two combine sources one way."""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any, NamedTuple

import numpy as np

from hertzforge.core.derivation import acceptance_of, being_replayed
from hertzforge.core.environment import content_hash
from hertzforge.core.field_limit import FieldLimit, gather, records_needed
from hertzforge.core.mission import FREE, MARGINS
from hertzforge.core.mission import margin as margin_of
from hertzforge.core.profile_shape import (
    ASSUMED_SIGMA_DB,
    MOST_LINES,
    SLACK_DB,
    SLOPES,
    STATISTIC_PRESETS,
    breakpoint_trade,
    overshoot,
    plateau,
)
from hertzforge.core.specify_findings import SpecifyFinding

from . import views as v
from .descriptors import Operation, Option, Param, Resolved
from .ops_environment import INSIDE, step_of
from .ops_project import MORE_RECORDS, RECORDS
from .ops_specify import (
    ADDERS,
    CONFIDENCE,
    COVERAGE,
    DOF,
    MORE,
    SIGMA,
    WEIGHTS,
    chosen_sources,
    drawn_sources,
    listed_sources,
    unlisted,
)
from .protocol import bad_request, core_refusals, refused
from .waterfalls import unit_text

COMBINE, SHAPE, MARGIN = ('project.combine_sources', 'project.shape_profile',
                          'project.add_margin')
#: what a value with no published source is said to rest on. A step's preset says it in its name
#: and leaves its reference blank, so it is not listed among a report's references
OWN = "this project's own"
#: the fewest records whose own scatter is used; under it the documents assume one
FEWEST_RECORDS = 3
FEWEST_REFERENCE = 'NASA-STD-7001C (2026), 4.5.2; SMC-S-016 (2014), B.1.1'
#: how the overshoot allowed is raised until the breakpoints allowed will do, dB, and the most it
#: is raised to; this project's own
OVERSHOOT_STEP_DB, MOST_OVERSHOOT_DB = 0.5, 40.0
#: the most lines a profile is fitted over; this project's own, so an answer takes seconds
MOST_SHAPED = 20000
#: the most breakpoints Suggest looks through, as many as the field takes
MOST_BREAKPOINTS = 60


# ---- what an event says of its sources ------------------------------------------------------


class SourceTerms(NamedTuple):
    """How a set's sources are weighed: `weight` and `adder_db` by source, empty where every
    source is read alike, what to say of them, and the class of each source an event lists."""

    weight: dict[str, float]
    adder_db: dict[str, float]
    notes: list[str]
    classes: dict[str, str]

    def settings(self) -> dict[str, dict[str, float]]:
        """The arguments `Project.source_limit` takes them as; none for sources read alike."""
        return {key: held for key, held in (('weight', self.weight), ('adder_db', self.adder_db))
                if held}

    def recorded(self, params: Resolved) -> Resolved:
        """The params with the values used filled in, so a replay, which has no event to ask,
        reads the same. One left blank was not chosen by whoever sent the form."""
        filled = {'weights': _lines(self.weight), 'adders': _lines(self.adder_db)}
        blank = {key for key in filled if not str(params[key]).strip()}
        return Resolved({**params, **filled}, params.given - blank)


def _lines(held: Mapping[str, float]) -> str:
    return ''.join(f'{name}: {value!r}\n' for name, value in held.items())


def _typed(text: str, what: str) -> dict[str, float]:
    """'Name: number' entries, as {name: number}: a line each, or in one line between
    semicolons."""
    out: dict[str, float] = {}
    for line in filter(None, (each.strip() for each in text.split('\n' if '\n' in text else ';'))):
        name, colon, number = line.rpartition(':')
        try:
            value = float(number)
        except ValueError:
            colon = ''
        if not colon or not name.strip() or not math.isfinite(value):
            raise bad_request(f'{what} is "Name: number" for each source, not {line!r}')
        if name.strip() in out:
            raise bad_request(f'{what} names {name.strip()} twice')
        out[name.strip()] = value
    return out


def source_terms(project: Any, params: Mapping[str, Any], names: Sequence[str],
                 largest: bool) -> SourceTerms:
    """The weight and the uncertainty adder of each of these sources: what the event the
    derivation is for says of them, unless `weights` or `adders` says otherwise. An adder may
    name a class of the event's sources, which is every source of that class; one that names a
    source goes before one that names its class.

    A limit that is the `largest` record is not changed by a weight: the event's are left out and
    said to be, and typed ones are the core's to refuse."""
    listed = listed_sources(project, params.get('derivation') or '')
    listed = {name: listed[name] for name in names if name in listed}
    classes = {name: each['class'] for name, each in listed.items()}
    notes: list[str] = []
    typed = _typed(params['weights'], 'Weight')
    weight = {name: typed.get(name, float(listed[name]['weight']) if name in listed else 1.0)
              for name in names}
    for name in typed:
        if name not in names:
            raise refused(f'a weight is given for {name!r}, which is not one of the sources read')
    if len(set(weight.values())) == 1:
        weight = {}
    elif largest and not typed:
        said = ', '.join(f'{name} {value:g}' for name, value in weight.items())
        notes.append(f'The weights the event states ({said}) were not applied: this limit is the '
                     'largest record, which no weight changes.')
        weight = {}
    elif not typed:
        notes.append('Weighted as the event states: '
                     + ', '.join(f'{name} {value:g}' for name, value in weight.items()) + '.')
    added = _typed(params['adders'], 'Uncertainty')
    for key in added:
        if key not in names and key not in classes.values():
            raise refused(f'an uncertainty is given for {key!r}, which is neither a source read '
                          'nor the class of one in the event')
    adder = {}
    for name in names:
        kind = classes.get(name)
        value = added.get(name, added.get(kind, None) if kind else None)
        if value is None and name in listed:
            value = float(listed[name]['uncertainty_db'])
            if value:
                notes.append(f'{value:g} dB of uncertainty added to {name}, as the event states.')
        elif name not in added and value:
            notes.append(f'{value:g} dB of uncertainty added to {name}, as to every {kind} '
                         'source.')
        if value:
            adder[name] = value
    return SourceTerms(weight, adder, notes, classes)


def unweighed(project: Any, derivation: str, names: Sequence[str]) -> list[str]:
    """What the derivation's event says of these sources that a reading of the limit does not
    apply, in words: a weight or an uncertainty adder."""
    listed = listed_sources(project, derivation)
    of = [name for name in names if name in listed and (
        listed[name]['weight'] != 1.0 or listed[name]['uncertainty_db'] != 0.0)]
    if not of:
        return []
    said = ', '.join(of)
    return [(f'The weight and the uncertainty the event states for {said} are not in this reading; '
            'Combine Sources and Derive Specification apply them.')]


def said_of_classes(classes: Mapping[str, str]) -> str:
    """Sources of different classes, each class with its sources; '' where there is one."""
    if len(set(classes.values())) < 2:
        return ''
    held = {kind: [name for name, of in classes.items() if of == kind]
            for kind in dict.fromkeys(classes.values())}
    return ('Sources of different classes are combined: '
            + '; '.join(f'{kind}, {", ".join(names)}' for kind, names in held.items()) + '.')


# ---- what a limit rests on --------------------------------------------------------------------


def own_preset(name: str, sets: Mapping[str, Any]) -> dict[str, Any]:
    """A preset with no published source, as a step holds it."""
    return {'name': f'{name}, {OWN}', 'reference': '', 'sets': dict(sets)}


def rests_on(preset: Mapping[str, Any]) -> str:
    """A preset's source in words."""
    said = preset['reference'] or OWN
    return said[0].upper() + said[1:]


def statistic_preset(limit: FieldLimit) -> dict[str, Any]:
    """The statistic as a step names it: with its published source when its coverage and
    confidence are a named pair's, and as this project's own otherwise."""
    if limit.statistic == 'tolerance':
        sets = {'coverage': limit.coverage, 'confidence': limit.confidence}
        for each in STATISTIC_PRESETS.values():
            if (each.coverage, each.confidence) == (limit.coverage, limit.confidence):
                return {'name': each.key, 'reference': each.reference, 'sets': sets}
        return own_preset('Coverage and confidence stated', sets)
    name = {'envelope': 'Envelope', 'distribution_free': 'Distribution-free limit',
            'mean_k': 'Mean plus k sigma'}[limit.statistic]
    sets = {} if limit.statistic == 'envelope' else (
        {'k': limit.factor} if limit.statistic == 'mean_k' else
        {'coverage': limit.coverage, 'confidence': limit.confidence})
    return own_preset(name, sets)


def term_presets(terms: SourceTerms) -> list[dict[str, Any]]:
    """The weighting and the adders as a step names them, where there are any."""
    return [own_preset(name, held)
            for name, held in (('Weight per source', terms.weight),
                               ('Uncertainty per source', terms.adder_db)) if held]


def _effective(weight: Mapping[str, float], per_record: Sequence[str]) -> int:
    """The records the factor is taken at (`profile_shape.sourced_limit`)."""
    w = np.array([weight.get(name, 1.0) for name in per_record])
    return math.floor(w.sum() ** 2 / np.sum(w ** 2) + 1e-9)


def record_count(limit: FieldLimit, terms: SourceTerms, per_record: Sequence[str],
                 coverage: float, confidence: float) -> tuple[int, int, list[SpecifyFinding]]:
    """(the records a limit counts, the records it needs, and a finding when it is short). A
    limit with a standard deviation of the records' own needs three; the largest record needs as
    many as `records_needed` gives; one whose deviation is stated needs one. The finding blocks
    an issue where the limit is a distribution-free one, which then is not what it says."""
    count = _effective(terms.weight, per_record)
    if limit.statistic in ('envelope', 'distribution_free'):
        need = records_needed(coverage, confidence)
        effect = (f'The largest of fewer than {need} records does not stand above '
                  f'{coverage:.0%} of the population with {confidence:.0%} confidence.')
    elif limit.sigma_db is None and limit.factor:
        need = FEWEST_RECORDS
        effect = ('The standard deviation is estimated from too few records to be relied on; '
                  f'{ASSUMED_SIGMA_DB:g} dB is assumed under {FEWEST_RECORDS} in '
                  f'{FEWEST_REFERENCE}, and is stated here as the standard deviation.')
    else:
        return count, 1, []
    if count >= need:
        return count, need, []
    whole = '' if count == len(per_record) else f', the effective count of {len(per_record)}'
    # the coverage and confidence of a distribution-free limit are all it claims, and here the
    # count does not bear them out; the others claim no more than their records give
    severity = {'severity': 'blocks'} if limit.statistic == 'distribution_free' else {}
    return count, need, [SpecifyFinding.of(
        'few_records', **severity, record_name=', '.join(dict.fromkeys(per_record)), measured=float(count),
        measure=f'records{whole}', limit=float(need), effect=effect,
        details={'records': len(per_record), 'effective': count, 'needed': need})]


def describe_sources(step: Any, chosen: Sequence[tuple[str, Sequence[int]]], terms: SourceTerms,
                     found: Sequence[SpecifyFinding], limit: FieldLimit) -> None:
    """Write to a step what each source was, what was found, and the presets used."""
    for name, records in chosen:
        entry: dict[str, Any] = {'record': name, 'records_read': [k + 1 for k in records]}
        if name in terms.classes:
            entry['class'] = terms.classes[name]
        entry['notes'] = [f'{len(records)} records read'
                          + (f', of class {terms.classes[name]}' if name in terms.classes else '')
                          + (f', weight {terms.weight[name]:g}' if name in terms.weight else '')
                          + (f', {terms.adder_db[name]:g} dB of uncertainty added'
                             if name in terms.adder_db else '')]
        step.quality.append(entry)
    put_findings(step, chosen[0][0], found)
    step.presets += [statistic_preset(limit), *term_presets(terms)]


def put_findings(step: Any, record: str, found: Sequence[SpecifyFinding]) -> None:
    """Findings on a step: in words among the notes of what it read, and whole beside them."""
    if found:
        step.quality.append({'record': record, 'notes': [each.describe() for each in found],
                             'findings': [each.as_dict() for each in found]})


# ---- a margin under zero ------------------------------------------------------------------------


def below_zero(project: Any, params: Mapping[str, Any], names: Sequence[str],
               decibels: float) -> SpecifyFinding | None:
    """The finding of a margin under zero that a person has accepted, None for one that is not
    under zero, and a refusal for one nobody has accepted, naming what to accept. The acceptance
    is the derivation's, by the name given here, which holds the values lowered: it is of this
    margin on these levels and of no other. A replay computes what a record already holds, and
    asks for none."""
    if decibels >= 0.0:
        return None
    from hertzforge.core.canonical import digest

    of = (f'{", ".join(names)} '
          f'[{digest([content_hash(project[name]) for name in names])[:8]}]')
    found = SpecifyFinding.of('margin_below_zero', record_name=of, measured=float(decibels),
                              unit='dB', measure='of margin', limit=0.0,
                              effect='The test is under the environment it is for.')
    inside = params.get('derivation') or ''
    held = acceptance_of(project[inside] if inside else None, found.name)
    if held is None and being_replayed() is not None:
        return found
    if held is None and not inside:
        raise refused(f'a margin of {decibels:g} dB lowers the test under its environment, and '
                      'is taken only as a step of a derivation, where a person accepts it')
    if held is None:
        raise refused(f'a margin of {decibels:g} dB lowers the test under its environment. A '
                      f'person accepts "{found.name}" with Accept a Finding first')
    found.details['accepted_by'] = held['by']
    return found


# ---- edits in place ---------------------------------------------------------------------------


def _change(before: Any, after: Any) -> str:
    """What an edit did to the levels, in words: the most each way over the lines of both."""
    from hertzforge.core.compliance import log_interpolate

    def autos(spec: Any) -> dict[str, np.ndarray]:
        references = spec.reference_dof or list(spec.response_dof)
        return {dof: np.abs(np.asarray(spec.ordinate[k])) for k, dof in
                enumerate(spec.response_dof) if references[k] == dof}

    was, now = autos(before), autos(after)
    moved = [0.0]
    for dof in was.keys() & now.keys():
        f = np.union1d(before.abscissa, after.abscissa)
        with np.errstate(all='ignore'):
            db = 10.0 * np.log10(log_interpolate(f, after.abscissa, now[dof])
                                 / log_interpolate(f, before.abscissa, was[dof]))
        moved += [float(x) for x in db[np.isfinite(db)]]
    said = [f'{word} by up to {abs(by):.3g} dB' for word, by in
            (('raised', max(moved)), ('lowered', min(moved))) if abs(by) > SLACK_DB]
    ends = [(float(spec.abscissa[0]), float(spec.abscissa[-1])) for spec in (before, after)]
    if ends[0] != ends[1]:
        said.append(f'its band changed from {ends[0][0]:g} to {ends[0][1]:g} Hz to '
                    f'{ends[1][0]:g} to {ends[1][1]:g} Hz')
    return ', '.join(said) or 'its levels were not changed'


def _limit_behind(project: Any, inside: str, name: str) -> str | None:
    """The limit the last Shape Profile that led to this object was fitted over, by the name it
    has now; None where none did, or the limit is not in the project."""
    record = project[inside]
    wanted = {name}
    for step in reversed(record.steps):
        if wanted & {each['name'] for each in step['produced']}:
            if step['operation'] == SHAPE:
                limit = step['reads'][0]['name']
                limit = record.aliases.get(limit, limit)
                return limit if limit in project else None
            wanted |= {each['name'] for each in step['reads']}
    return None


def under_limit(project: Any, inside: str, name: str) -> list[SpecifyFinding]:
    """The finding of a profile that, edited, is below the limit it was shaped over, at any line
    of the limit's or past an end of the profile."""
    behind = _limit_behind(project, inside, name)
    if behind is None:
        return []
    spec, limit = project[name], _limit_of(project, behind)
    references = spec.reference_dof or list(spec.response_dof)
    found = []
    for k, dof in enumerate(spec.response_dof):
        if references[k] != dof:
            continue
        try:
            strip = overshoot((spec.abscissa, np.abs(np.asarray(spec.ordinate[k]))), 0.0, limit)
        except ValueError:              # they share no frequency
            low, lines, uncovered = 0.0, limit.frequencies, len(limit.frequencies)
        else:
            low, uncovered = strip.lowest, strip.uncovered
            with np.errstate(invalid='ignore'):
                lines = strip.frequencies[~(strip.db >= -10.0 * SLACK_DB)]
        if low >= -10.0 * SLACK_DB and not uncovered:
            continue
        effect = 'The test is under the limit it was shaped over there.'
        if uncovered:
            effect += f' The profile does not reach {uncovered} of the limit\'s lines.'
        found.append(SpecifyFinding.of(
            'profile_under_limit', record_name=name, channel_name=dof,
            bands=((float(lines[0]), float(lines[-1])),),
            measured=max(-low, 0.0), unit='dB', measure=f'under {behind}', effect=effect))
    return found


@contextmanager
def edit_step(project: Any, op_id: str, params: Mapping[str, Any], stage: str,
              decibels: float = 0.0) -> Iterator[None]:
    """Run an edit in place of `params['specification']` as a step of the derivation its
    `derivation` param names, saying what it did to the levels; with none named, just run it. A
    step that lowers by `decibels` as a margin is held to `below_zero`."""
    if not params.get('derivation'):
        yield
        return
    name = params['specification']
    before = project[name]
    lowered = below_zero(project, params, [name], decibels)
    with step_of(project, op_id, params, stage, {'specification': [name]}) as step:
        yield
        step.produced.append(name)
        step.note = f'{name}: {_change(before, project[name])}.'
        step.quality.append({'record': name, 'notes': [step.note]})
        # a margin under zero says it already
        put_findings(step, name, under_limit(project, params['derivation'], name)
                     if lowered is None else [lowered])


# ---- Combine ------------------------------------------------------------------------------------

STATISTIC = Param('statistic', 'Limit', 'enum', default='P95/50', options=(
    *(Option(key, f'{key}, {each.label.lower()}') for key, each in STATISTIC_PRESETS.items()),
    Option('tolerance', 'Own coverage and confidence'),
    Option('distribution_free', 'Distribution-free'), Option('envelope', 'Envelope'),
    Option('mean_k', 'Mean plus k sigma'), Option('mean_db', 'Mean plus decibels')))
ABOVE = Param('above_db', 'Above the mean', 'number', default=3.0, unit='dB', min=0.0, max=40.0,
              step=0.5, shown_with=('statistic', 'mean_db'))
K_ABOVE = Param('k', 'k', 'number', default=2.0, min=-10.0, max=20.0, step=0.1,
                shown_with=('statistic', 'mean_k'))
KEEP = Param('keep', 'Keep', 'boolean', default=False)


def _asked(params: Mapping[str, Any]) -> tuple[dict[str, Any], Resolved, list[str]]:
    """(what `Project.source_limit` takes, the params with a named statistic's own pair filled
    in, and a note where that replaced one that was sent)."""
    assert isinstance(params, Resolved)
    statistic, notes = params['statistic'], []
    named = STATISTIC_PRESETS.get(statistic)
    if named is not None:
        pair = {'coverage': named.coverage, 'confidence': named.confidence}
        if any(key in params.given and params[key] != value for key, value in pair.items()):
            notes.append(f'{statistic} sets its own coverage and confidence, {named.coverage:g} '
                         f'and {named.confidence:g}; the ones given were not used.')
        params = Resolved({**params, **pair}, params.given - set(pair))
    settings = {'statistic': ('tolerance' if named else 'mean_k' if statistic == 'mean_db'
                              else statistic),
                'coverage': params['coverage'], 'confidence': params['confidence']}
    if statistic == 'mean_db':
        settings['k'] = 0.0
    elif statistic == 'mean_k':
        settings['k'] = params['k']
    if params['sigma_db'] > 0.0:
        if settings['statistic'] in ('tolerance', 'mean_k') and statistic != 'mean_db':
            settings['sigma_db'] = params['sigma_db']
        elif 'sigma_db' in params.given:
            notes.append('The standard deviation stated was not used: this limit takes none.')
    return settings, params, notes


def _raised(limit: FieldLimit, decibels: float) -> FieldLimit:
    from dataclasses import replace

    return replace(limit, levels=limit.levels * 10.0 ** (decibels / limit.fieldset.db_scale))


def _as_psd(project: Any, limit: FieldLimit, first: str, dof: str, comment: str) -> Any:
    """The limit as a PSD of one record on the lines it was taken over."""
    from hertzforge.core.data import Psd

    dofs = sorted(set(limit.fieldset.dofs))
    if not dof and len(dofs) != 1:
        raise refused(f'the set spans {", ".join(dofs)}; name the DOF the limit is written at')
    data = project[first]
    width = getattr(data, 'bandwidth', None)
    if width is not None:
        # bands stay bands: the lines are the first source's, or some of them
        at = np.searchsorted(data.abscissa, limit.frequencies)
        width = np.asarray(width)[at]
    # the levels are in SI whatever the source was typed in
    made = Psd(limit.frequencies.copy(), [limit.levels.copy()], response_dof=[dof or dofs[0]],
               ordinate_dim=limit.fieldset.dim, comment=comment, bandwidth=width)
    # simulated when any record is, and the records' label only when all agree
    made.source = limit.source
    return made


def combine_sources(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.combine_sources`: the limit over the chosen records of one source or of several,
    by a named statistic, as a PSD of its own (`Project.source_limit`). Without `keep` it is only
    drawn. The weights and the uncertainty adders are the event's unless given."""
    settings, params, notes = _asked(params)
    chosen = chosen_sources(project, params)
    names = [name for name, _records in chosen]
    for name in names:
        if type(project[name]).__name__ != 'Psd':
            raise refused(f'{name} is not a set of PSDs; Derive Specification reads the others')
    terms = source_terms(project, params, names,
                         settings['statistic'] in ('envelope', 'distribution_free'))
    params = terms.recorded(params)
    pairs = [(name, record) for name, held in chosen for record in held]
    per_record = [name for name, _record in pairs]
    if params['statistic'] == 'mean_db' and len(pairs) == 1:
        settings['sigma_db'] = ASSUMED_SIGMA_DB         # k is zero: it enters nothing
    with core_refusals():
        limit = project.source_limit(pairs, **settings, **terms.settings())
    if params['statistic'] == 'mean_db':
        limit = _raised(limit, params['above_db'])
        said = f'mean in dB plus {params["above_db"]:g} dB over {len(pairs)} records'
        preset = own_preset('Mean plus decibels', {'above_db': params['above_db']})
    else:
        said, preset = limit.describe(), statistic_preset(limit)
    count, need, found = record_count(limit, terms, per_record, params['coverage'],
                                      params['confidence'])
    apart = unlisted(project, params['derivation'], names)
    notes += [each for each in (said_of_classes(terms.classes), apart) if each]
    notes += [*terms.notes, *limit.notes]
    made = _as_psd(project, limit, names[0], params['dof'].strip(),
                   f'{said}, from {", ".join(names)}')
    title = f'{names[0]} Limit'
    if params['keep']:
        with step_of(project, COMBINE, params, 'combine',
                     {'source': names[:1], 'more': names[1:]}) as step:
            title = _added(project, title, made, names)
            step.produced.append(title)
            step.note = ' '.join([f'{said[0].upper()}{said[1:]}.', *notes])
            describe_sources(step, chosen, terms, found, limit)
            step.presets[0] = preset
    lines, on = drawn_sources(project, chosen)
    lines.append(v.shaped(title, 'limit', made, made.abscissa, made.ordinate[0].real))
    rows = [v.row('Limit', said, None, 'info'),
            v.row('Rests on', rests_on(preset), None, 'info'),
            v.row('Records', f'{len(pairs)}' + ('' if count == len(pairs) else
                                                f', counted as {count}'), None, 'info'),
            v.row('Records needed', f'{need}', None, 'warn' if found else 'pass')]
    if limit.factor is not None and params['statistic'] != 'mean_db':
        rows.append(v.row('Factor k', float(limit.factor), '', 'info'))
    if limit.scatter_db is not None:
        rows.append(v.row('Scatter (median)', float(np.median(limit.scatter_db)), 'dB', 'info'))
    rows += v.notes([each.describe() for each in found], 'warn') + v.notes(notes)
    return [v.spectrum(f'{title} over {len(pairs)} records of {", ".join(names)}', *on, lines,
                       link='frequency'),
            v.reading('Combined Limit', rows)]


def _added(project: Any, name: str, obj: Any, sources: Sequence[str]) -> str:
    """Add what was made from these objects beside the first. It has its label already."""
    added = project.add(name, obj)
    try:
        project.link(sources[0], added)
    except ValueError:                          # it will not share the first's geometry
        pass
    return added


# ---- Shape --------------------------------------------------------------------------------------

LIMIT = Param('limit', 'Limit', 'enum', options_from='objects:psd')
FORM = Param('shape', 'Shape', 'enum', default='plateau', options=(
    Option('plateau', 'Flat segments and ramps'), Option('lines', 'Straight lines')))
MOST = Param('max_breakpoints', 'Breakpoints, at most', 'integer', default=12, min=2,
             max=MOST_BREAKPOINTS, step=1, suggest='project.suggest_breakpoints')
ALLOWED = Param('max_overshoot_db', 'Overshoot wanted', 'number', default=3.0, unit='dB',
                min=0.0, max=MOST_OVERSHOOT_DB, step=0.5)
RAMPS = Param('slopes', 'Slopes, dB per octave', 'string',
              default=', '.join(f'{each:g}' for each in SLOPES), shown_with=('shape', 'plateau'))
OVER = Param('over_db', 'List where over by', 'number', default=1.5, unit='dB', min=0.0,
             max=MOST_OVERSHOOT_DB, step=0.5)


def _limit_of(project: Any, name: str) -> FieldLimit:
    """A PSD of one record as the limit it is."""
    data = project[name]
    if type(data).__name__ != 'Psd' or data.num_records != 1:
        raise refused(f'{name} is not one limit; take one over its records with Combine Sources')
    from hertzforge.core.field_limit import field_limit

    with core_refusals():
        limit = field_limit(gather(data), 'envelope')
    if len(limit.frequencies) > MOST_SHAPED:
        raise refused(f'{name} has {len(limit.frequencies)} lines, over the {MOST_SHAPED} a '
                      'profile is fitted over; band its sources first (Octave Bands)')
    return limit


def _slopes(text: str) -> tuple[float, ...]:
    from .parsing import parse_numbers

    return tuple(parse_numbers(text, 'the slopes'))


def _least_plateau(limit: FieldLimit, most: int, wanted: float, slopes: Sequence[float]
                   ) -> Any:
    """The plateau profile of at most `most` breakpoints at the smallest overshoot allowed that
    has one, from the one `wanted` up in steps; None when none does."""
    allowance = wanted
    while allowance <= MOST_OVERSHOOT_DB + 1e-9:
        try:
            fit = plateau(limit, allowance, slopes)
        except ValueError as error:
            if 'stays within' not in str(error):        # the slopes, not the allowance
                raise
        else:
            if fit.breakpoints <= most:
                return fit
        allowance += OVERSHOOT_STEP_DB
    return None


def _shaped(limit: FieldLimit, params: Mapping[str, Any]) -> Any:
    most, wanted = params['max_breakpoints'], params['max_overshoot_db']
    with core_refusals():
        if params['shape'] == 'plateau':
            fit = _least_plateau(limit, most, wanted, _slopes(params['slopes']))
            if fit is None:
                raise refused(f'no profile of {most} breakpoints with these slopes stays within '
                              f'{MOST_OVERSHOOT_DB:g} dB of the limit; allow more breakpoints, '
                              'or steeper slopes')
            return fit
        trade = breakpoint_trade(limit, wanted, most)
        return trade.chosen or trade.rows[-1].fit


def controller_accepts(frequencies: Any, levels: Any) -> None:
    """Refuse a profile the controller's own check would (`crates/hertzforge-breakpoints`,
    `validate_report`): two breakpoints or more, each at a frequency over zero and over the one
    before it, and a level over zero at each. It puts no bound on a slope, which it plays as a
    straight line on log-log axes between two levels."""
    f, y = np.asarray(frequencies, dtype=float), np.asarray(levels, dtype=float)
    if (f.size < 2 or f.shape != y.shape or not np.all(np.isfinite(f)) or f[0] <= 0.0
            or np.any(np.diff(f) <= 0.0) or not np.all(np.isfinite(y)) or np.any(y <= 0.0)):
        raise refused('a controller does not take this profile: it needs two breakpoints or '
                      'more, at rising frequencies over zero, each with a level over zero')


def _sources_behind(project: Any, params: Mapping[str, Any], name: str
                    ) -> list[tuple[str, list[int]]]:
    """The sources the step that made this limit read, and which records, for drawing."""
    inside = params.get('derivation') or ''
    for step in reversed(project[inside].steps if inside else ()):
        if step['operation'] == COMBINE and name in [e['name'] for e in step['produced']]:
            rows = {e['record']: e['records_read'] for e in step.get('quality', ())
                    if 'records_read' in e}
            return [(each, [k - 1 for k in held]) for each, held in rows.items()
                    if each in project and max(held) <= project[each].num_records]
    return []


def shape_profile(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.shape_profile`: a profile over a limit, at or above it at every line, in at most
    the breakpoints allowed: flat segments and ramps of the slopes given
    (`profile_shape.plateau`), or straight lines of any slope (`breakpoint_trade`). Without
    `keep` it is only drawn, with where it stands over the limit and by how much."""
    from hertzforge.core.author import SpecificationDraft

    name = params['limit']
    limit = _limit_of(project, name)
    fit = _shaped(limit, params)
    wanted, most = params['max_overshoot_db'], params['max_breakpoints']
    with core_refusals():
        spec = fit.specification(dof=params['dof'].strip() or None)
    # what is played is what is checked: the specification's own breakpoints
    levels = np.abs(np.asarray(spec.ordinate[0]))
    controller_accepts(spec.abscissa, levels)
    strip = overshoot((spec.abscissa, levels), params['over_db'], limit)
    if strip.lowest < -10.0 * SLACK_DB or strip.uncovered:
        raise refused(f'the profile falls {-strip.lowest:.3g} dB under the limit')
    found = []
    if fit.overshoot_db > wanted + SLACK_DB:
        worst = float(strip.frequencies[int(np.nanargmax(strip.db))])
        found.append(SpecifyFinding.of(
            'profile_overshoot', record_name=name, bands=((worst, worst),),
            measured=fit.overshoot_db, unit='dB', measure=f'over the limit at {worst:.4g} Hz',
            limit=wanted, effect=f'{fit.breakpoints} breakpoints, of {most} allowed, do not hold '
                                 'the overshoot wanted, so the test is higher there.',
            details={'breakpoints': fit.breakpoints, 'allowed': most}))
    rows = [v.row('Breakpoints', f'{fit.breakpoints} of {most} allowed', None, 'info'),
            v.row('Most over the limit', float(fit.overshoot_db), 'dB',
                  'warn' if found else 'pass'),
            v.row('Area added', float(fit.added_db), 'dB', 'info')]
    octaves = np.diff(np.log2(spec.abscissa))
    steepest = float(np.max(np.abs(10.0 * np.diff(np.log10(levels)) / octaves)))
    rows.append(v.row('Steepest slope', steepest, 'dB/octave', 'info'))
    said = f'{fit.breakpoints} breakpoints over {name}, at most {fit.overshoot_db:.2f} dB over it'
    title = f'{name} Profile'
    if params['keep']:
        with step_of(project, SHAPE, params, 'shape', {'limit': [name]}) as step:
            with core_refusals():
                title = project.author_specification(
                    name, SpecificationDraft.from_specification(spec), name=title)
            step.produced.append(title)
            step.note = said + '.'
            step.quality.append({'record': name, 'notes': [
                f'Over by more than {params["over_db"]:g} dB from {low:.4g} to {high:.4g} Hz'
                for low, high in strip.bands]})
            put_findings(step, name, found)
            step.presets.append(own_preset(
                'Fewest flat segments and ramps' if params['shape'] == 'plateau'
                else 'Fewest straight lines',
                {key: params[key] for key in ('max_breakpoints', 'max_overshoot_db', 'slopes')
                 if key != 'slopes' or params['shape'] == 'plateau'}))
    rows += v.notes([each.describe() for each in found], 'warn')
    behind = _sources_behind(project, params, name)
    lines, on = drawn_sources(project, behind) if behind else ([], None)
    on = on or (v.axis('Frequency', 'Hz', 'log'),
                v.axis('PSD', unit_text(limit.fieldset.dim), 'log'))
    data = project[name]
    lines += [v.shaped(name, 'limit', data, data.abscissa, np.abs(data.ordinate[0])),
              v.series(title, 'reference', spec.abscissa, levels, 'law')]
    f = strip.frequencies
    views = [v.spectrum(f'{title}, {said}', *on, lines, link='frequency'),
             v.spectrum('Profile over the limit', on[0], v.axis('Over the limit', 'dB', 'linear'),
                        [v.drawable('profile less limit', 'measured', f, strip.db),
                         v.series(f'{strip.amount_db:g} dB', 'tolerance', f[[0, -1]],
                                  [strip.amount_db] * 2)], link='frequency')]
    over = []
    for low, high in strip.bands:
        inside = (f >= low) & (f <= high)
        over.append([f'{low:.4g} to {high:.4g}',
                     f'{np.max(strip.db[inside], initial=strip.amount_db):.2f}'])
    views += [v.table(f'Over by more than {strip.amount_db:g} dB', ('Hz', 'Most over [dB]'), over),
              _trade_table(limit, wanted, most),
              v.reading('Shaped Profile', rows)]
    return views


def _trade_table(limit: FieldLimit, wanted: float, most: int) -> dict[str, Any]:
    """What each count of breakpoints costs, in straight lines of any slope."""
    with core_refusals():
        trade = breakpoint_trade(limit, wanted, min(most, 12))
    return v.table('Breakpoints against overshoot, straight lines of any slope',
                   ('Breakpoints', 'Most over [dB]', 'Area added [dB]',
                    f'Within {wanted:g} dB'),
                   [[f'{row["breakpoints"]}', f'{row["overshoot_db"]:.2f}',
                     f'{row["added_db"]:.2f}', 'Yes' if row['within'] else 'No']
                    for row in trade.table()])


def suggest_breakpoints(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.suggest_breakpoints`: the fewest breakpoints that hold the overshoot wanted, or
    the fewest at the least overshoot that has any, as `{value, reason}`. Nothing is applied."""
    name = str(params.get('limit') or '')
    if name not in project:
        raise refused('pick a limit first')
    try:
        wanted = float(params.get('max_overshoot_db', ALLOWED.default))
    except (TypeError, ValueError):
        raise bad_request('the overshoot is a number of decibels') from None
    if not 0.0 <= wanted <= MOST_OVERSHOOT_DB:
        raise bad_request(f'the overshoot is from 0 to {MOST_OVERSHOOT_DB:g} dB')
    limit = _limit_of(project, name)
    asked = {'shape': params.get('shape', FORM.default), 'max_overshoot_db': wanted,
             'slopes': str(params.get('slopes', RAMPS.default)),
             'max_breakpoints': MOST_BREAKPOINTS}
    fit = _shaped(limit, asked)
    held = fit.overshoot_db <= wanted + SLACK_DB
    reason = (f'{fit.breakpoints} is the fewest that keeps the profile within {wanted:g} dB of '
              f'{name}: at most {fit.overshoot_db:.2f} dB over it.' if held else
              f'No profile of up to {MOST_BREAKPOINTS} breakpoints keeps within {wanted:g} dB of '
              f'{name}; {fit.breakpoints} gives {fit.overshoot_db:.2f} dB.')
    if held and asked['shape'] == 'lines' and len(limit.frequencies) > MOST_LINES:
        reason += ' It is the fewest the fitting rule found, not proven the fewest.'
    return {'value': fit.breakpoints, 'reason': reason}


# ---- Margin -------------------------------------------------------------------------------------

SPECIFICATION = Param('specification', 'Specification', 'enum',
                      options_from='objects:specification')
PRESET = Param('preset', 'Margin', 'enum', default=FREE, options=(
    Option(FREE, 'Own value'),
    *(Option(each.name, f'{each.family} {each.purpose}, {each.decibels:+g} dB')
      for each in MARGINS.values())))
OWN_MARGIN = Param('margin_db', 'Own margin', 'number', default=0.0, unit='dB', min=-40.0,
                   max=40.0, step=0.5, shown_with=('preset', FREE))
REASON = Param('reason', 'Reason', 'string', default='')


def _margins_behind(project: Any, inside: str, name: str) -> list[tuple[str, float]]:
    """(preset or 'free', dB) of every margin the steps that led to this object added."""
    held, wanted = [], {name}
    for step in reversed(project[inside].steps if inside else ()):
        if not wanted & {each['name'] for each in step['produced']}:
            continue
        wanted |= {each['name'] for each in step['reads']}
        params = step['params']
        if step['operation'] == MARGIN:
            held.append((params['preset'], float(params['margin_db'])))
        elif step['operation'] == 'project.derive_specification' and params.get('margin_db'):
            held.append((FREE, float(params['margin_db'])))
        elif step['operation'] == 'project.scale_specification' and params.get('decibels'):
            held.append((FREE, float(params['decibels'])))
    return held


def add_margin(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.add_margin`: a specification with decibels added to every level, as one of its
    own beside the one it was, by a document's margin (`mission.MARGINS`) or an own value with
    its reason. It is a step apart from the statistic."""
    from hertzforge.core.author import SpecificationDraft

    name = params['specification']
    reason = params['reason'].strip()
    if params['preset'] == FREE:
        if not reason:
            raise refused('a margin of your own needs its reason')
        decibels, called = float(params['margin_db']), 'Margin stated'
        preset = own_preset(called, {'margin_db': decibels})
    else:
        chosen = margin_of(params['preset'])
        if params['margin_db'] not in (0.0, chosen.decibels):
            raise refused(f'{params["margin_db"]:g} dB is not the {chosen.decibels:g} dB of '
                          f'{chosen.name}; pick Own value to add it')
        decibels, called = chosen.decibels, chosen.name
        preset = {'name': called, 'reference': chosen.reference, 'sets': {'margin_db': decibels}}
        reason = reason or f'{chosen.family} {chosen.purpose}'
        # what was added, which the preset chose
        params = Resolved({**params, 'margin_db': decibels},
                          getattr(params, 'given', frozenset()) - {'margin_db'})
    held = _margins_behind(project, params['derivation'], name)
    presets = [each for each, _db in held if each != FREE]
    if presets and params['preset'] != FREE:
        raise refused(f'{name} already carries {presets[0]}, and margins from two documents, or '
                      f'two of one, are not added; add {called} to the profile without a margin')
    lowered = below_zero(project, params, [name], decibels)
    found = [] if lowered is None else [lowered]
    notes = []
    if held:
        notes.append(f'{name} already carries ' + ', '.join(
            f'{db:+g} dB ({"own" if each == FREE else each})' for each, db in held)
            + f'; {sum(db for _each, db in held) + decibels:+g} dB in all.')
    if not params['derivation'] and 'margin' in ' '.join(project[name].comment or ()):
        notes.append(f'{name} says it already carries a margin: {project[name].comment[0]}')
    with core_refusals():
        draft = SpecificationDraft.from_specification(project[name])
        with step_of(project, MARGIN, params, 'margin_duration',
                     {'specification': [name]}) as step:
            added = project.author_specification(name, draft.scaled_db(decibels),
                                                 name=f'{name} with Margin')
            step.produced.append(added)
            step.note = ' '.join([f'{decibels:+g} dB of margin on {name}: {reason}.', *notes])
            step.presets.append(preset)
            put_findings(step, name, found)
    lines = []
    for each, role in ((name, 'measured'), (added, 'reference')):
        spec = project[each]
        references = spec.reference_dof or list(spec.response_dof)
        lines += [v.drawable(f'{each}, {spec.response_dof[k]}', role, spec.abscissa,
                             np.abs(spec.ordinate[k]), True)
                  for k in range(spec.num_records) if references[k] == spec.response_dof[k]]
    rows = [v.row('Margin', decibels, 'dB', 'warn' if decibels < 0.0 else 'info'),
            v.row('Reason', reason, None, 'info'),
            v.row('Rests on', rests_on(preset), None, 'info')]
    rows += v.notes([each.describe() for each in found], 'warn') + v.notes(notes, 'warn')
    return [v.spectrum(f'{added}, {decibels:+g} dB on {name}', v.axis('Frequency', 'Hz', 'log'),
                       v.axis('PSD', unit_text(project[name].ordinate_dim[0]), 'log'), lines,
                       link='frequency'),
            v.reading('Margin', rows)]


OPERATIONS = (
    Operation(
        id=COMBINE, title='Combine Sources', workspace='specify',
        summary='The limit over the records of one or more sources, by a named statistic, as a '
                'spectrum of its own. Weights and uncertainty are the event\'s unless given, as '
                '"Name: number; Name: number".',
        params=(Param('source', 'Measured', 'enum', options_from='objects:psd'), RECORDS, MORE,
                MORE_RECORDS, STATISTIC, COVERAGE, CONFIDENCE, K_ABOVE, ABOVE, SIGMA, WEIGHTS,
                ADDERS, DOF, KEEP, INSIDE),
        outputs=('spectrum', 'reading'), run=combine_sources, previews=True,
        previews_in_place=True, commits='keep', edits_when=lambda params: params['keep']),
    Operation(
        id=SHAPE, title='Shape Profile', workspace='specify',
        summary='A profile over a limit in at most the breakpoints allowed, never under it, with '
                'where it stands over the limit and by how much.',
        params=(LIMIT, FORM, MOST, ALLOWED, RAMPS, OVER, DOF, KEEP, INSIDE),
        outputs=('spectrum', 'table', 'reading'), run=shape_profile, previews=True,
        previews_in_place=True, commits='keep', edits_when=lambda params: params['keep']),
    Operation(
        id=MARGIN, title='Add Margin', workspace='specify',
        summary='Decibels added to a specification for the test\'s purpose, as a step of its own '
                'with its reason. A margin under zero needs a person\'s acceptance.',
        params=(SPECIFICATION, PRESET, OWN_MARGIN, REASON, INSIDE),
        outputs=('spectrum', 'reading'), run=add_margin, previews=True),
)
