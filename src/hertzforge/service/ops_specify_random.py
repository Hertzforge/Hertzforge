"""Combine, Shape and Margin for a random event on one control, each a step of its own on the
derivation (`ops_environment.step_of`): the limit over an event's sources by a named statistic, a
profile a controller plays drawn over that limit, and the margin added to the profile.

The mathematics is `core.field_limit` and `core.profile_shape`; the margins' values are
`core.mission.MARGINS`. What a source's event says of it, its weight and its uncertainty, is read
here for Derive Specification as well (`source_terms`), so the two combine sources one way."""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, NamedTuple

import numpy as np

from hertzforge.core import canonical, component_reference
from hertzforge.core.band_cover import BAND_RULE_SAID, BAND_RULES, DIP_DB, MEAN_SQUARE, fits_over
from hertzforge.core.breakpoints import segment_slopes
from hertzforge.core.compliance import log_interpolate, specification_rms
from hertzforge.core.decibels import db_ratio
from hertzforge.core.derivation import being_replayed
from hertzforge.core.environment import content_hash
from hertzforge.core.fatigue import B_RANGE, Q_RANGE
from hertzforge.core.field_limit import (
    AREA_READ,
    SAME_LEVEL_DB,
    SEARCHED_BREAKPOINTS,
    FieldLimit,
    fit_envelope,
    gather,
    records_needed,
)
from hertzforge.core.mission import (
    FLOOR_FIRST,
    FREE,
    MARGIN_FIRST,
    MARGIN_ORDERS,
    MARGINS,
    ORDER_SHORT,
    ORDER_WORDS,
    document_order,
    floor_of_table,
    floor_said,
    floors_on,
    margin_help,
    margin_words,
    margins_and_floors,
    other_order,
)
from hertzforge.core.mission import margin as margin_of
from hertzforge.core.profile_damage import added_damage, damage_refusal
from hertzforge.core.profile_shape import (
    ASSUMED_SIGMA_DB,
    COMMON_TOLERANCE_DB,
    FLOORS,
    MOST_LINES,
    SLACK_DB,
    SLOPES,
    STATISTIC_PRESETS,
    STEEPEST_DB,
    breakpoint_trade,
    lift_to_floor,
    overshoot,
    plateau,
    steep_segments,
)
from hertzforge.core.progress import Ticker
from hertzforge.core.ranges import as_shown, assumed_past, digits, hertz, low_to_high
from hertzforge.core.rms_check import STANDARD_GRAVITY
from hertzforge.core.specify_findings import SpecifyFinding, first_few
from hertzforge.core.wording import count_of

from . import acting, band_ends, shape_advice, stated_band, typed_units
from . import views as v
from .descriptors import Operation, Option, Param, Resolved
from .made_names import after, of_several
from .op_progress import Passed
from .ops_environment import INSIDE, _op_title, step_of
from .ops_project import MORE_RECORDS, RECORDS
from .ops_specify import (
    ADDERS,
    BAND_RULE,
    BAND_RULE_TITLE,
    CONFIDENCE,
    COVERAGE,
    DOF,
    MORE,
    SHARED_HIGH,
    SHARED_LOW,
    SIGMA,
    WEIGHTS,
    channels_of,
    chosen_sources,
    drawn_sources,
    listed_sources,
    not_read,
    pooled_said,
    read_said,
    typed_dof,
    unlisted,
    written_elsewhere,
)
from .ops_specify_names import said_of_spellings
from .protocol import ProtocolError, bad_request, core_refusals, of_param, refused
from .stated_terms import alone, applied, below_zero, cannot_apply, unequal
from .step_facts import ENDS_HELD, TO_ENDS
from .waterfalls import unit_text
from .whole_steps import all_whole

COMBINE, SHAPE, MARGIN = ('project.combine_sources', 'project.shape_profile',
                          'project.add_margin')
DERIVE = 'project.derive_specification'
FLOOR = 'project.workmanship_floor'
#: what a value with no published source is said to rest on. A step's preset says it in its name
#: and leaves its reference blank, so it is not listed among a report's references
OWN = "this project's own"
#: the fewest records whose own scatter is used; under it the documents assume one
FEWEST_RECORDS = 3
FEWEST_REFERENCE = ('NASA-STD-7001C (2026), 4.5.2. SMC-S-016 (2014), B.1.1 assumes 3 dB for up to '
                    'about 14 flights, asks for a tolerance interval over that, and in 3.51 allows '
                    'another deviation where it can be justified')
#: the most records a deviation that is assumed or stated stands for in SMC-S-016 (2014), B.1.1
MOST_WITH_STATED_SCATTER = 14
#: how the overshoot allowed is raised until the breakpoints allowed will do, dB, and the most it
#: is raised to; this project's own
OVERSHOOT_STEP_DB, MOST_OVERSHOOT_DB = 0.5, 40.0
#: the most lines a profile is fitted over; this project's own, so an answer takes seconds
MOST_SHAPED = 20000
#: the most breakpoints Suggest looks through, as many as the field takes
MOST_BREAKPOINTS = SEARCHED_BREAKPOINTS


# ---- what an event says of its sources ------------------------------------------------------


class SourceTerms(NamedTuple):
    """How a set's sources are weighed: `weight` and `adder_db` by source, empty where every
    source is read alike, what to say of them, and the class of each source an event lists."""

    weight: dict[str, float]
    adder_db: dict[str, float]
    notes: list[str]
    classes: dict[str, str]
    #: what the event states that a person accepted is left out
    found: tuple[SpecifyFinding, ...] = ()

    def settings(self) -> dict[str, dict[str, float]]:
        """The arguments `Project.source_limit` takes them as; none for sources read alike."""
        return {key: held for key, held in (('weight', self.weight), ('adder_db', self.adder_db))
                if held}

    def recorded(self, params: Resolved) -> Resolved:
        """The params with the values used filled in, so a replay, which has no event to ask,
        reads the same. One left blank and filled in from the event was not chosen by whoever sent
        the form; one a person cleared, with nothing to fill in, was."""
        filled = {'weights': _lines(self.weight), 'adders': _lines(self.adder_db)}
        blank = {key for key in filled if filled[key] and not str(params[key]).strip()}
        return Resolved({**params, **filled}, params.given - blank)


def _lines(held: Mapping[str, float]) -> str:
    return ''.join(f'{name}: {value!r}\n' for name, value in held.items())


def _typed(text: str, what: str, unit: str = '', form: str = (
        '"Name: number", a line each or apart by semicolons, such as "Name 1: 2; Name 2: 3"'),
        by_number: bool = False) -> dict[str, float]:
    """'Name: number' entries, as {name: number} (`typed_units.entries`). A number may have
    `unit` after it, and no other."""
    out: dict[str, float] = {}
    for name, number in typed_units.entries(text, what, form, by_number):
        value = typed_units.quantity(number, unit, f'{what}, {name}')
        if name in out:
            raise bad_request(f'{what} names {name} twice')
        out[name] = value
    return out


def source_terms(project: Any, params: Mapping[str, Any], names: Sequence[str],
                 largest: bool) -> SourceTerms:
    """The weight and the uncertainty adder of each of these sources: what the event the
    derivation is for says of them, unless `weights` or `adders` says otherwise. An adder may
    name a class of the event's sources, which is every source of that class; one that names a
    source goes before one that names its class.

    A limit that is the `largest` record is not changed by a weight: the event's are refused until
    a person accepts that they are left out, and typed ones are the core's to refuse."""
    listed = listed_sources(project, params.get('derivation') or '')
    left = not_read(project, params.get('derivation') or '', names)
    listed = {name: listed[name] for name in names if name in listed}
    classes = {name: each['class'] for name, each in listed.items()}
    notes: list[str] = []
    typed = _typed(params['weights'], 'Weight')
    weight = {name: typed.get(name, float(listed[name]['weight']) if name in listed else 1.0)
              for name in names}
    for name in typed:
        if name not in names:
            raise refused(f'a weight is given for {name!r}, which is not one of the sources read')
    found: tuple[SpecifyFinding, ...] = ()
    if not unequal(weight):
        notes += alone(weight)
        weight = {}
    elif largest and not typed:
        held = cannot_apply(
            project, params, 'weight', weight, 'largest_record',
            'A limit that is the largest record',
            'the largest record is the largest whatever it weighs')
        found, weight = (held,), {}
    elif not typed:
        notes.append('Weighted as the event states: '
                     + ', '.join(f'{name} {value:g}' for name, value in weight.items()) + '.')
    added = _typed(params['adders'], 'Uncertainty', 'dB')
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
    if left:
        notes.append(f'{first_few(left, "sources")} of the event {"is" if len(left) == 1 else "are"} '
                     'left out: nothing the limit is over was made from '
                     f'{"it" if len(left) == 1 else "them"}.')
    return SourceTerms(weight, adder, notes, classes, found)


def one_alone(params: Resolved, count: int) -> tuple[Resolved, list[str]]:
    """The params of a limit, over one record without a scatter stated that record's own levels
    where nobody chose a statistic: the one a form opens at needs a scatter, which one record has
    none of. And what to say of it."""
    if count != 1 or params['statistic'] != 'tolerance' or params['sigma_db'] > 0.0 \
            or 'statistic' in params.given - acting.preselected() or being_replayed() is not None:
        return params, []
    return params.unsent('statistic', 'envelope'), [(
        'One record has no scatter, so the limit is its own levels. State a standard deviation for '
        'a tolerance limit over it.')]


def said_of_classes(classes: Mapping[str, str]) -> str:
    """Sources of different classes, each class with its sources; '' where there is one."""
    if len(set(classes.values())) < 2:
        return ''
    held = {kind: [name for name, of in classes.items() if of == kind]
            for kind in dict.fromkeys(classes.values())}
    return ('Sources of different classes are combined: '
            + '; '.join(f'{kind}, {", ".join(names)}' for kind, names in held.items()) + '.')


def sentences(said: Iterable[str]) -> str:
    """Statements as one text, each a sentence of its own: a capital first, a stop last."""
    return ' '.join(each[0].upper() + each[1:] + ('' if each[-1] in '.!?' else '.')
                    for each in map(str.strip, said) if each)


# ---- what a limit rests on --------------------------------------------------------------------


def picked_margin(options: Param, preset: str, decibels: float, reference: str
                  ) -> dict[str, Any]:
    """A margin as its step's quality records it (`margin`): the preset by its name, which a
    replay uses, and by the words of the form it was picked in."""
    return {'name': preset, 'decibels': decibels, 'reference': reference, 'label': next(
        (each.label for each in options.options if each.value == preset), preset)}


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


def stated_for_many(names: Sequence[str], count: int, sigma_db: float | None
                    ) -> list[SpecifyFinding]:
    """The note of a tolerance limit whose standard deviation is stated, over more records than the
    standard an assumed one is from holds it to; none for a deviation of the records' own."""
    if not sigma_db or count <= MOST_WITH_STATED_SCATTER:
        return []
    return [SpecifyFinding.of(
        'tolerance_interval_wanted', record_name=', '.join(dict.fromkeys(names)),
        facts={'sigma_db': sigma_db},
        measured=float(count), measure='records', limit=float(MOST_WITH_STATED_SCATTER),
        effect=f'A standard deviation of {sigma_db:g} dB is stated for them. SMC-S-016 (2014), '
               'B.1.1 holds an assumed one to about 14 flights and asks for a tolerance interval '
               'over that: leave the standard deviation at zero, and the limit is the tolerance '
               'interval from the scatter of the records.')]


def record_count(limit: FieldLimit, terms: SourceTerms, per_record: Sequence[str],
                 coverage: float, confidence: float) -> tuple[int, int, list[SpecifyFinding]]:
    """(the records a limit counts, the records it needs, and a finding when it is short, or when
    a deviation is stated for more records than an assumed one stands for). A
    limit with a standard deviation of the records' own needs three; the largest record needs as
    many as `records_needed` gives; one whose deviation is stated needs one. The finding blocks
    an issue where the limit is a distribution-free one, which then is not what it says."""
    count = _effective(terms.weight, per_record)
    if limit.statistic in ('envelope', 'distribution_free'):
        need = records_needed(coverage, confidence)
        effect = (f'The largest of fewer than {count_of(need, "record")} does not stand above '
                  f'{coverage:.0%} of the population with {confidence:.0%} confidence.')
    elif limit.sigma_db is None and limit.factor:
        need = FEWEST_RECORDS
        effect = ('The standard deviation is estimated from too few records to be relied on; '
                  f'{ASSUMED_SIGMA_DB:g} dB is assumed under {FEWEST_RECORDS} in '
                  f'{FEWEST_REFERENCE}. That can be stated as the standard deviation.')
    elif limit.statistic == 'tolerance':
        return count, 1, stated_for_many(per_record, count, limit.sigma_db)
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
        facts={'statistic': limit.statistic, 'coverage': coverage, 'confidence': confidence,
               'records': len(per_record)},
        details={'records': len(per_record), 'effective': count, 'needed': need})]


