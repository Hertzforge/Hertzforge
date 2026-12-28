"""The Specify workspace's tools on the connection's project: a test
specification derived from measured PSDs or SRSs.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any

import numpy as np

from hertzforge.core.band_cover import MEAN_SQUARE, STEPS
from hertzforge.core.compliance import log_log_area
from hertzforge.core.derivation import being_replayed, carried_sources, made_from
from hertzforge.core.environment import content_hash
from hertzforge.core.specify_findings import SpecifyFinding, first_few
from hertzforge.core.wording import count_of, joined

from . import projects, stated_band
from . import views as v
from .descriptors import Operation, Option, Param, Resolved
from .op_progress import Passed, hook
from .ops_environment import INSIDE, step_of
from .ops_project import MORE_RECORDS, RECORDS, chosen_records
from .protocol import ProtocolError, bad_request, core_refusals, of_param, refused
from .stated_terms import below_zero
from .step_facts import TO_ENDS
from .waterfalls import axes
from .whole_steps import all_whole

#: the other sources, a name to a line, read with the first as one set
MORE = Param('more', 'With (blank: the first alone)', 'string', default='')
SOURCE = Param('source', 'Measured', 'enum', options_from='objects:psd|srs')
STATISTIC = Param('statistic', 'Limit', 'enum', default='tolerance', options=(
    Option('tolerance', 'Tolerance limit'), Option('distribution_free', 'Distribution-free'),
    Option('mean_k', 'Mean plus k sigma'), Option('envelope', 'Envelope')))
COVERAGE = Param('coverage', 'Coverage', 'number', default=0.95, min=0.5, max=0.999, step=0.01,
                 shown_with=('statistic', 'tolerance', 'distribution_free', 'envelope'))
CONFIDENCE = Param('confidence', 'Confidence', 'number', default=0.5, min=0.5, max=0.999,
                   step=0.05,
                   shown_with=('statistic', 'tolerance', 'distribution_free'))
MARGIN = Param('margin_db', 'Margin', 'number', default=0.0, unit='dB', step=1.0)
DOF = Param('dof', 'Written at DOF (blank: the source\'s)', 'string', default='',
            required_when='the records are of more than one channel')
#: no default in a form: how many are enough is not known. A request without it takes the
#: `Project` method's own, and what is made says so (`counted`)
BREAKPOINTS = Param('max_breakpoints', 'Breakpoints, at most', 'integer', default=None, min=2,
                    max=60, step=1, required_when='the profile is kept; preview without it to '
                                                  'see what each count costs')
#: what a form's Preview and Apply send, false and true; a request without it goes ahead, as one
#: always has
KEEP = Param('keep', 'Keep', 'boolean', default=True)
K = Param('k', 'k', 'number', default=2.0, min=0.0, max=20.0, step=0.1,
          shown_with=('statistic', 'mean_k'))
SIGMA = Param('sigma_db', 'Std. dev. stated (0: from the records)', 'number', default=0.0, unit='dB', min=0.0,
              max=30.0, step=0.5, required_when='a tolerance limit rests on one record',
              shown_with=('statistic', 'tolerance', 'mean_k'))
OVERSHOOT = Param('max_overshoot_db', 'Overshoot', 'number', default=3.0, unit='dB',
                  min=0.0, max=40.0, step=0.5)
RMS = Param('rms', 'RMS of the profile against the limit\'s', 'enum', default='exceed', options=(
    Option('exceed', 'Exceeds it: the profile is nowhere under the limit'),
    Option('conserve', 'Is the same: the profile is under the limit in places')))
#: the band a limit is taken over: past it a record may hold only the roll-off of its filter
FROM = Param('low', 'From (0: the band the sources share)', 'number', default=0.0, unit='Hz',
             min=0.0, step=10.0)
TO = Param('high', 'To (0: the band the sources share)', 'number', default=0.0, unit='Hz',
           min=0.0, step=10.0)
#: the same in a derivation, where Screen may have been told the lowest of interest
SHARED_LOW = Param('low', 'From (0: the lowest stated at Screen, else the band the sources share)',
                   'number', default=0.0, unit='Hz', min=0.0, step=10.0)
SHARED_HIGH = TO
#: what "exceed" is over a limit of bands: what each choice holds and what it costs, before either
#: is chosen
BAND_RULE = Param('band_rule', 'Over a limit of bands, the profile holds', 'enum',
                  default=MEAN_SQUARE, options=(
    Option(MEAN_SQUARE, 'Each band\'s mean square', help=(
        'In every band the profile\'s mean square over the band is at least the band\'s level, '
        'so it never holds less area than the limit, in any band or in all. It may pass under a '
        'corner of the limit\'s steps inside a band. This is the program\'s default and not a '
        'judgment of the test; Cover the steps would add that no part of a band is under '
        'its level.')),
    Option(STEPS, 'Cover the steps', help=(
        'The profile is at or above each band\'s level from edge to edge, and at the higher of '
        'two bands on the edge they share, so no part of a band is under it. That usually takes '
        'more area (0.3 to 1.8 dB on the limits it was tried on), with steeper lines and as '
        'many breakpoints or more. A limit at lines is covered at every line whichever is '
        'chosen.'))))
BAND_RULE_TITLE = {str(each.value): each.label for each in BAND_RULE.options}
#: what a source counts for and what is added to it, 'Name: number' each; the event's when blank
WEIGHTS = Param('weights', 'Weight per source (blank: the event\'s)', 'string', default='',
                structured='name_value')
ADDERS = Param('adders', 'Uncertainty per source or class [dB] (blank: the event\'s)', 'string', default='',
               structured='name_value', reads=(
                   'a bare number is in dB; or type it, "Run 1: 3 dB"'))


def typed_dof(params: Mapping[str, Any], name: str) -> str:
    """The DOF typed for what is made of the object of this name, '' for none. One that is none
    is refused before anything is worked out."""
    from hertzforge.core.validate import dofs

    typed = params['dof'].strip()
    try:
        return dofs([typed], allow_unknown=True)[0]
    except ValueError:
        raise bad_request(f"{typed!r}, the DOF typed for what is made of {name}, is no DOF: type a "
                          "node and a direction, such as '101Z+', or leave it blank for the "
                          "record's own", of_param('dof')) from None


def written_elsewhere(name: str, written: str | Sequence[str],
                      dofs: Iterable[str]) -> list[SpecifyFinding]:
    """The finding on levels written at a DOF the records are not of: at another DOF than the one
    they are of, or, where they are of several, in a direction none of them has."""
    of = list(dict.fromkeys(each.rstrip('+-') for each in dofs if each))
    asked = [each for each in ([written] if isinstance(written, str) else written) if each]

    def direction(dof: str) -> str:
        return dof.lstrip('0123456789')

    out = [each for each in asked if of and (each_of := each.rstrip('+-')) not in of
           and (len(of) == 1 or direction(each_of) not in {direction(dof) for dof in of})]
    if not out:
        return []
    said = first_few(of)
    return [SpecifyFinding.of(
        'written_elsewhere', record_name=name, facts={'written': out, 'of': of},
        effect=f'The records are of {said}, and the levels are written at {first_few(out)}. They '
               f'are the levels measured at {said}, and no transfer from there was applied.')]


def looked_at(params: Resolved) -> tuple[Resolved, bool]:
    """The params without `KEEP`, which no step records, and whether they ask only to look."""
    return Resolved({key: value for key, value in params.items() if key != KEEP.name},
                    params.given - {KEEP.name}), not params[KEEP.name]


def counted(params: Any) -> tuple[Any, str]:
    """The params with a count of breakpoints, and what to say of it: the program's own where a
    script gave none, which is said to be that and no judgment. A form that applies sends `KEEP`,
    and is refused without a count."""
    from hertzforge.project import _FIELD_BREAKPOINTS

    from .ops_specify_random import needs_count

    if params['max_breakpoints'] is not None:
        return params, ''
    if KEEP.name in params.given and params[KEEP.name]:
        raise needs_count()
    return params.unsent('max_breakpoints', _FIELD_BREAKPOINTS), (
        f'The count of breakpoints, {_FIELD_BREAKPOINTS} at most, was the program\'s default and '
        'no judgment that it is enough')


def limit_settings(params: dict[str, Any]) -> dict[str, Any]:
    """The arguments `Project.field_limit` and `Project.derive_specification`
    both take, from the params both offer, each limit given only what it
    reads: Derive Specification writes the envelope Field Limit shows."""
    statistic = params['statistic']
    settings: dict[str, Any] = {
        'statistic': statistic, 'coverage': params['coverage'],
        'max_overshoot_db': params['max_overshoot_db'],
        'max_breakpoints': params['max_breakpoints'], 'rms': params['rms'],
        'band_rule': params['band_rule']}
    if statistic in ('tolerance', 'distribution_free'):
        settings['confidence'] = params['confidence']
    if statistic == 'mean_k':
        settings['k'] = params['k']
    if statistic in ('tolerance', 'mean_k') and params['sigma_db'] > 0.0:
        settings['sigma_db'] = params['sigma_db']
    return settings


def not_channels(data: Any, name: str, text: str) -> None:
    """Refuse the names of channels typed where record numbers are asked for, with the number each
    has."""
    dofs = [str(each) for each in data.response_dof]
    for part in text.replace(',', ' ').split():
        if part in dofs or re.fullmatch(r'\d+R?[XYZ][+-]?', part, re.IGNORECASE):
            of = [k for k, dof in enumerate(dofs) if dof.upper() == part.upper()]
            raise bad_request(
                f'{name}: {part!r} looks like the name of a channel, and Records takes the numbers '
                f'of records, as the project\'s tree lists them under {name}. ' + (
                    f'{part} is {_records(of)}' if of else f'No record of {name} is of {part}')
                + '. A channel picked in the tree fills Records with its number')


def chosen_sources(project: Any, params: Mapping[str, Any], whole: bool = False
                   ) -> list[tuple[str, list[int]]]:
    """(source, records) of each source named, in order: those said, or the largest group of
    one quantity it holds. The records said for the first are read from every other that has no
    line of its own. With `whole` records said of a second quantity are refused, not left out."""
    from hertzforge.drawing.viz.waterfall import waterfall_group

    more = [name.strip() for name in params['more'].split('\n') if name.strip()]
    lines = params['more_records'].split('\n') if params['more_records'].strip() else []
    if len(lines) > len(more):
        raise bad_request(f'records are said for {count_of(len(lines), "more source")}, and there '
                          f'are '
                          f'{len(more)}')
    lines += [''] * (len(more) - len(lines))
    lines = [line if line.strip() else params['records'] for line in lines]
    out: list[tuple[str, list[int]]] = []
    for name, text in zip([params['source'], *more], [params['records'], *lines], strict=True):
        if name not in project:
            raise refused(f'the project has no object {name!r}')
        if projects.kind_of(project[name]) not in SOURCE.kinds:
            raise refused(f'{name} is not a set of PSDs or SRSs')
        if any(name == each for each, _records in out):
            raise refused(f'{name} is named twice')
        data = project[name]
        not_channels(data, name, text)
        try:
            named = chosen_records(text, data.num_records) if text.strip() else None
        except ProtocolError as error:
            raise bad_request(f'{name}: {error}') from error
        records, left = waterfall_group(data, named)
        if whole and named and left:
            are = 'is' if len(left) == 1 else 'are'
            raise refused(f'{name}: {_records(left)} of those typed {are} of another quantity '
                          'than the rest; type the records of one quantity', detail=of_param('records'))
        if not records:
            raise refused(f'{name} has no records to derive from')
        out.append((name, records))
    return out


def _records(held: Sequence[int]) -> str:
    """Records counted from 0, as a person numbers them."""
    runs: list[list[int]] = []
    for k in sorted(held):
        if runs and k == runs[-1][1] + 1:
            runs[-1][1] = k
        else:
            runs.append([k, k])
    said = ', '.join(f'{a + 1}' if a == b else f'{a + 1}-{b + 1}' for a, b in runs)
    return f'record{"s" * (len(held) > 1)} {said}'


def channels_of(project: Any, chosen: Sequence[tuple[str, Sequence[int]]]) -> dict[str, int]:
    """How many of the chosen records are of each channel: a point and a direction, either way
    along it, and for a cross term the pair."""
    out: dict[str, int] = {}
    for name, held in chosen:
        data = project[name]
        references = data.reference_dof or list(data.response_dof)
        for k in held:
            dof, other = data.response_dof[k], references[k]
            called = dof if other == dof else f'{dof} with {other}'
            same = next((each for each in out if each.rstrip('+-') == called.rstrip('+-')), called)
            out[same] = out.get(same, 0) + 1
    return out


def pooled_said(channels: Mapping[str, int]) -> str:
    """'24 channels: 101X+ 2, 101Y+ 2, 101Z+ 2 and 21 more', the count of records of each."""
    return first_few([f'{name or "no DOF"} {count}' for name, count in channels.items()])


def read_said(project: Any, chosen: Sequence[tuple[str, Sequence[int]]]) -> str:
    """Which records are read from which source, once where it is the same from each."""
    said = []
    for name, held in chosen:
        dofs = list(dict.fromkeys(project[name].response_dof[k] for k in held))
        said.append((name, f'{_records(held)} ({first_few(dofs)})'))
    if len(said) > 1 and len({text for _name, text in said}) == 1:
        return f'{said[0][1]} of each source'
    return '; '.join(f'{text} of {name}' for name, text in said)


def listed_sources(project: Any, derivation: str) -> dict[str, dict[str, Any]]:
    """What the event of a derivation says of the objects worked on, by name: the sources it
    lists and what its steps made of them (`core.derivation.carried_sources`, the one rule by
    which a class, a weight and an adder follow a source); none without a derivation, or when the
    event was taken out since."""
    if not derivation:
        return {}
    record = project[derivation]
    life = project.get(record.environment)
    try:
        event = None if life is None else life.event(record.event)
    except ValueError:                              # the event was taken out since
        return {}
    return {} if event is None else carried_sources(project, record, event)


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


def not_read(project: Any, derivation: str, names: Sequence[str]) -> list[str]:
    """The sources the derivation's event lists that none of these objects is or was made from."""
    listed = listed_sources(project, derivation)
    if not listed or not any(name in listed for name in names):
        return []
    record = project[derivation]
    behind, todo = set(names), list(names)
    while todo:
        name = todo.pop()
        made_of = (project.provenance.get(name) or {}).get('source')
        for step in record.steps:
            for k, made in enumerate(step['produced']):
                if made['name'] != name:
                    continue
                read = set(made_from(step, k))
                # one product for each record read, which the project knows it was made of
                if step['stage'] in ('screen', 'reduce') and made_of in read:
                    read = {made_of}
                todo += read - behind
                behind |= read
    return [each['object'] for each in project[record.environment].event(record.event)['sources']
            if each['object'] not in behind]


