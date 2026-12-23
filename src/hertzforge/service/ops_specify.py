"""The Specify workspace's tools on the connection's project: a test
specification derived from measured PSDs or SRSs.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from hertzforge.core.environment import content_hash

from . import projects
from . import views as v
from .descriptors import Operation, Option, Param
from .op_progress import hook
from .ops_environment import INSIDE, step_of
from .ops_project import MORE_RECORDS, RECORDS, chosen_records
from .protocol import bad_request, core_refusals, refused
from .waterfalls import axes

#: the other sources, a name to a line, read with the first as one set
MORE = Param('more', 'With', 'string', default='')
SOURCE = Param('source', 'Measured', 'enum', options_from='objects:psd|srs')
STATISTIC = Param('statistic', 'Limit', 'enum', default='tolerance', options=(
    Option('tolerance', 'Tolerance limit'), Option('distribution_free', 'Distribution-free'),
    Option('mean_k', 'Mean plus k sigma'), Option('envelope', 'Envelope')))
COVERAGE = Param('coverage', 'Coverage', 'number', default=0.95, min=0.5, max=0.999, step=0.01)
CONFIDENCE = Param('confidence', 'Confidence', 'number', default=0.5, min=0.5, max=0.999,
                   step=0.05)
MARGIN = Param('margin_db', 'Margin', 'number', default=0.0, unit='dB', step=1.0)
DOF = Param('dof', 'Written at DOF', 'string', default='')
BREAKPOINTS = Param('max_breakpoints', 'Breakpoints, at most', 'integer', default=12, min=2,
                    max=60, step=1)
K = Param('k', 'k', 'number', default=2.0, min=-10.0, max=20.0, step=0.1)
SIGMA = Param('sigma_db', 'Std. dev. stated', 'number', default=0.0, unit='dB', min=0.0,
              max=30.0, step=0.5)
OVERSHOOT = Param('max_overshoot_db', 'Overshoot', 'number', default=3.0, unit='dB',
                  min=0.0, max=40.0, step=0.5)
RMS = Param('rms', 'RMS', 'enum', default='exceed',
            options=(Option('exceed', 'Exceed'), Option('conserve', 'Conserve')))
#: what a source counts for and what is added to it, 'Name: number' each; the event's when blank
WEIGHTS = Param('weights', 'Weight per source', 'string', default='')
ADDERS = Param('adders', 'Uncertainty per source or class [dB]', 'string', default='')


def limit_settings(params: dict[str, Any]) -> dict[str, Any]:
    """The arguments `Project.field_limit` and `Project.derive_specification`
    both take, from the params both offer, each limit given only what it
    reads: Derive Specification writes the envelope Field Limit shows."""
    statistic = params['statistic']
    settings: dict[str, Any] = {
        'statistic': statistic, 'coverage': params['coverage'],
        'max_overshoot_db': params['max_overshoot_db'],
        'max_breakpoints': params['max_breakpoints'], 'rms': params['rms']}
    if statistic in ('tolerance', 'distribution_free'):
        settings['confidence'] = params['confidence']
    if statistic == 'mean_k':
        settings['k'] = params['k']
    if statistic in ('tolerance', 'mean_k') and params['sigma_db'] > 0.0:
        settings['sigma_db'] = params['sigma_db']
    return settings


def chosen_sources(project: Any, params: Mapping[str, Any]) -> list[tuple[str, list[int]]]:
    """(source, records) of each source named, in order: those said, or the largest group of
    one quantity it holds."""
    from hertzforge.drawing.viz.waterfall import waterfall_group

    more = [name.strip() for name in params['more'].split('\n') if name.strip()]
    lines = params['more_records'].split('\n') if params['more_records'].strip() else []
    if len(lines) > len(more):
        raise bad_request(f'records are said for {len(lines)} more sources, and there are '
                          f'{len(more)}')
    lines += [''] * (len(more) - len(lines))
    out: list[tuple[str, list[int]]] = []
    for name, text in zip([params['source'], *more], [params['records'], *lines], strict=True):
        if name not in project:
            raise refused(f'the project has no object {name!r}')
        if projects.kind_of(project[name]) not in SOURCE.kinds:
            raise refused(f'{name} is not a set of PSDs or SRSs')
        if any(name == each for each, _records in out):
            raise refused(f'{name} is named twice')
        data = project[name]
        named = chosen_records(text, data.num_records) if text.strip() else None
        records, _left = waterfall_group(data, named)
        if not records:
            raise refused(f'{name} has no records to derive from')
        out.append((name, records))
    return out


def listed_sources(project: Any, derivation: str) -> dict[str, dict[str, Any]]:
    """The sources the event of a derivation lists, by the object each names; none without a
    derivation, or when the event was taken out since. What a Screen or Reduce step made of one
    source is with them, as that source: its class, weight and uncertainty are the event's word
    on the same record, and neither step applied them."""
    if not derivation:
        return {}
    record = project[derivation]
    life = project.get(record.environment)
    try:
        listed = {} if life is None else {
            source['object']: source for source in life.event(record.event)['sources']}
    except ValueError:                              # the event was taken out since
        return {}
    made = made_here(project, derivation)
    for step in record.steps:
        if step['stage'] not in ('screen', 'reduce'):
            continue
        read = {entry['name'] for entry in step['reads']}
        for entry in step['produced']:
            name = entry['name']
            of = (next(iter(read)) if len(read) == 1 else
                  (project.provenance.get(name) or {}).get('source'))
            if name in made and name not in listed and of in read and of in listed:
                listed[name] = listed[of]
    return listed


def made_here(project: Any, derivation: str) -> set[str]:
    """The objects the steps of a derivation made that are still as one left them."""
    made: dict[str, set[str]] = {}
    for step in project[derivation].steps:
        for entry in step['produced']:
            made.setdefault(entry['name'], set()).add(entry['sha256'])
    return {name for name, held in made.items()
            if name in project and content_hash(project[name]) in held}


def unlisted(project: Any, derivation: str, names: Sequence[str]) -> str:
    """Which of these sources the derivation's event does not list and no step of it made, in
    words; '' for none."""
    if not derivation:
        return ''
    listed, event = listed_sources(project, derivation), project[derivation].event
    apart = [name for name in names if name not in listed]
    if apart:
        made = made_here(project, derivation)
        apart = [name for name in apart if name not in made]
    if not apart:
        return ''
    return (f'{apart[0]} is not listed as a source of {event}.' if len(apart) == 1 else
            f'{", ".join(apart)} are not listed as sources of {event}.')


def read_alike(project: Any, derivation: str, names: Sequence[str]) -> str:
    """What the derivation's event says of these sources that an operation reading every record
    alike does not use: a weight, an uncertainty adder, or that one is not among them; '' for
    nothing."""
    listed = listed_sources(project, derivation)
    weighed = [name for name in names if name in listed
               and (listed[name]['weight'] != 1.0 or listed[name]['uncertainty_db'] != 0.0)]
    said = (f'The weight and the uncertainty adder of {", ".join(weighed)} were not applied: '
            'every record is read alike.' if weighed else '')
    return ' '.join(each for each in (said, unlisted(project, derivation, names)) if each)


def drawn_sources(project: Any, chosen: Sequence[tuple[str, Sequence[int]]]
                  ) -> tuple[list[dict[str, Any]], tuple[Any, Any]]:
    """(the curves of the chosen records of each source, the axes they are on), each drawn as
    its object is: a measured PSD flat across its bins."""
    import hertzforge as hz
    from hertzforge.drawing.viz.waterfall import waterfall_arrays

    from .ops_project import _curve

    lines, on = [], None
    for name, held in chosen:
        data = project[name]
        measured = waterfall_arrays(data, held, unit_system=hz.SI, exponents=False)
        on = on or axes(data, measured['drawn'][0], 'magnitude', measured)
        apart = '' if len(chosen) == 1 else f'{name}, '
        lines += [_curve(apart + data.record_label(record), 'measured', data, x, y, 'magnitude')
                  for record, (x, y) in zip(measured['drawn'], measured['curves'], strict=True)]
    return lines, on


def derive_specification(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.derive_specification`: the limit over the chosen records of one source or of
    several read as one set, the straight-line envelope over it and the margin added, as a
    specification (`Project.derive_specification`). The records are one quantity: blank, the
    largest group of the source's records; the plot draws them under the specification derived.
    Inside a derivation it is a step of it (`ops_environment.step_of`), its sources weighed as
    Combine Sources weighs them (`ops_specify_random.source_terms`)."""
    import hertzforge as hz
    from hertzforge.drawing.viz.waterfall import waterfall_arrays

    from . import ops_specify_random as combining
    from .ops_project import _curve

    chosen = chosen_sources(project, params)
    names = [name for name, _records in chosen]
    first, records = chosen[0]
    given: tuple[Any, Any] = ((first, records) if len(chosen) == 1 else
                              ([(name, record) for name, held in chosen for record in held], None))
    terms = combining.source_terms(project, params, names,
                                   params['statistic'] in ('envelope', 'distribution_free'))
    params = terms.recorded(params)
    # a margin under zero is held as Add Margin holds it wherever a derivation records it
    lowered = (combining.below_zero(project, params, names, params['margin_db'])
               if params['derivation'] else None)
    settings = {**limit_settings(params), **terms.settings()}
    with step_of(project, 'project.derive_specification', params, 'combine',
                 {'source': names[:1], 'more': names[1:]}) as step:
        with core_refusals():
            added = project.derive_specification(
                *given, **settings, margin_db=params['margin_db'],
                dof=params['dof'].strip() or None, progress=hook())
            limit = project.source_limit(*given, **{
                key: value for key, value in settings.items()
                if key not in ('max_overshoot_db', 'max_breakpoints', 'rms')})
        step.produced.append(added)
        _count, _need, short = combining.record_count(
            limit, terms, [name for name, held in chosen for _record in held],
            params['coverage'], params['confidence'])
        said = [combining.said_of_classes(terms.classes), *terms.notes,
                unlisted(project, params['derivation'], names)]
        found = [*short, *([lowered] if lowered else [])]
        combining.describe_sources(step, chosen, terms, found, limit)
        step.note = ' '.join(each for each in said if each)
    derived = waterfall_arrays(project[added], unit_system=hz.SI, exponents=False)
    # the derived specification is drawn along its power law between breakpoints
    lines, on = drawn_sources(project, chosen)
    lines += [_curve(added, 'reference', project[added], x, y, 'magnitude')
              for (x, y) in derived['curves'][:1]]
    count = sum(len(held) for _name, held in chosen)
    of = first if len(chosen) == 1 else f'{len(chosen)} sources'
    views = [v.spectrum(f'{added} over {count} records of {of}', *on, lines)]
    notes = [*([step.note] if step.note else []),
             *(each.describe() for each in found)]
    if notes:
        views.append(v.reading('Notes', v.notes(notes, 'warn')))
    return views


OPERATIONS = (
    Operation(
        id='project.derive_specification', title='Derive Specification',
        workspace='specify',
        summary='A test specification from measured PSDs or SRSs: the statistical '
                'limit over the records, the straight-line envelope over it, and a '
                'margin. Records "1-8"; blank for the largest group of one quantity. '
                'A set over several DOFs is written at the DOF named. Several sources are '
                'read as one set. Run as a step of a derivation, it is recorded there.',
        params=(SOURCE, RECORDS, MORE, MORE_RECORDS, STATISTIC, COVERAGE, CONFIDENCE, K, SIGMA, OVERSHOOT, RMS,
                MARGIN, BREAKPOINTS, DOF, WEIGHTS, ADDERS, INSIDE),
        outputs=('spectrum', 'reading'), run=derive_specification),
)