def _countable(terms: SourceTerms, per_record: Sequence[str], settings: Mapping[str, Any]) -> None:
    """Refuse a tolerance limit whose weights leave fewer than two records to count, and say the
    weights and every way on. One that is not positive is refused for that first."""
    for name, value in terms.weight.items():
        if not value > 0.0:
            raise bad_request(f'the weight of {name} is {value:g}, and a weight is positive: '
                              'type how much it counts beside the others under "Weight per '
                              'source", or leave the source out of the ones named',
                              of_param('weights'))
    if settings['statistic'] != 'tolerance' or 'sigma_db' in settings \
            or len({terms.weight.get(name, 1.0) for name in per_record}) < 2 \
            or _effective(terms.weight, per_record) >= 2:
        return
    w = np.array([terms.weight.get(name, 1.0) for name in per_record])
    said = ', '.join(f'{name} {terms.weight.get(name, 1.0):g}' for name in dict.fromkeys(per_record))
    raise refused(
        f'the weights ({said}) make {count_of(len(per_record), "record")} count as '
        f'{w.sum() ** 2 / np.sum(w ** 2):.2f}, and a tolerance limit takes a standard deviation '
        'from two or more. Either type weights nearer each other under "Weight per source", '
        'such as "Name: 1; Name: 1"; or state the standard deviation under "Std. '
        'dev. stated", in dB; or add records of the sources that weigh most; or '
        'take the limit "Mean plus k sigma" or "Mean plus decibels"',
        detail=of_param('weights', 'sigma_db', 'statistic'))


#: one limit over records of several channels, which nothing does unasked
POOL = Param('pool_channels', 'Pool different channels', 'boolean', default=False)


def said_of_pooling(channels: Mapping[str, int]) -> str:
    """That records of several channels are in one limit, and how many of each; '' for one."""
    return (f'Records of different channels were pooled into one limit: {pooled_said(channels)}.'
            if len(channels) > 1 else '')


def _of_one_channel(project: Any, names: Sequence[str], channels: Mapping[str, int], pool: bool
                    ) -> None:
    """Refuse one limit over records of several channels that nobody said to pool: its scatter
    would be that from place to place, and its coverage a claim about none of them."""
    if len(channels) > 1 and not pool:
        raise refused(
            f'a limit is over the records of one channel, and these {sum(channels.values())} are '
            f'of {pooled_said(channels)}; type the record of one channel in Records, '
            'which is read from every source, or say that they are to be pooled with "Pool '
            'different channels". For a level at each of several channels, '
            'derive a reference matrix' + said_of_spellings(project, list(names)),
            detail=of_param('records', 'pool_channels'))


def statistic_kept(limit: FieldLimit) -> dict[str, Any]:
    """The statistic of a limit as a sheet says it: how many records, and the factor k it stands
    over their mean by, with whether its scatter was stated."""
    return {'statistic': limit.statistic, 'records': limit.count, 'coverage': limit.coverage,
            'confidence': limit.confidence, 'k': limit.factor, 'sigma_db': limit.sigma_db}


def describe_sources(step: Any, chosen: Sequence[tuple[str, Sequence[int]]], terms: SourceTerms,
                     found: Sequence[SpecifyFinding], limit: FieldLimit,
                     channels: Mapping[str, int]) -> None:
    """Write to a step what each source was, the limit over them with its factor k, what was
    found, the presets used, and under `channels_pooled` how many records of each channel were
    pooled where they are of several."""
    for name, records in chosen:
        entry: dict[str, Any] = {'record': name, 'records_read': [k + 1 for k in records]}
        entry['applied'] = applied(terms.weight.get(name, 1.0), terms.adder_db.get(name, 0.0))
        if name in terms.classes:
            entry['class'] = terms.classes[name]
        entry['notes'] = [f'{count_of(len(records), "record")} read'
                          + (f', of class {terms.classes[name]}' if name in terms.classes else '')
                          + (f', weight {terms.weight[name]:g}' if name in terms.weight else '')
                          + (f', {terms.adder_db[name]:g} dB of uncertainty added'
                             if name in terms.adder_db else '')]
        step.quality.append(entry)
    step.quality[0]['limit'] = [statistic_kept(limit)]
    if len(channels) > 1:
        step.quality.append({'record': chosen[0][0], 'channels_pooled': dict(channels),
                             'notes': [f'pooled over {pooled_said(channels)}']})
    put_findings(step, chosen[0][0], found)
    step.presets += [statistic_preset(limit), *term_presets(terms)]


def put_findings(step: Any, record: str, found: Sequence[SpecifyFinding]) -> None:
    """Findings on a step: in words among the notes of what it read, and whole beside them."""
    if found:
        step.quality.append({'record': record, 'notes': [each.describe() for each in found],
                             'findings': [each.as_dict() for each in found]})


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
    said = [f'{word} by up to {abs(by):.2f} dB' for word, by in
            (('raised', max(moved)), ('lowered', min(moved))) if abs(by) > SLACK_DB]
    ends = [(float(spec.abscissa[0]), float(spec.abscissa[-1])) for spec in (before, after)]
    if ends[0] != ends[1]:
        said.append(f'its band changed from {low_to_high(*map(digits, ends[0]))} Hz to '
                    f'{low_to_high(*map(digits, ends[1]))} Hz')
    return ', '.join(said) or 'its levels were not changed'


def _fitted_at(project: Any, inside: str, name: str) -> Mapping[str, Any] | None:
    """The last Shape Profile that led to this object, whose slope an edit is held to; None
    where none did."""
    wanted = {name}
    for step in reversed(project[inside].steps):
        if wanted & {each['name'] for each in step['produced']}:
            if step['operation'] == SHAPE:
                return step
            wanted |= {each['name'] for each in step['reads']}
    return None


def _limit_behind(project: Any, inside: str, name: str
                  ) -> tuple[str, FieldLimit | None, str, str]:
    """(what it is called, the limit, why there is none, how the profile was held to one of bands)
    of the statistical limit an object was derived from: the one the last Shape Profile that led
    to it was fitted over, over the band asked, or the one the last Derive Specification took over
    its sources. The first three are blank where neither led to it."""
    record = project[inside]
    wanted = {name}
    for step in reversed(record.steps):
        if not wanted & {each['name'] for each in step['produced']}:
            continue
        rule = step['params'].get('band_rule') or MEAN_SQUARE
        if step['operation'] == SHAPE:
            limit = step['reads'][0]['name']
            limit = record.aliases.get(limit, limit)
            if limit not in project:
                return limit, None, f'{limit} is not in the project', rule
            low, high = (float(step['params'].get(key) or 0.0) for key in ('low', 'high'))
            try:
                held = _limit_of(project, limit, low, high, bool(step['params'].get(HOLD.name)))
            except ProtocolError as why:        # what cannot be compared stops no edit
                return limit, None, str(why).rstrip('.'), rule
            return limit, held[0], '', rule
        if step['operation'] == DERIVE and not step.get('by_hand'):
            return *_limit_derived(project, record, step), rule
        wanted |= {each['name'] for each in step['reads']}
    return '', None, '', MEAN_SQUARE


#: the settings of a derived specification that shape the profile and not the limit
FITTED = ('max_overshoot_db', 'max_breakpoints', 'rms', 'band_rule')


def _limit_derived(project: Any, record: Any, step: Mapping[str, Any]
                   ) -> tuple[str, FieldLimit | None, str]:
    """`_limit_behind` for a Derive Specification step, which leaves no limit in the project: made
    again from the sources and the settings the step has."""
    from .ops_specify import chosen_sources, limit_settings

    reads = {record.aliases.get(each['name'], each['name']): each['sha256']
             for each in step['reads']}
    called = f'the limit over {", ".join(reads)}'
    apart = [each for each, sha256 in reads.items()
             if each not in project or content_hash(project[each]) != sha256]
    if apart:
        return called, None, f'{", ".join(apart)} is not as it was read'
    params = step['params']
    settings = limit_settings(params)
    lowered = settings.pop('rms') == 'conserve'
    fitted = {key: settings.pop(key) for key in FITTED if key != 'rms'}
    settings |= {key: held for key, held in (
        ('weight', _typed(params['weights'], 'Weight')),
        ('adder_db', _typed(params['adders'], 'Uncertainty', 'dB'))) if held}
    # the band the step was asked for: a profile is not held to lines nobody asked it to cover
    full, _found = filled_band(project, params, list(reads))
    settings['band'] = full
    if any(entry.get(TO_ENDS) for entry in step.get('quality') or ()):
        settings['to_ends'] = True
    given = [(each, k) for each, held in chosen_sources(project, params) for k in held]
    limit = project.source_limit(given, **settings)
    if lowered:
        # to keep the rms the profile was let down through its limit, by this much
        fit = project.field_limit(given, rms='conserve', **fitted, **settings)
        limit = replace(limit, levels=limit.levels * 10.0 ** (
            -fit.added_db / limit.fieldset.db_scale))
        called += f', {fit.moved}'
    return called, limit, ''


def _by_rule(limit: FieldLimit, band_rule: str) -> str:
    """How a profile is held to a limit of bands, for a finding's own words, so that accepting it
    under one reading is not accepting it under the other; '' for a limit at lines."""
    rule = limit.band_rule(band_rule)
    return '' if rule is None else (
        ', by each band\'s mean square' if rule == MEAN_SQUARE else ', by the steps of its bands')


def _rule_as_fact(limit: FieldLimit, band_rule: str) -> dict[str, str]:
    """The same, for a finding's key."""
    rule = limit.band_rule(band_rule)
    return {} if rule is None else {'band_rule': rule}


def past_overshoot(limit: FieldLimit, params: Mapping[str, Any], name: str, progress: Any = None,
                   fit: Any = None) -> list[SpecifyFinding]:
    """That the straight lines fitted over a limit with these settings stand over it by more than
    was asked, by how much and how many breakpoints would hold it; nothing where they do not."""
    wanted, most, rule = (params[key] for key in (
        'max_overshoot_db', 'max_breakpoints', 'band_rule'))
    if fit is None:
        fit = fit_envelope(limit, wanted, params['rms'], max_breakpoints=most, band_rule=rule)
    if fit.met:
        return []
    return [_over_wanted(limit, fit, overshoot(fit, wanted), name, wanted, most, rule,
                         shape_advice.binding(limit, 'lines', most, wanted, (), MOST_BREAKPOINTS,
                                              progress, band_rule=rule))]


#: bands over the limit closer than this many octaves are one range: between them the profile is over
#: by a little less, and nobody reads a list of a hundred. This project's own.
ONE_RANGE_OCTAVES = 1.0 / 6.0


def _ranges_over(strip: Any) -> list[tuple[float, float, float, float]]:
    """The bands of a strip that are over by more than asked, those near each other as one: the ends
    of each, the most it is over by and the frequency of that."""
    ends: list[list[float]] = []
    for low, high in strip.bands:
        if ends and low <= ends[-1][1] * 2.0 ** ONE_RANGE_OCTAVES:
            ends[-1][1] = high
        else:
            ends.append([low, high])
    out = []
    for low, high in ends:
        inside = np.flatnonzero((strip.frequencies >= low) & (strip.frequencies <= high)
                                & np.isfinite(strip.db))
        # a band's ends are between lines where it is cut there, and it may hold none
        k = inside[np.argmax(strip.db[inside])] if inside.size else None
        out.append((low, high, strip.amount_db if k is None else float(strip.db[k]),
                    math.sqrt(low * high) if k is None else float(strip.frequencies[k])))
    return out


def _over_said(amount_db: float, over: list[tuple[float, float, float, float]]) -> list[str]:
    """One line on the ranges a profile is over its limit in, none where it is in none."""
    if not over:
        return []
    _low, _high, most, at = max(over, key=lambda each: each[2])
    return [f'Over by more than {amount_db:g} dB '
            + (f'in {len(over)} ranges from {hertz(over[0][0], over[-1][1])}' if len(over) > 1
               else f'from {hertz(over[0][0], over[0][1])}')
            + f', the most {most:.2f} dB at {hertz(at)}']


def _over_wanted(limit: FieldLimit, fit: Any, strip: Any, name: str, wanted: float, most: int,
                 rule: str, held_by: shape_advice.Binding) -> SpecifyFinding:
    worst = float(strip.frequencies[int(np.nanargmax(strip.db))])
    return SpecifyFinding.of(
        'profile_overshoot', record_name=name, bands=((worst, worst),),
        measured=fit.overshoot_db, unit='dB',
        measure=f'over the limit at {hertz(worst)}{_by_rule(limit, rule)}',
        limit=wanted, actions=(held_by.action,),
        effect=f'The test is higher there than was wanted. {held_by.words}',
        details={'breakpoints': fit.breakpoints, 'allowed': most, 'held_by': held_by.what,
                 **({} if held_by.breakpoints is None else {'needed': held_by.breakpoints}),
                 **({'band_rule': fit.band_rule} if fit.band_rule else {})},
        facts={**_rule_as_fact(limit, rule), 'held_by': held_by.what, 'breakpoints':
               fit.breakpoints, 'allowed': most, 'needed': held_by.breakpoints})