def read_alike(project: Any, derivation: str, names: Sequence[str]) -> str:
    """What the derivation's event says of these sources that an operation reading each record by
    itself leaves to what reads its products: a weight, an uncertainty adder, or that one is not
    among them; '' for nothing."""
    listed = listed_sources(project, derivation)
    weighed = [name for name in names if name in listed
               and (listed[name]['weight'] != 1.0 or listed[name]['uncertainty_db'] != 0.0)]
    said = ('The weight and the uncertainty adder the event states go with what is made of '
            f'{", ".join(weighed)}, and are applied where those are combined.' if weighed else '')
    return joined((said, unlisted(project, derivation, names)))


def _inside(data: Any, over: Any) -> Any:
    """A PSD's lines inside the band of the lines `over`; any other object as it is."""
    from hertzforge.core.data import Psd

    if over is None or type(data) is not Psd:
        return data
    lines = np.asarray(data.abscissa, dtype=float)
    keep = (lines >= over[0] * (1.0 - 1e-9)) & (lines <= over[-1] * (1.0 + 1e-9))
    if keep.all() or keep.sum() < 2:
        return data
    width = getattr(data, 'bandwidth', None)
    made = Psd(lines[keep], np.asarray(data.ordinate)[:, keep], **data.record_fields(),
               bandwidth=None if width is None else np.asarray(width)[keep])
    made.scale_db, made.source = data.scale_db, data.source
    return made