def under_to_keep_rms(limit: FieldLimit, made: Any, margin_db: float, name: str,
                      band_rule: str = MEAN_SQUARE) -> list[SpecifyFinding]:
    """What keeping the rms costs: over how much of the band the profile, before its margin, is
    under the limit it was fitted over. Nothing where it is under it nowhere."""
    levels = np.abs(np.asarray(made.ordinate[0])) * 10.0 ** (-margin_db / 10.0)
    strip = overshoot((made.abscissa, levels), 0.0, limit, band_rule=band_rule)
    share = strip.share_under
    if share == 0.0:
        return []
    said = f'{100.0 * share:.0f} %' if share >= 0.005 else 'less than 1 %'
    before = f' before its margin of {margin_db:g} dB' if margin_db else ''
    return [SpecifyFinding.of(
        'under_to_keep_rms', record_name=name, bands=strip.under, measured=100.0 * share, unit='%',
        measure=f'of the band, in octaves, under the limit{before}, by up to '
                f'{-strip.lowest:.2f} dB{_by_rule(limit, band_rule)}',
        effect=f'The covering lines were moved down until their rms was the limit\'s. Over {said} '
               'of the band the test is then under the limit it was derived from. RMS set to '
               'Exceed keeps the profile over it everywhere.',
        details={'share_under': share, 'deepest_db': -strip.lowest, **(
            {'band_rule': rule} if (rule := limit.band_rule(band_rule)) else {})},
        facts={**_rule_as_fact(limit, band_rule), 'deepest_db': -strip.lowest,
               'margin_db': margin_db})]


def against_limit(project: Any, inside: str, name: str) -> tuple[list[SpecifyFinding], list[str]]:
    """How a specification stands to the statistical limit it was derived from in the derivation
    `inside`: a finding for each channel that is under it by more than `SAME_LEVEL_DB` in any
    band, which holds the issue until a person accepts it, and one that no longer reaches its
    ends; and in words, by how much a channel is over it. For any operation that changes a
    specification's levels."""
    behind, limit, why, rule = _limit_behind(project, inside, name)
    if limit is None:
        return [], [f'{name} is not held against {behind}: {why}.'] if behind else []
    spec = project[name]
    references = spec.reference_dof or list(spec.response_dof)
    found, said = [], []
    for k, dof in enumerate(spec.response_dof):
        if references[k] != dof:
            continue
        try:
            strip = overshoot((spec.abscissa, np.abs(np.asarray(spec.ordinate[k]))), 0.0, limit,
                              band_rule=rule)
        except ValueError:              # they share no frequency
            missed, bands = limit.frequencies, ()
        else:
            missed = strip.frequencies[np.isnan(strip.db)]
            bands = strip.under
            if not bands:
                said.append(f'{name}, {dof} is '
                            f'{low_to_high(abs(strip.lowest), strip.highest):.2f} dB '
                            f'over {behind}.')
        if bands:
            where = ', '.join(f'{low_to_high(low, high):.4g}' for low, high in bands[:3])
            more = f' and in {len(bands) - 3} more bands' if len(bands) > 3 else ''
            found.append(SpecifyFinding.of(
                'profile_under_limit', record_name=name, channel_name=dof, bands=bands,
                measured=-strip.lowest, unit='dB',
                measure=f'under {behind}, from {where} Hz{more}{_by_rule(limit, rule)}',
                effect='The test is under the limit it was derived from there.',
                facts=_rule_as_fact(limit, rule)))
        if missed.size:
            start, stop = float(spec.abscissa[0]), float(spec.abscissa[-1])
            sides = [side for side in (missed[missed < start], missed[missed > stop])
                     if side.size]
            found.append(SpecifyFinding.of(
                'profile_ends_short', record_name=name, channel_name=dof,
                bands=tuple((float(side[0]), float(side[-1])) for side in sides or [missed]),
                measured=float(missed.size), unit='lines', measure=f'of {behind} not reached',
                effect='The test asks for nothing there, where the limit it was shaped over has '
                       'a level. Shape Profile takes the band a specification covers.'))
    return found, said


def tolerance_past_data(project: Any, inside: str, name: str) -> list[str]:
    """What the alarm and the abort of a specification assume where its level was held flat past
    the limit the derivation `inside` shaped it over; [] where it was not."""
    step = _fitted_at(project, inside, name) if inside else None
    held = next((entry[ENDS_HELD] for entry in (step or {}).get('quality', ())
                 if entry.get(ENDS_HELD)), None)
    return [assumed_past(held, project[name].abscissa)] if held else []


def under_limit(project: Any, inside: str, name: str) -> list[SpecifyFinding]:
    """The findings of `against_limit` alone."""
    return against_limit(project, inside, name)[0]


def _floor_edges(project: Any, inside: str, name: str) -> list[tuple[float, float]]:
    """The bands over which the floors that led to this object climb to it, as their steps
    found them steep (`steep`)."""
    out, wanted = [], {name}
    for step in reversed(project[inside].steps if inside else ()):
        if not wanted & {each['name'] for each in step['produced']}:
            continue
        wanted |= {each['name'] for each in step['reads']}
        if step['operation'] == FLOOR:
            out += [tuple(band) for entry in step.get('quality', ())
                    for each in entry.get('findings') or ()
                    for band in (each.get('details') or {}).get('floor_edges', ())]
    return list(dict.fromkeys(out))


def _why_steep(over: Sequence[tuple[float, float, float]], ends: Sequence[bool]) -> str:
    """What the steep segments of a profile are a sign of, `ends` saying which are a floor's
    own end."""
    moves = [abs(slope) * math.log2(high / low) for low, high, slope in over]
    far = [each for each, end in zip(moves, ends, strict=True)
           if not end and each >= COMMON_TOLERANCE_DB]
    near = [each for each, end in zip(moves, ends, strict=True)
            if not end and each < COMMON_TOLERANCE_DB]
    said = ['The controller plays it as a straight line.']
    if far:
        said.append(f'The level moves by up to {max(far):.2f} dB over a segment. A slope this '
                    'steep follows one narrow peak, or was typed by mistake: on coarse lines the '
                    'level moves by more than a tolerance from one line to the next.')
    if near:
        said.append(f'{"Over the others" if far else "Over it"} the level moves by '
                    f'{max(near):.2f} dB at most, under the {COMMON_TOLERANCE_DB:g} dB a random '
                    'test is commonly held to: the breakpoints are close together.')
    if any(ends):
        said.append('At ' + ' and '.join(
            hertz(low, high) for (low, high, _slope), end
            in zip(over, ends, strict=True) if end)
            + ' it is the end of the workmanship floor inside the profile, drawn over 1/24 octave '
              'because two levels cannot stand at one frequency.')
    return ' '.join(said)


def steep(name: str, spec: Any, steepest: float, edges: Sequence[tuple[float, float]] = ()
          ) -> list[SpecifyFinding]:
    """The finding, a channel, of the segments of a profile steeper than wanted, those in the
    `edges` of a floor said to be that. A target on a controller's lines has no segments: each
    line is a level of its own."""
    if getattr(spec, 'interpolation', None) == 'bin':
        return []
    references = spec.reference_dof or list(spec.response_dof)
    found = []
    for k, dof in enumerate(spec.response_dof):
        if references[k] != dof:
            continue
        f, levels = np.asarray(spec.abscissa, dtype=float), np.abs(np.asarray(spec.ordinate[k]))
        held = (f > 0.0) & (levels > 0.0)
        if held.sum() < 2:
            continue
        over = steep_segments(f[held], levels[held], steepest)
        if over:
            ends = [any(low >= a * (1.0 - 1e-9) and high <= b * (1.0 + 1e-9) for a, b in edges)
                    for low, high, _slope in over]
            worst = max((each for each, end in zip(over, ends, strict=True)
                         if not end or all(ends)), key=lambda each: abs(each[2]))
            found.append(SpecifyFinding.of(
                'profile_slope', record_name=name, channel_name=dof,
                bands=tuple((low, high) for low, high, _slope in over),
                measured=abs(worst[2]), unit='dB/octave',
                measure=f'from {hertz(worst[0], worst[1])}', limit=steepest,
                effect=_why_steep(over, ends), facts={
                    'slopes': [slope for _low, _high, slope in over], 'floor_ends': ends},
                details={'slopes_db_per_octave': [slope for _low, _high, slope in over],
                         **({'floor_edges': [each for each, end in zip(
                             ((low, high) for low, high, _slope in over), ends, strict=True)
                             if end]} if any(ends) else {})}))
    return found


@contextmanager
def edit_step(project: Any, op_id: str, params: Mapping[str, Any], stage: str,
              decibels: float = 0.0, sines: str = '') -> Iterator[None]:
    """Run an edit in place of `params['specification']` as a step of the derivation its
    `derivation` param names, saying what it did to the levels; with none named, just run it. A
    step that lowers by `decibels` as a margin is held to `below_zero`. `sines` is a sine
    specification the edit changes with it."""
    from .ops_specify_tailor import keeps_notches  # it reads this module

    name = params['specification']
    if not params.get('derivation'):
        # an agent's outside a derivation is a preview, which refuses what the edit would
        kept_notches = keeps_notches(project, op_id, [name])
        yield
        kept_notches([name])
        return
    before = project[name]
    lowered = below_zero(project, params, [name], decibels)
    with step_of(project, op_id, params, stage,
                 {'specification': [name], **({'sines': [sines]} if sines else {})}) as step:
        yield
        step.produced.append(name)
        if sines:
            from .ops_specify_tones import tones_banded

            step.produced.append(sines)
            step.of |= {name: [name], sines: [sines]}
            step.quality.append({'record': name, 'mixed_levels': tones_banded(
                project, name, {**params, 'sines': sines})})
        step.note = f'{name}: {_change(before, project[name])}.'
        found, stands = against_limit(project, params['derivation'], name)
        if op_id == 'project.set_tolerance':
            stands += tolerance_past_data(project, params['derivation'], name)
        step.quality.append({'record': name, 'notes': [step.note, *stands]})
        fitted = _fitted_at(project, params['derivation'], name)
        wanted = STEEPEST_DB if fitted is None else fitted['params'].get('max_slope', STEEPEST_DB)
        # a margin under zero says that it is under the limit already
        put_findings(step, name, [*(found if lowered is None else [lowered]),
                                  *steep(name, project[name], float(wanted),
                                         _floor_edges(project, params['derivation'], name))])


# ---- Combine ------------------------------------------------------------------------------------

STATISTIC = Param('statistic', 'Limit', 'enum', default='P95/50', options=(
    *(Option(key, f'{key}, {each.label.lower()}') for key, each in STATISTIC_PRESETS.items()),
    Option('tolerance', 'Own coverage and confidence'),
    Option('distribution_free', 'Distribution-free'), Option('envelope', 'Envelope'),
    Option('mean_k', 'Mean plus k sigma'), Option('mean_db', 'Mean plus decibels')))
ABOVE = Param('above_db', 'Above the mean', 'number', default=3.0, unit='dB', min=0.0, max=40.0,
              step=0.5, shown_with=('statistic', 'mean_db'))
K_ABOVE = Param('k', 'k', 'number', default=2.0, min=0.0, max=20.0, step=0.1,
                shown_with=('statistic', 'mean_k'))
#: a named limit rests on one record as readily as the tolerance limit it names
SIGMA_NAMED = replace(SIGMA, shown_with=('statistic', *STATISTIC_PRESETS, 'tolerance', 'mean_k'))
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


def _band(project: Any, params: Mapping[str, Any], names: Sequence[str]
          ) -> tuple[float, float] | None:
    """The band a limit is taken over: an end left at zero is that of the band the sources
    share. None where neither end is given."""
    low, high = params['low'], params['high']
    if not low and not high:
        return None
    lines = [np.asarray(project[name].abscissa, dtype=float) for name in names]
    low = low or max(float(each[each > 0.0][0]) for each in lines)
    high = high or min(float(each[-1]) for each in lines)
    if low >= high:
        raise bad_request(f'the band runs from {digits(low)} to {digits(high)} Hz; it goes up')
    return low, high


def filled_band(project: Any, params: Mapping[str, Any], names: Sequence[str]
                 ) -> tuple[tuple[float, float] | None, list[SpecifyFinding]]:
    """(`_band`, held inside the bands the sources' data fills, the findings of those left out).
    A band typed past the lines the sources share is left as typed, and refused as such."""
    band, (full, found) = _band(project, params, names), band_ends.shared(project, names)
    if band is not None and full is not None:
        lines = [np.asarray(project[name].abscissa, dtype=float) for name in names]
        if band[0] < max(float(each[0]) for each in lines) \
                or band[1] > min(float(each[-1]) for each in lines):
            return band, found
    return band_ends.within(band, full), found


def _raised(limit: FieldLimit, decibels: float) -> FieldLimit:
    from dataclasses import replace

    return replace(limit, levels=limit.levels * db_ratio(
        decibels, limit.fieldset.db_scale))


def _as_psd(project: Any, limit: FieldLimit, first: str, dof: str, comment: str) -> Any:
    """The limit as a PSD of one record on the lines it was taken over."""
    from hertzforge.core.data import Psd

    dofs = sorted({each for each in limit.fieldset.dofs if each}) or ['']
    if not dof and len(dofs) != 1:
        raise refused(f'the set spans {", ".join(dofs)}; name the DOF the limit is written at',
                      detail=of_param('dof'))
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


def combine_sources(project: Any, params: Resolved) -> list[dict]:
    """`project.combine_sources`: the limit over the chosen records of one source or of several,
    by a named statistic, as a PSD of its own (`Project.source_limit`). Without `keep` it is only
    drawn. The weights and the uncertainty adders are the event's unless given."""
    chosen, own = chosen_sources(project, params, whole=True), []
    if params['statistic'] in STATISTIC_PRESETS:
        plain, own = one_alone(Resolved({**params, 'statistic': 'tolerance'}, params.given),
                               sum(len(held) for _name, held in chosen))
        if own:
            own.append(f'{params["statistic"]}, which this form opens at, was not used.')
            params = plain
    settings, params, notes = _asked(params)
    notes += own
    names = [name for name, _records in chosen]
    for name in names:
        if type(project[name]).__name__ != 'Psd':
            raise refused(f'{name} is not a set of PSDs; Derive Specification reads the others')
    dof = typed_dof(params, names[0])
    channels = channels_of(project, chosen)
    _of_one_channel(project, names, channels, params['pool_channels'])
    pooled = said_of_pooling(channels)
    if params['pool_channels'] and not pooled:
        notes.append(f'"{POOL.label}" was not used: the records are of one channel.')
    terms = source_terms(project, params, names,
                         settings['statistic'] in ('envelope', 'distribution_free'))
    params = terms.recorded(params)
    pairs = [(name, record) for name, held in chosen for record in held]
    per_record = [name for name, _record in pairs]
    if params['statistic'] == 'mean_db' and len(pairs) == 1:
        settings['sigma_db'] = ASSUMED_SIGMA_DB         # k is zero: it enters nothing
    _countable(terms, per_record, settings)
    params, from_stated = stated_band.filled_in(project, params, names)
    notes += from_stated
    band, ends = filled_band(project, params, names)
    with core_refusals():
        limit = project.source_limit(pairs, **settings, **terms.settings(), band=band)
    if params['statistic'] == 'mean_db':
        limit = _raised(limit, params['above_db'])
        said = f'mean in dB plus {params["above_db"]:g} dB over {count_of(len(pairs), "record")}'
        preset = own_preset('Mean plus decibels', {'above_db': params['above_db']})
    else:
        said, preset = limit.describe(), statistic_preset(limit)
    count, need, found = record_count(limit, terms, per_record, params['coverage'],
                                      params['confidence'])
    short = count < need or bool(terms.found)
    found += [*terms.found, *ends, *written_elsewhere(names[0], dof, channels), *stated_band.under_it(
        project, params['derivation'], names[0], limit.frequencies, len(pairs), limit.levels)]
    apart = unlisted(project, params['derivation'], names)
    notes += [each for each in (pooled, said_of_classes(terms.classes), apart) if each]
    alone = (limit.sigma_db if len(pairs) == 1 and params['statistic'] != 'mean_db' else None)
    if alone:
        said = f'{said}, from 1 record and a standard deviation of {alone:g} dB that was stated'
    notes += [*terms.notes, *limit.notes]
    made = _as_psd(project, limit, names[0], dof,
                   f'{said}, from {", ".join(names)}')
    # a limit of one channel of several is run once for each, and is told apart by it
    title = of_several(project, names, f'{dof or next(iter(channels))} Limit' if not pooled and any(
        len(set(project[each].response_dof)) > 1 for each in names) else 'Limit',
        params['derivation'])
    if params['keep']:
        with step_of(project, COMBINE, params, 'combine',
                     {'source': names[:1], 'more': names[1:]}) as step:
            title = _added(project, title, made, names)
            step.produced.append(title)
            step.note = sentences([said, *notes])
            describe_sources(step, chosen, terms, found, limit, channels)
            step.presets[0] = preset
            if alone:
                # what the statistic's name does not say of itself, for whoever prints it
                step.quality.append({'record': names[0], 'one_record_stated_db': float(alone),
                                     'notes': [(f'One record, and a standard deviation of '
                                               f'{alone:g} dB stated and not measured')]})
    # over the band of the limit, so that the axis is not another's
    lines, on = drawn_sources(project, chosen, made.abscissa)
    lines.append(v.shaped(title, 'limit', made, made.abscissa, made.ordinate[0].real))
    rows = [v.row('Limit', said, None, 'info'),
            v.row('Rests on', rests_on(preset), None, 'info'),
            v.row('Records', f'{len(pairs)}' + ('' if count == len(pairs) else
                                                f', counted as {count}'), None, 'info'),
            v.row('Read', read_said(project, chosen), None, 'info'),
            *([v.row('Channels pooled', pooled_said(channels), None, 'warn')] if pooled else []),
            v.row('Records needed', f'{need}', None, 'warn' if short else 'pass')]
    if limit.factor is not None and params['statistic'] != 'mean_db':
        rows.append(v.row('Factor k', float(limit.factor), '', 'info'))
    if limit.scatter_db is not None:
        rows.append(v.row('Scatter (median)', float(np.median(limit.scatter_db)), 'dB', 'info'))
    if alone:
        rows.append(v.row('Rests on one record', f'Its standard deviation of {alone:g} dB was '
                          'stated and not measured', None, 'warn'))
    rows += v.notes([each.describe() for each in found], 'warn') + v.notes(notes)
    return [v.spectrum(f'{title} over {count_of(len(pairs), "record")} of '
                       f'{", ".join(names)}', *on, lines,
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

LIMIT = Param('limit', 'Limit', 'enum', options_from='verb:shape_profile')
FORM = Param('shape', 'Shape', 'enum', default='plateau', options=(
    Option('plateau', 'Flat segments and ramps'), Option('lines', 'Straight lines')))
#: no default: how many are enough is not known, and the trade is shown for a person to choose by
MOST = Param('max_breakpoints', 'Breakpoints, at most', 'integer', default=None, min=2,
             max=MOST_BREAKPOINTS, step=1, suggest='project.suggest_breakpoints',
             required_when='the profile is kept; preview without it to see what each count costs')
#: what the damage a profile adds is read at. Neither has a default, as no fatigue exponent has
#: one: left blank, the two a step of the derivation recorded, and with none the damage is not read
DAMAGE_B = Param('damage_b', 'Added damage read at exponent b', 'number', default=None,
                 min=B_RANGE[0], max=B_RANGE[1], step=0.5)
DAMAGE_Q = Param('damage_q', 'Added damage read at Q', 'number', default=None, min=Q_RANGE[0],
                 max=Q_RANGE[1], step=1.0)
#: what the damage is called, with the method it is by
DAMAGE_ADDED = 'Damage added, narrow-band'
#: the counts the trade is tabled for, from two up, where the profile has no more
TRADE_COUNTS = 20
ALLOWED = Param('max_overshoot_db', 'Overshoot wanted', 'number', default=3.0, unit='dB',
                min=0.0, max=MOST_OVERSHOOT_DB, step=0.5)
RAMPS = Param('slopes', 'Slopes, dB per octave', 'string',
              default=', '.join(f'{each:g}' for each in SLOPES), reads=typed_units.IN_DB,
              shown_with=('shape', 'plateau'), required_when='the slopes are chosen from a list')
LOW = Param('low', 'From (0: the limit\'s first line)', 'number', default=0.0, unit='Hz',
            min=0.0, step=10.0)
HIGH = Param('high', 'To (0: the limit\'s last line)', 'number', default=0.0, unit='Hz',
             min=0.0, step=100.0)
STEEPEST = Param('max_slope', 'Steepest slope wanted, per octave', 'number', default=STEEPEST_DB,
                 unit='dB', min=0.1, step=1.0)
HOLD = Param('hold_ends', 'Hold the end levels flat out to the band given, past the limit\'s lines',
             'boolean', default=False)
OVER = Param('over_db', 'List where over by', 'number', default=1.5, unit='dB', min=0.0,
             max=MOST_OVERSHOOT_DB, step=0.5)
RESONANCES = Param('resonances', 'Resonances of the component on its mount, in Hz (blank: not known)',
                   'string', default='')


@dataclass
class _Cut:
    """A limit over the band a person gave."""

    data: Any
    #: what was cut, in words
    said: str = ''
    #: each end carried past the limit's lines: 'end', 'level_from_hz', 'to_hz' and 'octaves'
    held: list[dict[str, Any]] = field(default_factory=list)
    #: what the ends of its bands left to say
    found: list[SpecifyFinding] = field(default_factory=list)
    #: where a band with two lines in it, an end of the cut and its center, was split between them
    split: list[float] = field(default_factory=list)
    #: the edges of the bands its levels are constant across; None for one at lines
    edges: np.ndarray | None = None


def _cut(data: Any, low: float, high: float, hold: bool = False) -> _Cut:
    """A limit from `low` to `high`, 0 for its own end, with a line at each end read off the
    straight line between the two about it, or, for a limit of banded spectra, at the level of the
    band it falls in; an end on the edge of two bands is in the one inside the cut. Nothing is carried past the lines the limit has,
    unless `hold` says so: then the level of its first or last line stands out to the end."""
    from hertzforge.core.compliance import log_interpolate, log_log_area
    from hertzforge.core.field_limit import band_edges

    f, y = np.asarray(data.abscissa, dtype=float), np.abs(np.asarray(data.ordinate[0]))
    held = np.isfinite(y) & (y > 0.0) & (f > 0.0)
    f, y = f[held], y[held]
    if not f.size:
        return _Cut(data)
    edges, banded, split = band_edges(data, held), y, []
    ends = low or float(f[0]), high or float(f[-1])
    # an end past the lines that is shown as the last of them is it, and so is one of a band's
    if ends[0] < f[0]:
        ends = as_shown(ends[0], f[0], *(() if edges is None else edges[:1])), ends[1]
    if ends[1] > f[-1]:
        ends = ends[0], as_shown(ends[1], f[-1], *(() if edges is None else edges[-1:]))
    if ends[0] >= ends[1]:
        raise refused(f'a band from {digits(ends[0])} to {digits(ends[1])} Hz is none: it ends above where '
                      'it starts')
    first, last = float(f[0]), float(f[-1])
    # a band's level is that of all of it, so an end asked between the center of the first or
    # the last band and its edge is inside the data, and nothing is carried
    reach = (first, last) if edges is None else (float(edges[0]), float(edges[-1]))
    covered = [at for at, line, inside in (
        (ends[0], first, reach[0] * (1.0 - 1e-9) <= ends[0] < first * (1.0 - 1e-9)),
        (ends[1], last, last * (1.0 + 1e-9) < ends[1] <= reach[1] * (1.0 + 1e-9))) if inside]
    if ends[0] in covered:
        f, y = np.insert(f, 0, ends[0]), np.insert(y, 0, y[0])
    if ends[1] in covered:
        f, y = np.append(f, ends[1]), np.append(y, y[-1])
    past = ends[0] < f[0] * (1.0 - 1e-9) or ends[1] > f[-1] * (1.0 + 1e-9)
    if past and not hold:
        raise refused(f'the limit runs from {digits(first)} to {digits(last)} Hz, and nothing is carried '
                      f'past it: {digits(ends[0])} to {digits(ends[1])} Hz was asked. Ask for a band inside '
                      f'it, or tick "{HOLD.label}": it is then recorded as your '
                      'choice')
    held_at = [{'end': end, 'level_from_hz': at, 'to_hz': to, 'octaves': abs(float(np.log2(to / at)))}
               for end, at, to in (('first', first, ends[0]), ('last', last, ends[1]))
               if hold and to not in covered
               and (to < at * (1.0 - 1e-9) if end == 'first' else to > at * (1.0 + 1e-9))]
    if held_at:
        # a line at the end asked, at the level of the nearest line the limit has
        for each in held_at:
            k = 0 if each['end'] == 'first' else len(f)
            f, y = np.insert(f, k, each['to_hz']), np.insert(y, k, y[0] if k == 0 else y[-1])
    ends = max(ends[0], float(f[0])), min(ends[1], float(f[-1]))
    below, above = int(np.sum(f < ends[0])), int(np.sum(f > ends[1]))
    if not below and not above and not held_at and not covered:
        return _Cut(data, edges=edges)
    lines = np.concatenate([ends[:1], f[(f > ends[0]) & (f < ends[1])], ends[1:]])
    if edges is None:
        level = log_interpolate(lines, f, y)
        share = log_log_area(f, y, *ends) / log_log_area(f, y)
    else:
        # an end band held out is as wide as it was carried
        edges[0], edges[-1] = min(edges[0], ends[0]), max(edges[-1], ends[1])
        # an end on an edge, to rounding, is in the band inside the cut: the low end in the one
        # above the edge and the high end in the one below
        inside = lines * (1.0 + 1e-9)
        inside[-1] = lines[-1] * (1.0 - 1e-9)
        band = np.clip(np.searchsorted(edges, inside, side='right') - 1, 0, len(banded) - 1)
        level = banded[band]
        share = (banded @ np.diff(np.clip(edges, *ends))) / (banded @ np.diff(edges))
        # two lines in one band, an end and the band's center, are at one level: any edge
        # between them gives the same area, and halfway leaves neither band without a width
        halfway = np.sqrt(lines[1:] * lines[:-1])
        parted = np.where(band[1:] == band[:-1], halfway, edges[band[:-1] + 1])
        split = halfway[band[1:] == band[:-1]].tolist()
        edges = np.concatenate([ends[:1], np.clip(parted, *ends), ends[1:]])
    part = type(data)(lines, level[None, :],
                      response_dof=list(data.response_dof),
                      ordinate_dim=list(data.ordinate_dim))
    part.source, part.comment = data.source, list(data.comment or ())
    if not below and not above:
        said = '' if not covered else (
            f'The band stated ends at {" and ".join(map(digits, covered))} Hz, inside the '
            f'limit\'s end {"bands" if len(covered) > 1 else "band"}: the level of the band '
            'stands out to there, and nothing was held past the data')
        return _Cut(part, said, held=held_at, split=split, edges=edges)
    return _Cut(part, (f'The limit was cut to {low_to_high(*map(digits, ends))} Hz, the band '
                       f'stated: '
                  f'{below} of its lines below and {above} above were left out, and '
                  f'{100.0 * np.sqrt(share):.4g} % of its rms is inside'), held_at,
                split=split, edges=edges)


def _held_finding(name: str, held: Sequence[Mapping[str, Any]]) -> SpecifyFinding:
    """The finding of a limit whose ends were carried past its lines."""
    how = ' and '.join(f'from its {each["end"]} line, {digits(each["level_from_hz"])} Hz, to '
                       f'{digits(each["to_hz"])} Hz ({each["octaves"]:.2g} octaves)' for each in held)
    return SpecifyFinding.of(
        'ends_held', record_name=name,
        bands=tuple(tuple(sorted((each['level_from_hz'], each['to_hz']))) for each in held),
        effect=f'The level was held flat {how}, as asked. No data is behind the level there.',
        details={'held': [dict(each) for each in held]},
        facts={'ends': [each['end'] for each in held],
               'octaves': [each['octaves'] for each in held]})


def _limit_of(project: Any, name: str, low: float = 0.0, high: float = 0.0, hold: bool = False
              ) -> tuple[FieldLimit, _Cut]:
    """(a PSD of one record as the limit it is, over the band stated, and what that cut). An end
    band its data only partly fills is left out first (`band_ends`)."""
    data = project[name]
    if type(data).__name__ != 'Psd' or data.num_records != 1:
        raise refused(f'{name} is not one limit; take one over its records with Combine Sources')
    from hertzforge.core.field_limit import field_limit

    data, ends = band_ends.filled(project, name)
    with core_refusals():
        cut = _cut(data, low, high, hold) if low or high else _Cut(data)
        fieldset = gather(cut.data)
        if cut.edges is not None:           # the cut's ends are not the centers of bands
            fieldset.band_edges = cut.edges
        limit = field_limit(fieldset, 'envelope')
    cut.found = [*ends, *([_held_finding(name, cut.held)] if cut.held else [])]
    if len(limit.frequencies) > MOST_SHAPED:
        raise refused(f'{name} has {count_of(len(limit.frequencies), "line")}, over the '
                      f'{MOST_SHAPED} a '
                      'profile is fitted over; band its sources first (Octave Bands, at Reduce)')
    return limit, cut


def _slopes(text: str) -> tuple[float, ...]:
    from .parsing import parse_numbers

    held = tuple(parse_numbers(text, 'the slopes'))
    if not held:
        raise bad_request('no slopes are given: type those the segments may have, such as '
                          f'{RAMPS.default}, or choose Straight lines, which may have any',
                          of_param('slopes'))
    return held


def _plateaus(limit: FieldLimit, wanted: float, slopes: Sequence[float], progress: Any = None,
              *, band_rule: str = MEAN_SQUARE) -> Iterator[Any]:
    """The plateau profile at each overshoot allowed that has one, from the one `wanted` up in
    steps."""
    allowance, over = wanted, Ticker(progress)
    over.add(int((MOST_OVERSHOOT_DB - wanted) / OVERSHOOT_STEP_DB + 1e-9) + 1)
    while allowance <= MOST_OVERSHOOT_DB + 1e-9:
        over.tick()
        try:
            yield plateau(limit, allowance, slopes, band_rule=band_rule)
        except ValueError as error:
            if 'stays within' not in str(error):        # the slopes, not the allowance
                raise
        allowance += OVERSHOOT_STEP_DB


def _least_plateau(limit: FieldLimit, most: int, wanted: float, slopes: Sequence[float],
                   progress: Any = None, *, band_rule: str = MEAN_SQUARE) -> Any:
    """The plateau profile of at most `most` breakpoints at the smallest overshoot allowed that
    has one; None when none does."""
    return next((fit for fit in _plateaus(limit, wanted, slopes, progress, band_rule=band_rule)
                 if fit.breakpoints <= most), None)


def kept_at(limit: FieldLimit, params: Mapping[str, Any], progress: Any = None
            ) -> list[tuple[int, Any]]:
    """(count, profile) for each count of breakpoints that has a profile, two to `TRADE_COUNTS`:
    the one an operation keeps when it is allowed that many, in the shape its form has chosen, or
    the straight lines of `field_limit.fit_envelope` where it has no shape to choose. It ends at
    the count that holds the overshoot wanted, as more allowed are not used."""
    wanted, shape = params['max_overshoot_db'], params.get('shape')
    rule = params.get('band_rule') or MEAN_SQUARE
    rows: list[tuple[int, Any]] = []
    if shape == 'plateau':
        fewest = TRADE_COUNTS + 1
        for fit in _plateaus(limit, wanted, _slopes(params['slopes']), progress, band_rule=rule):
            rows += [(count, fit) for count in range(fit.breakpoints, fewest)]
            fewest = min(fewest, fit.breakpoints)
            if fewest == 2:
                break
        rows.sort(key=lambda row: row[0])
    elif shape == 'lines':
        rows = [(row.breakpoints, row.fit) for row in
                breakpoint_trade(limit, wanted, TRADE_COUNTS, progress, band_rule=rule).rows]
    else:
        most, over = min(TRADE_COUNTS, len(limit.covered()[0])), Ticker(progress)
        over.add(most)
        for count in range(2, most + 1):
            rows.append((count, fit_envelope(limit, wanted, params['rms'],
                                             max_breakpoints=count, band_rule=rule)))
            over.tick()
            if rows[-1][1].met:
                break
    enough = next((k for k, (_count, fit) in enumerate(rows, 1)
                   if fit.overshoot_db <= wanted + SAME_LEVEL_DB), len(rows))
    return rows[:enough]


def _binding(limit: FieldLimit, params: Mapping[str, Any], progress: Any = None,
             most_overshoot: float = MOST_OVERSHOOT_DB) -> shape_advice.Binding:
    """What keeps a profile from the overshoot wanted, and what to do about that; more overshoot is
    advised up to `most_overshoot`."""
    return shape_advice.binding(limit, params['shape'], params['max_breakpoints'],
                                params['max_overshoot_db'], _slopes(params['slopes']),
                                MOST_BREAKPOINTS, progress, band_rule=params['band_rule'],
                                most_overshoot=most_overshoot)


def _shaped(limit: FieldLimit, params: Mapping[str, Any], progress: Any = None) -> Any:
    most, wanted = params['max_breakpoints'], params['max_overshoot_db']
    with core_refusals():
        if params['shape'] == 'plateau':
            fit = _least_plateau(limit, most, wanted, _slopes(params['slopes']), progress,
                                 band_rule=params['band_rule'])
            if fit is None:
                raise refused(f'no profile of {count_of(most, "breakpoint")} with these slopes '
                              f'stays within '
                              f'{MOST_OVERSHOOT_DB:g} dB of the limit. '
                              # none holds the most a form takes, so more of it is no way out
                              + _binding(limit, params, progress, most_overshoot=0.0).words)
            return fit
        trade = breakpoint_trade(limit, wanted, most, progress, band_rule=params['band_rule'])
        return trade.chosen or trade.rows[-1].fit


def area_said(added_db: float, read: str, rule: str | None = None) -> str:
    """In words, the area a profile adds to its limit, how the limit's own was read
    (`FieldSet.area_read`), and how the profile is held to one of bands (`BAND_RULES`)."""
    return ((f'The profile adds {added_db:.2f} dB of area to the limit' if added_db >= 0.005 else
             'The profile keeps the area of the limit' if added_db > -0.005 else
             f'The profile holds {-added_db:.2f} dB less area than the limit')
            + f', which is read {AREA_READ[read]}'
            + (f'; the profile {BAND_RULE_SAID[rule]}' if rule else ''))


def fitting_said(limit: FieldLimit, band_rule: str, moved: int | None = None,
                 split: Sequence[float] = ()) -> list[str]:
    """In words, what a step says of how its profile was fitted over a limit of bands: how far it
    may dip, that it is not proven the best, that its breakpoints were too many over the limit to
    be moved one at a time (`moved` is how many it has, None where they are not moved), and the
    bands `split` between two lines."""
    said = []
    if limit.band_rule(band_rule) == MEAN_SQUARE:
        said.append(f'The profile may dip up to {DIP_DB:g} dB under the quieter of the bands at a '
                    'line or an edge. It is the best the fitting rule found, not proven to have '
                    'the fewest breakpoints or to stand the least over the limit')
        points = len(limit.covered()[0])
        if moved is not None and not fits_over(limit).moves(moved):
            said.append(f'Its {count_of(moved, "breakpoint")} were not moved one at a time to look '
                        f'for a better profile: over {points} lines and edges they are too many '
                        'for that')
    if split:
        said.append(f'The end of the band stated is in a band of the limit with its center, and '
                    f'that band is split halfway between the two, at '
                    f'{" and ".join(map(digits, split))} Hz; both parts are at its level')
    return said


def controller_accepts(frequencies: Any, levels: Any) -> None:
    """Refuse a profile the controller's own check would (`crates/hertzforge-breakpoints`,
    `validate_report`): two breakpoints or more, each at a frequency over zero and over the one
    before it, and a level over zero at each. It puts no bound on a slope, which it plays as a
    straight line on log-log axes between two levels; `steep` says where one is worth a look."""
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


def _steepest_wanted(params: Resolved) -> Resolved:
    """The params with the steepest slope wanted at least the steepest of the slopes typed for
    the ramps, which are wanted as they are; one stated itself stays as it is."""
    if params['shape'] != 'plateau' or 'slopes' not in params.given or 'max_slope' in params.given:
        return params
    return params.unsent('max_slope', max(
        params['max_slope'], *(abs(each) for each in _slopes(params['slopes']))))


#: the operations whose spectra are records as they were measured, with no statistic in them
_AS_MEASURED = frozenset({'project.screen_data', 'project.reduce_data', 'project.lift_tones',
                          'project.octave_bands'})


def _bare(project: Any, params: Mapping[str, Any], name: str) -> str:
    """That what is shaped is a record as measured and no limit over records, in words; '' for a
    limit, a table, or outside a derivation."""
    if not params.get('derivation'):
        return ''
    steps = project[params['derivation']].steps
    made = next((step['operation'] for step in reversed(steps)
                 if name in [each['name'] for each in step['produced']]), None)
    held = listed_sources(project, params['derivation'])
    if made not in _AS_MEASURED and (made is not None or held.get(name, {}).get('class')
                                     not in ('field', 'lab', 'model')):
        return ''
    return (f'{name} is a record as measured, with no statistic over records in it. To shape a '
            'limit, take one in Combine Sources or Field Limit and pick it under Limit')


def shape_profile(project: Any, params: Resolved) -> list[dict]:
    """`project.shape_profile`: a profile over a limit, at or above one at lines at every line and
    held to one of bands by the reading chosen (`BAND_RULE`), in at most the breakpoints allowed: flat segments and ramps of the slopes given
    (`profile_shape.plateau`), or straight lines of any slope (`breakpoint_trade`). Without
    `keep` it is only drawn, with where it stands over the limit and by how much."""
    from hertzforge.core.author import SpecificationDraft

    name, params = params['limit'], _steepest_wanted(params)
    with core_refusals():
        resonances = component_reference.typed(canonical.text(params['resonances']), 'resonances')
    limit, made = _limit_of(project, name, params['low'], params['high'], params['hold_ends'])
    cut = '. '.join(each for each in (made.said, (
        f'"{HOLD.label}" was not used: the band given has no end past them'
        if params['hold_ends'] and not made.held else ''), _bare(project, params, name)) if each)
    if params['max_breakpoints'] is None:
        if params['keep']:
            raise needs_count()
        return uncounted(project, limit, params, name, *_limit_drawn(project, params, limit),
                         'Shape Profile', [cut] if cut else [])
    dof = typed_dof(params, name)
    # the profile, what holds it, and the table of what each breakpoint buys
    bar = Passed(3)
    fit = _shaped(limit, params, bar.within)
    bar.at(1)
    wanted, most = params['max_overshoot_db'], params['max_breakpoints']
    with core_refusals():
        spec = fit.specification(dof=dof or None)
    # what is played is what is checked: the specification's own breakpoints
    levels = np.abs(np.asarray(spec.ordinate[0]))
    controller_accepts(spec.abscissa, levels)
    rule = limit.band_rule(params['band_rule'])
    strip = overshoot((spec.abscissa, levels), params['over_db'], limit,
                      band_rule=params['band_rule'])
    ranges = _ranges_over(strip)
    if strip.lowest < -SAME_LEVEL_DB or strip.uncovered:
        raise refused(f'the profile falls {-strip.lowest:.2f} dB under the limit')
    found = [*made.found, *written_elsewhere(name, dof, project[name].response_dof),
             *component_reference.filled(spec, project[name], name, resonances, 'typed in Hz')]
    if over := fit.overshoot_db > wanted + SAME_LEVEL_DB:
        found.append(_over_wanted(limit, fit, strip, name, wanted, most, params['band_rule'],
                                  _binding(limit, params, bar.within)))
    rows = [v.row('Breakpoints', f'{fit.breakpoints} of {most} allowed', None, 'info'),
            *([v.row('Overall rms', float(specification_rms(spec, 0)),
                     unit_text(limit.fieldset.dim.removesuffix('**2/frequency')), 'info')]
              if limit.kind == 'psd' else []),
            v.row('Most over the limit', float(fit.overshoot_db), 'dB',
                  'warn' if over else 'pass'),
            v.row('Area added', float(fit.added_db), 'dB', 'info'),
            *([v.row('Held by', BAND_RULE_TITLE[rule], None, 'info')] if rule else []),
            v.row('Area of the limit', f'Read {AREA_READ[limit.fieldset.area_read]}', None, 'info')]
    bar.at(2)
    trade = Trade(limit, params, _read_at(project, params), fit, bar.within)
    damage = trade.damage[-1]
    rows += [v.row(DAMAGE_ADDED, 'Not read' if damage is None else damage,
                   None if damage is None else 'dB', 'info'),
             v.row('Damage', trade.read, None, 'info')]
    slopes = steep(f'{name} Profile', spec, params['max_slope'])
    steepest = float(np.max(np.abs(segment_slopes(spec.abscissa, levels))))
    rows.append(v.row('Steepest slope', steepest, 'dB/octave', 'warn' if slopes else 'pass'))
    with core_refusals():
        draft = SpecificationDraft.from_specification(spec)
    said = f'{count_of(fit.breakpoints, "breakpoint")} over {name}, at most {fit.overshoot_db:.2f} dB over it'
    title = after(name, 'Profile')
    how = fitting_said(limit, params['band_rule'],
                       fit.breakpoints if params['shape'] == 'lines' else None, made.split)
    if params['keep']:
        with step_of(project, SHAPE, params, 'shape', {'limit': [name]}) as step:
            with core_refusals():
                title = project.author_specification(name, draft, name=title)
            step.produced.append(title)
            step.note = (f'{said}. {area_said(fit.added_db, limit.fieldset.area_read, rule)}.'
                         + (f' {cut}.' if cut else '')
                         + ''.join(f' {each}.' for each in how))
            step.quality.append({'record': name, 'notes': [
                *([cut] if cut else []), *_over_said(strip.amount_db, ranges)],
                'area_added_db': float(fit.added_db),
                **({} if damage is None else {'damage_added_db': damage, 'damage_b': trade.b,
                                              'damage_q': trade.q,
                                              'damage_read_from': trade.at.said}),
                'limit_area_read': limit.fieldset.area_read,
                **({'band_rule': rule} if rule else {}),
                **({'ends_held': made.held} if made.held else {})})
            put_findings(step, name, [*found, *steep(title, spec, params['max_slope'])])
            step.presets.append(own_preset(
                'Fewest flat segments and ramps' if params['shape'] == 'plateau'
                else 'Fewest straight lines',
                {key: params[key] for key in ('max_breakpoints', 'max_overshoot_db', 'slopes',
                                              'band_rule')
                 if (key != 'slopes' or params['shape'] == 'plateau')
                 and (key != 'band_rule' or rule)}))
            step.presets.append(own_preset('Steepest slope', {'max_slope': params['max_slope']}))
    rows += v.notes(how)
    rows += v.notes([*([cut] if cut else []), *(each.describe() for each in (*found, *slopes))], 'warn')
    lines, on = _limit_drawn(project, params, limit)
    lines.append(v.series(title, 'reference', spec.abscissa, levels, 'law'))
    f = strip.frequencies
    views = [v.spectrum(f'{title}, {said}', *on, lines, link='frequency'),
             v.spectrum('Profile over the limit', on[0], v.axis('Over the limit', 'dB', 'linear'),
                        [v.drawable('profile less limit', 'measured', f, strip.db),
                         v.series(f'{wanted:g} dB wanted at most', 'tolerance', f[[0, -1]],
                                  [wanted] * 2)], link='frequency')]
    views += [v.table(f'Over by more than {strip.amount_db:g} dB', ('Hz', 'Most over [dB]', 'At [Hz]'),
                      [[f'{low_to_high(low, high):.4g}', f'{most:.2f}', f'{at:.4g}']
                       for low, high, most, at in ranges]),
              _points_table(spec.abscissa, levels, limit.fieldset.dim),
              *([trade.slopes()] if params['shape'] == 'plateau' else []), trade.table(),
              v.reading('Shaped Profile', rows)]
    return views


def _points_table(f: np.ndarray, levels: np.ndarray, dim: str) -> dict[str, Any]:
    """The breakpoints of a profile, what a person writes in a test procedure."""
    slopes = [f'{0.0 if abs(each) < 5e-3 else each:.2f}' for each in segment_slopes(f, levels)]
    return v.table('Breakpoints of the profile', ('Frequency [Hz]', f'Level [{unit_text(dim)}]',
                                   'Slope to the next [dB/octave]'),
                   [[f'{at:.4g}', f'{level:.4g}', slope]
                    for at, level, slope in zip(f, levels, [*slopes, ''], strict=True)])


def needs_count() -> Exception:
    """What keeping a profile is refused with while nobody has said of how many breakpoints."""
    return bad_request('choose how many breakpoints the profile may have: a preview without '
                       'a count lists what each one adds to the limit',
                       of_param('max_breakpoints'))


def uncounted(project: Any, limit: FieldLimit, params: Mapping[str, Any], title: str,
              lines: list[dict[str, Any]], on: tuple[Any, Any], of: str, notes: Sequence[str]
              ) -> list[dict]:
    """The limit and what each count of breakpoints costs over it, before one is chosen: the
    preview of every operation that fits a profile over a limit (`of`, its title)."""
    trade = Trade(limit, params, _read_at(project, params), progress=Passed(1).within)
    return [v.spectrum(title, *on, lines, link='frequency'), trade.table(),
            v.reading(of, [
                v.row('Breakpoints', 'Not chosen. The table says what each count adds', None, 'info'),
                *([v.row('Listed to', trade.ends, None, 'info')] if trade.ends else []),
                v.row('Damage', trade.read, None, 'info'), *v.notes(notes, 'warn')])]


def costs_listed(project: Any, limit: FieldLimit, params: Mapping[str, Any]) -> dict[str, Any]:
    """The table of what each count of breakpoints costs over a limit."""
    return Trade(limit, params, _read_at(project, params), progress=Passed(1).within).table()


def looked_over(project: Any, fit: Any, params: Mapping[str, Any], lines: list[dict[str, Any]],
                on: tuple[Any, Any], of: str, notes: Sequence[str]) -> list[dict]:
    """A profile fitted over a limit and what each count of breakpoints costs, with nothing kept."""
    trade = Trade(fit.limit, params, _read_at(project, params), progress=Passed(1).within)
    most = params['max_breakpoints']
    return [v.spectrum(f'{fit.limit.describe()}; {fit.describe()}', *on, lines, link='frequency'),
            trade.table(), v.reading(of, [
                v.row('Breakpoints', f'{fit.breakpoints} of {most} allowed', None, 'info'),
                v.row('Most over the limit', float(fit.overshoot_db), 'dB',
                      'pass' if fit.met else 'warn'),
                *([] if fit.band_rule is None else [
                    v.row('Held by', BAND_RULE_TITLE[fit.band_rule], None, 'info')]),
                v.row('Damage', trade.read, None, 'info'),
                *v.notes([*fit.notes, *notes], 'warn')])]


def _limit_drawn(project: Any, params: Mapping[str, Any], limit: FieldLimit
                 ) -> tuple[list[dict[str, Any]], tuple[Any, Any]]:
    """The curves of the sources behind a limit and of the limit, and the axes they are on."""
    name = params['limit']
    behind = _sources_behind(project, params, name)
    data = project[name]
    lines, on = drawn_sources(project, behind, data.abscissa) if behind else ([], None)
    lines.append(v.shaped(name, 'limit', data, data.abscissa, np.abs(data.ordinate[0])))
    return lines, on or (v.axis('Frequency', 'Hz', 'log'),
                         v.axis('PSD', unit_text(limit.fieldset.dim), 'log'))


class _ReadAt(NamedTuple):
    """The exponent, on the rms, and the Q that added damage is read at, None for one nobody
    stated, and where they are from, in words."""

    b: float | None
    q: float | None
    said: str


def _stated_in(step: Mapping[str, Any]) -> tuple[float, float] | None:
    """The fatigue exponent, on the rms, and the Q a step recorded; None where it has not both."""
    held = step['params']
    for exponent, q in (('b', 'q'), ('exponent', 'q'), ('damage_b', 'damage_q')):
        if held.get(exponent) and held.get(q):
            on_asd = exponent == 'exponent' and held.get('convention') == 'asd_exponent'
            return float(held[exponent]) * (2.0 if on_asd else 1.0), float(held[q])
    return None


def _read_at(project: Any, params: Mapping[str, Any]) -> _ReadAt:
    """What the damage a profile adds is read at: the two as stated, else those the last step of
    the derivation that recorded a fatigue exponent and a Q recorded."""
    b, q = params.get('damage_b'), params.get('damage_q')
    if b is not None and q is not None:
        return _ReadAt(b, q, 'as stated here')
    inside = params.get('derivation') or ''
    for k, step in reversed(list(enumerate(project[inside].steps if inside else (), 1))):
        if (found := _stated_in(step)) is not None:
            took = [name for name, own in (('b', b), ('Q', q)) if own is None]
            return _ReadAt(found[0] if b is None else b, found[1] if q is None else q,
                           f'{" and ".join(took)} from step {k}, {_op_title(step["operation"])}')
    return _ReadAt(b, q, '')


#: what each shape a form chooses is called in the title of its table; '' for the straight lines
#: of an operation that has no shape to choose
SHAPED_AS = {'plateau': 'flat segments and ramps', 'lines': 'straight lines of any slope',
             '': 'straight lines'}


class Trade:
    """What each count of breakpoints costs over a limit, of the profile that would be kept with
    that many allowed (`kept_at`): the most it stands over the limit, the area it adds and, where
    an exponent and a Q are stated, the damage it adds, none before the others."""

    def __init__(self, limit: FieldLimit, params: Mapping[str, Any], at: _ReadAt, fit: Any = None,
                 progress: Any = None) -> None:
        self.limit, self.at, self.b, self.q = limit, at, at.b, at.q
        self.shape, self.wanted = params.get('shape') or '', params['max_overshoot_db']
        self.none: str | None = damage_refusal(limit) or (
            'state a fatigue exponent and a Q to have it' if at.b is None or at.q is None else None)
        with core_refusals():
            self.rows: list[tuple[int, Any]] = kept_at(limit, params, progress)
            self.fits: list[Any] = [each for _count, each in self.rows]
            if fit is not None and self.shape == 'plateau':
                # straight lines of any slope, as many as the profile has
                free = breakpoint_trade(limit, self.wanted, max(TRADE_COUNTS, fit.breakpoints),
                                        band_rule=params['band_rule']).rows
                self.fits.append(free[min(fit.breakpoints, len(free) + 1) - 2].fit)
            self.fits += [fit] if fit is not None else []
            # one profile is kept for several counts: its damage is read once
            apart = {id(each): each for each in self.fits}
            read = {} if self.none or not apart else dict(zip(apart, (
                float(np.mean(row)) for row in added_damage(
                    limit, [(each.frequencies, each.levels) for each in apart.values()],
                    b=self.b, q=self.q)[1]), strict=True))
            self.damage: list[float | None] = [read.get(id(each)) for each in self.fits]
        self.lowered: bool = params.get('rms') == 'conserve'

    @property
    def columns(self) -> tuple[str, ...]:
        """The costs, as a table heads them."""
        return ('Most over [dB]', *(
            () if self.limit.kind != 'psd' else
            ('Lowered to keep the rms [dB]', 'Most under [dB]') if self.lowered else
            ('Area added [dB]',)), *(() if self.none else (f'{DAMAGE_ADDED} [dB]',)))

    def costs(self, at: int) -> list[str]:
        """The costs of one fit, in the order of `columns`."""
        fit, damage = self.fits[at], self.damage[at]
        return [f'{fit.overshoot_db:.2f}', *(
            () if self.limit.kind != 'psd' else (f'{fit.added_db:.2f}', *(
                (f'{fit.deepest_db:.2f}',) if self.lowered else ()))),
            *(() if damage is None else (f'{damage:.2f}',))]

    @property
    def read(self) -> str:
        """How the damage was read, in words."""
        return ('Not read: ' + self.none if self.none else
                f'Damage added is of a resonator at Q {self.q:g} and b {self.b:g}, '
                f'{self.at.said}, by the narrow-band method, as the change of level that would do '
                'it, averaged over natural frequency')

    @property
    def ends(self) -> str:
        """Why the list ends where it does, or begins past two; '' for nothing to say."""
        if not self.rows:
            return (f'No profile of {count_of(TRADE_COUNTS, "breakpoint")} or fewer stays within '
                    f'{MOST_OVERSHOOT_DB:g} dB of the limit')
        (first, _least), (count, last) = self.rows[0], self.rows[-1]
        said = []
        if last.overshoot_db <= self.wanted + SAME_LEVEL_DB:
            said.append(f'{count_of(count, "breakpoint")}, which hold the {self.wanted:g} dB '
                        'wanted: more allowed are not used')
        if first > 2:
            said.append(f'No profile of fewer than {first} stays within {MOST_OVERSHOOT_DB:g} dB '
                        'of the limit')
        return '. '.join(said)

    def table(self) -> dict[str, Any]:
        """A row a count, or a range of counts that are given the same profile."""
        rows: list[tuple[int, int, list[str]]] = []
        for k, (count, fit) in enumerate(self.rows):
            costs = [f'{fit.breakpoints}', *self.costs(k)]
            if rows and rows[-1][2] == costs:
                rows[-1] = (rows[-1][0], count, costs)
            else:
                rows.append((count, count, costs))
        return v.table(f'Breakpoints against what they add, {SHAPED_AS[self.shape]}',
                       ('Breakpoints allowed', 'Used', *self.columns),
                       [[f'{low}' if low == high else f'{low} to {high}', *costs]
                        for low, high, costs in rows])

    def slopes(self) -> dict[str, Any]:
        """The profile held to the slopes given beside straight lines of any slope with the same
        count of breakpoints: what holding to them costs on this limit."""
        held, other = self.costs(-1), self.costs(-2)
        return v.table('What holding to these slopes costs', ('Slopes', 'Breakpoints', *self.columns), [
            ['Those given', f'{self.fits[-1].breakpoints}', *held],
            ['Any, same count allowed', f'{self.fits[-2].breakpoints}', *other],
            ['Cost', '', *(f'{float(a) - float(b):+.2f}'
                           for a, b in zip(held, other, strict=True))]])


def suggest_breakpoints(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.suggest_breakpoints`: the fewest breakpoints that hold the overshoot wanted, or
    the fewest at the least overshoot that has any, as `{value, reason}`. Nothing is applied."""
    name = str(params.get('limit') or '')
    if name not in project:
        raise refused('pick a limit first', detail=of_param('limit'))
    try:
        wanted = float(params.get('max_overshoot_db', ALLOWED.default))
    except (TypeError, ValueError):
        raise bad_request('the overshoot is a number of decibels') from None
    if not 0.0 <= wanted <= MOST_OVERSHOOT_DB:
        raise bad_request(f'the overshoot is from 0 to {MOST_OVERSHOOT_DB:g} dB')
    try:
        band = [float(params.get(key) or 0.0) for key in ('low', 'high')]
    except (TypeError, ValueError):
        raise bad_request('the band is two numbers of hertz') from None
    limit, _made = _limit_of(project, name, *band, hold=params.get('hold_ends') in (True, 'true'))
    asked = {'shape': params.get('shape', FORM.default), 'max_overshoot_db': wanted,
             'slopes': str(params.get('slopes', RAMPS.default)),
             'max_breakpoints': MOST_BREAKPOINTS,
             'band_rule': params.get('band_rule') or MEAN_SQUARE}
    if asked['band_rule'] not in BAND_RULES:
        raise bad_request('what the profile holds over a limit of bands is one of '
                          + ', '.join(f'"{each}"' for each in BAND_RULE_TITLE.values()),
                          of_param('band_rule'))
    bar = Passed(2)
    fit = _shaped(limit, asked, bar.within)
    bar.at(1)
    held = fit.overshoot_db <= wanted + SAME_LEVEL_DB
    if not held:
        # fewer than the form has would then be what holds it, once the advice is followed
        value = max(fit.breakpoints, int(params.get('max_breakpoints') or 2))
        return {'value': value, 'reason': (
            f'No profile of up to {MOST_BREAKPOINTS} breakpoints keeps within {wanted:g} dB of '
            f'{name}; {fit.breakpoints} already gives the least, {fit.overshoot_db:.2f} dB. '
            + _binding(limit, asked, bar.within).words)}
    reason = (f'{fit.breakpoints} is the fewest that keeps the profile within {wanted:g} dB of '
              f'{name}: at most {fit.overshoot_db:.2f} dB over it, {fit.added_db:+.2f} dB of area. '
              'The preview lists what other counts add.')
    bar.at(2)
    if (limit.band_rule(asked['band_rule']) == MEAN_SQUARE
            or asked['shape'] == 'lines' and len(limit.covered()[0]) > MOST_LINES):
        reason += ' It is the fewest the fitting rule found, not proven the fewest.'
    return {'value': fit.breakpoints, 'reason': reason}


# ---- a workmanship floor ------------------------------------------------------------------------

SPECIFICATION = Param('specification', 'Specification', 'enum',
                      options_from='objects:specification')
REASON = Param('reason', 'Reason', 'string', default='',
               required_when='the floor or the margin is your own value')

#: a floor's density unit, by its choice: what the typed number is times to be SI
FLOOR_UNITS = {'g2': ('g²/Hz', STANDARD_GRAVITY ** 2), 'si': ('(m/s²)²/Hz', 1.0)}
#: asked for where both are there and the margin's document is not known to say
ORDER = Param('order', 'Order of margin and floor', 'enum', default='', options=(
    Option('', 'As the margin\'s document has it', help=' '.join(dict.fromkeys(
        f'{MARGINS[name].family} {MARGINS[name].purpose}: {ORDER_SHORT[each.order]} '
        f'({each.reference}).' for name, each in MARGIN_ORDERS.items()))),
    Option(MARGIN_FIRST, 'Margin added, then raised to the floor'),
    Option(FLOOR_FIRST, 'Raised to the floor, then margin added')), required_when=(
        'the profile carries a margin and a minimum spectrum and no document says which goes '
        'first: two margins, a floor of another document than the margin\'s, an own margin with a '
        'floor, or an own floor beside a margin of SMC-S-016'))
FLOOR_OF = Param('floor', 'Floor', 'enum', options=(
    *(Option(each.name, each.title, help=f'{each.reference}.') for each in FLOORS.values()),
    Option(FREE, 'Own floor', help=f'Typed as {typed_units.FLOOR_FORM}. Its unit is chosen beside '
           'it and its reason recorded. Beside a margin of SMC-S-016 the order of the two is asked '
           'for.')))
OWN_FLOOR = Param('levels', 'Own floor, "Hz: level" for each breakpoint', 'string', default='',
                  shown_with=('floor', FREE), reads=(
                      f'{typed_units.FLOOR_FORM}; a bare frequency is in Hz and a bare level in the unit chosen for the '
                      'floor; or type the units, "0.02 kHz: 0.01 g²/Hz"'),
                  required_when='the floor is your own')
FLOOR_UNIT = Param('unit', 'Unit of the own floor', 'enum', default='', options=(
    Option('', 'Must be chosen'), *(Option(key, text) for key, (text, _si) in
                                    FLOOR_UNITS.items())), shown_with=('floor', FREE),
                   required_when='the floor is your own')


def _floor_asked(params: Mapping[str, Any]) -> tuple[str, np.ndarray, np.ndarray, dict[str, Any]]:
    """(what it is called, breakpoints in Hz, levels in SI, the preset a step keeps)."""
    own = params['floor'] == FREE
    if not own:
        if params['levels'].strip() or params['unit']:
            raise refused('a floor was typed and a published one is picked; pick Own floor to '
                          'use the one typed', detail=of_param('floor'))
        chosen = FLOORS[params['floor']]
        f, y = np.array(chosen.frequencies), np.array(chosen.levels_g)
        return chosen.title, f, y * STANDARD_GRAVITY ** 2, {
            'name': chosen.title, 'reference': chosen.reference,
            'sets': {'floor': chosen.name, 'breakpoints_hz': list(chosen.frequencies),
                     'levels_g2_per_hz': list(chosen.levels_g)}}
    if not params['reason'].strip():
        raise refused('a floor of your own needs its reason', detail=of_param('reason'))
    if params['unit'] not in FLOOR_UNITS:
        raise refused('choose the unit the own floor is typed in: g²/Hz or (m/s²)²/Hz',
                      detail=of_param('unit'))
    text, si = FLOOR_UNITS[params['unit']]
    pairs = _typed(params['levels'], 'The floor', text, typed_units.FLOOR_FORM,
                   by_number=True)
    at = np.array([typed_units.quantity(each, 'Hz', 'The floor') for each in pairs])
    levels = np.array(list(pairs.values()))
    if at.size < 2 or not (np.all(np.isfinite(at)) and at[0] > 0.0 and np.all(np.diff(at) > 0.0)
                           and np.all(levels > 0.0)):
        raise refused('a floor is at least two breakpoints, their frequencies rising from above '
                      '0 Hz and every level above zero', detail=of_param('levels'))
    return 'Own floor', at, levels * si, own_preset('Workmanship floor', {
        'breakpoints_hz': at.tolist(), 'levels': levels.tolist(), 'unit': text})


class _Order(NamedTuple):
    """The order a margin and a floor are applied in, blank where there are not both, the params
    that say it, what a step says of it, the preset it is from, if it is from one, and the
    margins and floors it is the order of."""

    order: str
    params: Resolved
    said: list[str]
    presets: list[dict[str, Any]]
    margins: Sequence[str] = ()
    floors: Sequence[str] = ()

    def findings(self, name: str) -> list[SpecifyFinding]:
        """That it is not the order of the margin's document, of the profile `name`."""
        found = other_order(self.margins, self.floors, self.order, name) if self.order else None
        return [] if found is None else [found]


def _title_of(name: str) -> str:
    """What a person reads for a margin or a floor."""
    return FLOORS[name].title if name in FLOORS else margin_words(name)


def _and(names: Sequence[str], own: str) -> str:
    """Margins or floors in words, one of the user's own as `own`."""
    return ' and '.join(own if each == FREE else _title_of(each) for each in names)


def _steps_behind(project: Any, inside: str) -> Sequence[Mapping[str, Any]]:
    """The steps of the derivation, or of the one being replayed up to the step it is at."""
    replaying = being_replayed()
    if replaying is not None:
        return replaying.record.steps[:replaying.step]
    return project[inside].steps if inside else ()


def _margins_behind(project: Any, inside: str, name: str
                    ) -> tuple[list[tuple[str, float]], list[tuple[str, str]]]:
    """`mission.margins_and_floors` of an object by the steps behind it."""
    return margins_and_floors(_steps_behind(project, inside), name)


def _order_asked(params: Resolved, margins: Sequence[tuple[str, float]], floors: Sequence[str],
                 done: str) -> _Order:
    """The order of these margins and floors: a person's own, else the one the margin's document
    has for its own floor, or for an own one where nothing speaks against it, else refused. A step
    run again that names none did what its operation does, `done`."""
    stated, replaying = params['order'], being_replayed() is not None
    nonzero = [each for each, db in margins if db]
    if replaying:
        return _Order((stated or done) if nonzero and floors else '', params, [], [], nonzero,
                      floors)
    if stated and acting.agent() is not None:
        raise refused('the order of a margin and a floor is a person\'s to state. '
                      'Leave the order out. Tell the person: the order you recommend '
                      'and why, and that they state it here', 'person_only')
    if not nonzero or not floors:
        if stated:
            raise refused('an order of margin and floor is stated, and the steps behind do not '
                          'have both; clear it')
        return _Order('', params.unsent('order'), [], [])
    known = document_order(nonzero, floors)
    if stated:
        return _Order(stated, params, [f'Order: {ORDER_WORDS[stated]}. A person stated it'], [],
                      nonzero, floors)
    if known is None:
        of = MARGIN_ORDERS.get(nonzero[0]) if len(nonzero) == 1 and FREE in floors else None
        unsaid = f' Of an own floor: {of.not_own}.' if of is not None and of.not_own else ''
        raise refused(
            'state the order of margin and floor: no document read here gives one '
            f'for {_and(nonzero, "an own margin")} with {_and(floors, "an own floor")}.'
            f'{unsaid} Margin first leaves the bands raised at the floor itself, floor first at '
            'the floor '
            'plus the margin', detail=of_param('order'))
    return _Order(known.order, params.unsent('order', known.order), [
        (f'Order: {ORDER_WORDS[known.order]}, as {_title_of(nonzero[0])} has it '
         f'({known.reference})'),
        *(['The floor is an own one, and that order is said of the document\'s']
          if FREE in floors else [])],
        [{'name': f'Order of margin and floor, {nonzero[0]}', 'reference': known.reference,
          'sets': {'order': known.order}}], nonzero, floors)


def workmanship_floor(project: Any, params: Resolved) -> list[dict]:
    """`project.workmanship_floor`: a random specification raised to a stated floor where it is
    under it, as one of its own beside the one it was. Nothing is lowered, the band is not
    widened, and what is the floor's and not the data's is said channel by channel. A profile
    under the floor nowhere is left as it is, and the step says so. On a profile that carries a
    margin, the floor is raised by it where the order is floor first (`_order_asked`)."""
    from hertzforge.core.author import SpecificationDraft

    name = params['specification']
    called, at, floor, preset = _floor_asked(params)
    spec = project[name]
    references = spec.reference_dof or list(spec.response_dof)
    if any(a != b for a, b in zip(references, spec.response_dof, strict=True)):
        raise refused(f'{name} has cross terms: a level raised by itself changes what they '
                      'mean, so a floor goes on the levels before the matrix is written')
    if spec.interpolation == 'bin':
        raise refused(f'{name} is written on a controller\'s lines; raise the profile it was '
                      'made from, which has breakpoints')
    held, _floors = _margins_behind(project, params['derivation'], name)
    order = _order_asked(params, held, [params['floor']], MARGIN_FIRST)
    params, margin = order.params, sum(db for _each, db in held)
    if order.order == FLOOR_FIRST:
        floor = floor * db_ratio(margin, what='a margin')
        called = f'{called}, {margin:+g} dB of margin on it'
    with core_refusals():
        draft = SpecificationDraft.from_specification(spec)
        if set(draft.dims) != {'acceleration'}:
            raise refused(f'{name} is not all acceleration, and a workmanship floor is an '
                          'acceleration density')
        lifts = [lift_to_floor(draft.frequencies, row, at, floor) for row in draft.levels]
    raised = any(each.bands for each in lifts)
    # a breakpoint left out for having no level, and whatever else the sheet does not carry
    notes = [f'{name}: {each}' for each in draft.notes]
    if order.order:
        notes += [f'{name} already carries {margin:+g} dB of margin', *order.said]
    elif not params['derivation'] and 'margin' in ' '.join(spec.comment or ()):
        notes.append(f'{name} says it already carries a margin, and the floor was compared with '
                     f'the level it gave: {spec.comment[0]}')
    if lifts[0].unfloored:
        notes.append('The floor asks nothing ' + ' or '.join(
            f'from {hertz(a, b)}' for a, b in lifts[0].unfloored) + '.')
    if not raised:
        notes.append(f'{name} is under the floor nowhere, so nothing was changed.')
    with (core_refusals(),
          step_of(project, FLOOR, params, 'shape', {'specification': [name]}) as step):
        made = name
        if raised:
            for frequency in np.unique(np.concatenate([each.frequencies for each in lifts])):
                draft = draft.with_breakpoint(frequency)
            draft = draft._copy(levels=[
                log_interpolate(draft.frequencies, each.frequencies, each.levels).tolist()
                for each in lifts])
            made = project.author_specification(name, draft, name=f'{name} with Floor')
        found = _said_of_floor(made, called, draft.channels, lifts) + order.findings(made)
        fitted = _fitted_at(project, params['derivation'], name) if params['derivation'] else None
        found += steep(made, project[made], float(
            STEEPEST_DB if fitted is None else fitted['params'].get('max_slope', STEEPEST_DB)),
            [*(each for lift in lifts for each in lift.edges),
             *_floor_edges(project, params['derivation'], name)])
        step.produced.append(made)
        reason = params['reason'].strip()
        step.note = sentences([f'{name} raised to a floor: {called}'
                               + (f'. {reason}' if reason else ''), *notes])
        step.presets += [preset, *order.presets]
        put_findings(step, name, found)
    lines, table = [], []
    for k, (dof, lift) in enumerate(zip(draft.channels, lifts, strict=True)):
        lines.append(v.drawable(f'{name}, {dof}', 'measured', spec.abscissa,
                                np.abs(spec.ordinate[k]), True))
        if raised:
            lines.append(v.drawable(f'{made}, {dof}', 'reference', lift.frequencies,
                                    lift.levels, True))
        table += [[dof, f'{low_to_high(each["low"], each["high"]):.4g}', f'{each["most_db"]:.2f}',
                   f'{each["mean_db"]:.2f}', f'{100.0 * each["share"]:.1f}']
                  for each in lift.bands]
    lines.append(v.drawable(called, 'limit', at, floor, True))
    rows = [v.row('Floor', called, None, 'info'),
            v.row('Rests on', rests_on(preset), None, 'info')]
    unit = unit_text('acceleration')
    for dof, lift in zip(draft.channels, lifts, strict=True):
        rows += [v.row(f'{dof}, rms before', lift.rms_before, unit, 'info'),
                 v.row(f'{dof}, rms after', lift.rms_after, unit, 'info'),
                 v.row(f'{dof}, mean square in the bands raised', 100.0 * lift.share, '%', 'info'),
                 v.row(f'{dof}, mean square the floor added', 100.0 * lift.added_share, '%',
                       'info')]
    rows += v.notes([each.describe() for each in found], 'warn') + v.notes(notes, 'info')
    views = [v.spectrum(f'{name} against the floor', v.axis('Frequency', 'Hz', 'log'),
                        v.axis('PSD', unit_text(spec.ordinate_dim[0]), 'log'), lines,
                        link='frequency')]
    if table:
        views.append(v.table('Bands raised to the floor',
                             ['Channel', 'Hz', 'Most added [dB]', 'Mean square added [dB]',
                              'Share of the mean square (%)'], table))
    return [*views, v.reading('Workmanship floor', rows)]


def _said_of_floor(name: str, called: str, channels: Sequence[str], lifts: Sequence[Any]
                   ) -> list[SpecifyFinding]:
    """The findings of a floor: whose level it is, a channel, and where the floor goes on past
    the profile, once, since every channel has the same band."""
    found = [SpecifyFinding.of(
        'level_from_floor', record_name=name, channel_name=dof,
        bands=tuple((each['low'], each['high']) for each in lift.bands),
        measured=max(each['most_db'] for each in lift.bands), unit='dB',
        measure=f'added at most by {called}',
        effect=f'The level in these bands is the floor\'s, not the data\'s: '
               f'{100.0 * lift.share:.1f}% of the mean square is in them.',
        facts={'floor': called, 'share': lift.share},
        details={'bands': lift.bands, 'share': lift.share, 'added_share': lift.added_share,
                 'rms_before': lift.rms_before, 'rms_after': lift.rms_after})
        for dof, lift in zip(channels, lifts, strict=True) if lift.bands]
    if lifts[0].beyond:
        found.append(SpecifyFinding.of(
            'floor_beyond_profile', record_name=name, bands=tuple(lifts[0].beyond),
            effect='Nothing is specified there, so the floor is not met there. Shape the '
                   'profile over the floor\'s band to have it.'))
    return found


# ---- Margin -------------------------------------------------------------------------------------

PRESET = Param('preset', 'Margin', 'enum', default=FREE, options=(
    Option(FREE, 'Own value'),
    *(Option(each.name, f'{each.family} {each.purpose}, {each.decibels:+g} dB',
             help=margin_help(each.name)) for each in MARGINS.values())))
OWN_MARGIN = Param('margin_db', 'Own margin', 'number', default=0.0, unit='dB', min=-40.0,
                   max=40.0, step=0.5, shown_with=('preset', FREE))


def add_margin(project: Any, params: Resolved) -> list[dict]:
    """`project.add_margin`: a specification with decibels added to every level, as one of its
    own beside the one it was, by a document's margin (`mission.MARGINS`) or an own value with
    its reason. A matrix is raised whole: each cross term keeps its coherence and phase. It is a step
    apart from the statistic. On a profile raised to a floor it goes on
    all of it, which is the order floor first; where the order is the other it is refused."""
    from hertzforge.core.author import SpecificationDraft

    name = params['specification']
    reason = params['reason'].strip()
    if params['preset'] == FREE:
        if not reason:
            raise refused('a margin of your own needs its reason', detail=of_param('reason'))
        decibels, called, floor = float(params['margin_db']), 'Margin stated', ''
        preset = own_preset(called, {'margin_db': decibels})
    else:
        chosen = margin_of(params['preset'])
        if params['margin_db'] not in (0.0, chosen.decibels):
            raise refused(f'{params["margin_db"]:g} dB is not the {chosen.decibels:g} dB of '
                          f'{margin_words(chosen.name)}; pick Own value to add it',
                          detail=of_param('preset'))
        decibels, called = chosen.decibels, chosen.name
        preset = {'name': called, 'reference': chosen.reference, 'sets': {'margin_db': decibels}}
        reason = reason or f'{chosen.family} {chosen.purpose}'
        floor = floor_of_table(chosen.name, floors_on(
            _steps_behind(project, params['derivation']), name))
        # what was added, which the preset chose
        params = params.unsent('margin_db', decibels)
    held, floors = _margins_behind(project, params['derivation'], name)
    presets = [each for each, _db in held if each != FREE]
    if presets and params['preset'] != FREE:
        raise refused(f'{name} already carries {margin_words(presets[0])}, and margins from two '
                      f'documents, or two of one, are not added; add {margin_words(called)} to '
                      'the profile without a margin')
    order = _order_asked(params, [(params['preset'], decibels)], [each for each, _on in floors],
                         FLOOR_FIRST)
    params = order.params
    if order.order == MARGIN_FIRST:
        raise refused(f'the margin comes first here: {". ".join(order.said)}. Add the margin to '
                      f'{floors[-1][1]}, which is {name} before its floor, and apply the floor to '
                      'that')
    lowered = below_zero(project, params, [name], decibels)
    found = [*([] if lowered is None else [lowered]), *order.findings(name)]
    notes = list(order.said)
    if held:
        notes.append(f'{name} already carries ' + ', '.join(
            f'{db:+g} dB ({margin_words(each)})' for each, db in held)
            + f'; {sum(db for _each, db in held) + decibels:+g} dB in all.')
    if not params['derivation'] and 'margin' in ' '.join(project[name].comment or ()):
        notes.append(f'{name} says it already carries a margin: {project[name].comment[0]}')
    with core_refusals():
        spec = project[name]
        matrix = any(a != b for a, b in zip(spec.reference_dof or spec.response_dof,
                                            spec.response_dof, strict=True))
        draft = None if matrix else SpecificationDraft.from_specification(spec)
        with step_of(project, MARGIN, params, 'margin_duration',
                     {'specification': [name]}) as step:
            # a sheet holds a cross term as one coherence and phase, which a matrix's are not
            added = (project.scale_levels(name, decibels, into=after(name, 'with Margin'))
                     if draft is None else
                     project.author_specification(name, draft.scaled_db(decibels),
                                                  name=after(name, 'with Margin')))
            step.produced.append(added)
            step.note = sentences([f'{decibels:+g} dB of margin on {name}: {reason}',
                                   *([floor_said(floor)] if floor else []), *notes])
            step.presets += [preset, *order.presets]
            step.quality.append({
                'record': name, 'margin': picked_margin(PRESET, params['preset'], decibels,
                                                        preset['reference'] or OWN),
                **({'minimum_workmanship': floor} if floor else {})})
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
    rows += v.notes([floor_said(floor)] if floor else [], 'info')
    rows += v.notes([each.describe() for each in found], 'warn') + v.notes(notes, 'warn')
    return [v.spectrum(f'{added}, {decibels:+g} dB on {name}', v.axis('Frequency', 'Hz', 'log'),
                       v.axis('PSD', unit_text(project[name].ordinate_dim[0]), 'log'), lines,
                       link='frequency'),
            v.reading('Margin', rows)]


OPERATIONS = all_whole((
    Operation(
        id=COMBINE, title='Combine Sources', workspace='specify',
        summary='The limit over the records of one or more sources, by a named statistic, as a '
                'spectrum of its own. Weights and uncertainty are the event\'s unless given, as '
                '"Name: number; Name: number". Records "12" is read from every source, and a '
                'limit is over the records of one channel unless they are said to be pooled.',
        params=(Param('source', 'Measured', 'enum', options_from='objects:psd'), RECORDS, MORE,
                MORE_RECORDS, STATISTIC, COVERAGE, CONFIDENCE, K_ABOVE, ABOVE, SIGMA_NAMED, WEIGHTS,
                ADDERS, SHARED_LOW, SHARED_HIGH, DOF, POOL, KEEP, INSIDE),
        outputs=('spectrum', 'reading'), run=combine_sources, previews=True,
        previews_in_place=True, commits='keep', edits_when=lambda params: params['keep']),
    Operation(
        id=SHAPE, title='Shape Profile', workspace='specify',
        summary='A profile over a limit in at most the breakpoints allowed, over the band stated. '
                'It is never under a limit given line by line; it meets a limit given in bands by '
                'the reading chosen, each band\'s mean square or its steps. It says where it '
                'stands over the limit, and by how much.',
        params=(LIMIT, LOW, HIGH, HOLD, FORM, MOST, ALLOWED, BAND_RULE, RAMPS, STEEPEST, OVER, DAMAGE_B,
                DAMAGE_Q, RESONANCES, DOF, KEEP, INSIDE),
        outputs=('spectrum', 'table', 'reading'), run=shape_profile, previews=True,
        previews_in_place=True, commits='keep', edits_when=lambda params: params['keep']),
    Operation(
        id=FLOOR, title='Apply Workmanship Floor', workspace='specify',
        summary='A specification raised to a stated least level where it is under it, never '
                'lowered, with the dB added in each band and the part of the mean square that is '
                'the floor\'s. No floor is applied unless one is picked.',
        params=(SPECIFICATION, FLOOR_OF, OWN_FLOOR, FLOOR_UNIT, ORDER, REASON, INSIDE),
        outputs=('spectrum', 'table', 'reading'), run=workmanship_floor, previews=True),
    Operation(
        id=MARGIN, title='Add Margin', workspace='specify',
        summary='Decibels added to a specification for the test\'s purpose, as a step of its own '
                'with its reason. A margin under zero needs a person\'s acceptance.',
        params=(SPECIFICATION, PRESET, OWN_MARGIN, ORDER, REASON, INSIDE),
        outputs=('spectrum', 'reading'), run=add_margin, previews=True),
))