def drawn_sources(project: Any, chosen: Sequence[tuple[str, Sequence[int]]], over: Any = None
                  ) -> tuple[list[dict[str, Any]], tuple[Any, Any]]:
    """(the curves of the chosen records of each source, the axes they are on), each drawn as
    its object is: a measured PSD flat across its bins. With the lines of a limit in `over`, only
    in the band of the limit."""
    import hertzforge as hz
    from hertzforge.drawing.viz.waterfall import waterfall_arrays

    from .ops_project import _curve

    lines, on = [], None
    for name, held in chosen:
        data = _inside(project[name], over)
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
    Combine Sources weighs them (`ops_specify_random.source_terms`). Without `keep` it is only
    drawn, and with no count of breakpoints what each count costs is (`_derived_looked_at`)."""
    import hertzforge as hz
    from hertzforge.drawing.viz.waterfall import waterfall_arrays

    from . import ops_specify_random as combining
    from .ops_project import _curve

    if params[KEEP.name]:
        params, count_said = counted(params)
    params, looking = looked_at(params)
    chosen = chosen_sources(project, params)
    names = [name for name, _records in chosen]
    params, own = combining.one_alone(params, sum(len(held) for _name, held in chosen))
    dof = typed_dof(params, names[0])
    first, records = chosen[0]
    given: tuple[Any, Any] = ((first, records) if len(chosen) == 1 else
                              ([(name, record) for name, held in chosen for record in held], None))
    terms = combining.source_terms(project, params, names,
                                   params['statistic'] in ('envelope', 'distribution_free'))
    # run alone on one source, with nothing stated of it, it is the analysis operation: it says
    # what a derivation keeps only where one is named or several sources are read together
    channels = channels_of(project, chosen)
    told = any(params[key].strip() for key in ('derivation', 'more', 'weights', 'adders'))
    params = terms.recorded(params)
    # a margin under zero is held as Add Margin holds it wherever a derivation records it
    lowered = (below_zero(project, params, names, params['margin_db'])
               if params['derivation'] else None)
    params, from_stated = stated_band.filled_in(project, params, names)
    full, ends = combining.filled_band(project, params, names)
    settings = {**limit_settings(params), **terms.settings(), 'band': full}
    # the profile runs over the band stated, and not from the center of its first band to that of
    # its last. A step recorded before that was so is done again as it was
    replayed = being_replayed()
    to_ends = full is not None and (replayed is None or any(entry.get(
        TO_ENDS) for entry in replayed.record.steps[replayed.step].get('quality') or ()))
    if to_ends:
        settings['to_ends'] = True
    if looking:
        return _derived_looked_at(project, params, chosen, given, settings, dof, [
            *own, *terms.notes, *from_stated,
            *filter(None, [combining.said_of_pooling(channels)]), *(each.describe() for each in (
                *ends, *written_elsewhere(names[0], dof, channels), *terms.found,
                *([lowered] if lowered else [])))])
    with step_of(project, 'project.derive_specification', params, 'combine',
                 {'source': names[:1], 'more': names[1:]}) as step:
        with core_refusals():
            # what may take long and be cancelled comes before anything is added
            limit = project.source_limit(*given, **{
                key: value for key, value in settings.items() if key not in combining.FITTED})
            bar = Passed(2)
            past = combining.past_overshoot(limit, params, names[0], bar.within)
            bar.at(1)
            added = project.derive_specification(
                *given, **settings, margin_db=params['margin_db'],
                dof=dof or None, progress=bar.within)
            bar.at(2)
            past = [replace(each, record_name=added) for each in past]
        found: list[Any] = []
        if told:
            step.produced.append(added)
            _count, _need, short = combining.record_count(
                limit, terms, [name for name, held in chosen for _record in held],
                params['coverage'], params['confidence'])
            said = [*own, combining.said_of_classes(terms.classes), *terms.notes,
                    *(f'{each}.' for each in from_stated),
                    combining.said_of_pooling(channels),
                    unlisted(project, params['derivation'], names)]
            found = [*ends, *written_elsewhere(names[0], dof, channels), *short, *terms.found,
                     *([lowered] if lowered else []), *past, *stated_band.under_it(
                         project, params['derivation'], names[0], limit.frequencies,
                         limit.count, limit.levels, limit.fieldset.db_scale)]
            if params['rms'] == 'conserve':
                found += combining.under_to_keep_rms(limit, project[added], params['margin_db'],
                                                     added, params['band_rule'])
            combining.describe_sources(step, chosen, terms, found, limit, channels)
            if limit.kind == 'psd':
                # the profile as derived, before the margin, against the limit it was fitted over
                made = project[added]
                area = log_log_area(made.abscissa, np.abs(made.ordinate[0]))
                over = (10.0 * float(np.log10(area / limit.fieldset.area(limit.levels)))
                        - params['margin_db'])
                read = limit.fieldset.area_read
                rule = limit.band_rule(params['band_rule'])
                said.append(combining.area_said(over, read, rule) + '.')
                said += [f'{each}.' for each in combining.fitting_said(
                    limit, params['band_rule'], len(made.abscissa))]
                step.quality.append({'record': names[0], 'area_added_db': over,
                                     'limit_area_read': read,
                                     **({'band_rule': rule} if rule else {}),
                                     **({TO_ENDS: True} if to_ends and limit.fieldset.band_edges is not None
                                        else {})})
            step.note = joined([*said, count_said])
        elif own:
            count_said = joined([*own, count_said])
    derived = waterfall_arrays(project[added], unit_system=hz.SI, exponents=False)
    # the derived specification is drawn along its power law between breakpoints
    lines, on = drawn_sources(project, chosen, limit.frequencies)
    lines += [_curve(added, 'reference', project[added], x, y, 'magnitude')
              for (x, y) in derived['curves'][:1]]
    count = sum(len(held) for _name, held in chosen)
    of = first if len(chosen) == 1 else f'{count_of(len(chosen), "source")}'
    at = f' at {count_of(len(channels), "channel")}' if len(channels) > 1 else ''
    views = [v.spectrum(f'{added} over {count_of(count, "record")}{at} of {of}', *on, lines)]
    pooled = '' if told else combining.said_of_pooling(channels)
    notes = [*filter(None, [step.note or joined([pooled, count_said])]),
             *(each.describe() for each in (found if told else [*ends, *past]))]
    if notes:
        views.append(v.reading('Notes', v.notes(notes, 'warn')))
    return views


def _derived_looked_at(project: Any, params: Resolved, chosen: Sequence[tuple[str, list[int]]],
                       given: tuple[Any, Any], settings: Mapping[str, Any], dof: str,
                       notes: Sequence[str]) -> list[dict]:
    """What Derive Specification would make, with nothing kept: the limit and the profile over it,
    and what each count of breakpoints costs."""
    from .ops_specify_random import FITTED, looked_over, uncounted

    title, margin = 'Derive Specification', params['margin_db']
    with core_refusals():
        limit = project.source_limit(*given, **{
            key: value for key, value in settings.items() if key not in FITTED})
    lines, on = drawn_sources(project, chosen, limit.frequencies)
    lines.append(v.drawable(limit.describe(), 'limit', limit.frequencies, limit.levels, True))
    if margin:
        notes = [*notes, f'The margin of {margin:+g} dB goes on after and is not in what is listed']
    if params['max_breakpoints'] is None:
        return uncounted(project, limit, params, limit.describe(), lines, on, title, notes)
    with core_refusals():
        fit = project.field_limit(*given, **settings, progress=hook())
        made = fit.specification(margin_db=margin, dof=dof or None)
    lines.append(v.series('Specification' + (f', with {margin:+g} dB' if margin else ''),
                          'reference', made.abscissa, np.abs(made.ordinate[0]), 'law'))
    return looked_over(project, fit, params, lines, on, title, notes)


OPERATIONS = all_whole((
    Operation(
        id='project.derive_specification', title='Derive Specification',
        workspace='specify',
        summary='A test specification from measured PSDs or SRSs: the statistical '
                'limit over the records, the straight-line envelope over it, and a '
                'margin. Records "1-8"; blank for the largest group of one quantity. '
                'A set over several DOFs is written at the DOF named. Several sources are '
                'read as one set. Run as a step of a derivation, it is recorded there. With '
                'Keep off it is only drawn, with what each count of breakpoints costs.',
        params=(SOURCE, RECORDS, MORE, MORE_RECORDS, STATISTIC, COVERAGE, CONFIDENCE, K, SIGMA, OVERSHOOT, RMS,
                BAND_RULE, MARGIN, BREAKPOINTS, SHARED_LOW, SHARED_HIGH, DOF, WEIGHTS, ADDERS, KEEP,
                INSIDE),
        outputs=('spectrum', 'table', 'reading'), run=derive_specification, previews=True,
        previews_in_place=True, commits='keep', edits_when=lambda params: params['keep']),
))
